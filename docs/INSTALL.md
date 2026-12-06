# Install Guide

This guide covers installing the **ComfyUI Webcam PTZ** nodes.

## 1. What you need

| | |
|---|---|
| **OS** | Windows 10 or 11, 64-bit, for camera names and hardware controls (DirectShow). On Linux and macOS the node still captures, but cameras are numbered and PTZ is digital only. |
| **Camera** | Any webcam. Pan/tilt/zoom hardware is used when the driver exposes it (UVC PTZ cameras such as the EMEET PIXY). |
| **ComfyUI** | A recent ComfyUI with the current frontend. ComfyUI portable is easiest. |

## 2. Install the node

### Option A: git clone (recommended)

Open a terminal in ComfyUI's `custom_nodes` folder:

```powershell
cd <ComfyUI folder>\custom_nodes
git clone https://github.com/slowque-stack/comfyui-webcam-ptz.git
```

### Option B: ZIP download

Download the repository as a ZIP from GitHub, extract it into `ComfyUI\custom_nodes`, and rename the folder to `comfyui-webcam-ptz` (remove any `-main` suffix).

The result should be:

```
ComfyUI\custom_nodes\comfyui-webcam-ptz\
    __init__.py
    nodes.py, camera.py, dshow.py, routes.py
    requirements.txt
    web\webcam_ptz.js
    example_workflows\*.json
```

## 3. Python packages

The node needs OpenCV and NumPy. **ComfyUI portable already includes both**, so you can usually skip this step. Any of `opencv-python`, `opencv-python-headless` or `opencv-contrib-python` works.

For a manual or venv install, or if ComfyUI reports `No module named 'cv2'`, install them into the Python that runs ComfyUI.

ComfyUI portable (run from the portable folder, the one containing `python_embeded`):

```powershell
.\python_embeded\python.exe -m pip install -r .\ComfyUI\custom_nodes\comfyui-webcam-ptz\requirements.txt
```

venv / manual install (with the venv activated):

```powershell
pip install -r custom_nodes\comfyui-webcam-ptz\requirements.txt
```

## 4. Restart and check

1. Restart ComfyUI fully (close the console window and start it again), then hard-reload the page with `Ctrl+F5`.
2. The console should load `comfyui-webcam-ptz` without errors.
3. Double-click the canvas and search for **Webcam Capture (PTZ)** (category `image/webcam`).
4. Add **Webcam List Devices** and queue it: it lists your cameras and what each one supports.
5. Open an example: **Workflow → Browse Templates → comfyui-webcam-ptz**.

## 5. Troubleshooting

| Problem | Fix |
|---|---|
| Node missing after restart | Look for an import error in the ComfyUI console. Usually OpenCV is missing: see step 3. |
| Dropdown shows `0: (no camera found)` | Plug the camera in and press **⟳ devices** on the node, or reload the page. Check that it works in the Windows Camera app. |
| *Could not open camera … Is it in use by another app?* | Close Teams, Zoom, OBS, the Camera app or a browser tab using the camera, or press **⏏ release** on another webcam node. |
| No live preview / no buttons on the node | Restart ComfyUI and hard-reload the page (`Ctrl+F5`) so `web/webcam_ptz.js` loads. |
| PTZ buttons do nothing | The camera has no hardware PTZ (`info` says so). Digital PTZ shows in the preview and in the output. Vendor apps with auto-framing (e.g. EMEET Studio) can also override the position: turn auto-framing off there. |
| Picture is not the size I asked for | Most webcams offer only a few modes. `if_size_unsupported` crops and scales or stretches to your size. `info` shows what the camera really delivered. |
| A camera misbehaves with DirectShow | Set `backend` to `Media Foundation`. |

## Updating and uninstalling

- **Update:** `git pull` in the node folder, then restart ComfyUI.
- **Uninstall:** delete `ComfyUI\custom_nodes\comfyui-webcam-ptz` and restart ComfyUI.
