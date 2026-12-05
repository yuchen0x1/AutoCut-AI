param(
    [switch]$WithSpeech,
    [switch]$WithJianying,
    [switch]$Development,
    [string]$Python = "",
    [string]$Environment = ".venv"
)

$ErrorActionPreference = "Stop"
$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot "..")).Path
Push-Location -LiteralPath $root
try {
    if (-not $Python) {
        $Python = Join-Path $root "$Environment\Scripts\python.exe"
        if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) {
            $launcher = Get-Command py -CommandType Application -ErrorAction Stop
            & $launcher.Source -3.13 -m venv $Environment
            if ($LASTEXITCODE -ne 0) { throw "Could not create the Python 3.13 virtual environment." }
        }
    }
    $Python = (Resolve-Path -LiteralPath $Python).Path

    $extras = @()
    if ($WithSpeech) { $extras += "speech" }
    if ($WithJianying) { $extras += "jianying" }
    if ($Development) { $extras += "dev" }
    $specification = "."
    if ($extras.Count -gt 0) { $specification = ".[" + ($extras -join ",") + "]" }

    & $Python -m pip install --upgrade pip
    if ($LASTEXITCODE -ne 0) { throw "pip upgrade failed." }
    & $Python -m pip install -e $specification
    if ($LASTEXITCODE -ne 0) { throw "AutoCut AI dependency installation failed." }
    & $Python -m pip check
    if ($LASTEXITCODE -ne 0) { throw "The Python environment has dependency conflicts." }

    foreach ($toolName in @("ffmpeg", "ffprobe")) {
        $tool = Get-Command $toolName -CommandType Application -ErrorAction SilentlyContinue
        if ($tool) {
            Write-Output "$toolName`: $($tool.Source)"
        } else {
            Write-Warning "$toolName is not available on PATH. Install FFmpeg separately before importing or exporting media."
        }
    }
    Write-Output "Python environment ready: $Python"
    Write-Output "Launch with: `"$Python`" -m autocut.desktop"
}
finally {
    Pop-Location
}
