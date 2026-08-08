# YOLO 告警中心

[English](README.en.md) · 中文

一个可自行部署的多通道视频识别与告警服务。它可以连接海康摄像头或硬盘录像机，在本地使用 YOLO 识别人和车辆，并按时间段通过 Telegram 发送文字、截图和短视频。

> 这是社区开源项目，不替代专业安防系统。部署者应遵守当地隐私、监控和数据保存法律。

## 主要功能

- 摄像头和硬盘录像机设备管理，支持扫描录像机子通道
- 单画面、四画面、九画面实时预览和高清放大
- 每个通道独立选择模型、置信度、识别码流和告警规则
- 人员与车辆告警，支持跨夜时段、星期、持续时间和冷却间隔
- Telegram 文字、高清图片、历史录像或“文字＋图片＋短视频”
- 从录像机历史主码流提取告警前后视频，失败时使用识别瞬间截图兜底
- macOS MPS、Windows NVIDIA CUDA 和 CPU 自动回退
- 密码与 Telegram Token 在本地加密保存，网页接口不返回明文

## 一键部署

### macOS（Apple Silicon 推荐）

1. 下载并解压 macOS 发布包。
2. 双击 `install-macos.command`。
3. 首次运行可能要求安装 Python 3.12，完成后自动打开：<http://127.0.0.1:8878>

后续启动双击 `start-macos.command`，停止双击 `stop-macos.command`。Apple Silicon 会自动使用 MPS。

### Windows 10/11

1. 下载并完整解压 Windows 发布包。
2. 双击 `windows\install.bat` 并接受管理员权限。
3. 安装程序会自动配置 WSL 2 和 Docker Desktop。
4. 检测到可用 NVIDIA 显卡时自动启用 CUDA；否则使用 CPU。
5. 完成后自动打开：<http://127.0.0.1:8878>

若 Windows 要求重启，请重启后再次运行 `install.bat`。

### Docker / Linux

```bash
docker compose up -d --build
```

NVIDIA GPU：

```bash
docker compose -f docker-compose.yml -f docker-compose.gpu.yml up -d --build
```

## 第一次使用

1. 在“设备管理”添加独立摄像头或硬盘录像机。
2. 输入 IP、RTSP 端口、用户名和密码；密码只保存在本机加密配置中。
3. 为录像机选择需要识别的通道。
4. 在“实时预览”选择模型、置信度、人员/车辆告警和告警时段。
5. 在“Telegram”填写 Bot Token 与 Chat ID，先发送测试消息。
6. 建议先使用子码流识别；告警截图和录像从录像机历史高清主码流提取。

海康常用地址：独立摄像头主/子码流为 `101/102`；录像机通道 2 主/子码流为 `201/202`。其他品牌可使用自定义 RTSP 模板。

## 数据与安全

运行数据保存在 `data/`，该目录已被 Git 忽略：

- `config.enc`：加密配置
- `secret.key`：本机解密密钥
- `events.jsonl`：告警记录
- `snapshots/`：告警截图和录像

不要公开 `data/`。迁移时必须同时复制 `config.enc` 与 `secret.key`。

## 我们希望社区帮助优化

当前最需要共同改进的是：

- H.264/H.265 历史流关键帧处理，减少灰屏、花屏和时间错位
- 多通道低延迟预览，避免重复解码并降低 CPU/GPU/内存占用
- 夜间、逆光、雨雪和高速车辆场景的识别准确率
- 可配置 ROI、越线、方向、停留和目标追踪，减少无效告警
- ONVIF 通道发现与更多品牌录像机兼容
- 使用 TensorRT、OpenVINO、Core ML 或批量推理提升性能
- 建立可复现的画质、延迟、召回率和误报率测试

欢迎提交 Issue，附上已脱敏的设备类型、编码、分辨率、帧率、错误日志和复现步骤；也欢迎提交 Pull Request。请勿上传真实密码、Token 或含隐私的监控录像。

## 开源许可

本项目使用 [GNU AGPL-3.0](LICENSE)。本项目调用 [Ultralytics YOLO](https://github.com/ultralytics/ultralytics)，其开源版本同样采用 AGPL-3.0。商业闭源部署者应自行确认 Ultralytics Enterprise License 等许可要求。

详见 [贡献指南](CONTRIBUTING.md) 和 [英文说明](README.en.md)。
