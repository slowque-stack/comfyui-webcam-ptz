"""Device listing and a shared, thread-backed camera stream manager.

One CameraStream per (backend, index). A background thread keeps reading so
the newest frame is always available (no stale driver buffers), and the
same open camera serves both the node and the live preview in the browser.
Idle streams close themselves after `idle_timeout` seconds.
"""

from __future__ import annotations

import logging
import re
import sys
import threading
import time

import cv2
import numpy as np

from . import dshow

log = logging.getLogger("webcam_ptz")

BACKENDS = {
    "DirectShow": cv2.CAP_DSHOW,
    "Media Foundation": cv2.CAP_MSMF,
    "Auto": cv2.CAP_ANY,
}
if sys.platform != "win32":
    BACKENDS = {"Auto": cv2.CAP_ANY, "V4L2": getattr(cv2, "CAP_V4L2", cv2.CAP_ANY)}
DEFAULT_BACKEND = next(iter(BACKENDS))

NO_DEVICE = "0: (no camera found)"

# ----------------------------------------------------------------------------- devices

_device_cache = {"t": 0.0, "list": []}


def list_devices(force=False):
    """[{'index','name','label','path'}]. Cached for 5 s."""
    if not force and time.time() - _device_cache["t"] < 5 and _device_cache["list"]:
        return _device_cache["list"]
    devs = []
    try:
        devs = dshow.list_video_devices()
    except Exception as e:  # pragma: no cover - depends on the OS
        log.warning("[webcam_ptz] DirectShow enumeration failed: %s", e)
    if not devs:
        devs = _probe_indices()
    # Make duplicate names distinguishable.
    seen = {}
    for d in devs:
        seen[d["name"]] = seen.get(d["name"], 0) + 1
        name = d["name"] if seen[d["name"]] == 1 else f"{d['name']} #{seen[d['name']]}"
        d["label"] = f"{d['index']}: {name}"
    _device_cache.update(t=time.time(), list=devs)
    return devs


def _probe_indices(max_index=6):
    """Fallback without names: open indices 0..max_index and keep the ones that work."""
    found = []
    for i in range(max_index):
        if i in _streams_by_index():
            found.append({"index": i, "name": f"Camera {i}", "path": ""})
            continue
        cap = cv2.VideoCapture(i, BACKENDS[DEFAULT_BACKEND])
        try:
            if cap.isOpened():
                found.append({"index": i, "name": f"Camera {i}", "path": ""})
        finally:
            cap.release()
    return found


def device_labels():
    labels = [d["label"] for d in list_devices()]
    return labels or [NO_DEVICE]


def resolve_device(label):
    """Map a dropdown label to (index, name). Matches by name first, so a saved
    workflow still finds its camera if Windows renumbers the devices."""
    m = re.match(r"\s*(\d+)\s*:\s*(.*)$", str(label))
    idx, name = (int(m.group(1)), m.group(2).strip()) if m else (None, str(label).strip())
    if idx is None and name.isdigit():
        idx, name = int(name), ""
    devs = list_devices()
    for d in devs:
        if name and d["label"].split(": ", 1)[-1] == name:
            return d["index"], d["name"]
    for d in devs:
        if d["index"] == idx:
            return d["index"], d["name"]
    if idx is None or devs:
        raise ValueError(f"Camera '{label}' not found. Attached: {[d['label'] for d in devs] or 'none'}")
    return idx, name or f"Camera {idx}"


# ----------------------------------------------------------------------------- streams

class CameraStream:
    def __init__(self, index, backend_name):
        self.index = index
        self.backend_name = backend_name
        self.cap = None
        self.lock = threading.Lock()          # guards cap reconfiguration
        self.cond = threading.Condition()     # frame arrival
        self.frame = None                     # BGR uint8
        self.frame_id = 0
        self.frame_time = 0.0
        self.last_access = time.time()
        self.config = None
        self.thread = None
        self.running = False
        self.error = None
        self.idle_timeout = 30.0
        self.keep_open = False
        self.opened_at = 0.0

    # -- lifecycle
    def ensure_open(self, width=0, height=0, fps=0, fourcc=""):
        config = (int(width), int(height), float(fps), fourcc or "")
        self.last_access = time.time()
        with self.lock:
            if self.cap is not None and self.cap.isOpened() and self.running:
                if config == self.config or config == (0, 0, 0.0, ""):
                    return
            self._close_locked()
            self._open_locked(config)

    def _open_locked(self, config):
        width, height, fps, fourcc = config
        cap = cv2.VideoCapture(self.index, BACKENDS.get(self.backend_name, cv2.CAP_ANY))
        if not cap.isOpened():
            cap.release()
            raise RuntimeError(f"Could not open camera {self.index} with backend {self.backend_name}. "
                               "Is it in use by another app (Teams, OBS, browser)?")
        if fourcc and fourcc != "default":
            cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*fourcc[:4]))
        if width and height:
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
        if fps:
            cap.set(cv2.CAP_PROP_FPS, fps)
        try:
            cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        except Exception:
            pass
        self.cap = cap
        self.config = config
        self.frame = None
        self.error = None
        self.opened_at = time.time()
        self.running = True
        self.thread = threading.Thread(target=self._reader, name=f"webcam_ptz_{self.index}", daemon=True)
        self.thread.start()

    def _close_locked(self):
        self.running = False
        if self.thread is not None and self.thread is not threading.current_thread():
            self.thread.join(timeout=2.0)
        self.thread = None
        if self.cap is not None:
            self.cap.release()
        self.cap = None
        self.config = None

    def close(self):
        with self.lock:
            self._close_locked()

    def _reader(self):
        cap = self.cap
        failures = 0
        while self.running:
            ok, frame = cap.read()
            if not ok or frame is None:
                failures += 1
                if failures > 50:
                    self.error = "Camera stopped delivering frames (unplugged?)"
                    self.running = False
                    break
                time.sleep(0.02)
                continue
            failures = 0
            with self.cond:
                self.frame = frame
                self.frame_id += 1
                self.frame_time = time.time()
                self.cond.notify_all()
            if not self.keep_open and time.time() - self.last_access > self.idle_timeout:
                log.info("[webcam_ptz] closing idle camera %s", self.index)
                self.running = False
        # Release from the reader thread when it stopped on its own.
        with self.cond:
            self.cond.notify_all()
        if self.lock.acquire(blocking=False):
            try:
                if self.cap is cap and not self.running:
                    cap.release()
                    self.cap = None
                    self.config = None
            finally:
                self.lock.release()

    # -- frames
    def next_frame(self, after_id=None, timeout=5.0):
        """Block for a frame newer than `after_id` (default: newer than now). Returns (id, BGR)."""
        self.last_access = time.time()
        deadline = time.time() + timeout
        with self.cond:
            target = self.frame_id if after_id is None else after_id
            while self.frame_id <= target or self.frame is None:
                if not self.running:
                    raise RuntimeError(self.error or "Camera is not running")
                left = deadline - time.time()
                if left <= 0:
                    raise TimeoutError(f"No frame from camera {self.index} within {timeout:.0f}s")
                self.cond.wait(left)
            return self.frame_id, self.frame.copy()

    def latest_frame(self):
        self.last_access = time.time()
        with self.cond:
            return None if self.frame is None else self.frame.copy()

    def actual_format(self):
        cap = self.cap
        if cap is None:
            return {}
        fcc = int(cap.get(cv2.CAP_PROP_FOURCC)) & 0xFFFFFFFF
        fcc_s = "".join(chr((fcc >> 8 * i) & 0xFF) for i in range(4))
        fps = cap.get(cv2.CAP_PROP_FPS)
        return {
            "width": int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)),
            "height": int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)),
            "fps": round(fps, 2) if fps > 0 else "?",
            "fourcc": fcc_s if fcc_s.isalnum() else "?",
        }

    def open_driver_dialog(self):
        """Show the driver's own property page (DirectShow only, appears on the server's desktop)."""
        with self.lock:
            if self.cap is None:
                return False
            return bool(self.cap.set(cv2.CAP_PROP_SETTINGS, 1))


_streams = {}
_streams_lock = threading.Lock()


def _streams_by_index():
    return {k[1]: s for k, s in _streams.items() if s.running}


def get_stream(index, backend_name=DEFAULT_BACKEND):
    """Return the shared stream for this camera. A camera can only be held by one
    backend at a time, so a stream on another backend for the same index is closed."""
    key = (backend_name, int(index))
    with _streams_lock:
        for k, s in list(_streams.items()):
            if k[1] == key[1] and k[0] != backend_name:
                s.close()
                del _streams[k]
        if key not in _streams:
            _streams[key] = CameraStream(int(index), backend_name)
        return _streams[key]


def close_all():
    with _streams_lock:
        for s in _streams.values():
            s.close()
        _streams.clear()


# ----------------------------------------------------------------------------- hardware controls

PTZ_NAMES = ("pan", "tilt", "zoom")


def get_controls(index, force=False):
    """Driver-reported ranges for this camera (cached 10 s; ranges never change)."""
    key = int(index)
    entry = _controls_cache.get(key)
    if not force and entry and time.time() - entry[0] < 10:
        return entry[1]
    try:
        ranges = dshow.get_ranges(key)
    except Exception as e:
        log.warning("[webcam_ptz] reading controls of camera %s failed: %s", key, e)
        ranges = {}
    _controls_cache[key] = (time.time(), ranges)
    return ranges


_controls_cache = {}


def norm_to_raw(rng, value, centered=False):
    """Map a normalized value to the driver's raw integer range.

    centered=True: -1..1 maps min..max with 0 at the driver default (pan/tilt).
    centered=False: 0..1 maps min..max.
    """
    mn, mx, step = rng["min"], rng["max"], max(1, rng.get("step", 1))
    if centered:
        mid = rng.get("default", (mn + mx) / 2)
        if not (mn <= mid <= mx):
            mid = (mn + mx) / 2
        v = mid + value * ((mx - mid) if value >= 0 else (mid - mn))
    else:
        v = mn + value * (mx - mn)
    v = mn + round((v - mn) / step) * step
    return int(min(mx, max(mn, v)))


def raw_to_norm(rng, raw, centered=False):
    mn, mx = rng["min"], rng["max"]
    if centered:
        mid = rng.get("default", (mn + mx) / 2)
        if not (mn <= mid <= mx):
            mid = (mn + mx) / 2
        if raw >= mid:
            return 0.0 if mx == mid else (raw - mid) / (mx - mid)
        return 0.0 if mid == mn else -(mid - raw) / (mid - mn)
    return 0.0 if mx == mn else (raw - mn) / (mx - mn)


def apply_controls(index, requested):
    """requested: {name: ('norm'|'raw'|'auto', value, centered)}. Returns (applied, unsupported)."""
    ranges = get_controls(index)
    todo, unsupported, applied = {}, [], {}
    for name, (mode, value, centered) in requested.items():
        rng = ranges.get(name)
        if rng is None:
            unsupported.append(name)
            continue
        if mode == "auto":
            if rng["auto_capable"]:
                todo[name] = (None, True)
            else:
                unsupported.append(f"{name} (auto)")
            continue
        if not rng["manual_capable"]:
            unsupported.append(f"{name} (manual)")
            continue
        raw = int(value) if mode == "raw" else norm_to_raw(rng, float(value), centered)
        raw = int(min(rng["max"], max(rng["min"], raw)))
        todo[name] = (raw, False)
    if todo:
        ok = dshow.set_values(index, todo)
        for name, (raw, auto) in todo.items():
            if ok.get(name):
                applied[name] = "auto" if auto else raw
            else:
                unsupported.append(f"{name} (rejected)")
    if applied:
        _controls_cache.pop(int(index), None)
    return applied, unsupported


# ----------------------------------------------------------------------------- image ops

def digital_ptz(frame, pan, tilt, zoom, max_zoom=4.0):
    """Crop-and-scale PTZ. pan/tilt -1..1, zoom 0..1 -> 1x..max_zoom. Keeps output size."""
    if zoom <= 0 and pan == 0 and tilt == 0:
        return frame
    h, w = frame.shape[:2]
    factor = 1.0 + max(0.0, min(1.0, zoom)) * (max_zoom - 1.0)
    cw, ch = max(2, int(round(w / factor))), max(2, int(round(h / factor)))
    cx = w / 2 + pan * (w - cw) / 2
    cy = h / 2 - tilt * (h - ch) / 2  # positive tilt looks up
    x0 = int(round(min(max(cx - cw / 2, 0), w - cw)))
    y0 = int(round(min(max(cy - ch / 2, 0), h - ch)))
    crop = frame[y0:y0 + ch, x0:x0 + cw]
    if (cw, ch) == (w, h):
        return crop
    return cv2.resize(crop, (w, h), interpolation=cv2.INTER_CUBIC)


def fit_to(frame, width, height, mode):
    """Bring a frame to width x height when the camera delivered another size."""
    h, w = frame.shape[:2]
    if not width or not height or (w, h) == (width, height) or mode == "keep camera size":
        return frame
    if mode == "center-crop & scale":
        s = max(width / w, height / h)
        cw, ch = min(w, round(width / s)), min(h, round(height / s))
        x0, y0 = (w - cw) // 2, (h - ch) // 2
        frame = frame[y0:y0 + ch, x0:x0 + cw]
    interp = cv2.INTER_AREA if width * height < w * h else cv2.INTER_CUBIC
    return cv2.resize(frame, (width, height), interpolation=interp)


def orient(frame, rotate, mirror, flip):
    if mirror and flip:
        frame = cv2.flip(frame, -1)
    elif mirror:
        frame = cv2.flip(frame, 1)
    elif flip:
        frame = cv2.flip(frame, 0)
    rot = {"90 cw": cv2.ROTATE_90_CLOCKWISE, "180": cv2.ROTATE_180,
           "90 ccw": cv2.ROTATE_90_COUNTERCLOCKWISE}.get(rotate)
    return cv2.rotate(frame, rot) if rot is not None else frame


def color_adjust(frame, brightness, contrast, saturation, gamma, wb_shift):
    """Software adjustments on a BGR uint8 frame. Neutral values leave it untouched."""
    if brightness == 0 and contrast == 1 and saturation == 1 and gamma == 1 and wb_shift == 0:
        return frame
    f = frame.astype(np.float32) / 255.0
    if wb_shift:
        # +1 warmer (more red, less blue), -1 cooler.
        gains = np.array([1 - 0.25 * wb_shift, 1.0, 1 + 0.25 * wb_shift], dtype=np.float32)
        f = f * gains
    if saturation != 1:
        gray = f @ np.array([0.114, 0.587, 0.299], dtype=np.float32)
        f = gray[..., None] + (f - gray[..., None]) * saturation
    if contrast != 1 or brightness:
        f = (f - 0.5) * contrast + 0.5 + brightness
    f = np.clip(f, 0, 1)
    if gamma != 1:
        f = np.power(f, 1.0 / gamma)
    return (f * 255.0 + 0.5).astype(np.uint8)


def encode_jpeg(frame, max_side=640, quality=75):
    h, w = frame.shape[:2]
    s = max_side / max(h, w)
    if s < 1:
        frame = cv2.resize(frame, (int(w * s), int(h * s)), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), int(quality)])
    return buf.tobytes() if ok else None
