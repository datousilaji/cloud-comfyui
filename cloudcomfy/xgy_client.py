"""仙宫云 OpenAPI 客户端。

所有路径、字段名均来自配置（config.yaml -> xgy），以便对照官方文档调整，代码里不硬编码。
返回体按 {"code": 200, "success": true, "data": ...} 的通用结构解析，也兼容直接返回数据的情况。
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any

import httpx

log = logging.getLogger("cloudcomfy.xgy")

_SPECIAL_DEPLOY_KEYS = {"gpu_models", "gpu_model_key", "name_key", "extra"}


class XgyError(RuntimeError):
    pass


def pick_id(d: Any) -> str | None:
    if isinstance(d, (str, int)) and str(d):
        return str(d)
    if isinstance(d, dict):
        for k in ("id", "instance_id", "instanceId", "uuid"):
            if d.get(k):
                return str(d[k])
    return None


def as_list(data: Any) -> list[dict]:
    if isinstance(data, list):
        return [x for x in data if isinstance(x, dict)]
    if isinstance(data, dict):
        for k in ("list", "instances", "items", "records", "rows", "data"):
            v = data.get(k)
            if isinstance(v, list):
                return [x for x in v if isinstance(x, dict)]
    return []


def _ok(body: Any) -> bool:
    if not isinstance(body, dict):
        return True
    if body.get("success") is False:
        return False
    code = body.get("code")
    return code is None or code in (0, 200, "0", "200")


class XgyClient:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        token = (cfg.get("token") or "").strip()
        if not token:
            raise XgyError("未配置仙宫云访问令牌：请设置环境变量 XGY_TOKEN 或 config.yaml 中 xgy.token")
        self.paths: dict = cfg["paths"]
        self.http = httpx.AsyncClient(
            base_url=cfg["base_url"].rstrip("/"),
            timeout=httpx.Timeout(30.0),
            headers={"Authorization": f"Bearer {token}"},
        )

    async def close(self):
        await self.http.aclose()

    # ------------------------------------------------------------------ 基础请求
    async def call(self, key: str, *, json: Any = None, params: dict | None = None,
                   retry_unsafe: bool = False, **fmt) -> Any:
        spec = self.paths.get(key)
        if not spec:
            raise XgyError(f"config.yaml 中未配置 xgy.paths.{key}")
        method, path = spec.split(None, 1)
        method, path = method.upper(), path.strip().format(**fmt)
        safe_to_retry = method == "GET" or retry_unsafe
        last: Exception | None = None
        for attempt in range(4):
            try:
                r = await self.http.request(method, path, json=json, params=params)
                break
            except (httpx.ConnectError, httpx.ConnectTimeout) as e:  # 请求未发出，可安全重试
                last = e
            except httpx.TransportError as e:
                if not safe_to_retry:
                    raise XgyError(f"{method} {path} 网络异常（请求可能已送达，请到控制台核实）: {e!r}") from e
                last = e
            await asyncio.sleep(1.5 * (attempt + 1))
        else:
            raise XgyError(f"{method} {path} 网络失败: {last!r}")

        try:
            body = r.json()
        except ValueError:
            raise XgyError(f"{method} {path} -> HTTP {r.status_code}: {r.text[:300]}") from None
        if r.status_code >= 400 or not _ok(body):
            raise XgyError(f"{method} {path} 失败 (HTTP {r.status_code}): {str(body)[:500]}")
        log.debug("%s %s -> %s", method, path, str(body)[:500])
        if isinstance(body, dict) and "data" in body:
            return body["data"]
        return body

    # ------------------------------------------------------------------ 字段解析
    def status_of(self, inst: dict | None) -> str:
        if not inst:
            return ""
        return str(inst.get(self.cfg["status_field"], "")).strip().lower()

    def name_of(self, inst: dict) -> str:
        return str(inst.get(self.cfg["name_field"], "") or "")

    def is_gone(self, inst: dict | None) -> bool:
        return inst is None or self.status_of(inst) in {s.lower() for s in self.cfg["gone_status"]}

    def is_failed(self, inst: dict | None) -> bool:
        return self.status_of(inst) in {s.lower() for s in self.cfg["failed_status"]}

    def is_running(self, inst: dict | None) -> bool:
        running = {s.lower() for s in self.cfg.get("running_status") or []}
        if not running:  # 未配置则不依据平台状态判断
            return inst is not None
        return self.status_of(inst) in running

    # ------------------------------------------------------------------ 业务接口
    async def whoami(self) -> Any:
        return await self.call("whoami")

    async def list_instances(self) -> list[dict]:
        return as_list(await self.call("list_instances"))

    async def get_instance(self, iid: str) -> dict | None:
        """返回实例信息；平台上不存在时返回 None。接口报错时抛 XgyError。"""
        if self.paths.get("instance_info"):
            try:
                d = await self.call("instance_info", id=iid)
                if isinstance(d, dict) and d:
                    return d.get("instance", d) if isinstance(d.get("instance"), dict) else d
            except XgyError as e:
                log.debug("instance_info 失败，回退到列表查询: %s", e)
        for inst in await self.list_instances():
            if pick_id(inst) == str(iid):
                return inst
        return None

    async def find_by_name(self, name: str) -> dict | None:
        for inst in await self.list_instances():
            if self.name_of(inst) == name and not self.is_gone(inst):
                return inst
        return None

    async def deploy(self, name: str, gpu_model: str) -> str:
        d = self.cfg["deploy"]
        body = {k: v for k, v in d.items() if k not in _SPECIAL_DEPLOY_KEYS and v is not None}
        body[d.get("gpu_model_key") or "gpu_model"] = gpu_model
        if d.get("name_key"):
            body[d["name_key"]] = name
        body.update(d.get("extra") or {})
        log.info("部署实例: %s", body)
        data = await self.call("deploy", json=body)
        iid = pick_id(data)
        if not iid:
            raise XgyError(f"部署接口返回中未找到实例ID: {data}")
        return iid

    async def destroy(self, iid: str) -> Any:
        return await self.call("destroy", json={self.cfg.get("id_key") or "id": iid}, retry_unsafe=True)
