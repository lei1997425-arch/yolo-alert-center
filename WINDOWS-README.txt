YOLO Alert Center - Windows Installation
========================================

Installation:
1. Extract the complete ZIP file.
2. Open the windows folder and double-click install.bat.
3. Accept the administrator permission request.
4. If Windows asks for a restart after installing WSL or Docker Desktop,
   restart Windows and run install.bat again.
5. The website opens automatically at http://127.0.0.1:8878

Commands:
- windows\install.bat   Install, detect NVIDIA CUDA, and start
- windows\start.bat     Start service and open the website
- windows\stop.bat      Stop service temporarily
- windows\logs.bat      Show service logs
- windows\uninstall.bat Remove containers but preserve the data folder

The web interface and installer messages are displayed in Chinese.
The package uses English file names to prevent ZIP extraction encoding issues.

GPU mode:
- NVIDIA GPU and Docker GPU support are detected automatically.
- CUDA 12.6 PyTorch is installed when available.
- The installer automatically falls back to CPU when CUDA is unavailable.

Local address: http://127.0.0.1:8878
LAN address:   http://WINDOWS-IP:8878
