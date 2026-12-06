"""Minimal DirectShow helpers written with ctypes (no comtypes / pygrabber needed).

* list_video_devices()  -> camera names in DirectShow order (the same order
  OpenCV's CAP_DSHOW backend uses for its integer indices).
* get_ranges / get_value / set_value -> IAMCameraControl (pan, tilt, roll,
  zoom, exposure, iris, focus) and IAMVideoProcAmp (brightness, contrast, hue,
  saturation, sharpness, gamma, white balance, backlight, gain), including the
  min/max/step/default the driver reports.

Each call binds its own filter instance from the device moniker. UVC drivers
route these property calls to the hardware, so they work while OpenCV is
streaming from the same camera.
"""

from __future__ import annotations

import ctypes
import sys
import uuid
from ctypes import POINTER, byref, c_long, c_ulong, c_ushort, c_void_p, c_wchar_p

IS_WINDOWS = sys.platform == "win32"

# IAMCameraControl properties
CAMERA_CONTROL = {"pan": 0, "tilt": 1, "roll": 2, "zoom": 3, "exposure": 4, "iris": 5, "focus": 6}
# IAMVideoProcAmp properties
PROC_AMP = {
    "brightness": 0, "contrast": 1, "hue": 2, "saturation": 3, "sharpness": 4,
    "gamma": 5, "color_enable": 6, "white_balance": 7, "backlight": 8, "gain": 9,
}
FLAG_AUTO = 0x1
FLAG_MANUAL = 0x2


class _GUID(ctypes.Structure):
    _fields_ = [("data", ctypes.c_ubyte * 16)]

    def __init__(self, text: str):
        super().__init__()
        ctypes.memmove(self.data, uuid.UUID(text).bytes_le, 16)


class _VARIANT(ctypes.Structure):
    # 64-bit layout: vt + 3 reserved WORDs + 16-byte union. Only BSTR is read.
    _fields_ = [("vt", c_ushort), ("r1", c_ushort), ("r2", c_ushort), ("r3", c_ushort),
                ("ptr", c_void_p), ("pad", c_void_p)]


CLSID_SystemDeviceEnum = "62BE5D10-60EB-11D0-BD3B-00A0C911CE86"
IID_ICreateDevEnum = "29840822-5B84-11D0-BD3B-00A0C911CE86"
CLSID_VideoInputDeviceCategory = "860BB310-5D01-11D0-BD3B-00A0C911CE86"
IID_IPropertyBag = "55272A00-42CB-11CE-8135-00AA004BB851"
IID_IBaseFilter = "56A86895-0AD4-11CE-B03A-0020AF0BA770"
IID_IAMCameraControl = "C6E13370-30AC-11D0-A18C-00A0C9118956"
IID_IAMVideoProcAmp = "C6E13360-30AC-11D0-A18C-00A0C9118956"

CLSCTX_INPROC_SERVER = 1
COINIT_MULTITHREADED = 0
RPC_E_CHANGED_MODE = -2147417850  # 0x80010106
VT_BSTR = 8

if IS_WINDOWS:
    _ole32 = ctypes.WinDLL("ole32")
    _oleaut32 = ctypes.WinDLL("oleaut32")
    _ole32.CoInitializeEx.argtypes = [c_void_p, c_ulong]
    _ole32.CoInitializeEx.restype = c_long
    _ole32.CoCreateInstance.argtypes = [POINTER(_GUID), c_void_p, c_ulong, POINTER(_GUID), POINTER(c_void_p)]
    _ole32.CoCreateInstance.restype = c_long
    _oleaut32.VariantClear.argtypes = [POINTER(_VARIANT)]


def _vcall(obj, index, argtypes, *args):
    """Call method `index` of the COM vtable of interface pointer `obj`."""
    vtbl = ctypes.cast(obj, POINTER(POINTER(c_void_p))).contents
    proto = ctypes.WINFUNCTYPE(c_long, c_void_p, *argtypes)
    return proto(vtbl[index])(obj, *args)


def _release(obj):
    if obj:
        _vcall(obj, 2, [])


class _ComScope:
    """CoInitializeEx for the calling thread; tolerates an existing apartment."""

    def __enter__(self):
        hr = _ole32.CoInitializeEx(None, COINIT_MULTITHREADED)
        self._uninit = hr in (0, 1)  # S_OK / S_FALSE need a matching CoUninitialize
        if hr < 0 and hr != RPC_E_CHANGED_MODE:
            raise OSError(f"CoInitializeEx failed: 0x{hr & 0xFFFFFFFF:08X}")
        return self

    def __exit__(self, *exc):
        if self._uninit:
            _ole32.CoUninitialize()


def _monikers():
    """Yield IMoniker pointers for each video input device, in order. Caller releases."""
    dev_enum = c_void_p()
    hr = _ole32.CoCreateInstance(byref(_GUID(CLSID_SystemDeviceEnum)), None, CLSCTX_INPROC_SERVER,
                                 byref(_GUID(IID_ICreateDevEnum)), byref(dev_enum))
    if hr < 0:
        raise OSError(f"CoCreateInstance(SystemDeviceEnum) failed: 0x{hr & 0xFFFFFFFF:08X}")
    enum_mk = c_void_p()
    try:
        hr = _vcall(dev_enum, 3, [POINTER(_GUID), POINTER(c_void_p), c_ulong],
                    byref(_GUID(CLSID_VideoInputDeviceCategory)), byref(enum_mk), 0)
        if hr != 0 or not enum_mk:  # S_FALSE -> category empty
            return
        while True:
            mk = c_void_p()
            fetched = c_ulong(0)
            hr = _vcall(enum_mk, 3, [c_ulong, POINTER(c_void_p), POINTER(c_ulong)], 1, byref(mk), byref(fetched))
            if hr != 0 or fetched.value == 0:
                break
            yield mk
    finally:
        _release(enum_mk)
        _release(dev_enum)


def _read_prop(moniker, name):
    bag = c_void_p()
    hr = _vcall(moniker, 9, [c_void_p, c_void_p, POINTER(_GUID), POINTER(c_void_p)],
                None, None, byref(_GUID(IID_IPropertyBag)), byref(bag))
    if hr < 0:
        return None
    try:
        var = _VARIANT()
        hr = _vcall(bag, 3, [c_wchar_p, POINTER(_VARIANT), c_void_p], name, byref(var), None)
        if hr < 0:
            return None
        value = ctypes.wstring_at(var.ptr) if var.vt == VT_BSTR and var.ptr else None
        _oleaut32.VariantClear(byref(var))
        return value
    finally:
        _release(bag)


def list_video_devices():
    """Return [{'index', 'name', 'path'}] in DirectShow order. [] if unavailable."""
    if not IS_WINDOWS:
        return []
    out = []
    with _ComScope():
        for i, mk in enumerate(_monikers()):
            try:
                out.append({
                    "index": i,
                    "name": _read_prop(mk, "FriendlyName") or f"Camera {i}",
                    "path": _read_prop(mk, "DevicePath") or "",
                })
            finally:
                _release(mk)
    return out


def _with_interface(index, iid, fn):
    """Bind device `index` to a filter, QI `iid`, call fn(ptr). Returns fn's result or None."""
    with _ComScope():
        for i, mk in enumerate(_monikers()):
            try:
                if i != index:
                    continue
                flt = c_void_p()
                hr = _vcall(mk, 8, [c_void_p, c_void_p, POINTER(_GUID), POINTER(c_void_p)],
                            None, None, byref(_GUID(IID_IBaseFilter)), byref(flt))
                if hr < 0 or not flt:
                    return None
                try:
                    itf = c_void_p()
                    hr = _vcall(flt, 0, [POINTER(_GUID), POINTER(c_void_p)], byref(_GUID(iid)), byref(itf))
                    if hr < 0 or not itf:
                        return None
                    try:
                        return fn(itf)
                    finally:
                        _release(itf)
                finally:
                    _release(flt)
            finally:
                _release(mk)
    return None


def _table(name):
    if name in CAMERA_CONTROL:
        return IID_IAMCameraControl, CAMERA_CONTROL[name]
    if name in PROC_AMP:
        return IID_IAMVideoProcAmp, PROC_AMP[name]
    raise KeyError(name)


def get_ranges(index, names=None):
    """{name: {min,max,step,default,auto_capable,manual_capable,value,auto}} for supported props."""
    if not IS_WINDOWS:
        return {}
    names = names or list(CAMERA_CONTROL) + list(PROC_AMP)
    result = {}
    for iid, table in ((IID_IAMCameraControl, CAMERA_CONTROL), (IID_IAMVideoProcAmp, PROC_AMP)):
        wanted = [n for n in names if n in table]
        if not wanted:
            continue

        def query(itf, wanted=wanted, table=table):
            for n in wanted:
                mn, mx, st, df, caps = c_long(), c_long(), c_long(), c_long(), c_long()
                hr = _vcall(itf, 3, [c_long] + [POINTER(c_long)] * 5, table[n],
                            byref(mn), byref(mx), byref(st), byref(df), byref(caps))
                if hr < 0 or mx.value <= mn.value:
                    continue
                cur, flags = c_long(), c_long()
                hr2 = _vcall(itf, 5, [c_long, POINTER(c_long), POINTER(c_long)], table[n], byref(cur), byref(flags))
                result[n] = {
                    "min": mn.value, "max": mx.value, "step": max(1, st.value), "default": df.value,
                    "auto_capable": bool(caps.value & FLAG_AUTO),
                    "manual_capable": bool(caps.value & FLAG_MANUAL),
                    "value": cur.value if hr2 >= 0 else None,
                    "auto": bool(flags.value & FLAG_AUTO) if hr2 >= 0 else None,
                }

        _with_interface(index, iid, query)
    return result


def set_values(index, values):
    """values: {name: (raw_int_or_None, auto_bool)}. Returns {name: ok_bool}.

    raw None with auto=False keeps the current value but switches to manual.
    """
    if not IS_WINDOWS or not values:
        return {}
    ok = {}
    for iid, table in ((IID_IAMCameraControl, CAMERA_CONTROL), (IID_IAMVideoProcAmp, PROC_AMP)):
        todo = {n: v for n, v in values.items() if n in table}
        if not todo:
            continue

        def apply(itf, todo=todo, table=table):
            for n, (raw, auto) in todo.items():
                if raw is None:
                    cur, flags = c_long(), c_long()
                    if _vcall(itf, 5, [c_long, POINTER(c_long), POINTER(c_long)], table[n], byref(cur), byref(flags)) < 0:
                        ok[n] = False
                        continue
                    raw = cur.value
                hr = _vcall(itf, 4, [c_long, c_long, c_long], table[n], int(raw), FLAG_AUTO if auto else FLAG_MANUAL)
                ok[n] = hr >= 0

        if _with_interface(index, iid, apply) is None and not any(n in ok for n in todo):
            for n in todo:
                ok.setdefault(n, False)
    return ok


if __name__ == "__main__":
    for d in list_video_devices():
        print(d["index"], d["name"], d["path"][:60])
        for k, v in get_ranges(d["index"]).items():
            print("   ", k, v)
