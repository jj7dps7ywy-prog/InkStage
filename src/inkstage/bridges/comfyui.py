"""Optional ComfyUI discovery and portable image API workflow builder."""

from __future__ import annotations

import json
import os
import random
import urllib.error
import urllib.request
from pathlib import Path, PurePosixPath
from typing import Any

from ..prompts import PromptComposer
from ..workspace import Workspace

def probe_comfyui(timeout: float = 0.35) -> dict[str, Any]:
    """Non-blocking discovery of a local ComfyUI HTTP endpoint or configured install directory."""
    url = (os.environ.get("INKSTAGE_COMFYUI_URL") or "http://127.0.0.1:8188").rstrip("/")
    install_dir = os.environ.get("INKSTAGE_COMFYUI_DIR")

    try:
        req = urllib.request.Request(f"{url}/system_stats", method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status == 200:
                payload = json.loads(resp.read().decode("utf-8", errors="replace"))
                return {
                    "available": True,
                    "mode": "http",
                    "endpoint": url,
                    "version": (payload.get("system") or {}).get("comfyui_version"),
                }
    except (OSError, urllib.error.URLError, ValueError):
        pass

    if install_dir and (Path(install_dir).expanduser() / "nodes.py").is_file():
        return {
            "available": True,
            "mode": "directory",
            "path": str(Path(install_dir).expanduser().resolve()),
        }

    return {"available": False, "mode": None, "endpoint": url}


def build_comfyui_api_graph(
    *,
    positive: str,
    negative: str,
    width: int,
    height: int,
    checkpoint: str = "model.safetensors",
    seed: int | None = None,
    steps: int = 22,
    cfg: float = 6.5,
    denoise: float = 1.0,
    reference_image_name: str | None = None,
    filename_prefix: str = "inkstage_cand",
    global_positive: str = "",
    global_negative: str = "",
) -> dict[str, Any]:
    """
    Build a standard ComfyUI API workflow JSON (txt2img or img2img when reference_image_name is set).
    When global_positive / global_negative are supplied, adds dedicated Global Style CLIPTextEncode
    and native ConditioningConcat nodes so every shot passes through the global directive first.
    """
    actual_seed = seed if seed is not None else random.randint(1, 2**31 - 1)
    graph: dict[str, Any] = {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": checkpoint}},
        "2": {
            "class_type": "CLIPTextEncode",
            "inputs": {"clip": ["1", 1], "text": positive},
            "_meta": {"title": "Shot Positive (单镜正向)"},
        },
        "3": {
            "class_type": "CLIPTextEncode",
            "inputs": {"clip": ["1", 1], "text": negative},
            "_meta": {"title": "Shot Negative (单镜负向)"},
        },
    }

    pos_ref: list[Any] = ["2", 0]
    neg_ref: list[Any] = ["3", 0]

    if global_positive.strip():
        graph["10"] = {
            "class_type": "CLIPTextEncode",
            "inputs": {"clip": ["1", 1], "text": global_positive.strip()},
            "_meta": {"title": "Global Style Positive (全局正向指令)"},
        }
        graph["12"] = {
            "class_type": "ConditioningConcat",
            "inputs": {"conditioning_to": ["10", 0], "conditioning_from": ["2", 0]},
            "_meta": {"title": "Combine Positive (全局 + 单镜正向)"},
        }
        pos_ref = ["12", 0]

    if global_negative.strip():
        graph["11"] = {
            "class_type": "CLIPTextEncode",
            "inputs": {"clip": ["1", 1], "text": global_negative.strip()},
            "_meta": {"title": "Global Style Negative (全局负向指令)"},
        }
        graph["13"] = {
            "class_type": "ConditioningConcat",
            "inputs": {"conditioning_to": ["11", 0], "conditioning_from": ["3", 0]},
            "_meta": {"title": "Combine Negative (全局 + 单镜负向)"},
        }
        neg_ref = ["13", 0]

    if reference_image_name:
        graph["4"] = {"class_type": "LoadImage", "inputs": {"image": reference_image_name}}
        graph["5"] = {"class_type": "VAEEncode", "inputs": {"pixels": ["4", 0], "vae": ["1", 2]}}
        latent_ref = ["5", 0]
        actual_denoise = min(0.95, max(0.15, float(denoise)))
    else:
        graph["4"] = {
            "class_type": "EmptyLatentImage",
            "inputs": {"width": (width // 8) * 8, "height": (height // 8) * 8, "batch_size": 1},
        }
        latent_ref = ["4", 0]
        actual_denoise = 1.0

    graph["6"] = {
        "class_type": "KSampler",
        "inputs": {
            "model": ["1", 0],
            "positive": pos_ref,
            "negative": neg_ref,
            "latent_image": latent_ref,
            "seed": actual_seed,
            "steps": int(steps),
            "cfg": float(cfg),
            "sampler_name": "euler",
            "scheduler": "normal",
            "denoise": actual_denoise,
        },
    }
    graph["7"] = {"class_type": "VAEDecode", "inputs": {"samples": ["6", 0], "vae": ["1", 2]}}
    graph["8"] = {"class_type": "SaveImage", "inputs": {"images": ["7", 0], "filename_prefix": filename_prefix}}
    return graph


def _catalog_name(value: str, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"请填写 ComfyUI 中实际显示的{label}")
    path = PurePosixPath(value.strip().replace("\\", "/"))
    if path.is_absolute() or path.name == "" or ".." in path.parts or ":" in path.as_posix():
        raise ValueError(f"{label}需为 ComfyUI 目录内的相对名称")
    return path.as_posix()


def asset_api_graph(
    workspace: Workspace,
    asset_id: str,
    *,
    checkpoint: str,
    input_image: str = "",
    positive: str | None = None,
    negative: str | None = None,
    seed: int | None = None,
) -> dict[str, Any]:
    """Compose the core-node graph for a chosen checkpoint and optional uploaded image."""
    checkpoint = _catalog_name(checkpoint, "模型名")
    image = _catalog_name(input_image, "输入图片名") if input_image else None
    if seed is not None and (type(seed) is not int or not 0 <= seed < 2**64):
        raise ValueError("随机种子须为非负 64 位整数")
    if any(value is not None and not isinstance(value, str) for value in (positive, negative)):
        raise ValueError("正向和负向提示词须为文本")
    composed = PromptComposer(workspace).compose_for_asset(asset_id)
    if composed.get("author_supplied"):
        raise ValueError("人设和物品由作者自备，不生成工作流。")
    params = composed["channels"]["node_or_webui"]
    # Overrides affect only the edited channel.
    pos_global = params.get("global_positive", "") if positive is None else ""
    neg_global = params.get("global_negative", "") if negative is None else ""
    return build_comfyui_api_graph(
        positive=positive if positive is not None else params["shot_positive" if pos_global else "positive"],
        negative=negative if negative is not None else params["shot_negative" if neg_global else "negative"],
        global_positive=pos_global, global_negative=neg_global,
        width=params["width"], height=params["height"],
        checkpoint=checkpoint, seed=seed,
        denoise=params["suggested_denoise"] if params["mode"] != "txt2img" else 0.68,
        reference_image_name=image, filename_prefix=f"inkstage_{asset_id}",
    )
