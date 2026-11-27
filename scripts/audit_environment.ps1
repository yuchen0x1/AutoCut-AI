param(
    [switch]$TestEncoders,
    [switch]$TestNetwork,
    [string]$PythonExecutable = 'python'
)

$ErrorActionPreference = 'Stop'

function Get-ToolInfo {
    param([string]$Name, [string[]]$VersionArguments = @('--version'))
    $command = Get-Command $Name -ErrorAction SilentlyContinue
    if (-not $command) { return [ordered]@{ available = $false } }
    $version = $null
    if ($VersionArguments.Count -gt 0) {
        try { $version = @(& $command.Source @VersionArguments 2>&1)[0].ToString() } catch { }
    }
    return [ordered]@{ available = $true; version = $version }
}

$cpu = @(Get-CimInstance Win32_Processor | Select-Object Name, NumberOfCores, NumberOfLogicalProcessors)
$computer = Get-CimInstance Win32_ComputerSystem
$os = Get-CimInstance Win32_OperatingSystem
$volumes = @(Get-Volume | Where-Object DriveLetter | ForEach-Object {
    [ordered]@{
        drive = "$($_.DriveLetter):"
        filesystem = $_.FileSystem
        total_gib = [math]::Round($_.Size / 1GB, 2)
        free_gib = [math]::Round($_.SizeRemaining / 1GB, 2)
        health = $_.HealthStatus.ToString()
    }
})
$gpu = @(Get-CimInstance Win32_VideoController | Select-Object Name, DriverVersion)
$nvidia = $null
if (Get-Command nvidia-smi -ErrorAction SilentlyContinue) {
    try {
        $nvidia = @(& nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader 2>$null)
    } catch { }
}

$modules = @()
$pythonCommand = Get-Command $PythonExecutable -ErrorAction SilentlyContinue
if ($pythonCommand) {
    $pythonProbe = @'
import importlib.util, json, socket
names = ['torch','torch_directml','onnxruntime','faster_whisper','whisper','cv2','scenedetect','pyannote','PySide6','fastapi','uvicorn','mcp','pywinauto','uiautomation','psutil','pytest','PyInstaller']
modules = {}
for name in names:
    try:
        modules[name] = importlib.util.find_spec(name) is not None
    except (ImportError, ValueError, ModuleNotFoundError):
        modules[name] = False
with socket.socket() as connection:
    connection.bind(('127.0.0.1', 0))
    loopback = True
print(json.dumps({'modules': modules, 'loopback_bind': loopback}))
'@
    try { $modules = (& $PythonExecutable -c $pythonProbe | ConvertFrom-Json) } catch { $modules = @{ error = $_.Exception.GetType().Name } }
}

$encoders = @()
$ffmpeg = Get-Command ffmpeg -ErrorAction SilentlyContinue
if ($ffmpeg) {
    $advertised = (& $ffmpeg.Source -hide_banner -encoders 2>&1) -join "`n"
    foreach ($name in @('libx264', 'h264_nvenc', 'hevc_nvenc', 'av1_nvenc', 'h264_amf', 'h264_qsv')) {
        $item = [ordered]@{ name = $name; advertised = ($advertised -match "(?m)^\s*V\S*\s+$name\s"); tested = $false }
        if ($TestEncoders -and $item.advertised) {
            $diagnostic = @(& $ffmpeg.Source -hide_banner -loglevel error -f lavfi -i 'testsrc2=size=320x180:rate=24' -t 0.25 -an -c:v $name -f null - 2>&1)
            $item.tested = $true
            $item.exit_code = $LASTEXITCODE
            $item.available = ($LASTEXITCODE -eq 0)
            if (-not $item.available) { $item.diagnostic = ($diagnostic | Select-Object -First 3) -join "`n" }
        }
        $encoders += $item
    }
}

$uia = $false
try {
    Add-Type -AssemblyName UIAutomationClient
    Add-Type -AssemblyName UIAutomationTypes
    $uia = ($null -ne [System.Windows.Automation.AutomationElement]::RootElement)
} catch { }
$directml = Join-Path $env:WINDIR 'System32\DirectML.dll'
$modelRoot = $env:OLLAMA_MODELS
if (-not $modelRoot) { $modelRoot = Join-Path $env:USERPROFILE '.ollama\models' }
$manifestRoot = Join-Path $modelRoot 'manifests'
$modelCount = 0
if (Test-Path -LiteralPath $manifestRoot) {
    $modelCount = @(Get-ChildItem -LiteralPath $manifestRoot -File -Recurse -ErrorAction SilentlyContinue).Count
}
$codexRoot = $env:CODEX_HOME
if (-not $codexRoot) { $codexRoot = Join-Path $env:USERPROFILE '.codex' }
$apiEnvironmentNames = @(Get-ChildItem Env: | Where-Object { $_.Name -match '(?i)OPENAI|ANTHROPIC|GEMINI|DASHSCOPE|API_KEY|HF_TOKEN' } | Select-Object -ExpandProperty Name)
$network = @()
if ($TestNetwork) {
    foreach ($uri in @('https://github.com', 'https://api.github.com', 'https://raw.githubusercontent.com', 'https://pypi.org/simple/')) {
        try {
            $response = Invoke-WebRequest -Uri $uri -Method Head -TimeoutSec 15 -SkipHttpErrorCheck
            $network += [ordered]@{ endpoint = $uri; status = [int]$response.StatusCode }
        } catch { $network += [ordered]@{ endpoint = $uri; error_type = $_.Exception.GetType().Name } }
    }
}

[ordered]@{
    generated_at = (Get-Date).ToString('o')
    scope = 'Read-only hardware/runtime audit; no credentials or configuration contents read; no media written.'
    operating_system = [ordered]@{ name = $os.Caption; version = $os.Version; architecture = $os.OSArchitecture }
    cpu = $cpu
    memory = [ordered]@{ total_gib = [math]::Round($computer.TotalPhysicalMemory / 1GB, 2); free_gib = [math]::Round($os.FreePhysicalMemory / 1MB, 2) }
    volumes = $volumes
    gpu = $gpu
    nvidia_smi = $nvidia
    cuda_toolkit_command_present = [bool](Get-Command nvcc -ErrorAction SilentlyContinue)
    directml = [ordered]@{ system_dll_present = (Test-Path -LiteralPath $directml); inference_tested = $false }
    tools = [ordered]@{
        python = (Get-ToolInfo $PythonExecutable)
        node = (Get-ToolInfo node)
        npm = (Get-ToolInfo npm)
        git = (Get-ToolInfo git)
        ffmpeg = (Get-ToolInfo ffmpeg @('-version'))
        ffprobe = (Get-ToolInfo ffprobe @('-version'))
        uv = (Get-ToolInfo uv)
        ollama_launcher_present = [bool](Get-Command ollama -ErrorAction SilentlyContinue)
    }
    python_capabilities = $modules
    encoders = $encoders
    windows_uia_root_accessible = $uia
    local_ai = [ordered]@{ ollama_manifest_count = $modelCount; inference_tested = $false }
    codex = [ordered]@{ config_detected = (Test-Path -LiteralPath (Join-Path $codexRoot 'config.toml')); configuration_contents_read = $false }
    api_environment_variable_names = $apiEnvironmentNames
    secret_values_included = $false
    network = $network
} | ConvertTo-Json -Depth 8
