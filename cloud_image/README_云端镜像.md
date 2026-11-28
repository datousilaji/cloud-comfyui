# 仙宫云 GPU 实例 · 镜像部署指南

> 目标：把仙宫云的一台 GPU 实例，一键装成「本地 ComfyUI 点一下就能跑」���云端算力节点，
> 并且**开机自启**，方便直接存成私有镜像反复使用。

---

## 一、先看清楚：H3 工作流到底需要什么

我把本地的文生视频工作流拆开逐个节点查过（`MiniMax_H3_T2V_API.json`），结论如下：

| 工作流里的节点 | 属于哪部分 | 云端需要装什么 |
|---|---|---|
| `MinimaxHailuo03TextToVideoNode` | ComfyUI 核心自带的 `comfy_api_nodes` | 随 ComfyUI 源码一起装，**不需要额外装** |
| `SaveVideo` | ComfyUI 核心 | 随源码一起，依赖 `av`(PyAV) + ffmpeg |

**关键结论：**

1. **不需要任何模型权重。** H3 是「合作方 API 节点」——视频是 MiniMax 云端生成的，
   实例只负责发请求和收文件。所以镜像里不用下载任何模型（哪怕几十 GB 的视频模型）。
2. **必须有 comfy.org 的凭证。** 节点调 API 时要带 `X-API-KEY` 头，
   而 ComfyUI **只从 `POST /prompt` 请求体的 `extra_data.api_key_comfy_org` 里取**
   （`comfy_api_nodes/util/_helpers.py: get_auth_header`），**服务端没有任何环境变量兜底**。
3. **但调度器提交任务时不带 extra_data** —— `cloudcomfy/comfy_client.py` 里
   `queue_prompt()` 只发 `{"prompt": ..., "client_id": ...}`。
   所以**云端必须自己把 Key 补上**，这正是安装脚本第 6 步干的事。

> 第 3 条是整套方案里最容易踩坑、也最难自查的一环。
> 本地手工点「运行」时，前端会自动把 Key 放进 extra_data，所以本地能跑；
> 换成云端跑就 401，而且报错信息很难指向真正的原因。

---

## 二、脚本都做了什么

`install_cloud_comfyui.sh`（自包含单文件，另外带一个 `watchdog.py`）：

| 步骤 | 内容 |
|---|---|
| 0 | 环境体检：GPU、驱动、CUDA 轮子自动选型、Python ≥3.9、包管理器 |
| 1 | 系统依赖：git / curl / ffmpeg / build-essential / python venv |
| 2 | 建 venv：`/root/ComfyUI/venv` |
| 3 | 克隆 ComfyUI（默认 checkout `da8bd08e`，与本地版本一致） |
| 4 | **PyTorch CUDA 版**（按驱动自动选 cu128/cu126/cu124） |
| 5 | `pip install -r requirements.txt` |
| 6 | **写入 API Key 注入扩展** `custom_nodes/comfy_cloudrun_key/` |
| 7 | 写入 comfy.org API Key 到 `/root/.comfy_api_key`（权限 600） |
| 8 | **开机自启**：systemd（`Restart=always` 崩溃自动拉起）；无 systemd 自动降级 cron @reboot |
| 9 | 可选：云端「死人开关」watchdog |
| - | 健康检查：等 `/system_stats` 返回，打印版本/设备 |

**GPU 模式与本地 CPU 模式的区别**（脚本里已硬性保证）：

| | 本机 | 云端 |
|---|---|---|
| torch | `2.9.1+cpu` | CUDA 版（cu124/126/128） |
| 启动参数 | `--cpu --preview-method none` | `--listen 0.0.0.0 --port 8188 --disable-auto-launch`，**没有 `--cpu`** |
| 监听 | 127.0.0.1 | 0.0.0.0（平台通过 `{id}-8188.container.x-gpu.com` 转发进来） |

> 顺带一提：如果云端装成 CPU 版 torch，ComfyUI 会在**导入阶段**就崩
> （`AssertionError: Torch not compiled with CUDA enabled`，`comfy/model_management.py:340`），
> 不是跑到一半才失败 —— 所以脚本把 torch 放在第 4 步装，且装完立刻打印 `torch.cuda.is_available()` 自检。

---

## 三、怎么用

### 1. 传到实例并执行

```bash
# 把 install_cloud_comfyui.sh 和 watchdog.py 传到实例（比如 /root/）
chmod +x install_cloud_comfyui.sh

# 带 Key 跑（推荐，Key 不会留在 shell 历史里的话可以自己 export）
COMFY_API_KEY=你的comfy.org_API_Key ./install_cloud_comfyui.sh

# 或者不传，脚本会提示输入（不回显）
./install_cloud_comfyui.sh
```

跑完最后会打印监听地址、API Key 文件位置、日志路径和自启方式。

### 2. 常用环境变量

```bash
COMFY_DIR=/root/ComfyUI          # 装哪
COMFY_PORT=8188                  # 端口（平台转发规则是 8188，一般别改）
COMFY_REF=da8bd08e               # ComfyUI 版本；填 master 取最新
TORCH_INDEX=https://download.pytorch.org/whl/cu128   # 手动指定 torch 源
TORCH_VERSION=2.9.1              # 手动指定 torch 版本
XGY_TOKEN=你的仙宫云令牌          # 给 watchdog 用
ENABLE_WATCHDOG=0                # 不装死人开关
SKIP_TORCH=1                     # torch 已装好时跳过
```

### 3. 装完的日常操作

```bash
systemctl status comfyui          # 看状态
systemctl restart comfyui         # 重启（改了 API Key 后要执行）
journalctl -u comfyui -f           # 实时日志
tail -f /root/ComfyUI/logs/comfyui.log
```

---

## 四、做成私有镜像（推荐）

CloudComfy 的工作方式是「**按需拉起 → 跑 → 空闲 60 秒自动销毁**」，
所以理想形态是：**镜像里装好一切，实例一起来就能干活**。

1. 在仙宫云控制台开一台实例（RTX 4090 / 4090 D 均可）
2. 把 `install_cloud_comfyui.sh` + `watchdog.py` 传上去执行
3. 装好后**先重启一次实例**，确认 ComfyUI 是自动起来的
   （这一步就是在验证「开机自启」）
4. 在控制台把该实例**存成/拍快照 → 私有镜像**
5. 把镜像 ID 填到本地 `C:\code\cloud\config.yaml`：

   ```yaml
   xgy:
     deploy:
       image: "你的私有镜像ID"     # ← 填这里
       image_type: private
   ```

6. 之后本地每次点「☁️ 云端生成」，调度器就用这个镜像开实例，冷启动即可干活。

> ⚠️ 镜像里会存着 comfy.org 的 API Key（`/root/.comfy_api_key`）和
> 可选的仙宫云令牌（`/root/.xgy_token`）。**镜像务必设为私有，勿公开分享。**

---

## 五、验证清单

装完在实例上依次执行：

```bash
# 1. 服务活着 & 跑在 GPU 上
curl -s http://127.0.0.1:8188/system_stats | python3 -m json.tool | grep -E 'device|pytorch_version'

# 2. H3 节点已注册
curl -s http://127.0.0.1:8188/object_info/MinimaxHailuo03TextToVideoNode | head -c 300

# 3. Key 注入扩展已加载（在启动日志里搜）
grep -i "cloudrun_key" /root/ComfyUI/logs/comfyui.log

# 4. 开机自启已生效
systemctl is-enabled comfyui        # 期望 enabled
```

第 4 步最直接的办法是**重启一次实例**，然后看 ComfyUI 是否自动起来了。

---

## 六、可选：把工作流也传到云端

调度器本身不需要这个（它直接提交提示图）。但人工打开云端页面时，
想在「工作流（w）」面板里直接看到 H3 工作流，就在**本地**执行：

```powershell
powershell -ExecutionPolicy Bypass -File "C:\code\cloud\cloud_image\上传工作流到云端.ps1" `
  -Url "https://xxxx-8188.container.x-gpu.com"
```

---

## 七、已知边界

| 事项 | 现状 |
|---|---|
| `comfy.url_template` | 现在是 `https://{id}-8188.container.x-gpu.com`（技术文档默认值）。真实实例跑起来后要用 `probe` 或 `/api/status` 核对，不符就改 `config.yaml` 的 `comfy.url_field` |
| `xgy.paths.*` | 六个 `/open/...` 路径已用真令牌验证过 `whoami` / `list_instances` / `images` 可用；`deploy` / `destroy` 要等真实例才完整验证 |
| GPU 型号 | `config.yaml` 里配的是 `NVIDIA GeForce RTX 4090` 和 `... 4090 D`，首次部署若报"无库存"就按控制台实际型号改 |
| 冷启动 | 脚本本身约 5~10 分钟（装 torch 最慢）；镜像化之后实例起来约 1~2 分钟 |
| 费用 | CloudComfy 按 `lifecycle.idle_seconds=60` 空闲即销毁；面板上的 2 元/小时只是估算，实际看仙宫云控制台 |

---

## 八、文件清单

```
C:\code\cloud\cloud_image\
├─ install_cloud_comfyui.sh   ← 主脚本（自包含，扩展/systemd/启动脚本都内嵌）
├─ watchdog.py                ← 云端死人开关（与 C:\code\cloud\remote\watchdog.py 同源）
├─ 上传工作流到云端.ps1        ← 本地侧：把 H3 工作流传到云端实例
└─ README_云端镜像.md          ← 本文件
```

### 脚本自测结果（2026-11-24）

| 测试 | 结果 |
|---|---|
| `bash -n` 语法检查 | 通过 |
| 注入逻辑单测（从脚本里抽取内嵌扩展源码跑） | 5 项全过：文件读取注入 / 不覆盖客户端凭证 / 环境变量优先 / 无 Key 不注入 / 非 dict 输入安全 |
| 真实 ComfyUI 环境导入 | 通过（`PromptServer.instance` 未就绪时优雅降级不崩，就绪时钩子注册成功） |
