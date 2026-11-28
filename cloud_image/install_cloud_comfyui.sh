#!/usr/bin/env bash
# =============================================================================
#  CloudComfy · 仙宫云 GPU 实例一键部署脚本
# -----------------------------------------------------------------------------
#  用途：把一台刚开出来的仙宫云 GPU 实例，变成"本地 ComfyUI 点一下就能跑"的
#        云端算力节点。装完即用，且**开机自启**。
#
#  部署内容（针对 MiniMax H3 文生视频工作流实测得出）：
#    1. ComfyUI 核心 0.46.x（含 comfy_api_nodes，H3 节点本体）
#    2. PyTorch **CUDA 版**（云端是 GPU 模式，绝不带 --cpu）
#    3. ffmpeg / PyAV（SaveVideo 编码视频用）
#    4. comfy.org API Key 注入扩展（★最关键，见下方说明）
#    5. systemd 开机自启 + 崩溃自动拉起
#    6. 可选：云端"死人开关" watchdog（本地断线自动销毁实例，防空转计费）
#
#  ★ 为什么需要第 4 项：
#    MiniMax H3 是**合作方 API 节点**，视频由 MiniMax 云端生成，实例上**不需要
#    任何模型权重**。但节点调 API 时要带 comfy.org 凭证，ComfyUI 只从
#    POST /prompt 请求体的 extra_data.api_key_comfy_org 里取
#    （见 comfy_api_nodes/util/_helpers.py: get_auth_header → X-API-KEY 头），
#    **服务端没有任何环境变量兜底**。而 CloudComfy 调度器提交任务时只发
#    {prompt, client_id}，不带 extra_data —— 所以必须由云端自己补上。
#    本扩展用官方 on_prompt 钩子（PromptServer.add_on_prompt_handler）注入。
#
#  用法：
#    # 把本文件和 watchdog.py 一起传到实例
#    chmod +x install_cloud_comfyui.sh
#    COMFY_API_KEY=<你的comfy.org API Key> ./install_cloud_comfyui.sh
#    # 或者不传 Key，脚本会提示输入（不回显）
#    ./install_cloud_comfyui.sh
#
#  可用环境变量（都有合理默认值）：
#    COMFY_DIR            ComfyUI 目录            默认 /root/ComfyUI
#    COMFY_PORT           监听端口                默认 8188
#    COMFY_REF            ComfyUI 版本            默认 da8bd08e（与本地一致）
#    COMFY_API_KEY        comfy.org API Key       默认读 /root/.comfy_api_key
#    COMFY_API_KEY_FILE   Key 文件位置            默认 /root/.comfy_api_key
#    TORCH_INDEX          torch 源                默认按驱动自动选 cu128/cu126/cu124
#    TORCH_VERSION        指定 torch 版本         默认空=装最新
#    XGY_TOKEN            仙宫云令牌(给 watchdog)  默认空=不启用 watchdog
#    ENABLE_WATCHDOG      1=装死人开关            默认 1
#    ENABLE_SYSTEMD       1=用 systemd 自启       默认 1（非 systemd 自动降级）
#    SKIP_TORCH           1=跳过 torch 安装       默认 0
# =============================================================================
set -Eeuo pipefail

# ----------------------------------------------------------------- 配置区
COMFY_DIR="${COMFY_DIR:-/root/ComfyUI}"
VENV_DIR="${VENV_DIR:-$COMFY_DIR/venv}"
COMFY_PORT="${COMFY_PORT:-8188}"
COMFY_REF="${COMFY_REF:-da8bd08e}"
COMFY_REPO="${COMFY_REPO:-https://github.com/comfyanonymous/ComfyUI.git}"
COMFY_API_KEY_FILE="${COMFY_API_KEY_FILE:-/root/.comfy_api_key}"
XGY_TOKEN_FILE="${XGY_TOKEN_FILE:-/root/.xgy_token}"
ENABLE_WATCHDOG="${ENABLE_WATCHDOG:-1}"
ENABLE_SYSTEMD="${ENABLE_SYSTEMD:-1}"
SKIP_TORCH="${SKIP_TORCH:-0}"
TORCH_VERSION="${TORCH_VERSION:-}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# ----------------------------------------------------------------- 输出
if [ -t 1 ] && command -v tput >/dev/null 2>&1; then
  C_B="\033[1m"; C_G="\033[32m"; C_Y="\033[33m"; C_R="\033[31m"; C_C="\033[36m"; C_0="\033[0m"
else
  C_B=""; C_G=""; C_Y=""; C_R=""; C_C=""; C_0=""
fi
log()  { printf '%s[ %s ]%s %s\n' "$C_C" "$(date '+%H:%M:%S')" "$C_0" "$*"; }
ok()   { printf '%s  ✅ %s%s\n' "$C_G" "$*" "$C_0"; }
warn() { printf '%s  ⚠️  %s%s\n' "$C_Y" "$*" "$C_0"; }
err()  { printf '%s  ❌ %s%s\n' "$C_R" "$*" "$C_0"; }
step() { printf '\n%s━━ %s %s%s\n' "$C_B" "$*" "$C_0"; }
die()  { err "$*"; exit 1; }

SUDO=""
if [ "$(id -u)" != "0" ]; then
  if command -v sudo >/dev/null 2>&1; then SUDO="sudo"; else die "需要 root 权限（请用 root 或加 sudo）"; fi
fi

# =============================================================================
step "0/9  环境体检"
# =============================================================================
if [ -r /etc/os-release ]; then
  # shellcheck disable=SC1091
  . /etc/os-release
  log "系统: ${PRETTY_NAME:-unknown}"
else
  log "系统: $(uname -a)"
fi
log "内核: $(uname -r)   架构: $(uname -m)"

if command -v nvidia-smi >/dev/null 2>&1; then
  GPU_INFO="$(nvidia-smi --query-gpu=name,driver_version,memory.total --format=csv,noheader 2>/dev/null | head -1 || true)"
  ok "检测到 NVIDIA GPU: ${GPU_INFO:-（信息读取失败）}"
else
  warn "未检测到 nvidia-smi —— 这台机器没有可用 GPU！"
  warn "本脚本装的是 CUDA 版 PyTorch，没有显卡时 ComfyUI 会回落到 CPU（会很慢）。"
fi

# 驱动版本 -> 可用 CUDA 轮子
TORCH_INDEX="${TORCH_INDEX:-}"
if [ -z "$TORCH_INDEX" ]; then
  DRV="$(nvidia-smi --query-gpu=driver_version --format=csv,noheader 2>/dev/null | head -1 | tr -d ' ' || true)"
  DRV_MAJOR="${DRV%%.*}"
  if [ -n "$DRV_MAJOR" ] && [ "$DRV_MAJOR" -ge 570 ] 2>/dev/null; then
    TORCH_INDEX="https://download.pytorch.org/whl/cu128"
  elif [ -n "$DRV_MAJOR" ] && [ "$DRV_MAJOR" -ge 560 ] 2>/dev/null; then
    TORCH_INDEX="https://download.pytorch.org/whl/cu126"
  elif [ -n "$DRV_MAJOR" ] && [ "$DRV_MAJOR" -ge 525 ] 2>/dev/null; then
    TORCH_INDEX="https://download.pytorch.org/whl/cu124"
  else
    TORCH_INDEX="https://download.pytorch.org/whl/cu121"
    warn "驱动版本 ${DRV:-未知} 偏旧，torch 轮子降级到 cu121"
  fi
  log "驱动 ${DRV:-未知} -> torch 源 ${TORCH_INDEX}"
else
  log "torch 源（指定）: ${TORCH_INDEX}"
fi

PKG=""
if command -v apt-get >/dev/null 2>&1; then PKG="apt"
elif command -v dnf >/dev/null 2>&1; then PKG="dnf"
elif command -v yum >/dev/null 2>&1; then PKG="yum"
elif command -v apk >/dev/null 2>&1; then PKG="apk"
else die "没找到可用的包管理器（apt/dnf/yum/apk）"; fi
log "包管理器: ${PKG}"

PY=""
find_python() {
  for cand in python3.12 python3.11 python3.10 python3; do
    if command -v "$cand" >/dev/null 2>&1; then
      v="$("$cand" -c 'import sys;print(sys.version_info[0]*100+sys.version_info[1])' 2>/dev/null || echo 0)"
      if [ "$v" -ge 309 ]; then PY="$cand"; return 0; fi
    fi
  done
  return 1
}
find_python || true
if [ -z "$PY" ]; then
  if [ "$PKG" = "apt" ]; then
    log "系统 python3 版本过低，尝试安装 python3.10"
    $SUDO apt-get update -qq || true
    $SUDO apt-get install -y --no-install-recommends python3 python3-venv python3-pip >/dev/null 2>&1 || true
  fi
  find_python || true
fi
[ -n "$PY" ] || die "没有找到 Python >= 3.9"
ok "Python: $PY ($($PY -V 2>&1))"

# =============================================================================
step "1/9  系统依赖"
# =============================================================================
if [ "$PKG" = "apt" ]; then
  export DEBIAN_FRONTEND=noninteractive
  $SUDO apt-get update -qq
  $SUDO apt-get install -y --no-install-recommends \
    git curl ca-certificates ffmpeg build-essential \
    "${PY}-venv" "${PY}-pip" >/dev/null 2>&1 || \
  $SUDO apt-get install -y --no-install-recommends \
    git curl ca-certificates ffmpeg build-essential python3-venv python3-pip
elif [ "$PKG" = "dnf" ]; then
  $SUDO dnf install -y git curl ca-certificates ffmpeg gcc gcc-c++ python3-devel || true
elif [ "$PKG" = "yum" ]; then
  $SUDO yum install -y git curl ca-certificates ffmpeg gcc gcc-c++ python3-devel || true
elif [ "$PKG" = "apk" ]; then
  $SUDO apk add --no-cache git curl ca-certificates ffmpeg build-base python3 py3-pip || true
fi
if command -v ffmpeg >/dev/null 2>&1; then
  ok "ffmpeg: $(ffmpeg -version 2>/dev/null | head -1)"
else
  warn "ffmpeg 未装上（SaveVideo 编码视频会失败）"
fi

# =============================================================================
step "2/9  Python 虚拟环境"
# =============================================================================
mkdir -p "$COMFY_DIR"
if [ ! -x "$VENV_DIR/bin/python" ]; then
  log "创建 venv: $VENV_DIR"
  "$PY" -m venv "$VENV_DIR"
else
  log "复用已有 venv: $VENV_DIR"
fi
PIP="$VENV_DIR/bin/pip"
PYBIN="$VENV_DIR/bin/python"
"$PIP" install --quiet --upgrade pip setuptools wheel
ok "venv 就绪: $($PYBIN -V 2>&1)"

# =============================================================================
step "3/9  ComfyUI 源码"
# =============================================================================
if [ ! -d "$COMFY_DIR/ComfyUI/.git" ]; then
  log "克隆 ComfyUI ...（$COMFY_REPO）"
  $SUDO git clone --depth 1 "$COMFY_REPO" "$COMFY_DIR/ComfyUI"
else
  log "已存在 ComfyUI 仓库，尝试切到 $COMFY_REF"
fi
cd "$COMFY_DIR/ComfyUI"
if [ "$COMFY_REF" != "master" ] && [ -n "$COMFY_REF" ]; then
  if git fetch --depth 1 origin "$COMFY_REF" 2>/dev/null; then
    git checkout -q FETCH_HEAD
    ok "已切到 $COMFY_REF（与本地一致）"
  else
    warn "拉取 $COMFY_REF 失败，保持当前分支 $(git rev-parse --short HEAD)"
  fi
else
  git pull -q --ff-only 2>/dev/null || true
fi
COMFY_VER="$(grep -oE '__version__[[:space:]]*=[[:space:]]*"[^"]+"' comfyui_version.py 2>/dev/null | head -1 | sed 's/.*"\(.*\)"/\1/' || true)"
ok "ComfyUI 版本: ${COMFY_VER:-未知}  (commit $(git rev-parse --short HEAD))"

# =============================================================================
step "4/9  PyTorch（CUDA 版 · 云端 GPU 模式）"
# =============================================================================
if [ "$SKIP_TORCH" = "1" ]; then
  warn "SKIP_TORCH=1，跳过 torch 安装"
else
  TORCH_SPEC="torch torchvision torchaudio"
  [ -n "$TORCH_VERSION" ] && TORCH_SPEC="torch==$TORCH_VERSION torchvision torchaudio"
  log "安装: $TORCH_SPEC  (源 $TORCH_INDEX)"
  "$PIP" install --index-url "$TORCH_INDEX" --extra-index-url https://pypi.org/simple \
    $TORCH_SPEC || "$PIP" install $TORCH_SPEC
  ok "torch: $("$PYBIN" -c 'import torch;print(torch.__version__, "| cuda =", torch.cuda.is_available(), "|", torch.cuda.get_device_name(0) if torch.cuda.is_available() else "")' 2>&1)"
fi

# =============================================================================
step "5/9  ComfyUI Python 依赖"
# =============================================================================
"$PIP" install --quiet -r requirements.txt
ok "依赖安装完成"

# =============================================================================
step "6/9  comfy.org API Key 注入扩展"
# =============================================================================
EXT_DIR="$COMFY_DIR/ComfyUI/custom_nodes/comfy_cloudrun_key"
mkdir -p "$EXT_DIR"
cat > "$EXT_DIR/__init__.py" <<'PYEOF'
"""CloudRun Key Injector —— 让远端提交的提示图也能带上 comfy.org 凭证。

背景：MiniMax H3 等合作方节点在执行时通过
    comfy_api_nodes/util/_helpers.py: get_auth_header()
读取 hidden.api_key_comfy_org / hidden.auth_token_comfy_org，
最终变成 HTTP 头 X-API-KEY 或 Authorization: Bearer。
这两个值只来自 POST /prompt 请求体的 extra_data
（ComfyUI execution.py: extra_data.get("api_key_comfy_org")），
**服务端没有任何环境变量/配置文件兜底**。

CloudComfy 调度器提交任务时只发 {prompt, client_id}，不带 extra_data，
所以云端实例自己在这里把 Key 补上，用的是 ComfyUI 官方的
PromptServer.add_on_prompt_handler 钩子。

Key 来源优先级：
    1. 环境变量 COMFY_API_KEY
    2. 文件 COMFY_API_KEY_FILE（默认 /root/.comfy_api_key）
请求里已经带了凭证时不做任何修改。
"""

import logging
import os

from server import PromptServer

log = logging.getLogger("cloudrun_key")

KEY_FILE = os.environ.get("COMFY_API_KEY_FILE", "/root/.comfy_api_key")
_warned = False


def _read_key() -> str:
    env_key = (os.environ.get("COMFY_API_KEY") or "").strip()
    if env_key:
        return env_key
    try:
        with open(KEY_FILE, "r", encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError:
        return ""


def _inject(json_data):
    """on_prompt 钩子：把 comfy.org 凭证补进 extra_data。"""
    global _warned
    if not isinstance(json_data, dict):
        return json_data
    extra = json_data.get("extra_data")
    if not isinstance(extra, dict):
        extra = {}
        json_data["extra_data"] = extra
    # 客户端自己带了凭证就别覆盖
    if extra.get("api_key_comfy_org") or extra.get("auth_token_comfy_org"):
        return json_data
    key = _read_key()
    if key:
        extra["api_key_comfy_org"] = key
    elif not _warned:
        _warned = True
        log.warning(
            "未找到 comfy.org API Key（环境变量 COMFY_API_KEY 或文件 %s），"
            "合作方节点（MiniMax H3 等）会因缺少凭证而失败。", KEY_FILE
        )
    return json_data


_server = getattr(PromptServer, "instance", None)
if _server is not None:
    _server.add_on_prompt_handler(_inject)
    log.info("CloudRun Key Injector 已加载，Key 文件: %s", KEY_FILE)
else:
    log.warning("PromptServer 尚未初始化，CloudRun Key Injector 未注册钩子。")
PYEOF
ok "扩展已安装: $EXT_DIR"

# =============================================================================
step "7/9  写入 comfy.org API Key"
# =============================================================================
KEY_SRC="${COMFY_API_KEY:-}"
if [ -z "$KEY_SRC" ] && [ -s "$COMFY_API_KEY_FILE" ]; then
  KEY_SRC="$(cat "$COMFY_API_KEY_FILE")"
  log "复用已有 Key 文件"
fi
if [ -z "$KEY_SRC" ] && [ -t 0 ]; then
  printf '  请输入 comfy.org API Key（输入不回显，存到 %s）：' "$COMFY_API_KEY_FILE"
  read -r -s KEY_SRC
  printf '\n'
fi
if [ -n "$KEY_SRC" ]; then
  printf '%s' "$KEY_SRC" > "$COMFY_API_KEY_FILE"
  chmod 600 "$COMFY_API_KEY_FILE"
  ok "API Key 已写入 $COMFY_API_KEY_FILE（权限 600）"
else
  warn "未提供 API Key —— H3 等合作方节点将无法调用。"
  warn "  之后可执行：  export COMFY_API_KEY=xxx  或把 Key 写进 $COMFY_API_KEY_FILE"
  warn "  再执行 systemctl restart comfyui"
fi

# =============================================================================
step "8/9  启动方式 + 开机自启"
# =============================================================================
mkdir -p "$COMFY_DIR/logs"
cat > "$COMFY_DIR/start_comfyui.sh" <<EOF
#!/usr/bin/env bash
# CloudComfy 云端 ComfyUI 启动脚本（GPU 模式）
# 注意：这里**没有** --cpu —— 云端必须用 GPU。
cd "$COMFY_DIR/ComfyUI" || exit 1
export PYTHONUNBUFFERED=1
export COMFY_API_KEY_FILE="$COMFY_API_KEY_FILE"
exec "$VENV_DIR/bin/python" main.py \\
  --listen 0.0.0.0 \\
  --port $COMFY_PORT \\
  --disable-auto-launch
EOF
chmod +x "$COMFY_DIR/start_comfyui.sh"

USE_SYSTEMD=0
if [ "$ENABLE_SYSTEMD" = "1" ] && command -v systemctl >/dev/null 2>&1 && [ -d /run/systemd/system ]; then
  USE_SYSTEMD=1
fi

if [ "$USE_SYSTEMD" = "1" ]; then
  cat > /etc/systemd/system/comfyui.service <<EOF
[Unit]
Description=ComfyUI (CloudComfy, GPU)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=root
WorkingDirectory=$COMFY_DIR/ComfyUI
Environment=PYTHONUNBUFFERED=1
Environment=COMFY_API_KEY_FILE=$COMFY_API_KEY_FILE
ExecStart=$COMFY_DIR/start_comfyui.sh
Restart=always
RestartSec=10
TimeoutStopSec=30
KillSignal=SIGINT
StandardOutput=append:$COMFY_DIR/logs/comfyui.log
StandardError=append:$COMFY_DIR/logs/comfyui.log

[Install]
WantedBy=multi-user.target
EOF
  $SUDO systemctl daemon-reload
  $SUDO systemctl enable comfyui >/dev/null 2>&1 || true
  $SUDO systemctl restart comfyui
  ok "systemd 服务已启用（开机自启 + 崩溃自动拉起）"
else
  warn "本机没有 systemd，降级为 cron @reboot + nohup 自启"
  if [ "$PKG" = "apt" ]; then
    $SUDO apt-get install -y --no-install-recommends cron >/dev/null 2>&1 || true
  elif [ "$PKG" = "dnf" ]; then
    $SUDO dnf install -y cronie >/dev/null 2>&1 || true
  elif [ "$PKG" = "yum" ]; then
    $SUDO yum install -y cronie >/dev/null 2>&1 || true
  elif [ "$PKG" = "apk" ]; then
    $SUDO apk add --no-cache busybox crond >/dev/null 2>&1 || true
  fi
  {
    echo "@reboot root $COMFY_DIR/start_comfyui.sh >> $COMFY_DIR/logs/comfyui.log 2>&1"
    if [ "$ENABLE_WATCHDOG" = "1" ] && [ -f "$SCRIPT_DIR/watchdog.py" ]; then
      echo "@reboot root /usr/bin/env python3 /root/watchdog.py >> $COMFY_DIR/logs/watchdog.log 2>&1"
    fi
  } > /etc/cron.d/comfyui
  chmod 644 /etc/cron.d/comfyui
  # 立刻先跑起来
  nohup "$COMFY_DIR/start_comfyui.sh" >> "$COMFY_DIR/logs/comfyui.log" 2>&1 &
  ok "已写入 /etc/cron.d/comfyui（开机自启）并启动一次"
fi

# =============================================================================
step "9/9  可选：云端死人开关 watchdog"
# =============================================================================
if [ "$ENABLE_WATCHDOG" = "1" ]; then
  WD_SRC="$SCRIPT_DIR/watchdog.py"
  if [ -f "$WD_SRC" ]; then
    cp "$WD_SRC" /root/watchdog.py
    chmod +x /root/watchdog.py
    if [ -n "${XGY_TOKEN:-}" ]; then
      printf '%s' "$XGY_TOKEN" > "$XGY_TOKEN_FILE"; chmod 600 "$XGY_TOKEN_FILE"
      ok "watchdog 已安装，仙宫云令牌写入 $XGY_TOKEN_FILE"
    else
      warn "watchdog 已安装但缺少 XGY_TOKEN —— 它将无法销毁实例"
      warn "  设置方式：写文件 $XGY_TOKEN_FILE 或 export XGY_TOKEN=xxx 后重启服务"
    fi
    if [ "$USE_SYSTEMD" = "1" ]; then
      cat > /etc/systemd/system/comfyui-watchdog.service <<EOF
[Unit]
Description=CloudComfy watchdog (destroy instance when heartbeat stops)
After=network-online.target comfyui.service

[Service]
Type=simple
User=root
Environment=COMFY_INPUT_DIR=$COMFY_DIR/ComfyUI/input
Environment=HEARTBEAT_STALE_SEC=300
ExecStart=/usr/bin/env python3 /root/watchdog.py
Restart=always
RestartSec=30
StandardOutput=append:$COMFY_DIR/logs/watchdog.log
StandardError=append:$COMFY_DIR/logs/watchdog.log

[Install]
WantedBy=multi-user.target
EOF
      $SUDO systemctl daemon-reload
      $SUDO systemctl enable comfyui-watchdog >/dev/null 2>&1 || true
      $SUDO systemctl restart comfyui-watchdog || true
      ok "watchdog 服务已启用"
    else
      nohup /usr/bin/env python3 /root/watchdog.py >> "$COMFY_DIR/logs/watchdog.log" 2>&1 &
      ok "watchdog 已加入开机自启"
    fi
  else
    warn "没找到 watchdog.py（应在脚本同目录），跳过死人开关"
    warn "  可从 C:\\code\\cloud\\remote\\watchdog.py 复制过来再执行本脚本"
  fi
else
  log "ENABLE_WATCHDOG=0，跳过"
fi

# =============================================================================
step "健康检查"
# =============================================================================
log "等待 ComfyUI 就绪（最多 180 秒）..."
READY=0
for _ in $(seq 1 60); do
  if curl -fsS "http://127.0.0.1:${COMFY_PORT}/system_stats" >/dev/null 2>&1; then READY=1; break; fi
  sleep 3
done
if [ "$READY" = "1" ]; then
  ok "ComfyUI 已就绪"
  curl -fsS "http://127.0.0.1:${COMFY_PORT}/system_stats" 2>/dev/null \
    | "$PYBIN" -c "import json,sys; d=json.load(sys.stdin); s=d.get('system',{}); print('  ComfyUI 版本:', s.get('comfyui_version')); print('  PyTorch    :', s.get('pytorch_version')); print('  设备       :', s.get('device'))" 2>/dev/null || true
else
  err "ComfyUI 没能在 180 秒内就绪，请看日志：$COMFY_DIR/logs/comfyui.log"
  tail -40 "$COMFY_DIR/logs/comfyui.log" 2>/dev/null || true
  exit 1
fi

echo
ok "=========================================================="
ok " 部署完成"
ok "=========================================================="
if [ "$USE_SYSTEMD" = "1" ]; then
  BOOT_NOTE="systemd（systemctl status comfyui）"
else
  BOOT_NOTE="cron @reboot（/etc/cron.d/comfyui）"
fi
cat <<EOF

  ComfyUI 目录 : $COMFY_DIR/ComfyUI
  虚拟环境     : $VENV_DIR
  监听地址     : 0.0.0.0:${COMFY_PORT}
  API Key 文件 : $COMFY_API_KEY_FILE
  日志         : $COMFY_DIR/logs/comfyui.log
  开机自启     : $BOOT_NOTE

  常用命令：
    systemctl status comfyui        # 看状态
    systemctl restart comfyui       # 重启
    journalctl -u comfyui -f         # 看实时日志
    tail -f $COMFY_DIR/logs/comfyui.log

  接下来回到本地，把 config.yaml 的 xgy.deploy.image 填成"基于本实例快照创建的
  私有镜像 ID"，然后在本地 ComfyUI 点「☁️ 云端生成」即可。

EOF
