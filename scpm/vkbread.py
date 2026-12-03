"""EXPERIMENTAL: read a VKB stick's settings straight off the stick (Windows).

This does what VKBDevCfg's Get button does, and nothing else. The stick's
settings are one 4096-byte block; it is requested over HID feature report
0x59 and comes back in 33 frames, which are decrypted, checked against the
stick's own CRC-32 and turned into a .cfg file VKBDevCfg can Load.

Safety rules, enforced in code below:
  * only two requests exist here, both long READS (flag 0xC0): 0x0B (the
    stick's id, needed for the transfer key) and 0x02 (the stored settings).
    There is no write, reset, calibration or bootloader command in this file;
  * every read is completed (all frames fetched) so the stick is never left
    mid-transfer;
  * nothing runs while VKBDevCfg is open, so the two never interleave;
  * a block is only kept if its CRC-32 matches the one the stick stores.

Protocol: https://github.com/brewer-corp/vkbdevcfg-explained (MIT), docs/PROTOCOL.md,
verified there on a Gladiator EVO R at firmware 2.20.C. Not yet verified on a
Gladiator NXT at firmware 2.18.9, which is why the app keeps this opt-in.
"""
from __future__ import annotations

import ctypes
import struct
import sys
import time
from dataclasses import dataclass

from . import vkb

REPORT_ID = 0x59
FEAT_LEN = 129
HDR_LEN = 8
FLAG_LONG_READ = 0xC0
CMD_READ_CPUID = 0x0B
CMD_READ_EEPROM = 0x02
ALLOWED_READS = {CMD_READ_CPUID: 0x78, CMD_READ_EEPROM: vkb.BLOCK_SIZE}
CPUID_KEY = bytes.fromhex("f91462a0d26c8d4e88c6b04c29")


def crc16(data: bytes, crc: int = 0xFFFF) -> int:
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc


def read_request(cmd: int) -> bytes:
    """The only frame this module can build: a long-read request."""
    if cmd not in ALLOWED_READS:
        raise ValueError(f"command 0x{cmd:02X} is not an allowed read")
    frame = bytearray(FEAT_LEN)
    frame[0] = REPORT_ID
    struct.pack_into("<BBHHH", frame, 1, 0xA5, cmd | FLAG_LONG_READ, ALLOWED_READS[cmd], 0, 0)
    return bytes(frame)


class StaleReply(IOError):
    pass


class ReadError(RuntimeError):
    pass


class Transport:
    """set_feature(frame) / get_feature() -> 129 bytes. Swapped out in tests."""

    def set_feature(self, frame: bytes) -> None:
        raise NotImplementedError

    def get_feature(self) -> bytes:
        raise NotImplementedError

    def close(self) -> None:
        pass


def _long_read_once(t: Transport, cmd: int, delay: float, log: list | None = None) -> bytes:
    size = ALLOWED_READS[cmd]
    t.set_feature(read_request(cmd))
    time.sleep(0.004 + delay)
    rx = t.get_feature()
    prefix, rcmd, rsize, raddr, rcrc = struct.unpack_from("<BBHHH", rx, 1)
    if log is not None:
        log.append(f"request 0x{cmd:02X} size 0x{size:X}: reply header {rx[1:1 + HDR_LEN].hex(' ')}"
                   f" (size 0x{rsize:X})")
    if prefix != 0x5A or rcmd != (cmd | FLAG_LONG_READ) or raddr != 0:
        raise StaleReply(rx[:1 + HDR_LEN].hex(" "))
    want = min(size, rsize)
    data = bytearray(rx[1 + HDR_LEN:1 + HDR_LEN + want])
    while len(data) < want:                    # always drain the whole transfer
        time.sleep(delay)
        data += t.get_feature()[1:1 + want - len(data)]
    if crc16(bytes(data)) != rcrc:
        raise IOError("transfer checksum mismatch")
    return bytes(data)


def long_read(t: Transport, cmd: int, tries: int = 4, delay: float = 0.02, log: list | None = None) -> bytes:
    """The first request after READ_CPUID gets a stale answer; check the echo and retry."""
    last = None
    for _ in range(tries):
        try:
            return _long_read_once(t, cmd, delay, log)
        except StaleReply as e:
            last = e
            time.sleep(0.05)
    raise ReadError(f"the stick did not answer the read (last reply {last})")


@dataclass
class StickRead:
    block: bytes
    firmware: str
    type_id: int

    def to_cfg(self) -> bytes:
        return vkb.cfg_encrypt(self.block)


def _valid(block: bytes) -> bool:
    return (len(block) >= 16 and block[:2] == b"\xff\xff"
            and vkb.crc32_stm32(block[8:]) == struct.unpack_from("<I", block, 4)[0])


def read_settings(t: Transport, log: list | None = None) -> StickRead:
    """Read and decrypt the settings block. `log` collects what happened, for a
    diagnostics file when a stick answers in a way this code does not expect."""
    log = [] if log is None else log
    reply = long_read(t, CMD_READ_CPUID, log=log)
    log.append(f"id reply: {len(reply)} bytes")
    token = vkb.rc4(reply[0x58:0x68], CPUID_KEY)
    cipher = long_read(t, CMD_READ_EEPROM, log=log)
    log.append(f"settings reply: {len(cipher)} bytes, starts {cipher[:16].hex(' ')}")
    block = vkb.rc4(cipher, token[:15])
    log.append(f"decrypted starts {block[:16].hex(' ')}")
    for cand in (block, cipher):               # some devices might not encrypt the block
        if _valid(cand):
            return StickRead(cand, vkb.firmware_text(struct.unpack_from("<H", cand, 8)[0]), cand[2])
    if block[:2] == b"\xff\xff":
        raise ReadError("the settings read failed their checksum; nothing was saved")
    raise ReadError("the data read does not look like VKB settings; nothing was saved")


# --------------------------------------------------------------- Windows
if sys.platform == "win32":
    from ctypes import wintypes

    class WinTransport(Transport):
        def __init__(self, path: str):
            self.k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            self.hid = ctypes.WinDLL("hid")
            self.k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                             wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
            self.k32.CreateFileW.restype = ctypes.c_void_p
            self.k32.CloseHandle.argtypes = [ctypes.c_void_p]
            for fn in (self.hid.HidD_SetFeature, self.hid.HidD_GetFeature):
                fn.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.ULONG]
                fn.restype = wintypes.BOOLEAN
            GENERIC_READ, GENERIC_WRITE = 0x80000000, 0x40000000
            h = self.k32.CreateFileW(path, GENERIC_READ | GENERIC_WRITE, 0x1 | 0x2, None, 3, 0, None)
            if not h or h == ctypes.c_void_p(-1).value:
                raise ReadError(f"could not open the stick (Windows error {ctypes.get_last_error()})")
            self.h = h

        def set_feature(self, frame: bytes) -> None:
            buf = ctypes.create_string_buffer(bytes(frame), FEAT_LEN)
            if not self.hid.HidD_SetFeature(self.h, buf, FEAT_LEN):
                raise ReadError(f"request refused (Windows error {ctypes.get_last_error()})")

        def get_feature(self) -> bytes:
            buf = ctypes.create_string_buffer(FEAT_LEN)
            buf[0] = REPORT_ID
            if not self.hid.HidD_GetFeature(self.h, buf, FEAT_LEN):
                raise ReadError(f"read refused (Windows error {ctypes.get_last_error()})")
            return buf.raw

        def close(self) -> None:
            if self.h:
                self.k32.CloseHandle(self.h)
                self.h = None


def config_interfaces(hids: list[vkb.HidInfo]) -> dict[int, list[vkb.HidInfo]]:
    """pid -> interfaces that carry a 128-byte feature report (the config channel)."""
    out: dict[int, list[vkb.HidInfo]] = {}
    for h in hids:
        if h.vid == vkb.VKB_VID and h.feature_len >= FEAT_LEN:
            out.setdefault(h.pid, []).append(h)
    return out


def read_stick(hids_for_pid: list[vkb.HidInfo], log: list | None = None) -> StickRead:
    """Try each candidate interface of one physical stick until one answers."""
    if sys.platform != "win32":
        raise ReadError("Reading from the stick needs Windows.")
    if vkb.is_vkbdevcfg_running():
        raise ReadError("Close VKBDevCfg first, so the two programs don't talk to the stick at once.")
    log = [] if log is None else log
    errors = []
    for h in hids_for_pid:
        log.append(f"interface {h.path} (feature report {h.feature_len} B, firmware {h.firmware})")
        t = None
        try:
            t = WinTransport(h.path)
            return read_settings(t, log)
        except (ReadError, OSError) as e:
            errors.append(str(e))
            log.append(f"failed: {e}")
        finally:
            if t:
                t.close()
    raise ReadError("; ".join(errors) or "this stick has no configuration interface")
