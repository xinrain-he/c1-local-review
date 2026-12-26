param(
    [switch]$KeepStage,
    [switch]$Signed
)

# Build the HarmonyOS application package (.app / App Pack) for AGC upload.
# hvigor builds the unsigned Release container; -Signed signs the .app container
# with the release certificate/profile/key via hap-sign-tool (-inForm zip).
# AGC validates the container signature (unsigned .app is rejected as 991).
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
    Push-Location $PSScriptRoot
    try { & $ohpm install --all; if ($LASTEXITCODE -ne 0) { throw 'ohpm install failed' } }
    finally { Pop-Location }
}

$stage = Join-Path $PSScriptRoot '.appbuild'
if (Test-Path $stage) { Remove-Item $stage -Recurse -Force }
& robocopy $PSScriptRoot $stage /E /XD '.hvigor' 'build' 'oh_modules' '.appbuild' '.appstage' '.stage-build' '.stage-standard' '.stage-pro' '.signstage' 'signing' /NFL /NDL /NJH /NJS /NP | Out-Null
if ($LASTEXITCODE -ge 8) { throw "staging copy failed (robocopy $LASTEXITCODE)" }
Copy-Item (Join-Path $PSScriptRoot 'oh_modules') (Join-Path $stage 'oh_modules') -Recurse -Force

$www = Join-Path $stage 'entry\src\main\resources\rawfile\www'
New-Item -ItemType Directory -Force -Path $www | Out-Null
Copy-Item (Join-Path $root 'static\*') $www -Recurse -Force

$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
$appFile = Join-Path $stage 'AppScope\app.json5'
$appText = [System.IO.File]::ReadAllText($appFile)
$appText = [regex]::Replace($appText, '"versionName"\s*:\s*"[^"]+"', '"versionName": "' + $version + '"')
$appText = [regex]::Replace($appText, '"versionCode"\s*:\s*\d+', '"versionCode": ' + $versionCode)
[System.IO.File]::WriteAllText($appFile, $appText, $utf8NoBom)

Write-Host "building HarmonyOS Release App Pack v$version ..."
Push-Location $stage
try {
    & $hvigor assembleApp --mode project -p product=default -p buildMode=release --no-daemon
    if ($LASTEXITCODE -ne 0) { throw 'hvigor assembleApp failed' }
} finally { Pop-Location }

$outDir = Join-Path $stage 'build\outputs\default'
$built = Get-ChildItem $outDir -File -Filter '*-unsigned.app' -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $built) { throw "unsigned APP output missing under $outDir" }
$dist = Join-Path $root 'dist'
New-Item -ItemType Directory -Force -Path $dist | Out-Null
$unsignedTarget = Join-Path $dist "CLReview-Harmony-v$version-release-unsigned.app"
Copy-Item $built.FullName $unsignedTarget -Force
Write-Host ("built: {0} ({1:N0} bytes)" -f $unsignedTarget, (Get-Item $unsignedTarget).Length)

if ($Signed) {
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
    $signedTarget = Join-Path $dist "CLReview-Harmony-v$version-release-signed.app"
    $signArgs = @('-jar', $tool, 'sign-app', '-mode', 'localSign', '-keyAlias', 'clreview-release',
        '-keyPwd', $pw, '-appCertFile', $cert, '-profileFile', $profile,
        '-inFile', $unsignedTarget, '-inForm', 'zip', '-signAlg', 'SHA256withECDSA',
        '-keystoreFile', $store, '-keystorePwd', $pw, '-outFile', $signedTarget)
    & $java @signArgs 2>&1 | Select-Object -Last 4
    if ($LASTEXITCODE -ne 0) { throw 'hap-sign-tool sign-app (container) failed' }
    Write-Host ("built signed container: {0} ({1:N0} bytes)" -f $signedTarget, (Get-Item $signedTarget).Length)
}

if (-not $KeepStage) { Remove-Item $stage -Recurse -Force -ErrorAction SilentlyContinue }
