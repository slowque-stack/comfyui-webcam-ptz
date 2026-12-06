"""HTTP routes for the node's frontend widget: device refresh, live preview, live PTZ."""

from __future__ import annotations

import asyncio
import logging

from aiohttp import web
from server import PromptServer

from . import camera

log = logging.getLogger("webcam_ptz")
routes = PromptServer.instance.routes


def _run(fn, *args):
    return asyncio.get_running_loop().run_in_executor(None, fn, *args)


def _f(q, key, default=0.0):
    try:
        return float(q.get(key, default))
    except (TypeError, ValueError):
        return default


@routes.get("/webcam_ptz/devices")
async def devices(request):
    devs = await _run(camera.list_devices, True)
    return web.json_response({
        "devices": [{"index": d["index"], "name": d["name"], "label": d["label"]} for d in devs],
        "labels": [d["label"] for d in devs] or [camera.NO_DEVICE],
    })


@routes.get("/webcam_ptz/controls")
async def controls(request):
    try:
        index, name = camera.resolve_device(request.query.get("device", ""))
    except ValueError as e:
        return web.json_response({"error": str(e)}, status=404)
    ctl = await _run(camera.get_controls, index, True)
    for a in camera.PTZ_NAMES:
        if a in ctl and ctl[a]["value"] is not None:
            ctl[a]["norm"] = camera.raw_to_norm(ctl[a], ctl[a]["value"], a != "zoom")
    return web.json_response({"index": index, "name": name, "controls": ctl,
                              "ptz": [a for a in camera.PTZ_NAMES if a in ctl]})


def _grab(index, backend, q):
    stream = camera.get_stream(index, backend)
    stream.ensure_open()  # keeps whatever format the node opened it with
    frame = stream.latest_frame()
    if frame is None:
        _, frame = stream.next_frame(None, 5.0)
    dig = q.get("digital", "")
    frame = camera.digital_ptz(frame,
                               _f(q, "pan") if "pan" in dig else 0.0,
                               _f(q, "tilt") if "tilt" in dig else 0.0,
                               _f(q, "zoom") if "zoom" in dig else 0.0)
    frame = camera.orient(frame, q.get("rotate", "none"), q.get("mirror") == "true", q.get("flip") == "true")
    return camera.encode_jpeg(frame, int(_f(q, "size", 640)))


@routes.get("/webcam_ptz/frame")
async def frame(request):
    q = request.query
    try:
        index, _ = camera.resolve_device(q.get("device", ""))
        backend = q.get("backend", camera.DEFAULT_BACKEND)
        if backend not in camera.BACKENDS:
            backend = camera.DEFAULT_BACKEND
        jpg = await _run(_grab, index, backend, q)
    except Exception as e:
        return web.json_response({"error": str(e)}, status=503)
    if not jpg:
        return web.json_response({"error": "encode failed"}, status=500)
    return web.Response(body=jpg, content_type="image/jpeg", headers={"Cache-Control": "no-store"})


@routes.post("/webcam_ptz/ptz")
async def ptz(request):
    """Body: {device, pan, tilt, zoom} normalized. Moves the hardware axes the camera has."""
    body = await request.json()
    try:
        index, _ = camera.resolve_device(body.get("device", ""))
    except ValueError as e:
        return web.json_response({"error": str(e)}, status=404)
    req = {}
    for a in camera.PTZ_NAMES:
        if a in body and body[a] is not None:
            req[a] = ("norm", float(body[a]), a != "zoom")
    applied, unsupported = await _run(camera.apply_controls, index, req)
    return web.json_response({"applied": applied, "unsupported": unsupported})


@routes.post("/webcam_ptz/release")
async def release(request):
    body = await request.json()
    try:
        index, _ = camera.resolve_device(body.get("device", ""))
    except ValueError:
        return web.json_response({"ok": False})
    for (b, i), s in list(camera._streams.items()):
        if i == index and not s.keep_open:
            await _run(s.close)
    return web.json_response({"ok": True})


@routes.post("/webcam_ptz/driver_dialog")
async def driver_dialog(request):
    body = await request.json()
    try:
        index, _ = camera.resolve_device(body.get("device", ""))
    except ValueError as e:
        return web.json_response({"error": str(e)}, status=404)
    backend = body.get("backend", camera.DEFAULT_BACKEND)
    if backend not in camera.BACKENDS:
        backend = camera.DEFAULT_BACKEND
    stream = camera.get_stream(index, backend)
    await _run(stream.ensure_open)
    ok = await _run(stream.open_driver_dialog)
    return web.json_response({"ok": ok})
