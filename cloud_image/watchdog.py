#!/usr/bin/env python3
"""（可选）云端"死人开关"：放进镜像，随实例启动。

本地调度器在实例就绪后每 30s 往云端 ComfyUI 的 input 目录写入 .cloudcomfy_heartbeat.json。
如果本地断网/电脑休眠/调度器崩溃，心跳停止；本脚本在
    心跳超过 HEARTBEAT_STALE_SEC 未更新  且  ComfyUI 队列为空
时调用仙宫云 API 销毁自身，避免实例无人看管持续计费。

仅依赖标准库。环境变量：
  XGY_TOKEN             仙宫云访问令牌（或写在 /root/.xgy_token）。⚠ 令牌会存在镜像里，请勿公开镜像
  COMFY_LOCAL           默认 http://127.0.0.1:8188
  COMFY_INPUT_DIR       默认 /root/ComfyUI/input
  HEARTBEAT_STALE_SEC   默认 300
  XGY_API               默认 https://api.xiangongyun.com
  XGY_DESTROY_PATH      默认 /open/instance/destroy

启动示例（加入镜像开机脚本）：
  nohup python3 /root/watchdog.py > /root/watchdog.log 2>&1 &
"""
import json
import os
import time
import urllib.request

COMFY = os.environ.get("COMFY_LOCAL", "http://127.0.0.1:8188")
INPUT_DIR = os.environ.get("COMFY_INPUT_DIR", "/root/ComfyUI/input")
STALE = int(os.environ.get("HEARTBEAT_STALE_SEC", "300"))
API = os.environ.get("XGY_API", "https://api.xiangongyun.com")
DESTROY_PATH = os.environ.get("XGY_DESTROY_PATH", "/open/instance/destroy")
HB = os.path.join(INPUT_DIR, ".cloudcomfy_heartbeat.json")


def token():
    t = os.environ.get("XGY_TOKEN", "").strip()
    if not t and os.path.exists("/root/.xgy_token"):
        t = open("/root/.xgy_token").read().strip()
    return t


def comfy_busy() -> bool:
    try:
        with urllib.request.urlopen(COMFY + "/queue", timeout=10) as r:
            q = json.load(r)
        return bool(q.get("queue_running") or q.get("queue_pending"))
    except Exception:
        return False


def destroy(iid: str):
    req = urllib.request.Request(API + DESTROY_PATH, data=json.dumps({"id": iid}).encode(),
                                 headers={"Authorization": "Bearer " + token(), "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        print(time.strftime("%F %T"), "destroy ->", r.read()[:300], flush=True)


def main():
    boot = time.time()
    while True:
        time.sleep(30)
        if not os.path.exists(HB):
            continue  # 从未收到心跳（不是本工具拉起的实例），不处理
        try:
            iid = json.load(open(HB)).get("instance_id")
        except Exception:
            continue
        last = max(os.path.getmtime(HB), boot)  # 用本机时钟，规避两端时钟偏差
        if iid and time.time() - last > STALE and not comfy_busy():
            print(time.strftime("%F %T"), f"心跳已 {time.time() - last:.0f}s 未更新，销毁实例 {iid}", flush=True)
            try:
                destroy(iid)
            except Exception as e:
                print("destroy failed:", e, flush=True)


if __name__ == "__main__":
    main()
