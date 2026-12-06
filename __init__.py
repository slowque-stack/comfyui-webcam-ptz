"""ComfyUI Webcam PTZ: webcam capture with device selector, pan/tilt/zoom and camera controls."""

from .nodes import NODE_CLASS_MAPPINGS, NODE_DISPLAY_NAME_MAPPINGS

try:
    from . import routes  # noqa: F401  (registers the preview / PTZ HTTP routes)
except Exception as e:  # routes need a running PromptServer; nodes still work without them
    import logging
    logging.getLogger("webcam_ptz").warning("[webcam_ptz] live preview routes not loaded: %s", e)

WEB_DIRECTORY = "./web"

__all__ = ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS", "WEB_DIRECTORY"]
