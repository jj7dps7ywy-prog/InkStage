"""Optional local rendering bridges (Blender, ComfyUI)."""

from .blender import find_blender, inspect_blend, render_asset_base_ref, render_video_clip_preview
from .comfyui import probe_comfyui

__all__ = [
    "find_blender",
    "inspect_blend",
    "probe_comfyui",
    "render_asset_base_ref",
    "render_video_clip_preview",
]
