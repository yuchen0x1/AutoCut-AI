param(
    [string]$Python = "",
    [string]$Version = ""
)

$ErrorActionPreference = "Stop"
$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot "..")).Path
if (-not $Python) { $Python = Join-Path $root ".venv\Scripts\python.exe" }
# Get-Command 在多 Python（WindowsApps 别名、多个版本）环境里会返回多个应用，
# .Source 直接变成数组，后面 & $Python 就会报「不是可识别的程序」。只取第一个。
$Python = @(Get-Command $Python -CommandType Application -ErrorAction Stop)[0].Source

Push-Location -LiteralPath $root
try {
    # Validate all version sources before using the requested version in a path.
    $versionCheck = @'
import os, re, struct, sys, tomllib
sys.path.insert(0, os.getcwd())  # the snippet runs from temp, keep repo root importable
from pathlib import Path
from autocut import __version__
metadata_version = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
requested = sys.argv[1] or __version__
if not re.fullmatch(r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)", requested):
    raise SystemExit("Package version must be a stable semantic version (major.minor.patch).")
if requested != __version__ or requested != metadata_version:
    raise SystemExit(f"Version mismatch: requested={requested}, app={__version__}, project={metadata_version}")
if sys.platform != "win32" or struct.calcsize("P") != 8:
    raise SystemExit("The windows-x64 package requires a 64-bit Windows Python interpreter.")
print(requested)
'@
    # Windows PowerShell 5.1 drops embedded double quotes when a multi-line string is
    # passed to a native program via -c, which turns the regex above into a syntax error.
    # Writing the snippet to a temp file keeps 5.1 and pwsh 7 behaviour identical.
    $versionScript = Join-Path ([System.IO.Path]::GetTempPath()) "autocut-version-check.py"
    try {
        [System.IO.File]::WriteAllText($versionScript, $versionCheck, [System.Text.UTF8Encoding]::new($false))
        $versionOutput = @(& $Python $versionScript $Version)
    } finally {
        Remove-Item -LiteralPath $versionScript -ErrorAction SilentlyContinue
    }
    if ($LASTEXITCODE -ne 0) { throw "Package version/platform validation failed." }
    $Version = $versionOutput[-1].Trim()
    $dist = Join-Path $root "dist\AutoCut-AI-$Version-windows-x64"
    $work = Join-Path $root "build\pyinstaller"
    New-Item -ItemType Directory -Path $work -Force | Out-Null
    $entryPoint = Join-Path $work "autocut_desktop.py"
    $entrySource = "from autocut.desktop import main`n`nif __name__ == '__main__':`n    raise SystemExit(main())`n"
    [System.IO.File]::WriteAllText($entryPoint, $entrySource, [System.Text.UTF8Encoding]::new($false))
    & $Python -m PyInstaller --noconfirm --clean --onedir --windowed `
        --name "AutoCut AI" `
        --distpath (Join-Path $root "dist") `
        --workpath $work `
        --specpath $work `
        --paths $root `
        --hidden-import autocut.desktop `
        --hidden-import PySide6.QtWidgets `
        --hidden-import PySide6.QtMultimedia `
        --hidden-import PySide6.QtMultimediaWidgets `
        --collect-data pyJianYingDraft `
        --add-data "$root\plugins\strategies.json;plugins" `
        --add-data "$root\plugins\plugin.schema.json;plugins" `
        $entryPoint
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed with exit code $LASTEXITCODE" }
    $built = Join-Path $root "dist\AutoCut AI"
    if (-not (Test-Path -LiteralPath (Join-Path $built "AutoCut AI.exe") -PathType Leaf)) {
        throw "PyInstaller did not produce the expected application executable."
    }
    & $Python (Join-Path $root "scripts\collect_licenses.py") --output (Join-Path $built "third_party_licenses")
    if ($LASTEXITCODE -ne 0) { throw "Third-party license collection failed with exit code $LASTEXITCODE" }
    Copy-Item -LiteralPath README.md -Destination $built
    Copy-Item -LiteralPath LICENSE -Destination $built
    Copy-Item -LiteralPath docs -Destination $built -Recurse -Force
    # A validated fixed child path is the only previous output this script removes.
    if ((Split-Path -Parent $dist) -ne (Join-Path $root "dist")) { throw "Unsafe package destination." }
    if (Test-Path -LiteralPath $dist) { Remove-Item -LiteralPath $dist -Recurse -Force }
    Move-Item -LiteralPath $built -Destination $dist
    Write-Output $dist
}
finally {
    Pop-Location
}
