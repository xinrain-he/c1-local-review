#Requires -RunAsAdministrator
<#
给本程序放行 Windows 防火墙入站端口，让手机/平板能访问。

不运行这个脚本时，本机浏览器能打开 http://127.0.0.1:8765，
但同一局域网的其他设备打不开——这是 Windows 防火墙默认拦截入站连接。

用法（管理员 PowerShell）：
    .\add-firewall-rule.ps1
    .\add-firewall-rule.ps1 -Port 8765
    .\add-firewall-rule.ps1 -Remove
#>
param(
    [int]$Port = 6866,
    [switch]$Remove
)

$ErrorActionPreference = "Stop"
$name = "CL Review (TCP $Port)"
$legacy = "C1 Local Review (TCP $Port)"

if ($Remove) {
    Get-NetFirewallRule -DisplayName @($name, $legacy) -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    Write-Host "removed: $name"
    return
}

Get-NetFirewallRule -DisplayName @($name, $legacy) -ErrorAction SilentlyContinue | Remove-NetFirewallRule

# Private + Domain：家庭/办公网络放行；Public 默认不放行，避免在咖啡厅暴露
New-NetFirewallRule `
    -DisplayName $name `
    -Direction Inbound `
    -Action Allow `
    -Protocol TCP `
    -LocalPort $Port `
    -Profile Private, Domain `
    -Description "CL Review preview server" | Out-Null

Write-Host "added: $name  (Private/Domain profiles)"

$profiles = Get-NetConnectionProfile | Select-Object Name, NetworkCategory
Write-Host ""
Write-Host "当前网络位置："
$profiles | Format-Table -AutoSize | Out-String | Write-Host

if ($profiles | Where-Object { $_.NetworkCategory -eq "Public" }) {
    Write-Warning "有网络被识别为“公用(Public)”，该配置下入站仍被拦截。"
    Write-Warning "把该网络改成“专用(Private)”：设置 → 网络和 Internet → 属性 → 网络位置。"
}
