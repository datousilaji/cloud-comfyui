"""任务队列：串行执行（单 GPU），每个任务 = 确保实例就绪 → 上传参考文件 → 提交 → 轮询 → 回传成果。"""
from __future__ import annotations

import asyncio
import copy
import json
import logging
import time
import uuid
from collections import OrderedDict
from dataclasses import asdict, dataclass, field
from pathlib import Path

import httpx

from . import workflow as wf
from .comfy_client import ComfyClient, ComfyError, format_exec_error
from .instance_manager import InstanceManager

log = logging.getLogger("cloudcomfy.job")

_KIND = {**{e: "image" for e in (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif")},
         **{e: "video" for e in (".mp4", ".webm", ".mov", ".mkv", ".m4v")},
         **{e: "audio" for e in (".wav", ".mp3", ".flac", ".ogg", ".m4a", ".aac")}}


@dataclass
class Job:
    id: str
    name: str
    prompt: dict
    files: dict[str, str]
    status: str = "queued"   # queued|starting|uploading|running|downloading|done|error|cancelled
    phase: str = "排队中"
    created_at: float = field(default_factory=time.time)
    started_at: float | None = None
    finished_at: float | None = None
    prompt_id: str | None = None
    outputs: list[dict] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    error: str | None = None
    released: bool = False

    def to_dict(self) -> dict:
        d = asdict(self)
        d.pop("prompt")
        d.pop("released")
        d["files"] = list(self.files)
        return d


class JobRunner:
    def __init__(self, cfg: dict, im: InstanceManager):
        self.cfg = cfg
        self.jc = cfg["job"]
        self.im = im
        self.q: asyncio.Queue[str] = asyncio.Queue()
        self.jobs: OrderedDict[str, Job] = OrderedDict()
        self.client_id = uuid.uuid4().hex
        self.outputs_dir = Path(cfg["local"]["outputs_dir"])
        self.input_dir = Path(cfg["local"]["comfyui_input_dir"]) if cfg["local"]["comfyui_input_dir"] else None

    # ------------------------------------------------------------------ 公共接口
    def submit(self, name: str, prompt: dict, files: dict[str, str]) -> Job:
        job = Job(id=uuid.uuid4().hex[:10], name=name or "job", prompt=prompt, files=files)
        _, missing = wf.find_file_refs(prompt, files, self.input_dir)
        for nid, key, ref in missing:
            job.warnings.append(f"节点 #{nid}.{key} 引用的 {ref} 本地未找到，将假定云端已存在")
        self.jobs[job.id] = job
        while len(self.jobs) > 200:
            self.jobs.popitem(last=False)
        self.im.hold()            # 入队即持有实例，防止空闲销毁
        self.q.put_nowait(job.id)
        return job

    def cancel(self, jid: str) -> bool:
        job = self.jobs.get(jid)
        if not job or job.status != "queued":
            return False
        job.status, job.phase, job.finished_at = "cancelled", "已取消", time.time()
        self._release(job)
        return True

    def _release(self, job: Job):
        if not job.released:
            job.released = True
            self.im.release()

    async def worker(self):
        while True:
            jid = await self.q.get()
            job = self.jobs.get(jid)
            if not job or job.status == "cancelled":
                continue
            try:
                await self._run(job)
            except asyncio.CancelledError:
                job.status, job.error = "error", "调度器退出"
                raise
            except Exception as e:
                log.exception("任务 %s 失败", job.id)
                job.status, job.error, job.phase = "error", str(e) or repr(e), "失败"
            finally:
                job.finished_at = time.time()
                self._release(job)

    # ------------------------------------------------------------------ 执行
    async def _run(self, job: Job):
        job.started_at = time.time()
        job.status, job.phase = "starting", "准备云端实例（冷启动需数分钟）"
        comfy = await self.im.ensure_ready()

        job.status = "uploading"
        prompt = copy.deepcopy(job.prompt)
        refs, _ = wf.find_file_refs(prompt, job.files, self.input_dir)
        uploaded: dict[str, str] = {}
        for nid, key, ref, path in refs:
            if ref not in uploaded:
                job.phase = f"上传参考文件 {ref}"
                uploaded[ref] = await comfy.upload(Path(path), ref)
            prompt[nid]["inputs"][key] = uploaded[ref]

        job.status, job.phase = "running", "已提交，等待执行"
        job.prompt_id = await comfy.queue_prompt(prompt, self.client_id)
        entry = await self._wait(comfy, job)

        job.status, job.phase = "downloading", "回传成果"
        outdir = self.outputs_dir / f"{time.strftime('%Y%m%d-%H%M%S')}_{job.id}"
        outdir.mkdir(parents=True, exist_ok=True)
        (outdir / "prompt.json").write_text(json.dumps(prompt, ensure_ascii=False, indent=2), "utf-8")
        for nid, key, item in wf.iter_output_files(entry.get("outputs", {}), self.jc.get("download_temp")):
            dest = outdir / Path(item["filename"]).name
            i = 1
            while dest.exists():
                dest = outdir / f"{Path(item['filename']).stem}_{i}{Path(item['filename']).suffix}"
                i += 1
            job.phase = f"下载 {item['filename']}"
            await comfy.download(item, dest)
            rel = dest.relative_to(self.outputs_dir).as_posix()
            job.outputs.append({"node": nid, "key": key, "file": str(dest), "url": f"/outputs/{rel}",
                                "kind": _KIND.get(dest.suffix.lower(), "file")})
        if not job.outputs:
            job.warnings.append("工作流执行完成，但没有可下载的输出（是否缺少 Save 节点？）")
        job.status, job.phase = "done", f"完成，共 {len(job.outputs)} 个文件 → {outdir}"

    async def _wait(self, comfy: ComfyClient, job: Job) -> dict:
        pid = job.prompt_id
        t0 = time.time()
        fails = 0
        while True:
            try:
                h = await comfy.history(pid)
                entry = h.get(pid)
                if entry:
                    st = entry.get("status") or {}
                    if st.get("status_str") == "error":
                        raise ComfyError(format_exec_error(st))
                    if st.get("completed", True):
                        return entry
                else:
                    q = await comfy.queue()
                    running = [x[1] for x in q.get("queue_running", []) if len(x) > 1]
                    pending = [x[1] for x in q.get("queue_pending", []) if len(x) > 1]
                    el = int(time.time() - t0)
                    if pid in running:
                        job.phase = f"GPU 执行中… {el}s"
                    elif pid in pending:
                        job.phase = f"云端排队中（前方 {len(running) + len(pending) - 1} 个）"
                    else:
                        job.phase = f"等待结果… {el}s"
                fails = 0
            except (httpx.HTTPError, ValueError) as e:
                fails += 1
                job.phase = f"与云端通信异常，重试中({fails}): {e!r}"[:200]
                if fails >= 30:
                    raise ComfyError(f"长时间无法连接云端 ComfyUI: {e!r}") from e
            if time.time() - t0 > self.jc["timeout"]:
                await comfy.interrupt()
                raise TimeoutError(f"任务超过 {self.jc['timeout']}s 未完成，已中断")
            await asyncio.sleep(self.jc["poll_interval"])
