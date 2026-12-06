# Changelog

All notable changes to this project are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses [Semantic Versioning](https://semver.org/).

## [1.0.0] - 2026-12-06

First release.

### Added

- **Webcam Capture (PTZ)** node (`image/webcam`). Captures one frame or a burst as an `IMAGE` batch `[B,H,W,3]` RGB 0–1, with `motion_mask`, `info`, `width` and `height` outputs. Takes a fresh frame on every queue.
- **Device selector** listing cameras by name through DirectShow (ctypes, no extra packages), with index probing as fallback. Saved workflows find their camera by name.
- **Pan/tilt/zoom** in normalized units, mapped to each camera's own range: hardware with digital fallback, hardware only, digital only, or off. Cameras without PTZ are reported in `info` instead of failing.
- Resolution, FPS and pixel format selection, with crop-and-scale or stretch when the camera can't deliver the requested size.
- Burst capture with an interval, warm-up frames, rotate, mirror and vertical flip, and a `keep_open` option. Idle cameras close after 30 s.
- **Webcam Settings** node: autofocus and focus, auto exposure and exposure, auto white balance and Kelvin, brightness, contrast, saturation, sharpness, gain and backlight. Missing controls can fall back to software.
- **Webcam List Devices** node: every camera with its supported controls and raw ranges.
- **On-node live preview** and PTZ pad: hold-to-repeat arrows, zoom, home, step size, read PTZ from the camera, device refresh, driver settings window, and release camera.
- Three example workflows: capture to Save Image, PTZ preset burst with motion mask, and webcam to SDXL img2img.
- Install guide, user guide, `requirements.txt` and MIT license.

[1.0.0]: https://github.com/slowque-stack/comfyui-webcam-ptz/releases/tag/v1.0.0
