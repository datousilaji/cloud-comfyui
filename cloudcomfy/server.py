"""本地调度服务（FastAPI）：Web 面板 + 供本地 ComfyUI 扩展调用的 API。"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Body, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import workflow as wf
from .instance_manager import InstanceManager
from .job_runner import JobRunner
from .xgy_client import XgyClient

log = logging.getLogger("cloudcomfy.server")
WEB_DIR = Path(__file__).resolve().parent.parent / "web"


def _safe_name(name: str, suffix: str = "") -> str:
    name = Path(name or "").name
    name = re.sub(r"[^\w\-. ()一-鿿]", "_", name).strip(" .") or uuid.uuid4().hex[:8]
    if suffix and not name.lower().endswith(suffix):
        name += suffix
    return name


def create_app(cfg: dict) -> FastAPI:
    local = cfg["local"]
    outputs_dir, workflows_dir, data_dir = (Path(local[k]) for k in ("outputs_dir", "workflows_dir", "data_dir"))
    for d in (outputs_dir, workflows_dir, data_dir / "uploads"):
        d.mkdir(parents=True, exist_ok=True)

    xgy = XgyClient(cfg["xgy"])
    im = InstanceManager(cfg, xgy)
    runner = JobRunner(cfg, im)
    bg: set[asyncio.Task] = set()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await im.reconcile()
        tasks = [asyncio.create_task(im.run_reaper()), asyncio.create_task(runner.worker())]
        try:
            yield
        finally:
            for t in tasks + list(bg):
                t.cancel()
            await asyncio.gather(*tasks, *bg, return_exceptions=True)
            if cfg["lifecycle"].get("destroy_on_exit") and im.instance_id:
                log.info("调度器退出，销毁云端实例 %s", im.instance_id)
                try:
                    await asyncio.wait_for(im.destroy("本地调度器退出"), 120)
                except Exception:
                    log.exception("退出时销毁失败，请到仙宫云控制台手动确认！")
            await xgy.close()

    app = FastAPI(title="CloudComfy", lifespan=lifespan)
    app.add_middleware(CORSMiddleware, allow_origins=cfg["server"]["cors_origins"],
                       allow_methods=["*"], allow_headers=["*"])

    def _prompt_or_400(raw) -> dict:
        try:
            return wf.parse_prompt(raw)
        except wf.WorkflowError as e:
            raise HTTPException(400, str(e))
        except (ValueError, TypeError) as e:
            raise HTTPException(400, f"工作流 JSON 解析失败: {e}")

    # ------------------------------------------------------------------ 页面
    @app.get("/")
    async def index():
        return FileResponse(WEB_DIR / "index.html")

    # ------------------------------------------------------------------ 状态 / 实例
    @app.get("/api/status")
    async def status():
        return {**im.status(), "idle_seconds": cfg["lifecycle"]["idle_seconds"],
                "queued": sum(1 for j in runner.jobs.values() if j.status == "queued")}

    @app.post("/api/instance/warmup")
    async def warmup():
        """提前拉起实例（比如开始调最后一步参数时），就绪后同样遵循空闲销毁规则。"""
        async def _w():
            im.hold()
            try:
                await im.ensure_ready()
            except Exception as e:
                log.warning("预热失败: %s", e)
            finally:
                im.release()
        t = asyncio.create_task(_w())
        bg.add(t)
        t.add_done_callback(bg.discard)
        return {"ok": True}

    @app.post("/api/instance/destroy")
    async def destroy_now():
        if im.active:
            raise HTTPException(409, f"还有 {im.active} 个任务未完成")
        await im.destroy("手动销毁")
        return {"ok": True}

    # ------------------------------------------------------------------ 工作流库
    @app.get("/api/workflows")
    async def list_workflows():
        return sorted(p.name for p in workflows_dir.glob("*.json"))

    @app.get("/api/workflows/{name}")
    async def get_workflow(name: str):
        p = workflows_dir / _safe_name(name, ".json")
        if not p.is_file():
            raise HTTPException(404, "工作流不存在")
        return _prompt_or_400(p.read_text("utf-8"))

    @app.post("/api/workflows")
    async def save_workflow(body: dict = Body(...)):
        prompt = _prompt_or_400(body.get("prompt"))
        name = _safe_name(body.get("name") or "workflow", ".json")
        (workflows_dir / name).write_text(json.dumps(prompt, ensure_ascii=False, indent=2), "utf-8")
        return {"ok": True, "name": name}

    # ------------------------------------------------------------------ 任务
    @app.post("/api/jobs")
    async def create_job(workflow: str = Form(...), overrides: str = Form("{}"), name: str = Form(""),
                         files: list[UploadFile] = File(default=[])):
        """Web 面板提交：API 格式工作流 + 参数覆盖 + 参考文件。"""
        prompt = _prompt_or_400(workflow)
        try:
            wf.apply_overrides(prompt, json.loads(overrides or "{}"))
        except ValueError as e:
            raise HTTPException(400, f"overrides 解析失败: {e}")
        updir = data_dir / "uploads" / uuid.uuid4().hex[:10]
        saved: dict[str, str] = {}
        for f in files:
            if not f.filename:
                continue
            updir.mkdir(parents=True, exist_ok=True)
            fname = _safe_name(f.filename)
            p = updir / fname
            with open(p, "wb") as out:
                while chunk := await f.read(1 << 20):
                    out.write(chunk)
            saved[f.filename] = str(p)
            saved[fname] = str(p)
        return runner.submit(name or "web", prompt, saved).to_dict()

    @app.post("/api/jobs/json")
    async def create_job_json(body: dict = Body(...)):
        """本地 ComfyUI 扩展提交：{prompt: <graphToPrompt().output>, name?, save_as?}。
        参考文件从 local.comfyui_input_dir 读取。"""
        prompt = _prompt_or_400(body.get("prompt"))
        if body.get("save_as"):
            n = _safe_name(body["save_as"], ".json")
            (workflows_dir / n).write_text(json.dumps(prompt, ensure_ascii=False, indent=2), "utf-8")
        return runner.submit(body.get("name") or "comfyui", prompt, {}).to_dict()

    @app.get("/api/jobs")
    async def list_jobs():
        return [j.to_dict() for j in reversed(runner.jobs.values())]

    @app.get("/api/jobs/{jid}")
    async def get_job(jid: str):
        j = runner.jobs.get(jid)
        if not j:
            raise HTTPException(404, "任务不存在")
        return j.to_dict()

    @app.post("/api/jobs/{jid}/cancel")
    async def cancel_job(jid: str):
        if not runner.cancel(jid):
            raise HTTPException(409, "只能取消排队中的任务")
        return {"ok": True}

    app.mount("/outputs", StaticFiles(directory=outputs_dir), name="outputs")
    return app
