# MiniMax H3 V3 双采参考生视频 —— 依赖清单与安装指南

> 工作流：《极速高清新版-文武双修均衡版》MiniMax+H3双采参考生视频V3
> 规模：63 节点 / 85 连线 ｜ 作者：T8star-Aix（B站/YouTube），原始发布于 RunningHub
> 本地已装入：`MiniMax_H3_V3_Ref2VA.json`（ComfyUI 工作流库 + `G:\ComfyUI\ComfyUI\user\default\workflows\`）

---

## 一、结论先说

**这条工作流本地跑不动，必须上仙宫云 GPU 实例。**

- hybrid int8 DiT **19.5 GB** + Qwen3VL-32B 文本编码器 **14.6 GB** ≈ **34 GB 显存**
- 双遍采样 + 3D 潜空间放大同时驻留，实际峰值更高 → **24G 卡要大量 offload（慢 2~4 倍），48G 卡（4090 D）才舒服**
- 本机：纯 CPU + 15.7 GB 内存，**物理上放不下那 19.5 GB 的 DiT**

所以分工是：
- **本地**：只装 5 个自定义节点包（几十 MB），用来搭图、点「☁️ 云端生成」
- **云端**：装节点包 + 下 11 个模型（约 45.3 GB），真正跑推理

---

## 二、工作流用到哪些节点（我拿本地 ComfyUI 的注册表逐个比对过）

工作流共 **29 种节点类型**，本地 ComfyUI（0.46.0）**已有 15 种，缺 14 种**：

### 缺的 14 种 → 由 5 个包提供

| 缺失节点 | 提供仓库 | stars |
|---|---|---|
| `MiniMaxH3AudioConditioningT8`<br>`MiniMaxH3DualClockSamplerT8`<br>`MiniMaxH3AVDecodeT8`<br>`MiniMaxH3LearnedLatentUpscaleT8Advanced`<br>`MiniMaxH3LearnedTwoPassParityPlanT8Advanced`<br>`MiniMaxH3TwoPassLatentReconcileT8Advanced`<br>`MiniMaxH3TwoPassDetailMixerT8Advanced`<br>`SolAttnMiniMax` | **T8mars/comfyui-minimax-h3-audio-T8** | 1296 |
| `easy anythingIndexSwitch` | **yolain/ComfyUI-Easy-Use** | 2837 |
| `CR Prompt Text` | **Suzie1/ComfyUI_Comfyroll_CustomNodes** | 1352 |
| `ConcatTextOfUtils` | **zhangp365/ComfyUI-utils-nodes** | 144 |
| `Float` | **M1kep/ComfyLiterals** | 129 |
| `MarkdownNote` | **xm6018924/BSAI-Qwen-Prompt-Enhancer**（可选） | 15 |

> 节点归属不是我猜的：用 ComfyUI-Manager 官方 `extension-node-map.json`（5749 个节点）反查，
> 再抓仓库源码逐个 grep 确认（如 `Float` 确实定义在 ComfyLiterals 的 `__init__.py` 里）。

### 已经是红框也不影响运行的

`Note` ×4、`MarkdownNote` ×1 —— 纯注释节点，**没有任何连线**，缺了只是画布上显示红框，不影响执行。

### 本来就有的（已装）

`BasicGuider` / `CLIPLoader` / `ComfyMathExpression` / `LoadImage` / `LoraLoaderModelOnly` /
`LoraLoaderBypassModelOnly` / `ModelAttentionBackend` / `PrimitiveFloat` / `RandomNoise` /
`ResolutionSelector` / `SamplerCustomAdvanced` / `UNETLoader` / `VAELoader` —— 全部来自 ComfyUI 核心；
`MiniMaxH3MemoryEfficientSageAttentionPatch` 来自已装的 KJNodes；`VHS_VideoCombine` 来自已装的 VideoHelperSuite。

---

## 三、模型清单（11 个，约 45.3 GB）

> 下面每个文件名都经过 **HuggingFace API 实测核对**（不是抄文档），
> 并且**落地名与工作流节点里写的名字完全一致**，否则节点会报「文件不存在」。

| 放到 | 落地文件名 | 大小 | 来源 |
|---|---|---|---|
| `models/diffusion_models/` | `minimax_h3_hybrid_fl2va_ref2va_b25-49-int8_r.safetensors` | 19.5 GB | `RunningHubAI/rh-minimax-h3-hybrid-fl2va-ref2va-b25-49-int8-r-unet` |
| `models/text_encoders/` | `qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors` | 14.6 GB | `Comfy-Org/MiniMax-H3` |
| `models/vae/` | `minimax_h3_video_vae_fp16.safetensors` | 4.85 GB | `Comfy-Org/MiniMax-H3` |
| `models/vae/` | `minimax_h3_audio_vae_fp32.safetensors` | 0.56 GB | `Comfy-Org/MiniMax-H3` |
| `models/diffusion_models/` | `minimax_h3_latent_upscaler_3d_fp16.safetensors` | 0.64 GB | `KENIC-1/minimax_h3_latent_upscaler_3d_fp16_V2` |
| `models/loras/` | `minimax_h3_fl2v_turbo_4step_v1.2_768p_comfyui_bf16.safetensors` | 1.82 GB | `RunningHubAI/rh-minimax-h3-fl2v-turbo-4step-v1.2-768p-comfyui-bf16.safetensors-lora` |
| `models/loras/` | `minimax_h3_lms_v1.0_r64.safetensors` | 1.15 GB | `RunningHubAI/rh-minimax-h3-lms-v1.0-r64-lora` |
| `models/loras/` | `minimax_h3_turbo_v4_step600_ema_DasiwaREF2VAHybridV1_0_curveproj1025_compat_v001.safetensors` | 0.74 GB | `t8star/minimax_h3_turbo_v4_step600_ema_DasiwaREF2VAHybridV1_0_curveproj1025_compat_v001` |
| `models/loras/` | `minimax_h3_turbo_4step_10ErosMax_test4_pruned_curveproj1025_exp_v001-T8.safetensors` | 0.74 GB | `t8star/minimax_h3_turbo_4step_10ErosMax_test4_pruned_curveproj1025_T8`（需 `--include "*exp_v001-T8.safetensors"`，同仓库还有 v002，别下错） |
| `models/loras/` | `H3_Combat_V2.safetensors` | 0.15 GB | `JOKER141/MiniMax-H3-Combat-Base-V2` |
| `models/loras/` | `Motion_Repair.safetensors` | 0.15 GB | `JOKER141/MiniMax-H3-General-Motion-Continuity-Repair`（同仓库还有 `Motion_Repair_V2`，别下错） |
| `models/loras/` | `Minimax H3真实电影质感V0.1_ComfyUI通用版.safetensors` | 0.30 GB | **Civitai** modelId 2890588 / versionId 3267949<br>`https://civitai.com/api/download/models/3267949?fileId=3151712` |

### ⚠️ 三处「下载名 ≠ 工作流名」（脚本已自动改名）

1. `minimax_h3_latent_upscaler_3d_fp16_V2.safetensors` → **`minimax_h3_latent_upscaler_3d_fp16.safetensors`**
   （仓库文件名带 `_V2` 后缀，工作流里没有 → 不改名就报文件不存在）
2. `minimax_h3_lms_v1.0_r64_r.safetensors` → **`minimax_h3_lms_v1.0_r64.safetensors`**
3. Civitai 的 `Minimax H3真实电影质感.safetensors` → **`Minimax H3真实电影质感V0.1_ComfyUI通用版.safetensors`**

> 第 1、2 条是我实测 HuggingFace 文件列表后发现的，原始文档里没提。
> 另外 `Comfy-Org/MiniMax-H3` 里的 turbo LoRA 只有 **v1.0**，工作流要的是 **v1.2**，
> 所以 v1.2 必须从 `RunningHubAI/...-v1.2-...` 拿，别在 Comfy-Org 里找。

### 体积更小的替代方案（显存/磁盘紧张时）

| 替代 | 文件 | 大小 |
|---|---|---|
| DiT | `minimax_h3_ref2va_pruned_int8_convrot.safetensors` | 19.53 GB（大小一样，但**不含 FL2V**，文生视频可换） |
| DiT（更小） | `minimax_h3_ref2va_pruned_w6a8.safetensors` | 14.89 GB |
| 文本编码器 | `qwen3vl_32b_minimax_h3_int8_convrot.safetensors` | 25.28 GB（更大，不推荐） |
| 视频 VAE | `minimax_h3_video_vae_int8_convrot.safetensors` | 2.62 GB（省 2.2 GB） |
| 电影质感 LoRA | Civitai `H3电影感V2.0.safetensors` | 0.15 GB（推荐强度 0.85） |

---

## 四、pip 依赖（实测过 requirements.txt，**没有会冲掉 torch 的**）

| 包 | requirements 内容 | 风险 |
|---|---|---|
| comfyui-minimax-h3-audio-T8 | **空**（原文：*"No extra packages are required... keep them out of this file so installation cannot replace ComfyUI's Torch/CUDA stack"*） | ✅ 无 |
| ComfyUI-Easy-Use | diffusers, accelerate, clip_interrogator, onnxruntime, opencv-python-headless, matplotlib, peft, lark | ⚠️ 见下 |
| ComfyUI-utils-nodes | google-generativeai, volcengine, replicate, fal-client, onnxruntime, opencv-python | ⚠️ 见下 |
| ComfyLiterals / Comfyroll / BSAI-Qwen | 无 requirements.txt | ✅ 无 |

⚠️ **opencv 冲突**：Easy-Use 要 `opencv-python-headless`，utils-nodes 要 `opencv-python`，
两者都提供 `cv2` 模块，后装的会覆盖先装的。Windows 上 headless 也能正常用，不影响。

⚠️ `clip_interrogator` 会带 `open_clip_torch`，依赖已满足的 torch，不会重装。
安装后脚本会打印 torch/numpy 版本自查。

可选：`pip install sageattention`（节点 32 `MemoryEfficientSageAttentionPatch` 用；
不装就把节点 32 摘掉，它不是管线必需）。

---

## 五、安装

### A. 云端（仙宫云 GPU 实例）—— 真正跑起来的地方

```bash
# 传 install_h3_v3.sh 到实例
chmod +x install_h3_v3.sh
./install_h3_v3.sh
```

脚本做 6 件事：
1. 环境检查（GPU / torch / HF 端点）
2. 装 6 个节点包 + 各自 requirements
3. 磁盘预检（≥55 GB）→ 下载 11 个模型 → **自动改名成工作流要的文件名**
4. 模型清单校验（逐个打印 ✅/❌ + 实际体积）
5. 重启 ComfyUI → 拉 `/object_info` **逐个核对 29 种节点**
6. 打印下一步提示

常用参数：

```bash
SKIP_MODELS=1 ./install_h3_v3.sh                    # 只装节点不下载模型
WITH_CIVITAI=1 ./install_h3_v3.sh                   # 同时下电影质感 LoRA（civitai 需代理）
HF_ENDPOINT=https://huggingface.co ./install_h3_v3.sh   # 不用国内镜像
```

> 国内默认走 `https://hf-mirror.com`；我实测过所有模型直链 **HTTP 200、免登录可下**，
> 不需要 HF 账号。`HF_TOKEN` 只是留个口子。

### B. 本地（只装节点，用于搭图 + 点云端生成）

双击：

```
G:\ComfyUI\安装_H3_V3_节点包.bat
```

装完**重启 ComfyUI**，然后跑：

```powershell
powershell -ExecutionPolicy Bypass -File "G:\ComfyUI\检查_H3_V3节点.ps1"
```

它会输出节点清单（✅/❌）和模型清单（本地缺是正常的，模型在云端）。

---

## 六、使用要点

| 节点 | 作用 |
|---|---|
| **6** | 首帧图（LoadImage），**必须换成实际图片**，否则不生效 |
| 35–42 | 参考图槽，当前为空，可留空 |
| **64 / 69** | 文戏/武戏开关：0 = 文戏（高清化权重 0.4 / 首采 0.4MP），1 = 武戏（0.8 / 0.5MP） |
| 29 | `ResolutionSelector` 的 megapixels；**显存不足就降到 0.3** |
| 13 | 3D 潜空间放大，scale_by 1.5 → 1280×704；别调太大 |
| 2 | 音频 VAE，**不装就没声音**（音画同源） |
| 48 / 49 | 电影质感 LoRA，没下就会报文件不存在 → 要么下，要么删这两个节点 |

---

## 七、文件清单

```
C:\code\cloud\cloud_image\
├─ install_h3_v3.sh        ← 云端一键脚本（节点 + 45.3GB 模型 + 自检）
├─ 上传工作流到云端.ps1     ← 把本地工作流传到云端实例
└─ README_云端镜像.md       ← 上一阶段的通用镜像部署说明

G:\ComfyUI\
├─ 安装_H3_V3_节点包.bat    ← 本地：只装节点包
├─ 检查_H3_V3节点.ps1       ← 本地：节点/模型自检
└─ ComfyUI\user\default\workflows\MiniMax_H3_V3_Ref2VA.json  ← 工作流（已装入）
```

### 已完成的验证

| 项 | 结果 |
|---|---|
| 工作流解析 | 63 节点 / 85 连线 / 29 种节点类型，与文档一致 |
| 与本地注册表比对 | 15 已有 / **14 缺失**，缺失清单与官方映射表逐一对应 |
| 6 个节点仓库 | GitHub API 全部 ✅，最近更新 2026-11-04 ~ 11-24 |
| 11 个模型源 | HuggingFace API 全部列出真实文件名与体积；直链 HTTP 200 免令牌 |
| `install_h3_v3.sh` | `bash -n` 语法检查通过 |
| `检查_H3_V3节点.ps1` | PowerShell 解析器校验通过（UTF-8 BOM） |
| 工作流导入 | 已装入本地 ComfyUI 工作流库 ✅ |
