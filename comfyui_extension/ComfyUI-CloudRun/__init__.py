"""ComfyUI-CloudRun：在本地 ComfyUI 界面加一个「☁️ 云端生成」按钮。

安装：把本目录复制/软链到 本地ComfyUI/custom_nodes/ComfyUI-CloudRun 后重启 ComfyUI。
按钮会把当前画布转换为 API 格式并提交给本地 CloudComfy 调度服务（默认 http://127.0.0.1:8899）。
"""

WEB_DIRECTORY = "./js"
NODE_CLASS_MAPPINGS = {}
NODE_DISPLAY_NAME_MAPPINGS = {}
__all__ = ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS", "WEB_DIRECTORY"]
