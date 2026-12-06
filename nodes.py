from __future__ import annotations

import time

import cv2
import numpy as np
import torch

from . import camera

try:
    import comfy.model_management as _mm
    import comfy.utils as _cu
except Exception:  # allows importing outside ComfyUI for tests
    _mm = _cu = None

RESOLUTIONS = ["camera default", "640x480", "800x600", "1280x720", "1920x1080",
               "2560x1440", "3840x2160", "custom"]
PIXEL_FORMATS = ["default", "MJPG", "YUY2", "NV12"]
PTZ_MODES = ["hardware, digital fallback", "hardware only", "digital only", "off"]
ROTATIONS = ["none", "90 cw", "180", "90 ccw"]
FIT_MODES = ["center-crop & scale", "stretch", "keep camera size"]

# Last hardware PTZ values sent per camera, so the settle delay only runs after a move.
_last_ptz = {}
# Last processed frame per camera, for the first frame's motion mask.
_last_frame = {}


def _to_tensor(frames_bgr):
    arr = np.stack([cv2.cvtColor(f, cv2.COLOR_BGR2RGB) for f in frames_bgr]).astype(np.float32) / 255.0
    return torch.from_numpy(arr)


def _motion_masks(frames, prev, threshold=0.04):
    masks = []
    for f in frames:
        g = cv2.GaussianBlur(cv2.cvtColor(f, cv2.COLOR_BGR2GRAY), (5, 5), 0).astype(np.float32) / 255.0
        if prev is None or prev.shape != g.shape:
            masks.append(np.zeros_like(g))
        else:
            m = (np.abs(g - prev) > threshold).astype(np.uint8)
            m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
            masks.append(cv2.dilate(m, np.ones((5, 5), np.uint8)).astype(np.float32))
        prev = g
    return torch.from_numpy(np.stack(masks)), prev


class WebcamCapturePTZ:
    """Capture one frame or a burst from a webcam, with PTZ and camera controls."""

    @classmethod
    def INPUT_TYPES(cls):
        labels = camera.device_labels()
        return {
            "required": {
                "device": (labels, {"default": labels[0],
                                    "tooltip": "Attached cameras (DirectShow order). Use the refresh button after plugging one in."}),
                "backend": (list(camera.BACKENDS), {"default": camera.DEFAULT_BACKEND,
                            "tooltip": "DirectShow opens fast and matches the device list order. Try Media Foundation if a camera misbehaves."}),
                "resolution": (RESOLUTIONS, {"default": "1280x720"}),
                "width": ("INT", {"default": 1280, "min": 64, "max": 7680, "step": 8, "tooltip": "Used when resolution = custom"}),
                "height": ("INT", {"default": 720, "min": 64, "max": 4320, "step": 8, "tooltip": "Used when resolution = custom"}),
                "if_size_unsupported": (FIT_MODES, {"default": FIT_MODES[0],
                                        "tooltip": "Many webcams offer only a few sizes. If the camera can't deliver the "
                                                   "requested resolution, crop+scale or stretch to it, or keep the camera's size."}),
                "fps": ("INT", {"default": 0, "min": 0, "max": 240, "tooltip": "0 = camera default"}),
                "pixel_format": (PIXEL_FORMATS, {"default": "MJPG",
                                 "tooltip": "MJPG usually unlocks 1080p/4K at full frame rate over USB"}),
                "ptz_mode": (PTZ_MODES, {"default": PTZ_MODES[0],
                             "tooltip": "hardware = move the camera's motors / optical zoom. digital = crop and scale. "
                                        "With fallback, each axis the camera lacks is done digitally. off = don't touch PTZ."}),
                "pan": ("FLOAT", {"default": 0.0, "min": -1.0, "max": 1.0, "step": 0.01, "tooltip": "-1 left … 0 center … 1 right"}),
                "tilt": ("FLOAT", {"default": 0.0, "min": -1.0, "max": 1.0, "step": 0.01, "tooltip": "-1 down … 0 center … 1 up"}),
                "zoom": ("FLOAT", {"default": 0.0, "min": 0.0, "max": 1.0, "step": 0.01, "tooltip": "0 widest … 1 max zoom (digital: up to 4x)"}),
                "ptz_settle_ms": ("INT", {"default": 800, "min": 0, "max": 10000, "step": 50,
                                  "tooltip": "Wait after a hardware move so the motors and autofocus settle"}),
                "batch_size": ("INT", {"default": 1, "min": 1, "max": 512, "tooltip": "Frames to capture (burst)"}),
                "interval_ms": ("INT", {"default": 0, "min": 0, "max": 600000, "step": 10,
                                "tooltip": "Time between burst frames. 0 = as fast as the camera delivers"}),
                "warmup_frames": ("INT", {"default": 5, "min": 0, "max": 300,
                                  "tooltip": "Frames discarded before capturing, so auto exposure/white balance can settle"}),
                "rotate": (ROTATIONS, {"default": "none"}),
                "mirror": ("BOOLEAN", {"default": False, "tooltip": "Flip left-right (selfie view)"}),
                "flip_vertical": ("BOOLEAN", {"default": False}),
                "keep_open": ("BOOLEAN", {"default": False,
                              "tooltip": "Keep the camera running between queues (instant captures, light stays on). "
                                         "Otherwise it closes after 30 s idle."}),
            },
            "optional": {
                "settings": ("WEBCAM_SETTINGS", {"tooltip": "From 'Webcam Settings': focus, exposure, white balance, image controls"}),
            },
        }

    RETURN_TYPES = ("IMAGE", "MASK", "STRING", "INT", "INT")
    RETURN_NAMES = ("image", "motion_mask", "info", "width", "height")
    OUTPUT_TOOLTIPS = (
        "RGB frames [B,H,W,C], 0-1",
        "Pixels that changed since the previous frame (the previous queue's last frame for the first one)",
        "Device, actual format, PTZ and control report",
        "Output width", "Output height",
    )
    FUNCTION = "capture"
    CATEGORY = "image/webcam"
    DESCRIPTION = "Capture from a webcam with device selection, PTZ (hardware or digital), burst capture and camera controls."

    @classmethod
    def IS_CHANGED(cls, **kwargs):
        return float("nan")  # always capture a fresh frame

    @classmethod
    def VALIDATE_INPUTS(cls, device):
        # Accept device labels that are not in the current list (camera unplugged or
        # renumbered); capture() resolves by name and reports a clear error.
        return True

    def capture(self, device, backend, resolution, width, height, if_size_unsupported, fps, pixel_format, ptz_mode,
                pan, tilt, zoom, ptz_settle_ms, batch_size, interval_ms, warmup_frames,
                rotate, mirror, flip_vertical, keep_open, settings=None):
        if device == camera.NO_DEVICE:
            raise RuntimeError("No camera found. Plug one in, then press 'refresh devices' on the node.")
        index, name = camera.resolve_device(device)
        if resolution == "custom":
            w, h = width, height
        elif resolution == "camera default":
            w = h = 0
        else:
            w, h = (int(v) for v in resolution.split("x"))
        fourcc = "" if pixel_format == "default" else pixel_format

        stream = camera.get_stream(index, backend)
        stream.keep_open = keep_open
        stream.ensure_open(w, h, fps, fourcc)
        report = [f"device: {index}: {name} ({backend})"]

        # --- hardware controls (settings node)
        settle = 0.0
        sw = None
        if settings:
            requested = settings.get("hardware", {})
            applied, unsupported = camera.apply_controls(index, requested) if requested else ({}, [])
            if applied:
                report.append("controls: " + ", ".join(f"{k}={v}" for k, v in applied.items()))
            if unsupported:
                report.append("not supported: " + ", ".join(unsupported))
            sw = settings.get("software") if settings.get("software_fallback") else None
            if sw:
                missing = {u.split(" ")[0] for u in unsupported}
                sw = {k: v for k, v in sw.items() if k in missing}
                if sw:
                    report.append("software fallback: " + ", ".join(sw))

        # --- PTZ
        digital = {"pan": 0.0, "tilt": 0.0, "zoom": 0.0}
        if ptz_mode != "off":
            want = {"pan": pan, "tilt": tilt, "zoom": zoom}
            hw_axes = set()
            if ptz_mode != "digital only":
                ranges = camera.get_controls(index)
                hw_axes = {a for a in want if a in ranges and ranges[a]["manual_capable"]}
                missing = [a for a in want if a not in hw_axes]
                if hw_axes:
                    req = {a: ("norm", want[a], a != "zoom") for a in hw_axes}
                    raw = {a: camera.norm_to_raw(ranges[a], want[a], a != "zoom") for a in hw_axes}
                    if _last_ptz.get(index) != raw:
                        applied, bad = camera.apply_controls(index, req)
                        hw_axes -= {b.split(" ")[0] for b in bad}
                        _last_ptz[index] = raw
                        settle = max(settle, ptz_settle_ms / 1000.0)
                    report.append("hardware ptz: " + ", ".join(f"{a}={raw[a]} [{ranges[a]['min']}..{ranges[a]['max']}]"
                                                               for a in sorted(hw_axes)))
                if missing:
                    report.append("camera has no hardware " + "/".join(missing)
                                  + ("; using digital" if ptz_mode != "hardware only" else "; ignored"))
            if ptz_mode != "hardware only":
                for a in want:
                    if a not in hw_axes:
                        digital[a] = want[a]
            if any(digital.values()):
                report.append("digital ptz: " + ", ".join(f"{k}={v:+.2f}" for k, v in digital.items() if v))

        if settle:
            time.sleep(settle)

        # --- capture
        timeout = max(5.0, 4.0 / max(fps, 1)) + interval_ms / 1000.0
        last_id = None
        for _ in range(warmup_frames):
            last_id, _f = stream.next_frame(last_id, timeout)

        pbar = _cu.ProgressBar(batch_size) if (_cu and batch_size > 1) else None
        frames = []
        t0 = time.time()
        for i in range(batch_size):
            if _mm is not None:
                _mm.throw_exception_if_processing_interrupted()
            if i and interval_ms:
                wait = t0 + i * interval_ms / 1000.0 - time.time()
                if wait > 0:
                    time.sleep(wait)
            last_id, f = stream.next_frame(last_id, timeout)
            f = camera.digital_ptz(f, digital["pan"], digital["tilt"], digital["zoom"])
            f = camera.fit_to(f, w, h, if_size_unsupported)
            if sw:
                f = camera.color_adjust(f, sw.get("brightness", 0.0), sw.get("contrast", 1.0),
                                        sw.get("saturation", 1.0), 1.0, sw.get("white_balance", 0.0))
            frames.append(camera.orient(f, rotate, mirror, flip_vertical))
            if pbar:
                pbar.update(1)

        fmt = stream.actual_format()
        report.insert(1, f"format: {fmt.get('width')}x{fmt.get('height')} @ {fmt.get('fps')} fps {fmt.get('fourcc')}"
                         + (f" (asked {w}x{h}: {if_size_unsupported})"
                            if w and (w, h) != (fmt.get('width'), fmt.get('height')) else ""))
        report.append(f"captured {len(frames)} frame(s) in {time.time() - t0:.2f}s")

        image = _to_tensor(frames)
        masks, _last_frame[index] = _motion_masks(frames, _last_frame.get(index))
        if not keep_open:
            stream.last_access = time.time()  # idle timer starts now
        info = "\n".join(report)
        return (image, masks, info, int(image.shape[2]), int(image.shape[1]))


class WebcamSettings:
    """Focus, exposure, white balance and image controls for Webcam Capture (PTZ)."""

    @classmethod
    def INPUT_TYPES(cls):
        c = {"default": 0.0, "min": -1.0, "max": 1.0, "step": 0.01,
             "tooltip": "0 = driver default, -1 = minimum, 1 = maximum"}
        return {
            "required": {
                "autofocus": ("BOOLEAN", {"default": True}),
                "focus": ("FLOAT", {"default": 0.5, "min": 0.0, "max": 1.0, "step": 0.005,
                          "tooltip": "Manual focus when autofocus is off: 0 = one end of the lens range, 1 = the other"}),
                "auto_exposure": ("BOOLEAN", {"default": True}),
                "exposure": ("FLOAT", {"default": 0.5, "min": 0.0, "max": 1.0, "step": 0.01,
                             "tooltip": "Manual exposure when auto exposure is off: 0 = shortest, 1 = longest"}),
                "auto_white_balance": ("BOOLEAN", {"default": True}),
                "white_balance_kelvin": ("INT", {"default": 5000, "min": 1500, "max": 12000, "step": 50,
                                         "tooltip": "Manual white balance; clamped to what the camera supports"}),
                "apply_image_controls": ("BOOLEAN", {"default": False,
                                         "tooltip": "Send the sliders below to the camera. Off = leave the camera's current values alone."}),
                "brightness": ("FLOAT", dict(c)),
                "contrast": ("FLOAT", dict(c)),
                "saturation": ("FLOAT", dict(c)),
                "sharpness": ("FLOAT", dict(c)),
                "gain": ("FLOAT", dict(c)),
                "backlight_compensation": ("BOOLEAN", {"default": False}),
                "software_fallback": ("BOOLEAN", {"default": True,
                                      "tooltip": "If the camera lacks brightness/contrast/saturation/white balance, "
                                                 "apply them to the image in software instead"}),
            }
        }

    RETURN_TYPES = ("WEBCAM_SETTINGS",)
    RETURN_NAMES = ("settings",)
    FUNCTION = "build"
    CATEGORY = "image/webcam"
    DESCRIPTION = "Camera controls for Webcam Capture (PTZ). Unsupported controls are listed in the capture node's info output."

    def build(self, autofocus, focus, auto_exposure, exposure, auto_white_balance, white_balance_kelvin,
              apply_image_controls, brightness, contrast, saturation, sharpness, gain,
              backlight_compensation, software_fallback):
        hw = {
            "focus": ("auto", None, False) if autofocus else ("norm", focus, False),
            "exposure": ("auto", None, False) if auto_exposure else ("norm", exposure, False),
            "white_balance": ("auto", None, False) if auto_white_balance else ("raw", white_balance_kelvin, False),
        }
        sw = {}
        if apply_image_controls:
            for k, v in (("brightness", brightness), ("contrast", contrast), ("saturation", saturation),
                         ("sharpness", sharpness), ("gain", gain)):
                hw[k] = ("norm", v, True)
            hw["backlight"] = ("norm", 1.0 if backlight_compensation else 0.0, False)
            sw.update(brightness=brightness * 0.25, contrast=1.0 + contrast * 0.5, saturation=1.0 + saturation)
        if not auto_white_balance:
            sw["white_balance"] = float(np.clip((white_balance_kelvin - 5500) / 3500.0, -1, 1))
        return ({"hardware": hw, "software": sw, "software_fallback": software_fallback},)


class WebcamListDevices:
    """Lists cameras and what each one supports. Handy to check PTZ capability."""

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"refresh": ("BOOLEAN", {"default": True})}}

    RETURN_TYPES = ("STRING",)
    RETURN_NAMES = ("devices",)
    FUNCTION = "run"
    CATEGORY = "image/webcam"
    OUTPUT_NODE = True

    @classmethod
    def IS_CHANGED(cls, **kwargs):
        return float("nan")

    def run(self, refresh):
        lines = []
        for d in camera.list_devices(force=refresh):
            ctl = camera.get_controls(d["index"], force=refresh)
            ptz = [a for a in camera.PTZ_NAMES if a in ctl]
            lines.append(f"{d['label']}\n  PTZ: {', '.join(ptz) or 'none'}\n  controls: "
                         + ", ".join(f"{k}[{v['min']}..{v['max']}{', auto' if v['auto_capable'] else ''}]"
                                     for k, v in ctl.items()))
        text = "\n".join(lines) or "No cameras found"
        return {"ui": {"text": [text]}, "result": (text,)}


NODE_CLASS_MAPPINGS = {
    "WebcamCapturePTZ": WebcamCapturePTZ,
    "WebcamSettingsPTZ": WebcamSettings,
    "WebcamListDevicesPTZ": WebcamListDevices,
}
NODE_DISPLAY_NAME_MAPPINGS = {
    "WebcamCapturePTZ": "Webcam Capture (PTZ)",
    "WebcamSettingsPTZ": "Webcam Settings (focus/exposure/WB)",
    "WebcamListDevicesPTZ": "Webcam List Devices",
}
