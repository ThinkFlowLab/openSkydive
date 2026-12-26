"""The size of the page in the browser."""

from .shortcut import Shortcut, ctrl_or_cmd, sentence

COMMANDS = (
    Shortcut(
        "zoom_in",
        sentence(r"zoom in", r"放大(?:页面|视图)?"),
        ctrl_or_cmd("="),
        step="zoomIn", step_zh="放大页面", done="zoomIn", done_zh="已放大。",
    ),
    Shortcut(
        "zoom_out",
        sentence(r"zoom out", r"缩小(?:页面|视图)?"),
        ctrl_or_cmd("-"),
        step="zoomOut", step_zh="缩小页面", done="zoomOut", done_zh="已缩小。",
    ),
    Shortcut(
        "zoom_reset",
        sentence(r"zoom reset|reset zoom", r"恢复默认大小|重置缩放|恢复缩放"),
        ctrl_or_cmd("0"),
        step="zoomReset", step_zh="恢复默认大小", done="zoomReset", done_zh="已恢复默认大小。",
    ),
)
