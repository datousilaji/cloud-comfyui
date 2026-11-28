"""命令行入口：python -m cloudcomfy <命令>

  serve         启动本地调度服务 + Web 面板
  probe         调用仙宫云接口并打印原始返回，用于核对 config.yaml 中的路径/字段名
  destroy       销毁指定实例，或 --prefixed 销毁所有本工具创建的实例
  sync-models   获取云端 ComfyUI 的模型清单，在本地生成 0 字节占位文件（本地无需下载模型）
  stubs         根据清单文件生成占位模型
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
from pathlib import Path

from .config import load_config


def _print(title, data):
    print(f"\n===== {title} =====")
    print(json.dumps(data, ensure_ascii=False, indent=2, default=str)[:6000])


def write_stubs(models: dict[str, list[str]], models_dir: Path) -> int:
    n = 0
    for folder, names in models.items():
        for name in names:
            p = (models_dir / folder / name).resolve()
            if models_dir.resolve() not in p.parents:
                continue
            if p.exists():
                continue
            p.parent.mkdir(parents=True, exist_ok=True)
            p.touch()
            n += 1
    return n


async def cmd_probe(cfg):
    from .xgy_client import XgyClient, XgyError
    x = XgyClient(cfg["xgy"])
    try:
        for key in ("whoami", "list_instances", "images"):
            if not cfg["xgy"]["paths"].get(key):
                continue
            try:
                _print(f"{key}  ({cfg['xgy']['paths'][key]})", await x.call(key))
            except XgyError as e:
                print(f"\n===== {key} 失败 =====\n{e}")
        print("\n请核对：实例ID / 状态 / 名称 字段名，与 config.yaml 的 xgy.status_field、name_field 等是否一致；"
              "以及实例信息中是否有可直接使用的 ComfyUI 访问地址字段（填到 comfy.url_field）。")
    finally:
        await x.close()


async def cmd_destroy(cfg, ids: list[str], prefixed: bool):
    from .xgy_client import XgyClient, pick_id
    x = XgyClient(cfg["xgy"])
    try:
        targets = list(ids)
        if prefixed:
            prefix = cfg["xgy"]["name_prefix"]
            for inst in await x.list_instances():
                if prefix and x.name_of(inst).startswith(prefix) and not x.is_gone(inst):
                    targets.append(pick_id(inst))
        if not targets:
            print("没有需要销毁的实例")
        for iid in targets:
            await x.destroy(iid)
            print(f"已发送销毁: {iid}")
    finally:
        await x.close()


async def cmd_sync_models(cfg, url: str | None, models_dir: Path, stubs: bool):
    from .comfy_client import ComfyClient
    im = None
    if url:
        comfy = ComfyClient(url, cfg["comfy"].get("headers"), cfg["comfy"].get("verify_tls", True))
    else:
        from .instance_manager import InstanceManager
        from .xgy_client import XgyClient
        print("将临时启动一台云端实例来读取模型清单（会产生少量费用），完成后立即销毁…")
        im = InstanceManager(cfg, XgyClient(cfg["xgy"]))
        im.hold()
        comfy = await im.ensure_ready()
    try:
        models = await comfy.list_models()
    finally:
        if im:
            await im.destroy("同步模型清单完成")
            await im.xgy.close()
        else:
            await comfy.close()
    manifest = Path(cfg["local"]["data_dir"]) / "model_manifest.json"
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(json.dumps(models, ensure_ascii=False, indent=2), "utf-8")
    total = sum(len(v) for v in models.values())
    print(f"云端共 {total} 个模型文件，清单已保存: {manifest}")
    if stubs:
        n = write_stubs(models, models_dir)
        print(f"已在 {models_dir} 生成 {n} 个 0 字节占位文件（已存在的跳过）")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="cloudcomfy", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("-c", "--config", default=None, help="配置文件路径，默认 ./config.yaml")
    ap.add_argument("-v", "--verbose", action="store_true")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("serve")
    sub.add_parser("probe")
    p = sub.add_parser("destroy")
    p.add_argument("ids", nargs="*")
    p.add_argument("--prefixed", action="store_true", help="销毁所有名称带 name_prefix 的实例")
    p = sub.add_parser("sync-models")
    p.add_argument("--url", help="已在运行的云端 ComfyUI 地址；不填则临时拉起一台实例")
    p.add_argument("--models-dir", help="本地 ComfyUI models 目录，默认 local.comfyui_models_dir")
    p.add_argument("--no-stubs", action="store_true", help="只保存清单，不生成占位文件")
    p = sub.add_parser("stubs")
    p.add_argument("manifest", help="model_manifest.json（{目录: [文件名]}）")
    p.add_argument("--models-dir")
    args = ap.parse_args(argv)

    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    cfg = load_config(args.config)
    models_dir = Path(getattr(args, "models_dir", None) or cfg["local"]["comfyui_models_dir"] or "./models").expanduser()

    if args.cmd == "serve":
        import uvicorn
        from .server import create_app
        uvicorn.run(create_app(cfg), host=cfg["server"]["host"], port=int(cfg["server"]["port"]))
    elif args.cmd == "probe":
        asyncio.run(cmd_probe(cfg))
    elif args.cmd == "destroy":
        asyncio.run(cmd_destroy(cfg, args.ids, args.prefixed))
    elif args.cmd == "sync-models":
        asyncio.run(cmd_sync_models(cfg, args.url, models_dir, not args.no_stubs))
    elif args.cmd == "stubs":
        models = json.loads(Path(args.manifest).read_text("utf-8"))
        print(f"生成 {write_stubs(models, models_dir)} 个占位文件 → {models_dir}")
