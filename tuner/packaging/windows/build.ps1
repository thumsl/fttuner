# Build fttuner's Windows installer. From anywhere, with python on PATH holding pyinstaller, pystray and Pillow, and
# Inno Setup 6's iscc:
#
#   powershell -File tuner\packaging\windows\build.ps1        -> dist\fttuner-windows-x64-setup.exe
#
# It carries libusb-1.0.dll and libusbK.dll from their releases (checked against the SHA-256 below): through
# libusbK, libusb reaches an ECU on the libusb0 driver FT Manager installs, so FT Manager's driver stays.
$ErrorActionPreference = 'Stop'
$Root = (Resolve-Path "$PSScriptRoot\..\..\..").Path
Set-Location $Root
$Version = (& python -I -c "import sys; sys.path.insert(0, r'$Root\tuner'); import fttune; print(fttune.__version__)").Trim()

$Work = Join-Path ([System.IO.Path]::GetTempPath()) ("fttuner-build-" + [guid]::NewGuid())
New-Item -ItemType Directory -Path $Work | Out-Null
$Wanted = @(
  @{ Url = 'https://github.com/libusb/libusb/releases/download/v1.0.30/libusb-1.0.30.7z';
     Sha = '7fb1dfec805b97983763d7d0ae244320da12add1003d4249c96cc4d586398c79'; Dll = 'VS2022\MS64\dll\libusb-1.0.dll' },
  @{ Url = 'https://github.com/mcuee/libusbk/releases/download/V3.1.0.0/libusbK-3.1.0.0-bin.7z';
     Sha = '38605d8d5a86f408a4b7bec60f6d4a096050eee72f89a63a8d5be125252d3fe7'; Dll = 'libusbK-3.1.0.0-bin\bin\dll\amd64\libusbK.dll' }
)
$Dlls = @()
foreach ($One in $Wanted) {
  $Archive = Join-Path $Work ([System.IO.Path]::GetFileName($One.Url))
  Invoke-WebRequest -Uri $One.Url -OutFile $Archive
  $Sha = (Get-FileHash -Algorithm SHA256 $Archive).Hash.ToLower()
  if ($Sha -ne $One.Sha) { throw "$Archive is not the file expected (SHA-256 $Sha)" }
  $Into = Join-Path $Work ([System.IO.Path]::GetFileNameWithoutExtension($Archive))
  & 7z x $Archive "-o$Into" -y | Out-Null
  if ($LASTEXITCODE -ne 0) { throw "7z could not unpack $Archive" }
  $Dlls += (Join-Path $Into $One.Dll)
}
$env:FTTUNER_LIBUSB = $Dlls -join ';'

Remove-Item -Recurse -Force -ErrorAction SilentlyContinue build\fttuner, dist\fttuner
& python -m PyInstaller --noconfirm --distpath dist --workpath build tuner\packaging\fttuner.spec
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller failed' }
$Iscc = (Get-Command iscc -ErrorAction SilentlyContinue).Source
if (-not $Iscc) { $Iscc = "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe" }
& $Iscc "/DAppVersion=$Version" tuner\packaging\windows\fttuner.iss
if ($LASTEXITCODE -ne 0) { throw 'Inno Setup failed' }
Write-Output "made dist\fttuner-windows-x64-setup.exe (fttuner $Version)"
