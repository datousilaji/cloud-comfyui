#!/usr/bin/env bash
# =============================================================================
#  MiniMax H3 V3 双采参考生视频 —— 仙宫云 GPU 实例一键安装
# -----------------------------------------------------------------------------
#  对应工作流：《极速高清新版-文武双修均衡版》MiniMax+H3双采参考生视频V3
#             63 节点 / 85 连线 / 2 遍采样 + 3D 潜空间放大 + 音画同源
#
#  装两样东西：
#    A. 5 个自定义节点包（工作流缺的就是它们）
#    B. 11 个模型文件（约 45.3 GB，其中 hybrid DiT 19.5G + 文本编码器 14.6G）
#
#  ★ 这条工作流**必须跑在 GPU 上**：
#     hybrid int8 DiT 19.5GB + Qwen3VL-32B 文本编码器 14.6GB ≈ 34GB 显存，
#     加上双遍采样 + 3D 放大同时驻留，24G 卡要大量 offload（慢 2~4 倍），
#     48G 卡（4090 D）才舒服。本机是纯 CPU + 16GB 内存，**跑不动**。
#
#  用法：
#    chmod +x install_h3_v3.sh
#    ./install_h3_v3.sh                 # 全装（节点 + 模型）
#    SKIP_MODELS=1 ./install_h3_v3.sh   # 只装节点
#    HF_ENDPOINT=https://huggingface.co ./install_h3_v3.sh   # 不走国内镜像
#
#  环境变量：
#    COMFY_DIR       ComfyUI 目录          默认 /root/ComfyUI
#    HF_ENDPOINT     HuggingFace 端点      默认 https://hf-mirror.com（国内加速）
#    HF_TOKEN        模型令牌              默认空（这些模型公开可下，不需要）
#    SKIP_MODELS     1=跳过模型下载        默认 0
#    WITH_CIVITAI    1=同时下电影质感LoRA  默认 0（需代理，见下）
#    CIVITAI_URL     电影质感 LoRA 直链
# =============================================================================
set -Eeuo pipefail

COMFY_DIR="${COMFY_DIR:-/root/ComfyUI}"
COMFY_ROOT="$COMFY_DIR/ComfyUI"
MODELS="$COMFY_ROOT/models"
CUSTOM_NODES="$COMFY_ROOT/custom_nodes"
HF_ENDPOINT="${HF_ENDPOINT:-https://hf-mirror.com}"
SKIP_MODELS="${SKIP_MODELS:-0}"
WITH_CIVITAI="${WITH_CIVITAI:-0}"
CIVITAI_URL="${CIVITAI_URL:-https://civitai.com/api/download/models/3267949?fileId=3151712}"
CIVITAI_TARGET="Minimax H3真实电影质感V0.1_ComfyUI通用版.safetensors"
STAGE="/root/.h3v3_dl"

if [ -t 1 ] && command -v tput >/dev/null 2>&1; then
  C_B="\033[1m"; C_G="\033[32m"; C_Y="\033[33m"; C_R="\033[31m"; C_C="\033[36m"; C_0="\033[0m"
else C_B=""; C_G=""; C_Y=""; C_R=""; C_C=""; C_0=""; fi
log()  { printf '%s[ %s ]%s %s\n' "$C_C" "$(date '+%H:%M:%S')" "$C_0" "$*"; }
ok()   { printf '%s  ✅ %s%s\n' "$C_G" "$*" "$C_0"; }
warn() { printf '%s  ⚠️  %s%s\n' "$C_Y" "$*" "$C_0"; }
err()  { printf '%s  ❌ %s%s\n' "$C_R" "$*" "$C_0"; }
step() { printf '\n%s━━ %s %s%s\n' "$C_B" "$*" "$C_0"; }
die()  { err "$*"; exit 1; }

SUDO=""
[ "$(id -u)" != "0" ] && { command -v sudo >/dev/null 2>&1 && SUDO="sudo" || die "需要 root"; }

# =============================================================================
step "0/6  基础检查"
# =============================================================================
[ -d "$COMFY_ROOT" ] || die "找不到 $COMFY_ROOT，请先跑 install_cloud_comfyui.sh"
PYBIN="$COMFY_DIR/venv/bin/python"
[ -x "$PYBIN" ] || die "找不到 venv: $PYBIN"
export HF_ENDPOINT
[ -n "${HF_TOKEN:-}" ] && export HF_TOKEN
log "HF_ENDPOINT = $HF_ENDPOINT"

if command -v nvidia-smi >/dev/null 2>&1; then
  ok "GPU: $(nvidia-smi --query-gpu=name,memory.total --format=csv,noheader | head -1)"
else
  warn "没有检测到 GPU —— 这条工作流需要 GPU 才跑得动"
fi

"$PYBIN" -c "import torch;print('  torch', torch.__version__, '| cuda', torch.cuda.is_available())" || true

# =============================================================================
step "1/6  安装自定义节点包"
# =============================================================================
mkdir -p "$CUSTOM_NODES"
# 格式： 目录名|仓库地址|是否安装其 requirements
NODE_PACKS=(
  "comfyui-minimax-h3-audio-T8|https://github.com/T8mars/comfyui-minimax-h3-audio-T8.git|1"
  "ComfyUI-Easy-Use|https://github.com/yolain/ComfyUI-Easy-Use.git|1"
  "ComfyUI_Comfyroll_CustomNodes|https://github.com/Suzie1/ComfyUI_Comfyroll_CustomNodes.git|1"
  "ComfyUI-utils-nodes|https://github.com/zhangp365/ComfyUI-utils-nodes.git|1"
  "ComfyLiterals|https://github.com/M1kep/ComfyLiterals.git|1"
  "BSAI-Qwen-Prompt-Enhancer|https://github.com/xm6018924/BSAI-Qwen-Prompt-Enhancer.git|1"
)
for entry in "${NODE_PACKS[@]}"; do
  IFS='|' read -r name url with_req <<< "$entry"
  dir="$CUSTOM_NODES/$name"
  if [ -d "$dir/.git" ]; then
    log "更新 $name"
    git -C "$dir" pull -q --ff-only 2>/dev/null || warn "  $name 更新失败，沿用旧版"
  else
    log "克隆 $name"
    git clone --depth 1 "$url" "$dir" || { warn "  $name 克隆失败（网络？），继续"; continue; }
  fi
  if [ "$with_req" = "1" ] && [ -f "$dir/requirements.txt" ]; then
    log "  装依赖"
    "$COMFY_DIR/venv/bin/pip" install --quiet -r "$dir/requirements.txt" || warn "  $name 依赖安装有报错，继续"
  fi
  ok "$name"
done
ok "节点包安装完毕"

# =============================================================================
step "2/6  模型下载"
# =============================================================================
# 格式： 仓库|仓库内路径|放到 ComfyUI 的子目录|落地文件名
# 落地文件名与工作流里 LoraLoader/UNETLoader 写的名字**完全一致**，
# 否则节点会报"文件不存在"。
MODELS_SPEC=(
  "Comfy-Org/MiniMax-H3|text_encoders/qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors|text_encoders|qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors"
  "Comfy-Org/MiniMax-H3|vae/minimax_h3_video_vae_fp16.safetensors|vae|minimax_h3_video_vae_fp16.safetensors"
  "Comfy-Org/MiniMax-H3|vae/minimax_h3_audio_vae_fp32.safetensors|vae|minimax_h3_audio_vae_fp32.safetensors"
  "RunningHubAI/rh-minimax-h3-hybrid-fl2va-ref2va-b25-49-int8-r-unet|minimax_h3_hybrid_fl2va_ref2va_b25-49-int8_r.safetensors|diffusion_models|minimax_h3_hybrid_fl2va_ref2va_b25-49-int8_r.safetensors"
  "KENIC-1/minimax_h3_latent_upscaler_3d_fp16_V2|minimax_h3_latent_upscaler_3d_fp16_V2.safetensors|diffusion_models|minimax_h3_latent_upscaler_3d_fp16.safetensors"
  "RunningHubAI/rh-minimax-h3-fl2v-turbo-4step-v1.2-768p-comfyui-bf16.safetensors-lora|minimax_h3_fl2v_turbo_4step_v1.2_768p_comfyui_bf16.safetensors|loras|minimax_h3_fl2v_turbo_4step_v1.2_768p_comfyui_bf16.safetensors"
  "RunningHubAI/rh-minimax-h3-lms-v1.0-r64-lora|minimax_h3_lms_v1.0_r64_r.safetensors|loras|minimax_h3_lms_v1.0_r64.safetensors"
  "t8star/minimax_h3_turbo_v4_step600_ema_DasiwaREF2VAHybridV1_0_curveproj1025_compat_v001|minimax_h3_turbo_v4_step600_ema_DasiwaREF2VAHybridV1_0_curveproj1025_compat_v001.safetensors|loras|minimax_h3_turbo_v4_step600_ema_DasiwaREF2VAHybridV1_0_curveproj1025_compat_v001.safetensors"
  "t8star/minimax_h3_turbo_4step_10ErosMax_test4_pruned_curveproj1025_T8|minimax_h3_turbo_4step_10ErosMax_test4_pruned_curveproj1025_exp_v001-T8.safetensors|loras|minimax_h3_turbo_4step_10ErosMax_test4_pruned_curveproj1025_exp_v001-T8.safetensors"
  "JOKER141/MiniMax-H3-Combat-Base-V2|H3_Combat_V2.safetensors|loras|H3_Combat_V2.safetensors"
  "JOKER141/MiniMax-H3-General-Motion-Continuity-Repair|Motion_Repair.safetensors|loras|Motion_Repair.safetensors"
)

if [ "$SKIP_MODELS" = "1" ]; then
  warn "SKIP_MODELS=1，跳过模型下载"
else
  # 磁盘预检
  AVAIL_GB=$(df -BG --output=avail "$MODELS" 2>/dev/null | tail -1 | tr -dc '0-9' || echo 0)
  log "模型目录所在分区可用空间: ${AVAIL_GB} GB（需要 ≥ 55 GB）"
  if [ "$AVAIL_GB" -lt 55 ] 2>/dev/null; then
    die "空间不足（只有 ${AVAIL_GB} GB），需要至少 55 GB。先扩容或挂云盘（storage_mount_path）。"
  fi

  "$COMFY_DIR/venv/bin/pip" install --quiet -U "huggingface_hub[cli]" || true
  mkdir -p "$STAGE"
  mkdir -p "$MODELS/diffusion_models" "$MODELS/text_encoders" "$MODELS/vae" "$MODELS/loras"

  hf_dl() {  # repo, include, target_dir
    if command -v hf >/dev/null 2>&1; then
      hf download "$1" --include "$2" --local-dir "$3"
    else
      huggingface-cli download "$1" --include "$2" --local-dir "$3"
    fi
  }

  for entry in "${MODELS_SPEC[@]}"; do
    IFS='|' read -r repo inc dest target <<< "$entry"
    final="$MODELS/$dest/$target"
    if [ -s "$final" ]; then
      ok "已存在，跳过: $dest/$target ($(du -h "$final" | cut -f1))"
      continue
    fi
    log "下载 $repo :: $inc"
    tmp="$STAGE/$(echo "$repo" | tr '/' '_')"
    rm -rf "$tmp"; mkdir -p "$tmp"
    if hf_dl "$repo" "$inc" "$tmp"; then
      found="$(find "$tmp" -type f -name "$(basename "$inc")" | head -1)"
      if [ -n "$found" ]; then
        mv -f "$found" "$final"
        ok "$(du -h "$final" | cut -f1)  $dest/$target"
      else
        err "下载完成但没找到文件: $inc"
      fi
    else
      err "下载失败: $repo :: $inc"
    fi
    rm -rf "$tmp"
  done

  # Civitai 的电影质感 LoRA（国内需代理）
  if [ "$WITH_CIVITAI" = "1" ]; then
    cin="$MODELS/loras/$CIVITAI_TARGET"
    if [ -s "$cin" ]; then
      ok "电影质感 LoRA 已存在"
    elif command -v curl >/dev/null 2>&1; then
      log "下载电影质感 LoRA（Civitai，可能需要代理）"
      if curl -fL --retry 3 -o "$cin" "$CIVITAI_URL"; then
        ok "$(du -h "$cin" | cut -f1)  loras/$CIVITAI_TARGET"
      else
        rm -f "$cin"; err "电影质感 LoRA 下载失败（civitai.com 国内被墙，需要代理）"
      fi
    fi
  else
    warn "跳过电影质感 LoRA（WITH_CIVITAI=1 可下载；civitai.com 国内需要代理）"
    warn "  没有它，节点 48/49 会报找不到文件 —— 要么下，要么把这两个节点删掉"
  fi
  rm -rf "$STAGE"
fi

# =============================================================================
step "3/6  模型清单校验"
# =============================================================================
MISS=0
for entry in "${MODELS_SPEC[@]}"; do
  IFS='|' read -r repo inc dest target <<< "$entry"
  f="$MODELS/$dest/$target"
  if [ -s "$f" ]; then
    printf '  %s  %-88s %s\n' "✅" "$dest/$target" "$(du -h "$f" | cut -f1)"
  else
    printf '  %s  %-88s %s\n' "❌" "$dest/$target" "缺失"
    MISS=$((MISS+1))
  fi
done
echo ""
log "模型目录合计: $(du -sh "$MODELS" | cut -f1)"

# =============================================================================
step "4/6  重启 ComfyUI 并核对节点"
# =============================================================================
if command -v systemctl >/dev/null 2>&1 && [ -d /run/systemd/system ]; then
  systemctl restart comfyui
  log "已重启 comfyui 服务，等待就绪..."
  for _ in $(seq 1 40); do
    curl -fsS "http://127.0.0.1:${COMFY_PORT:-8188}/object_info" >/dev/null 2>&1 && break
    sleep 3
  done
fi

PORT="${COMFY_PORT:-8188}"
cat > /tmp/check_nodes.py <<'PYEOF'
import json, sys, urllib.request

WANT = [
    # 核心
    "BasicGuider", "CLIPLoader", "ComfyMathExpression", "Float", "LoadImage",
    "LoraLoaderBypassModelOnly", "LoraLoaderModelOnly", "ModelAttentionBackend",
    "Note", "MarkdownNote", "PrimitiveFloat", "RandomNoise", "ResolutionSelector",
    "SamplerCustomAdvanced", "UNETLoader", "VAELoader",
    # 缺失包提供
    "ConcatTextOfUtils", "CR Prompt Text", "easy anythingIndexSwitch",
    "MiniMaxH3AudioConditioningT8", "MiniMaxH3AVDecodeT8", "MiniMaxH3DualClockSamplerT8",
    "MiniMaxH3LearnedLatentUpscaleT8Advanced", "MiniMaxH3LearnedTwoPassParityPlanT8Advanced",
    "MiniMaxH3TwoPassDetailMixerT8Advanced", "MiniMaxH3TwoPassLatentReconcileT8Advanced",
    "SolAttnMiniMax",
    # 已装包提供
    "MiniMaxH3MemoryEfficientSageAttentionPatch", "VHS_VideoCombine",
]
PORT = sys.argv[1]
try:
    data = json.load(urllib.request.urlopen(f"http://127.0.0.1:{PORT}/object_info", timeout=120))
except Exception as e:
    print("  拿不到 /object_info:", e)
    sys.exit(2)
have = set(data.keys())
miss = [w for w in WANT if w not in have]
for w in WANT:
    print(f"  {'✅' if w in have else '❌'} {w}")
print(f"\n  合计 {len(WANT)} 种，缺失 {len(miss)} 种")
if miss:
    print("  缺失:", ", ".join(miss))
PYEOF
"$PYBIN" /tmp/check_nodes.py "$PORT" || warn "节点检查脚本执行失败（ComfyUI 可能没起来）"

# =============================================================================
step "5/6  完成"
# =============================================================================
if [ "$MISS" -gt 0 ]; then
  warn "有 $MISS 个模型缺失，看上面的 ❌ 列表"
fi
ok "=========================================================="
ok " 安装结束"
ok "=========================================================="
cat <<EOF

  下一步：
   1) 把工作流 JSON 拖进云端页面，或用本地脚本上传：
        powershell -ExecutionPolicy Bypass -File "C:\\code\\cloud\\cloud_image\\上传工作流到云端.ps1" \\
          -Url "https://<实例ID>-8188.container.x-gpu.com"
   2) 节点 6 是首帧图（LoadImage），必须换成实际图片；节点 35-42 是参考图槽，可留空
   3) 节点 64/69 是「文戏/武戏」开关：0=文戏(0.4 高清化权重/0.4MP)，1=武戏(0.8/0.5MP)
   4) 显存不足就把节点 29 的 megapixels 降到 0.3
   5) 建议把本实例做成私有镜像，避免每次重装 45GB 模型

EOF
