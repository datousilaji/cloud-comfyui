<#
  把本地 ComfyUI 的工作流上传到"已经跑起来的云端 ComfyUI"，
  这样人工打开云端页面时，工作流（w）面板里也能直接看到 H3 工作流。

  用法：
    powershell -ExecutionPolicy Bypass -File "C:\code\cloud\cloud_image\上传工作流到云端.ps1" -Url "https://xxxx-8188.container.x-gpu.com"
    # 或先设环境变量 CLOUD_COMFY_URL

  注意：调度器本身**不需要**这一步 —— 它直接把提示图提交给云端 /prompt。
        这一步只是方便人在云端界面上看/调。
#>
[CmdletBinding()]
param(
    [string]$Url = $env:CLOUD_COMFY_URL,
    [string]$WorkflowDir = 'G:\ComfyUI\ComfyUI\user\default\workflows',
    [string]$Dir = 'workflows'
)

$ErrorActionPreference = 'Stop'

if (-not $Url) {
    Write-Host '请用 -Url 指定云端 ComfyUI 地址，例如：' -ForegroundColor Yellow
    Write-Host '  -Url "https://xxxx-8188.container.x-gpu.com"' -ForegroundColor Yellow
    exit 1
}
$Url = $Url.TrimEnd('/')

Write-Host "=== 上传工作流到 $Url ===" -ForegroundColor Cyan

try {
    $stats = Invoke-RestMethod "$Url/system_stats" -TimeoutSec 20
    Write-Host ("  云端 ComfyUI: " + $stats.system.comfyui_version + "  设备: " + $stats.system.device) -ForegroundColor Green
} catch {
    Write-Host "  连不上云端 ComfyUI: $($_.Exception.Message)" -ForegroundColor Red
    exit 1
}

if (-not (Test-Path $WorkflowDir)) {
    Write-Host "  工作流目录不存在: $WorkflowDir" -ForegroundColor Red
    exit 1
}

$files = Get-ChildItem $WorkflowDir -Filter '*.json' -File
if (-not $files) {
    Write-Host "  目录里没有 .json 工作流: $WorkflowDir" -ForegroundColor Yellow
    exit 1
}

$ok = 0; $fail = 0
foreach ($f in $files) {
    # 注意：ComfyUI 的路由是 /userdata/{file}，只匹配单段路径，
    # 目录分隔符必须编码成 %2F，否则会 405 Method Not Allowed
    $rel = [System.Uri]::EscapeDataString("$Dir/$($f.Name)")
    $target = "$Url/api/userdata/$rel"
    try {
        $body = [System.IO.File]::ReadAllBytes($f.FullName)
        Invoke-WebRequest -Uri $target -Method Post -Body $body -ContentType 'application/json' -UseBasicParsing -TimeoutSec 60 | Out-Null
        Write-Host "  [OK]   $($f.Name)" -ForegroundColor Green
        $ok++
    } catch {
        Write-Host "  [FAIL] $($f.Name): $($_.Exception.Message)" -ForegroundColor Red
        $fail++
    }
}

Write-Host ""
Write-Host "完成：成功 $ok，失败 $fail" -ForegroundColor Cyan
Write-Host "在云端页面左侧「工作流（w）」面板点刷新即可看到。" -ForegroundColor Cyan
exit ($(if ($fail -gt 0) { 1 } else { 0 }))
