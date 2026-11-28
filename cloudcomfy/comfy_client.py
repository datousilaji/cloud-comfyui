"""云端 ComfyUI HTTP API 客户端（/prompt /upload/image /history /view /queue /models）。"""
from __future__ import annotations

import mimetypes
from pathlib import Path
from typing import Any

import httpx

# /models 返回的目录里这些不是模型
SKIP_MODEL_FOLDERS = {"custom_nodes", "configs"}


class ComfyError(RuntimeError):
    pass


def format_prompt_error(body: Any) -> str:
    if not isinstance(body, dict):
        return str(body)[:800]
    parts = []
    err = body.get("error")
    if isinstance(err, dict):
        parts.append(f"{err.get('message', '')} {err.get('details', '')}".strip())
    elif err:
        parts.append(str(err))
    for nid, ne in (body.get("node_errors") or {}).items():
        for e in ne.get("errors", []):
            parts.append(f"节点 #{nid} ({ne.get('class_type')}): {e.get('message')} - {e.get('details')}")
    return "；".join(p for p in parts if p) or str(body)[:800]


def format_exec_error(status: dict) -> str:
    for msg in status.get("messages") or []:
        if isinstance(msg, (list, tuple)) and len(msg) == 2 and msg[0] == "execution_error":
            d = msg[1] or {}
            return (f"节点 #{d.get('node_id')} ({d.get('node_type')}) 执行失败: "
                    f"{d.get('exception_type', '')} {d.get('exception_message', '')}".strip())
    return f"执行失败: {status}"


class ComfyClient:
    def __init__(self, base_url: str, headers: dict | None = None, verify: bool = True):
        self.base_url = base_url.rstrip("/")
        self.http = httpx.AsyncClient(
            base_url=self.base_url,
            headers=headers or {},
            timeout=httpx.Timeout(60.0, read=300.0),
            follow_redirects=True,
            verify=verify,
        )

    async def close(self):
        await self.http.aclose()

    async def ping(self) -> bool:
        try:
            r = await self.http.get("/system_stats", timeout=10)
            return r.status_code == 200 and "system" in r.json()
        except Exception:
            return False

    async def upload(self, local: Path, ref: str) -> str:
        """上传到云端 input 目录，返回云端引用名（可能含子目录）。"""
        sub, _, name = ref.replace("\\", "/").rpartition("/")
        mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
        with open(local, "rb") as f:
            r = await self.http.post(
                "/upload/image",
                files={"image": (name, f, mime)},
                data={"overwrite": "true", "type": "input", "subfolder": sub},
                timeout=httpx.Timeout(60.0, write=900.0, read=300.0),
            )
        if r.status_code != 200:
            raise ComfyError(f"上传 {ref} 失败: HTTP {r.status_code} {r.text[:300]}")
        j = r.json()
        return f"{j['subfolder']}/{j['name']}" if j.get("subfolder") else j.get("name", name)

    async def upload_bytes(self, data: bytes, name: str) -> None:
        r = await self.http.post(
            "/upload/image",
            files={"image": (name, data, "application/json")},
            data={"overwrite": "true", "type": "input"},
            timeout=30,
        )
        r.raise_for_status()

    async def queue_prompt(self, prompt: dict, client_id: str) -> str:
        r = await self.http.post("/prompt", json={"prompt": prompt, "client_id": client_id})
        try:
            body = r.json()
        except ValueError:
            raise ComfyError(f"提交失败: HTTP {r.status_code} {r.text[:300]}") from None
        if r.status_code != 200 or body.get("node_errors"):
            raise ComfyError("云端校验工作流失败：" + format_prompt_error(body))
        return body["prompt_id"]

    async def history(self, prompt_id: str) -> dict:
        r = await self.http.get(f"/history/{prompt_id}", timeout=30)
        r.raise_for_status()
        return r.json() or {}

    async def queue(self) -> dict:
        r = await self.http.get("/queue", timeout=30)
        r.raise_for_status()
        return r.json() or {}

    async def interrupt(self) -> None:
        try:
            await self.http.post("/interrupt", timeout=10)
        except Exception:
            pass

    async def download(self, item: dict, dest: Path) -> None:
        params = {"filename": item["filename"], "subfolder": item.get("subfolder", ""),
                  "type": item.get("type", "output")}
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + ".part")
        async with self.http.stream("GET", "/view", params=params,
                                    timeout=httpx.Timeout(60.0, read=600.0)) as r:
            if r.status_code != 200:
                raise ComfyError(f"下载 {item['filename']} 失败: HTTP {r.status_code}")
            with open(tmp, "wb") as f:
                async for chunk in r.aiter_bytes(1 << 20):
                    f.write(chunk)
        tmp.replace(dest)

    async def list_models(self) -> dict[str, list[str]]:
        r = await self.http.get("/models", timeout=30)
        r.raise_for_status()
        out: dict[str, list[str]] = {}
        for folder in r.json():
            if folder in SKIP_MODEL_FOLDERS:
                continue
            rr = await self.http.get(f"/models/{folder}", timeout=60)
            if rr.status_code == 200:
                out[folder] = list(rr.json())
        return out
