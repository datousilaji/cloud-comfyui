"""ComfyUI API 格式工作流的解析工具：识别参考文件、覆盖参数、遍历输出。"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Iterator

MEDIA_EXT = {
    ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff",
    ".mp4", ".mov", ".webm", ".mkv", ".avi", ".m4v",
    ".wav", ".mp3", ".flac", ".ogg", ".m4a", ".aac",
}
_ANNOT = re.compile(r"\s*\[(input|output|temp)\]\s*$")


class WorkflowError(ValueError):
    pass


def is_api_format(d) -> bool:
    return isinstance(d, dict) and bool(d) and all(
        isinstance(v, dict) and "class_type" in v for v in d.values())


def is_ui_format(d) -> bool:
    return isinstance(d, dict) and "nodes" in d and "links" in d


def parse_prompt(raw) -> dict:
    """接受 JSON 字符串或对象；支持 {"prompt": {...}} / {"output": {...}} 包装。"""
    d = json.loads(raw) if isinstance(raw, (str, bytes)) else raw
    if isinstance(d, dict):
        for k in ("prompt", "output"):
            if is_api_format(d.get(k)):
                d = d[k]
                break
    if is_ui_format(d):
        raise WorkflowError("这是 ComfyUI 的界面格式工作流。请在 ComfyUI 中使用「导出(API)」/「Save (API Format)」，"
                            "或直接使用本地 ComfyUI 中的「☁️ 云端生成」按钮。")
    if not is_api_format(d):
        raise WorkflowError("无法识别的工作流：需要 ComfyUI API 格式（{节点ID: {class_type, inputs}}）")
    return d


def split_annotation(v: str) -> tuple[str, str]:
    m = _ANNOT.search(v)
    if m:
        return v[: m.start()].strip(), m.group(1)
    return v.strip(), "input"


def looks_like_file(v) -> bool:
    return isinstance(v, str) and Path(split_annotation(v)[0]).suffix.lower() in MEDIA_EXT


def find_file_refs(prompt: dict, uploaded: dict[str, str], input_dir: Path | None):
    """找出工作流中引用的参考文件。

    返回 (refs, missing)：
      refs:    [(node_id, input_key, ref_name, local_path)]，需上传到云端
      missing: [(node_id, input_key, ref_name)]，本地找不到（可能云端镜像里自带）
    """
    refs, missing = [], []
    root = input_dir.resolve() if input_dir else None
    for nid, node in prompt.items():
        for key, v in (node.get("inputs") or {}).items():
            if not looks_like_file(v):
                continue
            ref, kind = split_annotation(v)
            if kind != "input":
                continue
            path = uploaded.get(ref) or uploaded.get(Path(ref).name)
            if path is None and root is not None:
                cand = (root / ref).resolve()
                if cand.is_file() and (cand == root or root in cand.parents):
                    path = str(cand)
            if path is None:
                missing.append((nid, key, ref))
            else:
                refs.append((nid, key, ref, path))
    return refs, missing


def apply_overrides(prompt: dict, overrides: dict) -> None:
    """overrides: {node_id: {input_name: value}}；不会覆盖节点连线。"""
    for nid, kv in (overrides or {}).items():
        node = prompt.get(str(nid))
        if not node or not isinstance(kv, dict):
            continue
        inputs = node.setdefault("inputs", {})
        for k, v in kv.items():
            if isinstance(inputs.get(k), list):
                continue
            inputs[k] = v


def iter_output_files(outputs: dict, include_temp: bool) -> Iterator[tuple[str, str, dict]]:
    for nid, out in (outputs or {}).items():
        if not isinstance(out, dict):
            continue
        for key, val in out.items():
            if not isinstance(val, list):
                continue
            for it in val:
                if isinstance(it, dict) and it.get("filename"):
                    if it.get("type", "output") == "temp" and not include_temp:
                        continue
                    yield nid, key, it
