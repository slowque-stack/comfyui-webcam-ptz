# User Guide

The **ComfyUI Webcam PTZ** nodes capture frames from a webcam into a workflow. They select the camera by name, aim it with pan/tilt/zoom, and set focus, exposure and white balance.

New here? Install first: see [INSTALL.md](INSTALL.md).

## Contents

1. [Quick start](#1-quick-start)
2. [How it works](#2-how-it-works)
3. [Webcam Capture (PTZ)](#3-webcam-capture-ptz)
4. [Live preview and PTZ pad](#4-live-preview-and-ptz-pad)
5. [Webcam Settings](#5-webcam-settings)
6. [Webcam List Devices](#6-webcam-list-devices)
7. [Example workflows](#7-example-workflows)
8. [Tips](#8-tips)
9. [FAQ](#9-faq)

---

## 1. Quick start

1. Add **Webcam Capture (PTZ)** (double-click the canvas and search "Webcam", category `image/webcam`).
2. Pick your camera in `device`.
3. Press **▶ Live** on the node to see the picture, and aim it with the arrow pad and **＋ －**.
4. Connect `image` to **Save Image** or **Preview Image** and queue. Every queue takes a fresh frame.

## 2. How it works

- ComfyUI opens the camera once and a background thread keeps reading it, so the newest frame is always ready (no stale frames from the driver's buffer).
- The node and the live preview share that one open camera.
- With `keep_open` off, the camera closes after 30 s without use, and its light goes off.
- Hardware controls go straight to the driver through DirectShow (`IAMCameraControl`, `IAMVideoProcAmp`). The driver also reports the real range of each control, so normalized values such as pan -1…1 map onto whatever range the camera has.
- Digital PTZ crops the frame and scales it back up. It is used for every axis the camera has no motor or optical zoom for.

## 3. Webcam Capture (PTZ)

| Input | Meaning |
|---|---|
| `device` | Attached cameras as `index: name`, in DirectShow order (the order OpenCV uses). A saved workflow finds its camera by **name** first, then by index. So `0: default camera` in the examples means "the first camera". |
| `backend` | `DirectShow` (default: opens fast and matches the list) or `Media Foundation`. `Auto` lets OpenCV choose. |
| `resolution`, `width`, `height` | Requested capture size. `custom` uses `width` × `height`; `camera default` takes what the camera gives. |
| `if_size_unsupported` | What to do when the camera can't deliver that size: `center-crop & scale` (default), `stretch`, or `keep camera size`. |
| `fps` | Requested frame rate. `0` = camera default. |
| `pixel_format` | `MJPG` usually unlocks 1080p/4K at full frame rate over USB. Cameras that don't offer it ignore it. |
| `ptz_mode` | `hardware, digital fallback` · `hardware only` · `digital only` · `off`. With `off`, PTZ is left alone, e.g. while another app aims the camera. |
| `pan` | -1 (left) … 0 (camera home) … 1 (right). |
| `tilt` | -1 (down) … 0 … 1 (up). |
| `zoom` | 0 (widest) … 1 (max optical zoom; up to 4× digital). |
| `ptz_settle_ms` | Wait after a hardware move, so the motors and autofocus can settle. Only applied when the position changed. |
| `batch_size` | Frames to capture. They come out as one IMAGE batch. |
| `interval_ms` | Time between burst frames (time-lapse). `0` = as fast as the camera delivers. Cancel works between frames. |
| `warmup_frames` | Frames discarded first, so auto exposure and white balance can settle. |
| `rotate`, `mirror`, `flip_vertical` | Orientation. `mirror` gives a selfie view. |
| `keep_open` | Keep the camera streaming between queues. Captures are instant, but the camera light stays on. |
| `settings` | Optional, from **Webcam Settings**. |

| Output | Meaning |
|---|---|
| `image` | `[B,H,W,3]` float 0–1 RGB. |
| `motion_mask` | `[B,H,W]` pixels that changed since the previous frame. The first frame is compared with the last frame of the previous run (empty on the very first run). |
| `info` | The device, the format really delivered, the raw PTZ values sent, the controls applied, and the controls the camera **doesn't** support. |
| `width`, `height` | Output size after rotation. |

## 4. Live preview and PTZ pad

| Control | What it does |
|---|---|
| **▶ Live / ■ Stop** | About 8 fps preview from ComfyUI's open camera. It includes digital PTZ, rotation and mirroring, so it shows what the output will look like. |
| Arrows, **⌂**, **＋ －** | Change `pan`, `tilt` and `zoom` (hold to repeat). Hardware axes move the camera immediately. **⌂** goes back to center and widest. |
| `fine / normal / coarse` | Step size of the pad. |
| **⇩ read PTZ** | Copy the camera's current position into the widgets, e.g. after you moved it with the vendor app. |
| **⟳ devices** | Re-scan cameras and update the dropdown. |
| **⚙ driver** | Open the driver's own settings window on the desktop of the PC running ComfyUI. |
| **⏏ release** | Stop the preview and free the camera for other apps. |

Typing a value into `pan`, `tilt` or `zoom` also moves the camera.

## 5. Webcam Settings

| Input | Meaning |
|---|---|
| `autofocus`, `focus` | Manual focus from 0 to 1 across the lens range, used when autofocus is off. |
| `auto_exposure`, `exposure` | Manual exposure from 0 (shortest) to 1 (longest), used when auto is off. |
| `auto_white_balance`, `white_balance_kelvin` | Manual colour temperature, clamped to the camera's range. |
| `apply_image_controls` | When on, sends the sliders below to the camera. When off, the camera keeps its current values. |
| `brightness`, `contrast`, `saturation`, `sharpness`, `gain` | -1 … 1, where **0 = the driver's default**. |
| `backlight_compensation` | Off = lowest, on = highest backlight setting. |
| `software_fallback` | If the camera lacks brightness, contrast, saturation or white balance, apply them to the image instead. |

Some cameras accept auto exposure only while streaming. The node applies settings after it opens the camera, so they take effect.

## 6. Webcam List Devices

Queue it to print every camera, whether it has hardware PTZ, and every control with its raw range (`[min..max, auto]`). Use it to see what a camera supports before you build a workflow.

## 7. Example workflows

In `example_workflows/` (*Workflow → Browse Templates → comfyui-webcam-ptz*):

- **Webcam_capture_to_Save_Image**: capture → *Save Image* (`output/webcam`), `info` → *Preview as Text*, and *Webcam List Devices*.
- **Webcam_PTZ_preset_burst_motion_mask**: *Webcam Settings* (manual focus/exposure) → capture at pan 0.3, tilt 0.1, zoom 0.3, 8 frames 500 ms apart → *Save Image*, plus the motion mask → *Preview Image*.
- **Webcam_to_SDXL_img2img**: capture cropped to 1344×768 → *VAE Encode* → *KSampler* (denoise 0.55) → *Save Image*. Pick any SDXL checkpoint.

## 8. Tips

- To store PTZ presets, save several copies of the capture node (or several workflows) with different `pan`/`tilt`/`zoom`.
- For time-lapses, use a large `interval_ms` with `keep_open` on. A 60-frame batch at `interval_ms` = 60000 takes one frame a minute for an hour.
- For img2img or ControlNet, set `resolution` to `custom` with the model's size. Cropping in the node avoids a separate resize node.
- Turn vendor auto-framing off when you want fixed framing.

## 9. FAQ

**Why is the device list order different from the Windows Settings app?** The list uses DirectShow order, which is what OpenCV uses to open cameras. The names are the same.

**Can I use the camera in another app at the same time?** Usually not: Windows lets only one app stream from a webcam. Press **⏏ release** or wait 30 s after the last capture.

**Does it work on Linux/macOS?** Capture and digital PTZ do. Camera names and hardware controls are Windows-only for now.

**The picture is upside down / mirrored.** Use `rotate`, `mirror` and `flip_vertical`. The preview shows the result.
