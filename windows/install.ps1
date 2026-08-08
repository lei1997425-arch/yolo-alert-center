# Windows installer uses ASCII text for Windows PowerShell 5 compatibility.
$ErrorActionPreference = "Stop"
$projectDir = Split-Path -Parent $PSScriptRoot

function Write-Step([string]$message) {
    Write-Host "`n==> $message" -ForegroundColor Cyan
}

function Test-Administrator {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Test-DockerReady {
    cmd.exe /c "docker info >nul 2>nul"
    return ($LASTEXITCODE -eq 0)
}

if (-not (Test-Administrator)) {
    Write-Host "Requesting administrator permission..." -ForegroundColor Yellow
    Start-Process powershell.exe -Verb RunAs -ArgumentList @(
        "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", ('"' + $PSCommandPath + '"')
    )
    exit
}

Write-Step "Checking WSL 2"
$wslReady = $false
try {
    wsl.exe --status | Out-Null
    if ($LASTEXITCODE -eq 0) { $wslReady = $true }
} catch {}
if (-not $wslReady) {
    Write-Host "Installing WSL 2. Windows may require a restart." -ForegroundColor Yellow
    wsl.exe --install --no-distribution
    Write-Host "Restart Windows, then run windows\install.bat again." -ForegroundColor Yellow
    exit
}

Write-Step "Checking Docker Desktop"
if (-not (Get-Command docker.exe -ErrorAction SilentlyContinue)) {
    if (-not (Get-Command winget.exe -ErrorAction SilentlyContinue)) {
        throw "winget was not found. Update Windows App Installer and run this installer again."
    }
    Write-Host "Downloading and installing Docker Desktop. This may take several minutes..." -ForegroundColor Yellow
    winget install --exact --id Docker.DockerDesktop --accept-package-agreements --accept-source-agreements
    $env:Path += ";C:\Program Files\Docker\Docker\resources\bin"
}

if (-not (Test-DockerReady)) {
    $dockerDesktop = "C:\Program Files\Docker\Docker\Docker Desktop.exe"
    if (Test-Path $dockerDesktop) {
        Write-Step "Starting Docker Desktop"
        Start-Process $dockerDesktop
    }
    Write-Host "Waiting for Docker Desktop. Complete its first-run prompts if shown." -ForegroundColor Yellow
    $ready = $false
    for ($i = 0; $i -lt 120; $i++) {
        Start-Sleep -Seconds 2
        if (Test-DockerReady) { $ready = $true; break }
    }
    if (-not $ready) {
        throw "Docker Desktop is not ready. Complete first-run setup or restart Windows, then try again."
    }
}

Write-Step "Creating the local data folder"
New-Item -ItemType Directory -Force -Path (Join-Path $projectDir "data\snapshots") | Out-Null

Write-Step "Detecting NVIDIA GPU and Docker CUDA support"
$gpuEnabled = $false
$nvidiaSmi = Get-Command nvidia-smi.exe -ErrorAction SilentlyContinue
if ($nvidiaSmi) {
    & nvidia-smi.exe | Out-Null
    if ($LASTEXITCODE -eq 0) {
        Write-Host "NVIDIA GPU detected. Testing Docker GPU access..." -ForegroundColor Green
        try {
            docker run --rm --gpus all nvidia/cuda:12.6.3-base-ubuntu24.04 nvidia-smi | Out-Null
            if ($LASTEXITCODE -eq 0) { $gpuEnabled = $true }
        } catch {}
    }
}

$gpuMarker = Join-Path $PSScriptRoot "gpu.enabled"
if ($gpuEnabled) {
    Set-Content -Path $gpuMarker -Value "CUDA 12.6" -Encoding ASCII
    $composeArgs = @("-f", "docker-compose.yml", "-f", "docker-compose.gpu.yml")
    Write-Host "CUDA is available. CUDA PyTorch and NVIDIA acceleration will be enabled." -ForegroundColor Green
} else {
    Remove-Item $gpuMarker -Force -ErrorAction SilentlyContinue
    $composeArgs = @("-f", "docker-compose.yml")
    Write-Host "Docker NVIDIA GPU is unavailable. The CPU build will be installed automatically." -ForegroundColor Yellow
}

Write-Step "Building and starting YOLO Alert Center"
Push-Location $projectDir
try {
    docker compose @composeArgs up -d --build
} finally {
    Pop-Location
}

Write-Step "Checking the inference device"
Push-Location $projectDir
try {
    $deviceResult = docker compose @composeArgs exec -T yolo-alert python -c "import torch; print('CUDA' if torch.cuda.is_available() else 'CPU')"
    Write-Host "Inference device: $deviceResult" -ForegroundColor Green
    if ($gpuEnabled -and ($deviceResult -notmatch "CUDA")) {
        Write-Host "Warning: NVIDIA was detected but CUDA is unavailable in the container. Update the NVIDIA driver and Docker Desktop." -ForegroundColor Yellow
    }
} finally {
    Pop-Location
}

Write-Step "Configuring Windows Firewall"
$ruleName = "YOLO Alert Center 8878"
if (-not (Get-NetFirewallRule -DisplayName $ruleName -ErrorAction SilentlyContinue)) {
    New-NetFirewallRule -DisplayName $ruleName -Direction Inbound -Action Allow -Protocol TCP -LocalPort 8878 | Out-Null
}

Write-Step "Waiting for the web service"
$online = $false
for ($i = 0; $i -lt 90; $i++) {
    try {
        $response = Invoke-WebRequest -UseBasicParsing -Uri "http://127.0.0.1:8878/" -TimeoutSec 3
        if ($response.StatusCode -eq 200) { $online = $true; break }
    } catch {}
    Start-Sleep -Seconds 2
}
if (-not $online) {
    Write-Host "Startup is taking longer than expected. Run windows\logs.bat to inspect progress." -ForegroundColor Yellow
    exit
}

Write-Host "`nInstallation completed: http://127.0.0.1:8878" -ForegroundColor Green
Start-Process "http://127.0.0.1:8878"
