param(
    [string]$Python = ".\.venv\Scripts\python.exe",
    [string]$Version = "0.1.0"
)

$ErrorActionPreference = "Stop"
$root = (Get-Location).Path
$dist = Join-Path $root "dist\AutoCut-AI-$Version-windows-x64"
if (Test-Path -LiteralPath $dist) { Remove-Item -LiteralPath $dist -Recurse -Force }
& $Python -m PyInstaller --noconfirm --clean --onedir --windowed `
    --name "AutoCut AI" `
    --distpath (Join-Path $root "dist") `
    --workpath (Join-Path $root "build\pyinstaller") `
    --paths $root `
    --collect-all PySide6 `
    --hidden-import autocut.desktop `
    autocut\desktop.py
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed with exit code $LASTEXITCODE" }
$built = Join-Path $root "dist\AutoCut AI"
if (Test-Path -LiteralPath $built) { Move-Item -LiteralPath $built -Destination $dist }
Copy-Item -LiteralPath README.md -Destination $dist
Copy-Item -LiteralPath LICENSE -Destination $dist -ErrorAction SilentlyContinue
Copy-Item -LiteralPath docs -Destination $dist -Recurse
Write-Output $dist
