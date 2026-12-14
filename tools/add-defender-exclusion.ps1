#Requires -RunAsAdministrator
<#
把本程序加入 Microsoft Defender 的排除项，避免每次启动都被完整扫描。

用法（右键“以管理员身份运行 PowerShell”）：
    .\add-defender-exclusion.ps1
    .\add-defender-exclusion.ps1 -Path "D:\Tools\C1LocalReview"

要撤销：
    .\add-defender-exclusion.ps1 -Remove
#>
param(
    [string]$Path = $PSScriptRoot,
    [switch]$Remove
)

$ErrorActionPreference = "Stop"

$targets = @()
if ($Path) {
    $resolved = (Resolve-Path $Path -ErrorAction SilentlyContinue)
    if ($resolved) { $targets += $resolved.Path }
}
# 单文件版会解压到这些位置，一并排除
$targets += (Join-Path $env:TEMP "C1LocalReview")
$targets += (Join-Path $env:LOCALAPPDATA "C1LocalReview")

foreach ($t in ($targets | Select-Object -Unique)) {
    if ($Remove) {
        try {
            Remove-MpPreference -ExclusionPath $t -ErrorAction SilentlyContinue
            Write-Host "removed: $t"
        } catch { Write-Warning "移除失败: $t" }
    } else {
        try {
            Add-MpPreference -ExclusionPath $t
            Write-Host "added  : $t"
        } catch { Write-Warning "添加失败: $t" }
    }
}

Write-Host ""
Write-Host "当前排除项:"
try { (Get-MpPreference).ExclusionPath } catch { Write-Warning "无法读取排除项" }
