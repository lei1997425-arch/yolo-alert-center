# YOLO Alert Center

English · [中文](README.md)

A self-hosted multi-channel video detection and alert service. It connects to Hikvision cameras or NVRs, detects people and vehicles locally with YOLO, and sends scheduled Telegram alerts with text, snapshots, and short clips.

> This is a community project, not a replacement for a certified security system. Deployers are responsible for complying with local privacy, surveillance, and data-retention laws.

## Features

- Camera and NVR management with optional NVR channel discovery
- 1, 4, and 9 channel live views with HD zoom
- Per-channel model, confidence, stream, schedule, and alert settings
- Person and vehicle alerts with overnight schedules, weekdays, hold time, and cooldown
- Telegram text, HD photo, historical clip, or text + photo + clip delivery
- NVR historical-main-stream extraction with detection-frame fallback
- macOS MPS, Windows NVIDIA CUDA, and automatic CPU fallback
- Local encrypted storage for camera passwords and Telegram bot tokens

## One-click deployment

### macOS (Apple Silicon recommended)

1. Download and extract the macOS release package.
2. Double-click `install-macos.command`.
3. The installer configures Python 3.12 and opens <http://127.0.0.1:8878>.

Use `start-macos.command` and `stop-macos.command` afterward. Apple Silicon automatically uses MPS.

### Windows 10/11

1. Download and fully extract the Windows release package.
2. Double-click `windows\install.bat` and accept administrator access.
3. The installer configures WSL 2 and Docker Desktop.
4. NVIDIA CUDA is enabled automatically when supported; otherwise it falls back to CPU.
5. Open <http://127.0.0.1:8878>.

If Windows requests a restart, restart it and run `install.bat` again.

### Docker / Linux

```bash
docker compose up -d --build
```

NVIDIA GPU:

```bash
docker compose -f docker-compose.yml -f docker-compose.gpu.yml up -d --build
```

## First-time setup

1. Add a camera or NVR under Device Management.
2. Enter its IP, RTSP port, username, and password. Secrets remain encrypted locally.
3. Select the NVR channels that should be monitored.
4. Configure the model, confidence, stream, alert types, and schedule in Live View.
5. Enter the Telegram Bot Token and Chat ID, then send a test message.
6. Start with the substream for detection; HD alert media can be extracted from NVR history.

Common Hikvision paths use `101/102` for a standalone camera main/substream and `201/202` for NVR channel 2. Other brands can use a custom RTSP template.

## Data and security

Runtime data is stored under the Git-ignored `data/` directory:

- `config.enc`: encrypted configuration
- `secret.key`: local decryption key
- `events.jsonl`: alert history
- `snapshots/`: alert images and clips

Never publish `data/`. Copy `config.enc` and `secret.key` together when migrating.

## Help us improve image quality and detection

Community contributions are especially welcome for:

- Reliable H.264/H.265 historical keyframe handling without grey or corrupt frames
- Low-latency multi-channel preview with shared decoding and lower resource use
- Better accuracy for night, glare, rain, and fast-moving vehicle scenes
- Configurable ROI, line crossing, direction, dwell time, and tracking
- ONVIF discovery and support for additional NVR vendors
- TensorRT, OpenVINO, Core ML, and batched inference acceleration
- Reproducible benchmarks for quality, latency, recall, and false-alert rate

Please open an Issue with sanitized device type, codec, resolution, frame rate, logs, and reproduction steps, or submit a Pull Request. Never upload passwords, tokens, or private surveillance footage.

## License

Licensed under [GNU AGPL-3.0](LICENSE). This project uses [Ultralytics YOLO](https://github.com/ultralytics/ultralytics), whose open-source distribution is also licensed under AGPL-3.0. Closed-source commercial deployments should review the relevant Ultralytics Enterprise License requirements.

See [CONTRIBUTING.md](CONTRIBUTING.md) for contribution guidelines.
