"""云端实例生命周期管理：按需部署 -> 等待就绪 -> 引用计数 -> 空闲 N 秒销毁。

状态机：
    none ──ensure_ready──▶ starting ──就绪──▶ ready ──空闲超时/手动/超时上限──▶ destroying ──▶ none
                              │ 失败                                                 │ 失败
                              └──────────────▶ destroying                            ▼
                                                                              destroy_failed（每30s重试）
计费从 deploy 调用成功开始，到 destroy 确认结束。
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from collections import deque
from pathlib import Path

from .comfy_client import ComfyClient
from .xgy_client import XgyClient, XgyError, pick_id

log = logging.getLogger("cloudcomfy.instance")


def _dig(d: dict, path: str):
    cur = d
    for p in path.split("."):
        if not isinstance(cur, dict):
            return None
        cur = cur.get(p)
    return cur


class InstanceManager:
    def __init__(self, cfg: dict, xgy: XgyClient):
        self.cfg = cfg
        self.lc = cfg["lifecycle"]
        self.xgy = xgy
        self.state = "none"
        self.phase = ""
        self.instance_id: str | None = None
        self.instance_name: str | None = None
        self.gpu_model: str | None = None
        self.comfy: ComfyClient | None = None
        self.comfy_url: str | None = None
        self.created_at: float | None = None
        self.ready_at: float | None = None
        self.idle_since: float | None = None
        self.active = 0                    # 正在排队/执行的任务数（引用计数）
        self.last_error: str | None = None
        self.billed_total = 0.0            # 历史累计计费秒数（估算）
        self.events: deque = deque(maxlen=200)
        self._lock = asyncio.Lock()
        self._last_health = 0.0
        self._last_hb = 0.0
        self._last_destroy_try = 0.0
        data_dir = Path(cfg["local"]["data_dir"])
        data_dir.mkdir(parents=True, exist_ok=True)
        self._state_file = data_dir / "state.json"
        self._sessions_file = data_dir / "sessions.jsonl"

    # ------------------------------------------------------------------ 工具
    def _event(self, msg: str):
        log.info(msg)
        self.events.append({"t": time.time(), "msg": msg})

    def _save(self):
        self._state_file.write_text(json.dumps({
            "instance_id": self.instance_id, "instance_name": self.instance_name,
            "created_at": self.created_at, "gpu_model": self.gpu_model,
            "billed_total": self.billed_total, "state": self.state,
        }, ensure_ascii=False, indent=2), "utf-8")

    def _load(self) -> dict:
        try:
            return json.loads(self._state_file.read_text("utf-8"))
        except Exception:
            return {}

    async def _safe_get(self) -> tuple[bool, dict | None]:
        """(查询是否成功, 实例信息或None)。接口异常时不当作实例消失。"""
        try:
            return True, await self.xgy.get_instance(self.instance_id)
        except XgyError as e:
            log.warning("查询实例失败: %s", e)
            return False, None

    def _resolve_url(self, inst: dict) -> str:
        c = self.cfg["comfy"]
        if c.get("url_field"):
            v = _dig(inst, c["url_field"])
            if v:
                return str(v)
        ctx = {k: v for k, v in inst.items() if not isinstance(v, (dict, list))}
        ctx["id"] = self.instance_id
        try:
            return c["url_template"].format(**ctx)
        except KeyError as e:
            raise RuntimeError(f"comfy.url_template 引用了实例信息中不存在的字段 {e}；可用字段: {list(inst)}") from None

    def _clear(self):
        self.state = "none"
        self.phase = ""
        self.instance_id = self.instance_name = self.gpu_model = None
        self.comfy = None
        self.comfy_url = None
        self.created_at = self.ready_at = self.idle_since = None
        self._save()

    def _account(self, reason: str):
        if not self.created_at:
            return
        secs = time.time() - self.created_at
        self.billed_total += secs
        rec = {"instance_id": self.instance_id, "gpu_model": self.gpu_model,
               "created_at": self.created_at, "destroyed_at": time.time(), "seconds": round(secs, 1),
               "cost_est": round(secs / 3600 * float(self.lc.get("price_per_hour") or 0), 4),
               "reason": reason}
        with open(self._sessions_file, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    # ------------------------------------------------------------------ 引用计数
    def hold(self):
        self.active += 1
        self.idle_since = None

    def release(self):
        self.active = max(0, self.active - 1)
        if self.active == 0:
            self.idle_since = time.time()
            if self.state == "ready":
                self._event(f"任务全部完成，{self.lc['idle_seconds']}s 内无新任务将销毁实例")

    # ------------------------------------------------------------------ 启动
    async def ensure_ready(self) -> ComfyClient:
        async with self._lock:
            if self.state == "ready" and self.comfy:
                return self.comfy
            if self.state == "destroy_failed":
                await self._destroy_locked("重试销毁旧实例")
                if self.state == "destroy_failed":
                    raise RuntimeError("旧实例销毁失败，为避免重复计费暂不创建新实例，请到控制台处理")
            try:
                if not self.instance_id:
                    await self._create_locked()
                await self._wait_ready_locked(self.lc["boot_timeout"])
            except Exception as e:
                self.last_error = str(e)
                self._event(f"实例启动失败: {e}")
                await self._destroy_locked("启动失败")
                raise
            return self.comfy

    async def _create_locked(self):
        name = f"{self.cfg['xgy'].get('name_prefix', '')}{time.strftime('%m%d-%H%M%S')}"
        errors = []
        gpu_models = self.cfg["xgy"]["deploy"].get("gpu_models") or []
        for gm in gpu_models:
            self.phase = f"正在部署 {gm}"
            try:
                iid = await self.xgy.deploy(name, gm)
            except XgyError as e:
                errors.append(f"{gm}: {e}")
                self._event(f"部署 {gm} 失败: {e}")
                # 网络超时等情况下实例可能已创建，按名称找回，避免成为"孤儿"持续计费
                try:
                    found = await self.xgy.find_by_name(name)
                except XgyError:
                    found = None
                if found and pick_id(found):
                    iid = pick_id(found)
                else:
                    continue
            self.instance_id, self.instance_name, self.gpu_model = iid, name, gm
            self.created_at = time.time()
            self.state = "starting"
            self._save()
            self._event(f"已创建实例 {iid}（{gm}），开始计费")
            return
        raise XgyError("所有候选 GPU 均部署失败：\n" + "\n".join(errors or ["xgy.deploy.gpu_models 为空"]))

    async def _wait_ready_locked(self, timeout: float):
        poll = self.lc["poll_interval"]
        deadline = time.monotonic() + timeout
        self.state = "starting"
        missing_since = None
        while True:
            ok, inst = await self._safe_get()
            if ok:
                if inst is None:
                    missing_since = missing_since or time.monotonic()
                    if time.monotonic() - missing_since > 90:
                        raise RuntimeError("平台上查询不到该实例")
                    st = "查询中"
                else:
                    missing_since = None
                    st = self.xgy.status_of(inst) or "?"
                    if self.xgy.is_failed(inst):
                        raise RuntimeError(f"实例状态异常: {st}")
                    if self.xgy.is_gone(inst):
                        raise RuntimeError(f"实例已被释放: {st}")
                    if self.xgy.is_running(inst):
                        break
                self.phase = f"等待实例运行（平台状态: {st}）"
            if time.monotonic() > deadline:
                raise TimeoutError(f"实例在 {timeout}s 内未进入运行状态")
            await asyncio.sleep(poll)

        url = self._resolve_url(inst)
        c = self.cfg["comfy"]
        comfy = ComfyClient(url, c.get("headers"), c.get("verify_tls", True))
        self.phase = f"等待 ComfyUI 就绪: {url}"
        while not await comfy.ping():
            if time.monotonic() > deadline:
                await comfy.close()
                raise TimeoutError(f"ComfyUI 在 {timeout}s 内未就绪: {url}")
            await asyncio.sleep(poll)
        self.comfy, self.comfy_url = comfy, url
        self.state, self.phase = "ready", ""
        self.ready_at = time.time()
        if self.active == 0:
            self.idle_since = time.time()
        self._save()
        self._event(f"ComfyUI 已就绪（冷启动 {self.ready_at - (self.created_at or self.ready_at):.0f}s）: {url}")

    # ------------------------------------------------------------------ 销毁
    async def destroy(self, reason: str):
        async with self._lock:
            await self._destroy_locked(reason)

    async def destroy_if_idle(self):
        idle = self.lc["idle_seconds"]
        async with self._lock:  # 锁内复核，避免与新任务竞争
            if (self.state == "ready" and self.active == 0 and self.idle_since
                    and time.time() - self.idle_since >= idle):
                await self._destroy_locked(f"空闲 {idle}s 无新任务")

    async def _destroy_locked(self, reason: str):
        iid = self.instance_id
        if not iid:
            self._clear()
            return
        self.state, self.phase = "destroying", f"销毁中（{reason}）"
        self._last_destroy_try = time.time()
        if self.comfy:
            try:
                await self.comfy.close()
            except Exception:
                pass
            self.comfy = None
        try:
            await self.xgy.destroy(iid)
        except XgyError as e:
            ok, inst = await self._safe_get()
            if not (ok and self.xgy.is_gone(inst)):
                self.state = "destroy_failed"
                self.last_error = str(e)
                self._save()
                self._event(f"⚠️ 销毁实例 {iid} 失败，将每 30s 重试，请留意控制台: {e}")
                return
        for _ in range(20):
            ok, inst = await self._safe_get()
            if ok and self.xgy.is_gone(inst):
                break
            await asyncio.sleep(3)
        else:
            self._event(f"已发送销毁指令，但平台尚未显示 {iid} 已释放，请留意控制台")
        self._account(reason)
        self._event(f"实例 {iid} 已销毁（{reason}），计费结束")
        self._clear()

    # ------------------------------------------------------------------ 后台巡检
    async def run_reaper(self):
        while True:
            await asyncio.sleep(2)
            try:
                await self._tick()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("巡检异常")

    async def _tick(self):
        now = time.time()
        if self.state == "destroy_failed" and now - self._last_destroy_try > 30:
            await self.destroy("重试销毁")
            return
        if self.state != "ready":
            return
        max_min = self.lc.get("max_session_minutes") or 0
        if max_min and self.created_at and now - self.created_at > max_min * 60:
            self._event(f"实例存活超过上限 {max_min} 分钟，强制销毁")
            await self.destroy("超过最长会话时长")
            return
        if self.active == 0 and self.idle_since and now - self.idle_since >= self.lc["idle_seconds"]:
            await self.destroy_if_idle()
            return
        if self.lc.get("heartbeat") and self.comfy and now - self._last_hb > 30:
            self._last_hb = now
            try:
                hb = json.dumps({"instance_id": self.instance_id, "ts": now}).encode()
                await self.comfy.upload_bytes(hb, ".cloudcomfy_heartbeat.json")
            except Exception as e:
                log.debug("心跳失败: %s", e)
        if now - self._last_health > 30:
            self._last_health = now
            ok, inst = await self._safe_get()
            if ok and self.xgy.is_gone(inst):
                self._event(f"实例 {self.instance_id} 已在平台侧被释放")
                self._account("平台侧释放")
                self._clear()

    # ------------------------------------------------------------------ 启动对账
    async def reconcile(self):
        """调度器启动时处理上次遗留的实例（崩溃/断电等），防止"孤儿实例"一直计费。"""
        saved = self._load()
        self.billed_total = float(saved.get("billed_total") or 0)
        known = saved.get("instance_id")
        policy = self.lc.get("orphan_policy", "adopt")
        prefix = self.cfg["xgy"].get("name_prefix") or ""
        candidates: dict[str, dict] = {}
        try:
            for inst in await self.xgy.list_instances():
                iid = pick_id(inst)
                if not iid or self.xgy.is_gone(inst):
                    continue
                if (prefix and self.xgy.name_of(inst).startswith(prefix)) or iid == str(known):
                    candidates[iid] = inst
        except XgyError as e:
            self._event(f"启动时查询实例列表失败: {e}")
            if known:
                candidates[str(known)] = {}
        if not candidates:
            self._clear()
            return
        if policy == "ignore":
            self._event(f"发现遗留实例 {list(candidates)}，按配置不处理（注意会持续计费）")
            self._clear()
            return
        adopt_id = None
        if policy == "adopt":
            adopt_id = str(known) if known and str(known) in candidates else next(iter(candidates))
        async with self._lock:
            for iid in candidates:
                if iid != adopt_id:
                    self.instance_id, self.created_at = iid, None
                    await self._destroy_locked("清理遗留实例")
        if adopt_id:
            self.instance_id = adopt_id
            self.instance_name = self.xgy.name_of(candidates[adopt_id]) or None
            self.created_at = saved.get("created_at") if adopt_id == str(known) else time.time()
            self.state = "starting"
            self._event(f"接管遗留实例 {adopt_id}，就绪后若 {self.lc['idle_seconds']}s 无任务将销毁")
            asyncio.create_task(self._adopt())

    async def _adopt(self):
        async with self._lock:
            if self.state != "starting" or not self.instance_id:
                return
            try:
                await self._wait_ready_locked(min(300, self.lc["boot_timeout"]))
            except Exception as e:
                self._event(f"接管失败: {e}")
                await self._destroy_locked("接管失败")

    # ------------------------------------------------------------------ 状态
    def status(self) -> dict:
        now = time.time()
        session = now - self.created_at if self.created_at else 0
        price = float(self.lc.get("price_per_hour") or 0)
        idle_left = None
        if self.state == "ready" and self.active == 0 and self.idle_since:
            idle_left = max(0, self.lc["idle_seconds"] - (now - self.idle_since))
        return {
            "state": self.state, "phase": self.phase, "instance_id": self.instance_id,
            "gpu_model": self.gpu_model, "comfy_url": self.comfy_url,
            "created_at": self.created_at, "ready_at": self.ready_at,
            "active_jobs": self.active, "idle_remaining": idle_left,
            "session_seconds": round(session, 1),
            "session_cost_est": round(session / 3600 * price, 4),
            "total_billed_seconds": round(self.billed_total + session, 1),
            "total_cost_est": round((self.billed_total + session) / 3600 * price, 4),
            "price_per_hour": price, "last_error": self.last_error,
            "events": list(self.events)[-40:],
        }
