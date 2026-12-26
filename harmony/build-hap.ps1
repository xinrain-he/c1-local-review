param(
    [switch]$KeepStage,
    [switch]$Signed
)

# Build the HarmonyOS CL Review client (standard, view-only edition).
# User decision 2026-12-26: no HarmonyOS Pro edition; Android Pro stays as built.
# Requirements: DevEco Studio 26.0.1 / HarmonyOS SDK 26.0.1 (API 26).
# No signing profile is configured here, so the output is an unsigned HAP.
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$versionMatch = Select-String -Path (Join-Path $root 'version.py') -Pattern '__version__\s*=\s*"([^"]+)"'
if (-not $versionMatch) { throw 'could not read __version__ from version.py' }
$version = $versionMatch.Matches[0].Groups[1].Value
$parts = @($version.Split('.') | ForEach-Object { [int]$_ })
while ($parts.Count -lt 3) { $parts += 0 }
$versionCode = 1000000 + $parts[0] * 10000 + $parts[1] * 100 + $parts[2]

$devEco = 'C:\Program Files\Huawei\DevEco Studio'
$env:DEVECO_SDK_HOME = "$devEco\sdk"
$env:NODE_HOME = "$devEco\tools\node"
$env:JAVA_HOME = "$devEco\jbr"
$env:PATH = "$env:NODE_HOME;$env:JAVA_HOME\bin;$env:PATH"
$hvigor = "$devEco\tools\hvigor\bin\hvigorw.bat"
$ohpm = "$devEco\tools\ohpm\bin\ohpm.bat"
if (-not (Test-Path $hvigor)) { throw "hvigorw not found: $hvigor" }

if (-not (Test-Path (Join-Path $PSScriptRoot 'oh_modules'))) {
    Write-Host 'oh_modules missing; running ohpm install --all'
    Push-Location $PSScriptRoot
    try { & $ohpm install --all; if ($LASTEXITCODE -ne 0) { throw 'ohpm install failed' } }
    finally { Pop-Location }
}

$stage = Join-Path $PSScriptRoot '.stage-build'
if (Test-Path $stage) { Remove-Item $stage -Recurse -Force }

# Stage a clean copy: generated web rawfile and version don't dirty git.
& robocopy $PSScriptRoot $stage /E /XD '.hvigor' 'build' 'oh_modules' '.stage-build' '.stage-standard' '.stage-pro' /NFL /NDL /NJH /NJS /NP | Out-Null
if ($LASTEXITCODE -ge 8) { throw "staging copy failed (robocopy $LASTEXITCODE)" }
Copy-Item (Join-Path $PSScriptRoot 'oh_modules') (Join-Path $stage 'oh_modules') -Recurse -Force

# Sync the shared web UI into the HAP's rawfile directory.
$www = Join-Path $stage 'entry\src\main\resources\rawfile\www'
New-Item -ItemType Directory -Force -Path $www | Out-Null
Copy-Item (Join-Path $root 'static\*') $www -Recurse -Force

# App version follows the single version.py source.
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
$appFile = Join-Path $stage 'AppScope\app.json5'
$appText = [System.IO.File]::ReadAllText($appFile)
$appText = [regex]::Replace($appText, '"versionName"\s*:\s*"[^"]+"', '"versionName": "' + $version + '"')
$appText = [regex]::Replace($appText, '"versionCode"\s*:\s*\d+', '"versionCode": ' + $versionCode)
[System.IO.File]::WriteAllText($appFile, $appText, $utf8NoBom)

$buildMode = if ($Signed) { 'release' } else { 'debug' }

Write-Host "building HarmonyOS client v$version ..."
Push-Location $stage
try {
    & $hvigor assembleHap --mode module -p product=default -p buildMode=$buildMode --no-daemon
    if ($LASTEXITCODE -ne 0) { throw 'hvigor assembleHap failed' }
} finally { Pop-Location }

$built = Join-Path $stage 'entry\build\default\outputs\default\entry-default-unsigned.hap'
if (-not (Test-Path $built)) { throw "HAP output missing: $built" }
$outDir = Join-Path $root 'dist'
New-Item -ItemType Directory -Force -Path $outDir | Out-Null
if ($Signed) {
    # Sign the built HAP with the release certificate/Profile via hap-sign-tool.
    # (hvigor signingConfigs require DevEco-encrypted passwords; direct SDK
    # signing also works in batch builds with the local key password file.)
    $signDir = Join-Path $PSScriptRoot 'signing\release'
    $cert = Join-Path $signDir 'CLReview-release.cer'
    $profile = Join-Path $signDir 'CLReview-release.p7b'
    $store = Join-Path $signDir 'CLReview-release.p12'
    $pwFile = Join-Path $signDir 'password.txt'
    foreach ($f in @($cert, $profile, $store, $pwFile)) {
        if (-not (Test-Path $f)) { throw "release signing material missing: $f" }
    }
    $pw = (Get-Content $pwFile -Raw).Trim()
    $java = Join-Path $env:JAVA_HOME 'bin\java.exe'
    $tool = Join-Path $env:DEVECO_SDK_HOME 'default\openharmony\toolchains\lib\hap-sign-tool.jar'
    $target = Join-Path $outDir "CLReview-Harmony-v$version-signed.hap"
    $signArgs = @('-jar', $tool, 'sign-app', '-mode', 'localSign', '-keyAlias', 'clreview-release',
        '-keyPwd', $pw, '-appCertFile', $cert, '-profileFile', $profile, '-inFile', $built,
        '-signAlg', 'SHA256withECDSA', '-keystoreFile', $store, '-keystorePwd', $pw,
        '-outFile', $target, '-compatibleVersion', '26', '-signCode', '1', '-permSign', '1')
    & $java @signArgs 2>&1 | Select-Object -Last 4
    if ($LASTEXITCODE -ne 0) { throw 'hap-sign-tool sign-app (HAP) failed' }
} else {
    $target = Join-Path $outDir "CLReview-Harmony-v$version-unsigned.hap"
    Copy-Item $built $target -Force
}
Write-Host ("built: {0} ({1:N0} bytes)" -f $target, (Get-Item $target).Length)

if (-not $KeepStage) { Remove-Item $stage -Recurse -Force -ErrorAction SilentlyContinue }
