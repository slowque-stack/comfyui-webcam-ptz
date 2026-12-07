# ComfyUI Webcam PTZ

[![Comfy Registry](https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fapi.comfy.org%2Fnodes%2Fcomfyui-webcam-ptz&query=%24.downloads&label=Comfy%20Registry&suffix=%20installs&color=blue)](https://registry.comfy.org/nodes/comfyui-webcam-ptz)

Captures frames from a webcam inside ComfyUI. Pick the camera by name, aim it with pan/tilt/zoom, and take single shots, bursts or time-lapses as a normal `IMAGE` batch.

The node **Webcam Capture (PTZ)** (category `image/webcam`) drives the camera's own motors and optical zoom where it has them (for example an EMEET PIXY or other UVC PTZ camera). Any axis the camera lacks is done by digital crop, so every webcam works. A live preview and a PTZ pad sit right on the node.

**Docs:** [Install Guide](docs/INSTALL.md) · [User Guide](docs/USER_GUIDE.md) · [Changelog](CHANGELOG.md)

## Quick install

```powershell
cd <ComfyUI folder>\custom_nodes
git clone https://github.com/slowque-stack/comfyui-webcam-ptz.git
```

Restart ComfyUI. ComfyUI portable already has everything it needs (OpenCV, NumPy, torch, aiohttp). For other installs, run `pip install -r requirements.txt` with ComfyUI's Python. Details are in the [Install Guide](docs/INSTALL.md).

## Requirements

- Windows 10/11 for named cameras and hardware controls. They use DirectShow (`IAMCameraControl`, `IAMVideoProcAmp`) directly through ctypes, so you don't need `pygrabber` or `comtypes`. Other systems get numbered cameras and digital PTZ.
- OpenCV 4.8 or newer; tested with 5.0.
- A recent ComfyUI with the current frontend, for the on-node preview widget.

## Nodes

| Node | What it does |
|---|---|
| **Webcam Capture (PTZ)** | Captures one frame or a burst. Outputs `image`, `motion_mask`, `info`, `width` and `height`. |
| **Webcam Settings (focus/exposure/WB)** | Optional `settings` input for the capture node: focus, exposure, white balance, brightness, contrast, saturation, sharpness, gain and backlight. |
| **Webcam List Devices** | Lists every camera with the controls it supports and their raw ranges. |

**Highlights**

- **Device dropdown** by camera name. Saved workflows find their camera by name even if Windows renumbers it.
- **PTZ:** pan and tilt from -1 to 1 and zoom from 0 to 1, scaled to each camera's range. Choose hardware with digital fallback, hardware only, digital only, or off.
- **Format:** resolution, FPS and pixel format (MJPG/YUY2/NV12). When a camera can't deliver the size you ask for, the frame is cropped and scaled, stretched, or left at the camera's size.
- **Capture:** burst capture with an interval, warm-up frames, rotate, mirror and flip, and a fresh frame on every queue.
- **Live preview** on the node, with an arrow pad, zoom, home, *read PTZ*, the driver's settings window, and *release camera*.
- **Info output:** cameras without PTZ, or controls a camera lacks, are reported in `info`. The node doesn't fail on them.

## Example workflows

In `example_workflows/` (in ComfyUI: *Workflow → Browse Templates → comfyui-webcam-ptz*). They use only this pack and core nodes. Their `device` is set to `0: default camera`, which means the first camera; pick yours from the dropdown.

- `Webcam_capture_to_Save_Image`: one frame to *Save Image*, the `info` text, and a list of all cameras.
- `Webcam_PTZ_preset_burst_motion_mask`: a PTZ preset, manual focus and exposure, and 8 frames 500 ms apart, plus the motion mask.
- `Webcam_to_SDXL_img2img`: a camera frame cropped to 1344×768 and repainted by an SDXL checkpoint. Pick your own in *Load Checkpoint*.

## License

[MIT](LICENSE).
