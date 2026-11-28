from __future__ import annotations

import copy
import os
import re
from pathlib import Path

import yaml

DEFAULTS: dict = {
    "xgy": {
        "base_url": "https://api.xiangongyun.com",
        "token": "${XGY_TOKEN}",
        "paths": {
            "whoami": "GET /open/whoami",
            "list_instances": "GET /open/instances",
            "instance_info": "GET /open/instance/{id}",
            "deploy": "POST /open/instance/deploy",
            "destroy": "POST /open/instance/destroy",
            "images": "GET /open/images",
        },
        "id_key": "id",
        "status_field": "status",
        "name_field": "name",
        "running_status": ["running"],
        "gone_status": ["destroyed", "destroying", "deleted", "released"],
        "failed_status": ["failed", "error", "deploy_failed"],
        "name_prefix": "cloudcomfy-",
        "deploy": {
            "gpu_models": ["NVIDIA GeForce RTX 4090"],
            "gpu_model_key": "gpu_model",
            "name_key": "name",
            "gpu_count": 1,
            "image": "",
            "image_type": "private",
            "extra": {},
        },
    },
    "comfy": {
        "url_template": "https://{id}-8188.container.x-gpu.com",
        "url_field": "",
        "headers": {},
        "verify_tls": True,
    },
    "lifecycle": {
        "idle_seconds": 60,
        "boot_timeout": 1200,
        "poll_interval": 5,
        "max_session_minutes": 240,
        "destroy_on_exit": True,
        "orphan_policy": "adopt",
        "heartbeat": True,
        "price_per_hour": 0.0,
    },
    "job": {"timeout": 3600, "poll_interval": 2, "download_temp": False},
    "local": {
        "comfyui_input_dir": "~/ComfyUI/input",
        "comfyui_models_dir": "~/ComfyUI/models",
        "outputs_dir": "./outputs",
        "workflows_dir": "./workflows",
        "data_dir": "./data",
    },
    "server": {
        "host": "127.0.0.1",
        "port": 8899,
        "cors_origins": ["http://127.0.0.1:8188", "http://localhost:8188"],
    },
}

_ENV = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")
_PATH_KEYS = ("comfyui_input_dir", "comfyui_models_dir", "outputs_dir", "workflows_dir", "data_dir")


def _expand(v):
    if isinstance(v, str):
        return _ENV.sub(lambda m: os.environ.get(m.group(1), m.group(2) or ""), v)
    if isinstance(v, dict):
        return {k: _expand(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_expand(x) for x in v]
    return v


def _merge(a: dict, b: dict | None) -> dict:
    out = copy.deepcopy(a)
    for k, v in (b or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def load_config(path: str | os.PathLike | None = None) -> dict:
    p = Path(path or os.environ.get("CLOUDCOMFY_CONFIG", "config.yaml"))
    user = yaml.safe_load(p.read_text("utf-8")) if p.exists() else {}
    cfg = _expand(_merge(DEFAULTS, user))
    base = p.resolve().parent
    for k in _PATH_KEYS:
        v = cfg["local"].get(k)
        if v:
            q = Path(v).expanduser()
            cfg["local"][k] = q if q.is_absolute() else (base / q).resolve()
        else:
            cfg["local"][k] = None
    cfg["_config_path"] = str(p.resolve())
    return cfg
