# 贡献指南 / Contributing

感谢你帮助改进 YOLO 告警中心。Thank you for helping improve YOLO Alert Center.

## 提交问题 / Reporting issues

请提供：操作系统、CPU/GPU、摄像头或录像机品牌型号、编码格式、分辨率、帧率、复现步骤和脱敏日志。请说明问题属于预览、识别、截图、历史录像还是 Telegram。

Please include the OS, CPU/GPU, camera or NVR model, codec, resolution, frame rate, reproduction steps, and sanitized logs. State whether the issue affects preview, inference, snapshots, historical playback, or Telegram.

绝对不要提交摄像头密码、Telegram Token、`data/`、真实私人监控画面或可识别个人的信息。

Never submit camera passwords, Telegram tokens, the `data/` folder, private surveillance footage, or personally identifiable information.

## 画质与识别优化 / Quality and detection work

优化提交最好同时报告修改前后的数据：

- 端到端延迟和预览 FPS
- CPU、GPU、内存与显存占用
- 测试视频数量、目标数量、召回率和误报数
- 编码格式、码率、分辨率、关键帧间隔
- 白天、夜间、逆光、雨天和高速移动场景

Quality-related pull requests should report before/after latency, preview FPS, CPU/GPU/RAM/VRAM use, dataset size, recall and false-alert count, codec, bitrate, resolution, keyframe interval, and relevant scene conditions.

## Pull Request

1. 从 `main` 创建功能分支。
2. 只提交与本次修改有关的文件。
3. 确保 Python 可编译、前端 JavaScript 可解析、Docker Compose 配置有效。
4. 在说明中写明原因、修改内容、验证方法、风险和回退方式。
5. 新功能应同步更新中英文 README。

Create a feature branch from `main`, keep the change focused, run the available Python/JavaScript/Compose checks, explain the reason and validation, and update both README languages for user-facing changes.
