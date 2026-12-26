param(
    [switch]$AndroidOnly,
    [switch]$HarmonyOnly
)

# Release client build entry point: Android (standard + Pro) and
# HarmonyOS (standard only; user decision, no Harmony Pro).
# Uses the same static/ UI and version.py as the server.
# Server builds remain build.ps1 (Windows) / build-macos.sh (macOS).
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

if (-not $HarmonyOnly) {
    & "$PSScriptRoot\android\build-apk.ps1"
    if ($LASTEXITCODE -ne 0) { throw 'Android standard build failed' }
    & "$PSScriptRoot\android\build-apk.ps1" -Pro
    if ($LASTEXITCODE -ne 0) { throw 'Android Pro build failed' }
}
if (-not $AndroidOnly) {
    $rel = "$PSScriptRoot\harmony\signing\release"
    $hasReleaseSigning = (Test-Path "$rel\CLReview-release.cer") -and
        (Test-Path "$rel\CLReview-release.p7b") -and
        (Test-Path "$rel\CLReview-release.p12") -and (Test-Path "$rel\password.txt")
    & "$PSScriptRoot\harmony\build-hap.ps1"
    if ($LASTEXITCODE -ne 0) { throw 'HarmonyOS build failed' }
    if ($hasReleaseSigning) {
        & "$PSScriptRoot\harmony\build-hap.ps1" -Signed
        if ($LASTEXITCODE -ne 0) { throw 'HarmonyOS signed build failed' }
    }
    & "$PSScriptRoot\harmony\build-app.ps1"
    if ($LASTEXITCODE -ne 0) { throw 'HarmonyOS .app build failed' }
    if ($hasReleaseSigning) {
        & "$PSScriptRoot\harmony\build-app.ps1" -Signed
        if ($LASTEXITCODE -ne 0) { throw 'HarmonyOS signed .app build failed' }
    }
}

Get-ChildItem "$PSScriptRoot\dist" | Where-Object {
    $versionMatch = Select-String -Path (Join-Path $PSScriptRoot 'version.py') -Pattern '__version__\s*=\s*"([^"]+)"'
    $version = $versionMatch.Matches[0].Groups[1].Value
    $_.Name -match ("v" + [regex]::Escape($version) + "(-Pro)?\.apk$|Harmony-v" + [regex]::Escape($version) + ".*\.(hap|app)$")
} | Select-Object Name, @{n='KB';e={[math]::Round($_.Length/1KB,1)}} | Format-Table -AutoSize
