param(
    [string]$Python = "python",
    [switch]$OneFileOnly
)

# Build Windows artifacts. Every artifact name carries the version.
#   .\build.ps1                 -> onefile exe + onedir portable zip
#   .\build.ps1 -OneFileOnly    -> onefile exe only

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$version = (Select-String -Path "version.py" -Pattern '__version__\s*=\s*"([^"]+)"').Matches[0].Groups[1].Value
if (-not $version) { throw "could not read __version__ from version.py" }
$parts = $version.Split(".")
while ($parts.Count -lt 3) { $parts += "0" }
$name = "CLReview-v$version"
Write-Host "building $name"

$vi = @"
VSVersionInfo(
  ffi=FixedFileInfo(filevers=($($parts[0]),$($parts[1]),$($parts[2]),0), prodvers=($($parts[0]),$($parts[1]),$($parts[2]),0), mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0,0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', 'CL Review'),
      StringStruct('FileDescription', 'CL Review - Capture Local Review server'),
      StringStruct('FileVersion', '$version'),
      StringStruct('InternalName', 'CLReview'),
      StringStruct('OriginalFilename', '$name.exe'),
      StringStruct('ProductName', 'CL Review'),
      StringStruct('ProductVersion', '$version')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"@
New-Item -ItemType Directory -Force -Path "build" | Out-Null
Set-Content -Path "build\version_info.txt" -Value $vi -Encoding ASCII

$common = @(
    "--noconfirm", "--clean", "--windowed",
    "--icon", "asset\icon.ico",
    "--collect-all", "pillow_jxl", "--collect-all", "pillow_heif",
    "--collect-all", "rawpy", "--collect-all", "watchfiles",
    "--collect-all", "watchfiles",
    "--add-data", "static;static",
    "--version-file", "build\version_info.txt",
    "app.py"
)

& $Python -m PyInstaller --onefile --name $name @common
if ($LASTEXITCODE -ne 0) { throw "onefile build failed" }

if (-not $OneFileOnly) {
    & $Python -m PyInstaller --onedir --name "$name-portable" @common
    if ($LASTEXITCODE -ne 0) { throw "onedir build failed" }
    Compress-Archive -Path "dist\$name-portable\*" -DestinationPath "dist\$name-portable.zip" -Force
}

Get-ChildItem dist | Select-Object Name, @{n='MB';e={[math]::Round($_.Length/1MB,1)}} | Format-Table -AutoSize
