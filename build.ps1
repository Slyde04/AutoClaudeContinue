$ErrorActionPreference = "Stop"

Set-Location -LiteralPath $PSScriptRoot

# 1. Package the Python worker as the Tauri sidecar.
powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot "build-backend.ps1")
if ($LASTEXITCODE -ne 0) { throw "The backend sidecar build failed" }

# 2. Build the Rust shell and the NSIS installer.
npm install
if ($LASTEXITCODE -ne 0) { throw "npm install failed" }

npm run build
if ($LASTEXITCODE -ne 0) { throw "Tauri build failed" }

$installer = Join-Path $PSScriptRoot "src-tauri\target\release\bundle\nsis"

# 3. Assemble a portable distribution that does not need the installer.
$package = Get-Content (Join-Path $PSScriptRoot "package.json") -Raw | ConvertFrom-Json
$version = $package.version
$portableName = "AutoClaudeContinue-$version-portable"
$portableDir = Join-Path $PSScriptRoot "dist\$portableName"
$portableZip = Join-Path $PSScriptRoot "dist\$portableName.zip"
$releaseExe = Join-Path $PSScriptRoot "src-tauri\target\release\autoclaudecontinue.exe"
$sidecarExe = Join-Path $PSScriptRoot "src-tauri\binaries\acc-backend-x86_64-pc-windows-msvc.exe"

foreach ($file in @($releaseExe, $sidecarExe)) {
    if (-not (Test-Path -LiteralPath $file)) {
        throw "The build did not produce $file"
    }
}

if (Test-Path -LiteralPath $portableDir) {
    Remove-Item -LiteralPath $portableDir -Recurse -Force
}
if (Test-Path -LiteralPath $portableZip) {
    Remove-Item -LiteralPath $portableZip -Force
}
New-Item -ItemType Directory -Force -Path $portableDir | Out-Null

Copy-Item -LiteralPath $releaseExe -Destination (Join-Path $portableDir "AutoClaudeContinue.exe")
Copy-Item -LiteralPath $sidecarExe -Destination (Join-Path $portableDir "acc-backend.exe")
Copy-Item -LiteralPath (Join-Path $PSScriptRoot "LICENSE.txt") -Destination $portableDir
Copy-Item -LiteralPath (Join-Path $PSScriptRoot "README.md") -Destination $portableDir

$portableReadme = @"
AutoClaudeContinue $version - portable build

Run AutoClaudeContinue.exe. No installation is required.

Requirements:
- Windows 10 or Windows 11 with the WebView2 runtime
- Claude Desktop and/or the ChatGPT desktop app
- Windows Terminal when using a terminal target

Settings and logs are stored in %APPDATA%\AutoClaudeContinue. To remove the
app completely, quit it from the tray, turn off Start with Windows, then delete
that folder.

See README.md for usage and LICENSE.txt for the license.
"@
Set-Content -LiteralPath (Join-Path $portableDir "PORTABLE.txt") -Value $portableReadme -Encoding utf8

Compress-Archive -Path $portableDir -DestinationPath $portableZip -CompressionLevel Optimal

Write-Host ""
Write-Host "Built the AutoClaudeContinue installer under:"
Write-Host "  $installer"
Write-Host ""
Write-Host "Built the portable distribution:"
Write-Host "  $portableDir"
Write-Host "  $portableZip"
