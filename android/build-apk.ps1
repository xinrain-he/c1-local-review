param(
    [string]$Version = "",
    [switch]$Pro
)

# Build the Android WebView client into a sideloadable APK.
# Needs: .toolchain\jdk17 (JDK 17) and .toolchain\android-sdk with
#   platforms;android-34, build-tools;34.0.0
$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot -Parent
$tc = Join-Path $root ".toolchain"
$sdk = Join-Path $tc "android-sdk"
$javaHome = (Get-ChildItem $tc -Directory -Filter "jdk-17*" | Select-Object -First 1).FullName
if (-not $javaHome) { throw "JDK not found under $tc" }
$env:JAVA_HOME = $javaHome
$env:PATH = (Join-Path $javaHome "bin") + ";" + $env:PATH
$buildTools = Join-Path $sdk "build-tools\34.0.0"
$androidJar = Join-Path $sdk "platforms\android-35\android.jar"
if (-not (Test-Path $androidJar)) { throw "android.jar missing: run sdkmanager" }

$javac = Join-Path $javaHome "bin\javac.exe"
$keytool = Join-Path $javaHome "bin\keytool.exe"
$aapt2 = Join-Path $buildTools "aapt2.exe"
$d8 = Join-Path $buildTools "d8.bat"
$zipalign = Join-Path $buildTools "zipalign.exe"
$apksigner = Join-Path $buildTools "apksigner.bat"

$work = Join-Path $root "android\build"
$out = Join-Path $root "dist"
New-Item -ItemType Directory -Force -Path $work, $out | Out-Null
Remove-Item "$work\*" -Recurse -Force -ErrorAction SilentlyContinue

if (-not $Version) {
    $Version = (Select-String -Path (Join-Path $root "android\AndroidManifest.xml") `
        -Pattern 'android:versionName="([^"]+)"').Matches[0].Groups[1].Value
}
$apkName = if ($Pro) { "CLReview-v$Version-Pro.apk" } else { "CLReview-v$Version.apk" }
$resDir = "res"
if ($Pro) {
    # Launcher label differs; same package/signature so either edition can
    # replace the other on a device (the Pro build is the high-spec edition).
    $resDir = Join-Path $work "res-pro"
    Copy-Item (Join-Path $root "android\res") $resDir -Recurse -Force
    $stringsFile = Join-Path $resDir "values\strings.xml"
    $proStrings = (Get-Content $stringsFile -Raw -Encoding UTF8).Replace(">CL Review<", ">CL Review Pro<")
    [System.IO.File]::WriteAllText($stringsFile, $proStrings, (New-Object System.Text.UTF8Encoding($false)))
}

# Bundle the current web UI in the APK. MainActivity serves these files
# instead of the server's /, /app.js and /style.css, so client features are
# upgraded by installing the APK alone - the server can stay on an old build.
$assets = Join-Path $root "android\assets\web"
New-Item -ItemType Directory -Force -Path $assets | Out-Null
Remove-Item "$assets\*" -Recurse -Force -ErrorAction SilentlyContinue
Copy-Item (Join-Path $root "static\*") $assets -Recurse -Force

Push-Location (Join-Path $root "android")
try {
    Write-Host "1/6 aapt2 compile"
    & $aapt2 compile --dir $resDir -o "$work\res.zip"
    if ($LASTEXITCODE -ne 0) { throw "aapt2 compile failed" }

    Write-Host "2/6 aapt2 link"
    New-Item -ItemType Directory -Force -Path "$work\gen" | Out-Null
    & $aapt2 link -o "$work\base.apk" -I $androidJar --manifest AndroidManifest.xml `
        -A assets `
        --java "$work\gen" --min-sdk-version 24 --target-sdk-version 35 `
        --auto-add-overlay "$work\res.zip"
    if ($LASTEXITCODE -ne 0) { throw "aapt2 link failed" }

    Write-Host "3/6 javac"
    New-Item -ItemType Directory -Force -Path "$work\gen\com\c1review" | Out-Null
    $proLiteral = if ($Pro) { "true" } else { "false" }
    # ASCII avoids PowerShell 5's UTF-8 BOM breaking javac.
    Set-Content "$work\gen\com\c1review\Edition.java" -Encoding ASCII -Value @"
package com.c1review;
final class Edition {
    static final boolean PRO = $proLiteral;
}
"@
    $sources = @()
    $sources += Get-ChildItem -Path src -Recurse -Filter *.java | Select-Object -ExpandProperty FullName
    $sources += Get-ChildItem -Path "$work\gen" -Recurse -Filter *.java | Select-Object -ExpandProperty FullName
    New-Item -ItemType Directory -Force -Path "$work\classes" | Out-Null
    & $javac -encoding UTF-8 --release 8 -classpath $androidJar -d "$work\classes" $sources
    if ($LASTEXITCODE -ne 0) { throw "javac failed" }

    Write-Host "4/6 d8"
    $classes = Get-ChildItem -Path "$work\classes" -Recurse -Filter *.class | Select-Object -ExpandProperty FullName
    New-Item -ItemType Directory -Force -Path "$work\dex" | Out-Null
    & $d8 --lib $androidJar --min-api 24 --output "$work\dex" $classes
    if ($LASTEXITCODE -ne 0) { throw "d8 failed" }

    Write-Host "5/6 package"
    Copy-Item "$work\base.apk" "$work\unsigned.apk" -Force
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $zip = [System.IO.Compression.ZipFile]::Open("$work\unsigned.apk", "Update")
    try {
        [System.IO.Compression.ZipFileExtensions]::CreateEntryFromFile(
            $zip, "$work\dex\classes.dex", "classes.dex", "Optimal") | Out-Null
    } finally { $zip.Dispose() }

    & $zipalign -f -p 4 "$work\unsigned.apk" "$work\aligned.apk"
    if ($LASTEXITCODE -ne 0) { throw "zipalign failed" }

    Write-Host "6/6 sign"
    $ks = Join-Path $tc "debug.keystore"
    if (-not (Test-Path $ks)) {
        & $keytool -genkeypair -keystore $ks -storepass android -keypass android `
            -alias androiddebugkey -keyalg RSA -keysize 2048 -validity 10000 `
            -dname "CN=Android Debug,O=Android,C=US"
        if ($LASTEXITCODE -ne 0) { throw "keytool failed" }
    }
    & $apksigner sign --ks $ks --ks-pass pass:android --key-pass pass:android `
        --out "$out\$apkName" "$work\aligned.apk"
    if ($LASTEXITCODE -ne 0) { throw "apksigner failed" }

    Write-Host ""
    Write-Host "built: $out\$apkName ($([math]::Round((Get-Item "$out\$apkName").Length / 1MB, 1)) MB)"
}
finally {
    Pop-Location
}
