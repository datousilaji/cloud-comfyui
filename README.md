# CloudComfy · 本地调试，云端按需生成

本地（无显卡）编辑 ComfyUI 工作流，点击生成时才通过仙宫云 API 拉起 GPU 实例；成果自动回传本地，**空闲 60 秒自动销毁实例**，计费只覆盖真正生成的那段时间。

```bash
pip install -r requirements.txt
cp config.example.yaml config.yaml && export XGY_TOKEN=xxx
python -m cloudcomfy probe          # 核对仙宫云接口返回（不产生费用）
python -m cloudcomfy sync-models    # 本地生成 0 字节占位模型（免下载大模型）
python -m cloudcomfy serve          # 面板 http://127.0.0.1:8899
```

本地 ComfyUI 安装 `comfyui_extension/ComfyUI-CloudRun` 后，右下角会出现「☁️ 云端生成」按钮。

完整设计、部署步骤、配置说明见 [docs/技术文档.md](docs/技术文档.md)。
