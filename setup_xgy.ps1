<#
  一次性配置仙宫云访问令牌 + 私有镜像 ID
  用法：右键本文件 -> "使用 PowerShell 运行"，或者：
  powershell -ExecutionPolicy Bypass -File "C:\code\cloud\setup_xgy.ps1"

  令牌只写入用户环境变量 XGY_TOKEN，不会落到 config.yaml 里。
#>
$ErrorActionPreference = 'Stop'
$cfg = 'C:\code\cloud\config.yaml'

Write-Host ''
Write-Host '=== 仙宫云配置向导 ===' -ForegroundColor Cyan
Write-Host ''
Write-Host '1) 访问令牌（仙宫云控制台 -> 访问令牌页面复制）'
$secure = Read-Host '   请输入令牌（输入不回显）' -AsSecureString
$plain = [System.Runtime.InteropServices.Marshal]::PtrToStringAuto(
    [System.Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure))
$plain = $plain.Trim()
if ($plain) {
    [Environment]::SetEnvironmentVariable('XGY_TOKEN', $plain, 'User')
    Write-Host '   [OK] 已写入用户环境变量 XGY_TOKEN' -ForegroundColor Green
} else {
    Write-Host '   [跳过] 未输入令牌' -ForegroundColor Yellow
}

Write-Host ''
Write-Host '2) 私有镜像 ID（需预装 ComfyUI + 自定义节点 + 模型 的镜像）'
$img = (Read-Host '   请输入镜像 ID（直接回车跳过）').Trim()
if ($img) {
    $text = [System.IO.File]::ReadAllText($cfg, [System.Text.Encoding]::UTF8)
    $text = [regex]::Replace($text, '(?m)^([ \t]*image:[ \t]*).*$', {
        param($m) $m.Groups[1].Value + '"' + $img + '"'
    })
    [System.IO.File]::WriteAllText($cfg, $text, (New-Object System.Text.UTF8Encoding($false)))
    Write-Host '   [OK] 已写入 config.yaml 的 xgy.deploy.image' -ForegroundColor Green
} else {
    Write-Host '   [跳过] 未填写镜像 ID' -ForegroundColor Yellow
}

Write-Host ''
Write-Host '=== 完成 ===' -ForegroundColor Cyan
Write-Host '1) 双击 "C:\code\cloud\启动_CloudComfy.bat" 启动调度服务'
Write-Host '2) 核对云端接口字段（不产生费用）：'
Write-Host '     cd C:\code\cloud; .\.venv\Scripts\python.exe -m cloudcomfy probe'
Write-Host ''
Read-Host '按回车退出'
