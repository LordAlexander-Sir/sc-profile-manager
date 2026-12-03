"""List VKB HID interfaces on Windows with read-only queries.

Uses SetupAPI to find HID interfaces whose path names vendor 231D, opens each
with no read or write access (query only) and asks Windows for its USB ids,
version number (VKB puts the firmware version there), product string and
report sizes. No report is sent to or read from the device.
"""
from __future__ import annotations

import ctypes
import sys

from .vkb import VKB_VID, HidInfo


def list_vkb_interfaces() -> list[HidInfo]:
    if sys.platform != "win32":
        return []
    try:
        return _list()
    except Exception:
        return []


if sys.platform == "win32":
    from ctypes import wintypes

    class _GUID(ctypes.Structure):
        _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                    ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]

    class SP_DEVICE_INTERFACE_DATA(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("InterfaceClassGuid", _GUID),
                    ("Flags", wintypes.DWORD), ("Reserved", ctypes.c_void_p)]

    class HIDD_ATTRIBUTES(ctypes.Structure):
        _fields_ = [("Size", wintypes.ULONG), ("VendorID", wintypes.USHORT),
                    ("ProductID", wintypes.USHORT), ("VersionNumber", wintypes.USHORT)]

    class HIDP_CAPS(ctypes.Structure):
        _fields_ = [("Usage", wintypes.USHORT), ("UsagePage", wintypes.USHORT),
                    ("InputReportByteLength", wintypes.USHORT), ("OutputReportByteLength", wintypes.USHORT),
                    ("FeatureReportByteLength", wintypes.USHORT), ("Reserved", wintypes.USHORT * 17),
                    ("counts", wintypes.USHORT * 10)]

    DIGCF_PRESENT, DIGCF_DEVICEINTERFACE = 0x2, 0x10
    INVALID_HANDLE = ctypes.c_void_p(-1).value
    HIDP_STATUS_SUCCESS = 0x00110000

    def _dlls():
        sa = ctypes.WinDLL("setupapi", use_last_error=True)
        hid = ctypes.WinDLL("hid")
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        hid.HidD_GetHidGuid.argtypes = [ctypes.POINTER(_GUID)]
        hid.HidD_GetHidGuid.restype = None
        sa.SetupDiGetClassDevsW.argtypes = [ctypes.POINTER(_GUID), wintypes.LPCWSTR, wintypes.HWND, wintypes.DWORD]
        sa.SetupDiGetClassDevsW.restype = ctypes.c_void_p
        sa.SetupDiEnumDeviceInterfaces.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(_GUID),
                                                   wintypes.DWORD, ctypes.POINTER(SP_DEVICE_INTERFACE_DATA)]
        sa.SetupDiEnumDeviceInterfaces.restype = wintypes.BOOL
        sa.SetupDiGetDeviceInterfaceDetailW.argtypes = [ctypes.c_void_p, ctypes.POINTER(SP_DEVICE_INTERFACE_DATA),
                                                        ctypes.c_void_p, wintypes.DWORD,
                                                        ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
        sa.SetupDiGetDeviceInterfaceDetailW.restype = wintypes.BOOL
        sa.SetupDiDestroyDeviceInfoList.argtypes = [ctypes.c_void_p]
        k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                    wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        k32.CreateFileW.restype = ctypes.c_void_p
        k32.CloseHandle.argtypes = [ctypes.c_void_p]
        hid.HidD_GetAttributes.argtypes = [ctypes.c_void_p, ctypes.POINTER(HIDD_ATTRIBUTES)]
        hid.HidD_GetAttributes.restype = wintypes.BOOLEAN
        hid.HidD_GetProductString.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.ULONG]
        hid.HidD_GetProductString.restype = wintypes.BOOLEAN
        hid.HidD_GetPreparsedData.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        hid.HidD_GetPreparsedData.restype = wintypes.BOOLEAN
        hid.HidD_FreePreparsedData.argtypes = [ctypes.c_void_p]
        hid.HidP_GetCaps.argtypes = [ctypes.c_void_p, ctypes.POINTER(HIDP_CAPS)]
        hid.HidP_GetCaps.restype = ctypes.c_long
        return sa, hid, k32

    def interface_paths(sa, hid) -> list[str]:
        guid = _GUID()
        hid.HidD_GetHidGuid(ctypes.byref(guid))
        hdev = sa.SetupDiGetClassDevsW(ctypes.byref(guid), None, None, DIGCF_PRESENT | DIGCF_DEVICEINTERFACE)
        if not hdev or hdev == INVALID_HANDLE:
            return []
        paths = []
        try:
            i = 0
            while True:
                ifd = SP_DEVICE_INTERFACE_DATA()
                ifd.cbSize = ctypes.sizeof(SP_DEVICE_INTERFACE_DATA)
                if not sa.SetupDiEnumDeviceInterfaces(hdev, None, ctypes.byref(guid), i, ctypes.byref(ifd)):
                    break
                i += 1
                need = wintypes.DWORD()
                sa.SetupDiGetDeviceInterfaceDetailW(hdev, ctypes.byref(ifd), None, 0, ctypes.byref(need), None)
                if not need.value:
                    continue
                buf = ctypes.create_string_buffer(need.value)
                # SP_DEVICE_INTERFACE_DETAIL_DATA_W.cbSize: 8 on 64-bit, 6 on 32-bit
                ctypes.cast(buf, ctypes.POINTER(wintypes.DWORD))[0] = 8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 6
                if sa.SetupDiGetDeviceInterfaceDetailW(hdev, ctypes.byref(ifd), buf, need, None, None):
                    paths.append(ctypes.wstring_at(ctypes.addressof(buf) + 4))
        finally:
            sa.SetupDiDestroyDeviceInfoList(hdev)
        return paths


def _list() -> list[HidInfo]:
    sa, hid, k32 = _dlls()
    out = []
    want = f"vid_{VKB_VID:04x}"
    for path in interface_paths(sa, hid):
        if want not in path.lower():
            continue
        # access 0 = query only: no reads or writes possible on this handle
        h = k32.CreateFileW(path, 0, 0x1 | 0x2, None, 3, 0, None)
        if not h or h == INVALID_HANDLE:
            continue
        try:
            attr = HIDD_ATTRIBUTES()
            attr.Size = ctypes.sizeof(HIDD_ATTRIBUTES)
            if not hid.HidD_GetAttributes(h, ctypes.byref(attr)):
                continue
            info = HidInfo(path, attr.VendorID, attr.ProductID, attr.VersionNumber)
            sbuf = ctypes.create_unicode_buffer(128)
            if hid.HidD_GetProductString(h, sbuf, ctypes.sizeof(sbuf)):
                info.product = " ".join(sbuf.value.split())   # the L THQ reports "NXT L  THQ"
            pp = ctypes.c_void_p()
            if hid.HidD_GetPreparsedData(h, ctypes.byref(pp)):
                caps = HIDP_CAPS()
                if hid.HidP_GetCaps(pp, ctypes.byref(caps)) & 0xFFFFFFFF == HIDP_STATUS_SUCCESS:
                    info.usage_page, info.usage = caps.UsagePage, caps.Usage
                    info.input_len, info.feature_len = caps.InputReportByteLength, caps.FeatureReportByteLength
                hid.HidD_FreePreparsedData(pp)
            out.append(info)
        finally:
            k32.CloseHandle(h)
    return out
