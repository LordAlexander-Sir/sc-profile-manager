import struct

import pytest

from scpm import devices, vkb, vkbread
from scpm.devices import Device

R = "{0200231D-0000-0000-0000-504944564944}"
L = "{0211231D-0000-0000-0000-504944564944}"


def rig():
    # Windows lists half B before half A here; labels must not depend on that
    return [Device(1, "VKBsim Gladiator NXT L THQ", "{B}", L, 1, 128, 4),
            Device(2, "VKBsim Gladiator NXT L THQ", "{A}", L, 8, 128, 1),
            Device(3, "VKBsim Gladiator NXT R", "{C}", R, 8, 128, 1),
            Device(4, "Some pedals", "{D}", "{00011234-0000-0000-0000-504944564944}", 3, 0, 0)]


def make_block(fw=0x2189, type_id=0x11, fill=0):
    body = bytearray(vkb.BLOCK_SIZE)
    body[0:4] = bytes([0xFF, 0xFF, type_id, 0xFF])
    struct.pack_into("<H", body, 8, fw)
    for i in range(0x3C, 0x7C):
        body[i] = (i + fill) & 0xFF
    struct.pack_into("<I", body, 4, vkb.crc32_stm32(bytes(body[8:])))
    return bytes(body)


def test_published_check_values():
    assert vkb.crc32_stm32(b"43218765") == 0x49E3C2FB
    assert vkb.crc32_stm32(bytes(4)) == 0xC704DD7B
    assert vkb.rc4(b"Plaintext", b"Key").hex() == "bbf316e8d940af0ad3"
    assert vkbread.crc16(b"123456789") == 0x4B37


def test_ids_and_halves():
    assert vkb.vid_pid(L) == (0x231D, 0x0211)
    assert vkb.vid_pid("{6F1D2B60-D5A0-11CF-BFC7-444553540000}") is None
    d = rig()
    assert [vkb.is_vkb(x) for x in d] == [True, True, True, False]
    h = vkb.half_labels(d)
    assert h == {"{A}": "half A", "{B}": "half B"}
    assert vkb.display_name(d[0], h) == "VKBsim Gladiator NXT L THQ (half B)"
    assert vkb.firmware_text(0x2189) == "2.18.9" and vkb.firmware_text(0x220C) == "2.20.C"


def test_cfg_roundtrip_and_damage():
    block = make_block()
    cfg = vkb.cfg_encrypt(block)
    assert len(cfg) == vkb.BLOCK_SIZE
    info, back = vkb.inspect_cfg(cfg)
    assert info.ok and info.type_id == 0x11 and info.firmware == "2.18.9"
    assert back[8:] == block[8:] and back[:4] == block[:4]
    bad = cfg[:200] + bytes([cfg[200] ^ 1]) + cfg[201:]
    info, back = vkb.inspect_cfg(bad)
    assert not info.ok and back is None and "checksum" in info.problem
    info, _ = vkb.inspect_cfg(vkb.HEADER_MAGIC + bytes(100))
    assert not info.ok and info.kind == "alternate layout"


def test_diff_names_regions():
    a, b = bytearray(make_block()), bytearray(make_block())
    b[0x084] ^= 0x04          # physical axis 1
    b[0x10C] = 0x81           # physical button table
    ch = vkb.diff_blocks(bytes(a), bytes(b))
    assert [c.region for c in ch] == ["Physical axes 1-8 (sensor, calibration, filters)",
                                      "Physical buttons (functions, shift)"]
    assert "2 byte(s) differ" in vkb.describe_changes(ch)


def test_library(tmp_path):
    lib = vkb.VkbLibrary(tmp_path / "VKB")
    src = tmp_path / "r.cfg"
    src.write_bytes(vkb.cfg_encrypt(make_block()))
    e, new = lib.add(src, "VKBsim Gladiator NXT R", "first")
    assert new and e.ok and e.firmware == "2.18.9" and e.path.exists() and e.meta_path.exists()
    e2, new2 = lib.add(src, "VKBsim Gladiator NXT R", "again")
    assert not new2 and e2.path == e.path               # identical file not stored twice
    e3, _ = lib.add(None, "VKBsim Gladiator NXT R", "changed", data=vkb.cfg_encrypt(make_block(fill=3)))
    # force distinct ordering regardless of clock resolution
    e3.saved = "9999-01-01T00:00:00"
    lib.save_meta(e3)
    assert lib.previous(lib.entries()[-1]).path == e.path
    changes, note = vkb.compare_files(e.path, e3.path)
    assert changes and not note
    rep = tmp_path / "report.fp3"
    rep.write_text("<xml/>")
    er, _ = lib.add(rep, "VKBsim Gladiator NXT R")
    assert er.kind == "report"
    junk = tmp_path / "junk.cfg"
    junk.write_bytes(b"not a profile at all, definitely")
    ej, _ = lib.add(junk, "VKBsim Gladiator NXT R")
    assert not ej.ok and ej.problem
    e.note = "before firmware update"
    lib.save_meta(e)
    assert any(x.note == "before firmware update" for x in lib.entries())
    moved = lib.remove(ej)
    assert moved.exists() and "_removed" in str(moved)
    assert lib.devices() == ["VKBsim Gladiator NXT R"]


def test_device_report(tmp_path):
    d = rig()
    rs = devices.RoleStore.load(tmp_path / "roles.json")
    rs.assign("Right stick", d[2])
    hids = [vkb.HidInfo("\\\\?\\hid#vid_231d&pid_0200#x", 0x231D, 0x0200, 0x2189, "VKBsim Gladiator NXT R",
                        1, 4, 129, 64)]
    text = vkb.device_report(d, hids, {"{C}": 1, "{A}": 2, "{B}": 3}, rs, vkb.VkbLibrary(tmp_path / "V"))
    assert "VID 231D PID 0200  (VKB)" in text and "firmware 2.18.9" in text
    assert "(half A)" in text and "Star Citizen slot: js1; role: Right stick" in text


class FakeStick(vkbread.Transport):
    """Behaves like the protocol notes: answers the first request after READ_CPUID with a stale frame."""

    def __init__(self, block):
        self.token = bytes(range(16))
        self.block = block
        self.sent = []
        self.queue = []
        self.stale_next = False

    def set_feature(self, frame):
        self.sent.append(bytes(frame))
        assert frame[0] == 0x59 and frame[1] == 0xA5
        cmd = frame[2]
        assert cmd & 0xC0 == 0xC0, "only long reads may be sent"
        cmd &= 0x3F
        if cmd == vkbread.CMD_READ_CPUID:
            payload = bytearray(0x78)
            payload[0x58:0x68] = vkb.rc4(self.token, vkbread.CPUID_KEY)
            self.stale_next = True
        else:
            if self.stale_next:
                self.stale_next = False
                self.queue = [b"\x59\x5a\x4b" + bytes(126)]
                return
            payload = bytearray(vkb.rc4(self.block, self.token[:15]))
        payload = bytes(payload)
        crc = vkbread.crc16(payload)
        first = bytes([0x59]) + struct.pack("<BBHHH", 0x5A, frame[2], len(payload), 0, crc) + payload[:120]
        frames = [first.ljust(129, b"\0")]
        for i in range(120, len(payload), 128):
            frames.append((b"\x59" + payload[i:i + 128]).ljust(129, b"\0"))
        self.queue = frames

    def get_feature(self):
        return self.queue.pop(0) if self.queue else bytes([0x59]) + bytes(128)


def test_stick_read_only_sends_reads(monkeypatch):
    monkeypatch.setattr(vkbread.time, "sleep", lambda _s: None)
    block = make_block()
    stick = FakeStick(block)
    r = vkbread.read_settings(stick)
    assert r.block == block and r.firmware == "2.18.9" and r.type_id == 0x11
    assert {f[2] for f in stick.sent} == {0xCB, 0xC2}        # READ_CPUID and READ_EEPROM, nothing else
    assert not stick.queue                                   # transfer fully drained
    info, back = vkb.inspect_cfg(r.to_cfg())
    assert info.ok and back[8:] == block[8:]


def test_stick_read_rejects_bad_data(monkeypatch):
    monkeypatch.setattr(vkbread.time, "sleep", lambda _s: None)
    good = make_block()
    bad = good[:200] + bytes([good[200] ^ 1]) + good[201:]   # block CRC no longer matches
    with pytest.raises(vkbread.ReadError):
        vkbread.read_settings(FakeStick(bad))


def test_read_request_refuses_other_commands():
    with pytest.raises(ValueError):
        vkbread.read_request(0x24)          # the write command
    assert vkbread.read_request(0x02)[1:3] == b"\xa5\xc2"


def test_config_interfaces():
    hs = [vkb.HidInfo("a", 0x231D, 0x0211, 0x2189, feature_len=129),
          vkb.HidInfo("b", 0x231D, 0x0211, 0x2189, feature_len=0),
          vkb.HidInfo("c", 0x1234, 0x0001, 1, feature_len=129)]
    assert {k: [h.path for h in v] for k, v in vkbread.config_interfaces(hs).items()} == {0x0211: ["a"]}


def test_library_folder_ignores_double_spaces(tmp_path):
    lib = vkb.VkbLibrary(tmp_path / "VKB")
    lib.add(None, "VKBsim Gladiator NXT L  THQ", data=vkb.cfg_encrypt(make_block()))
    lib.add(None, "VKBsim Gladiator NXT L THQ", data=vkb.cfg_encrypt(make_block(fill=2)))
    assert lib.devices() == ["VKBsim Gladiator NXT L THQ"]
    assert len(lib.entries("VKBsim Gladiator NXT L  THQ")) == 2


def test_split_stick_block_without_ff_ff(monkeypatch):
    # Nathan's L THQ (PID 0211, fw 2.20.C) starts its block with 8d df 11 ff
    monkeypatch.setattr(vkbread.time, "sleep", lambda _s: None)
    b = bytearray(make_block(fw=0x220C))
    b[0], b[1] = 0x8D, 0xDF
    b = bytes(b)
    r = vkbread.read_settings(FakeStick(b))
    assert r.block == b and r.firmware == "2.20.C"
    info, back = vkb.inspect_cfg(r.to_cfg())
    assert info.ok and back[:4] == b[:4] and back[8:] == b[8:]
