import io
import json
import os
import signal
import subprocess
import sys
import threading
import time
import uuid
import urllib.error
import urllib.parse
import urllib.request
from collections import deque
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp|timeout;5000000")

import cv2
import numpy as np
import psutil
import torch
from flask import Flask, Response, jsonify, render_template, request, send_from_directory
from ultralytics import YOLO

from config_store import DATA, load, public_config, save

ROOT = Path(__file__).resolve().parent
SNAPSHOTS = DATA / "snapshots"
EVENTS = DATA / "events.jsonl"
SNAPSHOTS.mkdir(parents=True, exist_ok=True)
app = Flask(__name__)
PROCESS = psutil.Process()
psutil.cpu_percent(interval=None)
PROCESS.cpu_percent(interval=None)


@app.after_request
def disable_dynamic_cache(response):
    if request.path == "/" or request.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"
    return response
config = load()
config_lock = threading.RLock()
model_lock = threading.Lock()
inference_lock = threading.Lock()
preview_lock = threading.Lock()
models = {}
workers = {}
preview_workers = {}
preview_consumers = {}
runtime = {}
running = True
DEVICE = "mps" if torch.backends.mps.is_available() else ("cuda" if torch.cuda.is_available() else "cpu")
MODEL_OPTIONS = {
    "yolo26n": {"name": "YOLO26n（最快）", "path": "yolo26n.pt"},
    "yolo26s": {"name": "YOLO26s（更准确）", "path": "yolo26s.pt"},
    "yolo11n": {"name": "YOLO11n（兼容）", "path": "yolo11n.pt"},
}


def source_url(source, stream_override=None):
    device = config["devices"][source["device_id"]]
    user = urllib.parse.quote(device["username"], safe="")
    password = urllib.parse.quote(device["password"], safe="")
    stream = stream_override or source.get("stream", "02")
    if device.get("rtsp_template"):
        return device["rtsp_template"].format(user=user, password=password, ip=device["ip"],
                                               channel=source.get("channel", 1), stream=stream)
    code = ("101" if stream == "01" else "102") if device["type"] == "camera" else f'{int(source.get("channel", 1))}{stream}'
    return f"rtsp://{user}:{password}@{device['ip']}:{device.get('port', 554)}/Streaming/Channels/{code}"


def nvr_utc_time(value):
    """Hikvision playback URLs ending in Z require a real UTC timestamp."""
    if value.tzinfo is None:
        value = value.astimezone()
    return value.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def check_rtsp(url, timeout=12):
    script = "import cv2,sys; c=cv2.VideoCapture(sys.stdin.readline().strip(),cv2.CAP_FFMPEG); ok,f=c.read(); c.release(); raise SystemExit(0 if ok else 2)"
    try:
        result = subprocess.run([sys.executable, "-c", script], input=url + "\n", text=True,
                                capture_output=True, timeout=timeout)
        return result.returncode == 0, "" if result.returncode == 0 else "读取不到视频，请检查通道、RTSP权限和编码"
    except subprocess.TimeoutExpired:
        return False, "连接超时，请检查IP、端口和网络"


def new_source(device_id, name, channel=1, stream="02"):
    return {"name": name, "device_id": device_id, "channel": max(1, int(channel)), "stream": stream,
            "enabled": True, "model": "yolo26n", "confidence": .6, "imgsz": 640, "interval": .5,
            "alert": {"enabled": False, "vehicle_enabled": False, "vehicle_confidence": .3,
                      "vehicle_min_area": 1.0, "media_mode": "photo",
                      "video_before": 5, "video_after": 10,
                      "days": [0, 1, 2, 3, 4, 5, 6], "start": "22:00", "end": "08:00",
                      "hold_seconds": 2, "vehicle_hold_seconds": 0,
                      "cooldown_minutes": 5}}


def scan_nvr_channels(device_id, maximum):
    device = config["devices"][device_id]
    maximum = max(1, min(64, int(maximum)))
    found = []

    def probe(channel):
        candidate = new_source(device_id, "", channel, "02")
        ok, _ = check_rtsp(source_url(candidate), timeout=8)
        return channel if ok else None

    with ThreadPoolExecutor(max_workers=min(6, maximum)) as pool:
        futures = [pool.submit(probe, channel) for channel in range(1, maximum + 1)]
        for future in as_completed(futures):
            channel = future.result()
            if channel is not None:
                found.append(channel)
    created = []
    for channel in sorted(found):
        source_id = uuid.uuid4().hex[:10]
        config["sources"][source_id] = new_source(device_id, f"{device['name']} - 通道{channel}", channel, "02")
        created.append(source_id)
    return created


def get_model(model_id):
    option = MODEL_OPTIONS.get(model_id, MODEL_OPTIONS["yolo26n"])
    with model_lock:
        if model_id not in models:
            models[model_id] = YOLO(option["path"])
        return models[model_id]


def schedule_active(rule, now=None):
    if not rule.get("enabled"):
        return False
    tz = ZoneInfo(config.get("settings", {}).get("timezone", "America/Santiago"))
    now = now or datetime.now(tz)
    days = rule.get("days", [0, 1, 2, 3, 4, 5, 6])
    start = rule.get("start", "00:00")
    end = rule.get("end", "23:59")
    current = now.strftime("%H:%M")
    if start <= end:
        return now.weekday() in days and start <= current <= end
    if current >= start:
        return now.weekday() in days
    return (now.weekday() - 1) % 7 in days and current <= end


def telegram_send(text, snapshot=None, video=None):
    tg = config.get("telegram", {})
    if not tg.get("enabled") or not tg.get("bot_token") or not tg.get("chat_id"):
        return False, "Telegram尚未启用"
    token = str(tg["bot_token"]).strip()
    # Allow users to paste either the raw token, "bot<token>", or the full API URL.
    if "api.telegram.org/bot" in token:
        token = token.split("api.telegram.org/bot", 1)[1].split("/", 1)[0]
    elif token.lower().startswith("bot"):
        token = token[3:]
    base = f"https://api.telegram.org/bot{token}"
    try:
        if snapshot or video:
            boundary = uuid.uuid4().hex
            media_path = Path(video or snapshot)
            media = media_path.read_bytes()
            field = "video" if video else "photo"
            mime = "video/mp4" if video else "image/jpeg"
            filename = "alert.mp4" if video else "alert.jpg"
            parts = []
            for name, value in (("chat_id", tg["chat_id"]), ("caption", text)):
                parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}\r\n".encode())
            parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{field}\"; filename=\"{filename}\"\r\nContent-Type: {mime}\r\n\r\n".encode() + media + b"\r\n")
            body = b"".join(parts) + f"--{boundary}--\r\n".encode()
            method = "/sendVideo" if video else "/sendPhoto"
            req = urllib.request.Request(base + method, body, {"Content-Type": f"multipart/form-data; boundary={boundary}"})
        else:
            body = urllib.parse.urlencode({"chat_id": tg["chat_id"], "text": text}).encode()
            req = urllib.request.Request(base + "/sendMessage", body)
        with urllib.request.urlopen(req, timeout=90 if video else 15) as response:
            return response.status == 200, ""
    except urllib.error.HTTPError as exc:
        try:
            detail = json.loads(exc.read().decode("utf-8")).get("description", "")
        except (ValueError, UnicodeDecodeError):
            detail = ""
        if exc.code == 404:
            return False, "Bot Token 无效或已被撤销，请重新填写 BotFather 提供的新令牌"
        if exc.code == 400 and "chat not found" in detail.lower():
            return False, "找不到 Chat ID，请先向机器人发送 /start，并检查 Chat ID"
        if exc.code == 403:
            return False, "机器人无法发送消息，请确认没有屏蔽机器人"
        return False, f"Telegram 返回 {exc.code}：{detail or exc.reason}"
    except (OSError, urllib.error.URLError) as exc:
        return False, f"无法连接 Telegram：{exc}"


def record_event(source_id, kind, message, image=None):
    event = {"id": uuid.uuid4().hex[:12], "time": datetime.now().astimezone().isoformat(timespec="seconds"),
             "source_id": source_id, "kind": kind, "message": message, "image": image}
    with open(EVENTS, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(event, ensure_ascii=False) + "\n")
    return event


def recent_events(limit=100):
    if not EVENTS.exists():
        return []
    lines = EVENTS.read_text(encoding="utf-8").splitlines()[-limit:]
    return [json.loads(line) for line in reversed(lines) if line.strip()]


def create_and_send_alert_video(source_id, timed_frames, message, record=True):
    """Encode buffered JPEG frames to H.264 MP4, then deliver without blocking detection."""
    if len(timed_frames) < 2:
        runtime.setdefault(source_id, {})["alert_result"] = "视频帧不足，未发送"
        return
    decoded = [cv2.imdecode(np.frombuffer(frame, dtype=np.uint8), cv2.IMREAD_COLOR)
               for _, frame in timed_frames]
    decoded = [frame for frame in decoded if frame is not None]
    if len(decoded) < 2:
        return
    duration = max(.5, timed_frames[-1][0] - timed_frames[0][0])
    fps = max(1, min(12, round(len(decoded) / duration)))
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    draft = SNAPSHOTS / f"{source_id}-video-{stamp}-draft.mp4"
    final = SNAPSHOTS / f"{source_id}-video-{stamp}.mp4"
    height, width = decoded[0].shape[:2]
    writer = cv2.VideoWriter(str(draft), cv2.VideoWriter_fourcc(*"mp4v"), fps, (width, height))
    for frame in decoded:
        if frame.shape[:2] != (height, width):
            frame = cv2.resize(frame, (width, height))
        writer.write(frame)
    writer.release()
    try:
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(draft),
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
                        str(final)], check=True, timeout=120)
        sent, error = telegram_send(message, video=final)
        if record:
            record_event(source_id, "video", message, final.name)
        runtime.setdefault(source_id, {})["alert_result"] = "视频已发送" if sent else f"视频发送失败（{error}）"
    except (OSError, subprocess.SubprocessError) as exc:
        runtime.setdefault(source_id, {})["alert_result"] = f"视频生成失败：{str(exc)[:60]}"
    finally:
        draft.unlink(missing_ok=True)


def record_and_send_test_video(source_id, seconds, message):
    frames = []
    deadline = time.time() + seconds
    previous = None
    while time.time() < deadline:
        frame = runtime.get(source_id, {}).get("alert_frame") or runtime.get(source_id, {}).get("frame")
        if frame and frame is not previous:
            previous = frame
            frames.append((time.time(), frame))
        time.sleep(.12)
    create_and_send_alert_video(source_id, frames, message, record=False)


def retrieve_and_send_nvr_video(source_id, start_time, end_time, message, include_photo=False):
    wait_seconds = (end_time - datetime.now()).total_seconds() + 2
    if wait_seconds > 0:
        runtime.setdefault(source_id, {})["alert_result"] = f"等待录像结束（约{max(1, int(wait_seconds))}秒）"
        time.sleep(wait_seconds)
    with config_lock:
        source = dict(config.get("sources", {}).get(source_id, {}))
        device = dict(config.get("devices", {}).get(source.get("device_id"), {}))
    if not source or device.get("type") != "nvr":
        runtime.setdefault(source_id, {})["alert_result"] = "只有硬盘录像机通道支持历史录像"
        return
    user = urllib.parse.quote(device.get("username", ""), safe="")
    password = urllib.parse.quote(device.get("password", ""), safe="")
    track = f"{int(source.get('channel', 1))}01"
    url = (f"rtsp://{user}:{password}@{device['ip']}:{device.get('port', 554)}"
           f"/Streaming/tracks/{track}?starttime={nvr_utc_time(start_time)}&endtime={nvr_utc_time(end_time)}")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    final = SNAPSHOTS / f"{source_id}-nvr-{stamp}.mp4"
    raw = SNAPSHOTS / f"{source_id}-nvr-{stamp}.ts"
    photo = SNAPSHOTS / f"{source_id}-nvr-photo-{stamp}.jpg"
    duration = max(1, min(60, int(round((end_time - start_time).total_seconds()))))
    runtime.setdefault(source_id, {})["alert_result"] = "正在从录像机提取高清录像"
    capture = ["ffmpeg", "-y", "-loglevel", "error", "-rtsp_transport", "tcp", "-i", url,
               "-t", str(duration), "-map", "0:v:0", "-c:v", "copy", "-an", "-f", "mpegts", str(raw)]
    process = None
    try:
        process = subprocess.Popen(capture, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            process.communicate(timeout=duration + 15)
        except subprocess.TimeoutExpired:
            # MPEG-TS 不依赖结尾索引，录像机不关闭连接时也可以安全结束并继续转换。
            process.send_signal(signal.SIGINT)
            try:
                process.communicate(timeout=8)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate()
    except OSError:
        if process and process.poll() is None:
            process.kill()

    generated = False
    if raw.exists() and raw.stat().st_size > 1000:
        if include_photo:
            runtime.setdefault(source_id, {})["alert_result"] = "正在生成并发送高清图片"
            try:
                subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", str(max(0, duration // 2)),
                                "-i", str(raw), "-frames:v", "1", "-q:v", "2", str(photo)],
                               check=True, capture_output=True, timeout=30)
                if photo.exists() and photo.stat().st_size > 1000:
                    photo_sent, photo_error = telegram_send(message, snapshot=photo)
                    record_event(source_id, "nvr_photo", message, photo.name)
                    if not photo_sent:
                        runtime.setdefault(source_id, {})["alert_result"] = f"图片发送失败（{photo_error}），继续处理录像"
            except (OSError, subprocess.SubprocessError):
                photo.unlink(missing_ok=True)
        runtime.setdefault(source_id, {})["alert_result"] = "正在转换高清录像"
        commands = [
            ["ffmpeg", "-y", "-loglevel", "error", "-i", str(raw), "-t", str(duration),
             "-map", "0:v:0", "-vf", "scale=min(1920\\,iw):-2", "-c:v", "h264_videotoolbox",
             "-b:v", "5M", "-an", "-movflags", "+faststart", str(final)],
            ["ffmpeg", "-y", "-loglevel", "error", "-i", str(raw), "-t", str(duration),
             "-map", "0:v:0", "-vf", "scale=min(1920\\,iw):-2", "-c:v", "libx264",
             "-preset", "veryfast", "-crf", "23", "-an", "-movflags", "+faststart", str(final)],
        ]
        for command in commands:
            try:
                subprocess.run(command, check=True, capture_output=True, timeout=90)
                generated = final.exists() and final.stat().st_size > 1000
                if generated:
                    break
            except (OSError, subprocess.SubprocessError):
                final.unlink(missing_ok=True)
    raw.unlink(missing_ok=True)
    if not generated:
        runtime.setdefault(source_id, {})["alert_result"] = "录像机历史录像提取失败"
        return
    runtime.setdefault(source_id, {})["alert_result"] = "正在发送录像到 Telegram"
    sent, error = telegram_send(message, video=final)
    record_event(source_id, "nvr_video", message, final.name)
    runtime.setdefault(source_id, {})["alert_result"] = "录像机视频已发送" if sent else f"录像发送失败（{error}）"


def retrieve_and_send_nvr_photo(source_id, event_time, message, detection_frame=None):
    # Start before the event and capture a short GOP. Decoding the first frame
    # directly from an HEVC playback URL can produce a grey/corrupt image when
    # the stream begins between keyframes (especially with Windows FFmpeg).
    start_time = event_time - timedelta(seconds=2)
    end_time = event_time + timedelta(seconds=4)
    wait_seconds = (end_time - datetime.now()).total_seconds() + 1
    if wait_seconds > 0:
        time.sleep(wait_seconds)
    with config_lock:
        source = dict(config.get("sources", {}).get(source_id, {}))
        device = dict(config.get("devices", {}).get(source.get("device_id"), {}))
    if not source or device.get("type") != "nvr":
        runtime.setdefault(source_id, {})["alert_result"] = "只有硬盘录像机通道支持历史截图"
        return
    user = urllib.parse.quote(device.get("username", ""), safe="")
    password = urllib.parse.quote(device.get("password", ""), safe="")
    track = f"{int(source.get('channel', 1))}01"
    url = (f"rtsp://{user}:{password}@{device['ip']}:{device.get('port', 554)}"
           f"/Streaming/tracks/{track}?starttime={nvr_utc_time(start_time)}&endtime={nvr_utc_time(end_time)}")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    final = SNAPSHOTS / f"{source_id}-nvr-photo-{stamp}.jpg"
    raw = SNAPSHOTS / f"{source_id}-nvr-photo-{stamp}.ts"
    try:
        runtime.setdefault(source_id, {})["alert_result"] = "正在等待录像机关键帧"
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-rtsp_transport", "tcp", "-i", url,
                        "-t", "6", "-map", "0:v:0", "-c:v", "copy", "-an", "-f", "mpegts", str(raw)],
                       check=True, capture_output=True, timeout=35)
        if not raw.exists() or raw.stat().st_size < 5000:
            raise OSError("录像机返回的历史码流为空")
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", "2", "-i", str(raw),
                        "-frames:v", "1", "-vf", "scale=min(1920\\,iw):-2", "-q:v", "2", str(final)],
                       check=True, capture_output=True, timeout=30)
        if not final.exists() or final.stat().st_size < 1000:
            raise OSError("未生成截图")
        check_image = cv2.imread(str(final), cv2.IMREAD_COLOR)
        if (check_image is None or min(check_image.shape[:2]) < 240
                or float(check_image.std()) < 12
                or cv2.Laplacian(cv2.cvtColor(check_image, cv2.COLOR_BGR2GRAY), cv2.CV_64F).var() < 6):
            raise OSError("历史截图疑似花屏")
        sent, error = telegram_send(message, final)
        record_event(source_id, "nvr_photo", message, final.name)
        runtime.setdefault(source_id, {})["alert_result"] = "录像机截图已发送" if sent else f"截图发送失败（{error}）"
    except (OSError, subprocess.SubprocessError) as exc:
        # Some NVR models disable historical RTSP snapshots. Preserve the alert
        # by sending the exact frame used for detection instead.
        fallback = detection_frame or runtime.get(source_id, {}).get("alert_frame") or runtime.get(source_id, {}).get("frame")
        if fallback:
            try:
                final.write_bytes(fallback)
                sent, error = telegram_send(message, snapshot=final)
                record_event(source_id, "alert_photo", message, final.name)
                runtime.setdefault(source_id, {})["alert_result"] = (
                    "历史截图不可用，已发送识别瞬间截图" if sent else f"实时截图发送失败（{error}）"
                )
                return
            except OSError:
                pass
        detail = str(exc).replace("\n", " ")[:80]
        runtime.setdefault(source_id, {})["alert_result"] = f"录像机历史截图提取失败：{detail}"
    finally:
        raw.unlink(missing_ok=True)


class SourceWorker(threading.Thread):
    def __init__(self, source_id):
        super().__init__(daemon=True, name=f"source-{source_id}")
        self.source_id = source_id
        self.stop_event = threading.Event()

    def stop(self):
        self.stop_event.set()

    def run(self):
        cap = None
        first_seen = {"person": None, "vehicle": None}
        last_alert = {"person": 0, "vehicle": 0}
        video_buffer = deque()
        pending_videos = []
        last_full_encode = 0
        last_raw_sequence = 0
        alert_warmup_until = 0
        failures = 0
        while running and not self.stop_event.is_set():
            with config_lock:
                source = dict(config["sources"].get(self.source_id, {}))
                valid = source and source.get("enabled") and source.get("device_id") in config["devices"]
                url = source_url(source) if valid else None
            if not valid:
                break
            state = runtime.setdefault(self.source_id, {})
            sequence = state.get("_raw_sequence", 0)
            raw_frame = state.get("_raw_frame")
            if raw_frame is None or sequence == last_raw_sequence:
                state.update(status="正在等待预览视频", online=raw_frame is not None)
                self.stop_event.wait(.02)
                continue
            last_raw_sequence = sequence
            frame = raw_frame.copy()
            if not alert_warmup_until:
                # Ignore unstable decoder startup frames after connecting/reconnecting.
                alert_warmup_until = time.time() + 5
            failures = 0
            started = time.time()
            try:
                model = get_model(source.get("model", "yolo26n"))
                # Ultralytics/MPS model objects are not safe to call concurrently. Serialize only inference;
                # capture, reconnect, JPEG encoding and alert delivery still run independently per channel.
                person_confidence = float(source.get("confidence", .6))
                vehicle_confidence = float(source.get("alert", {}).get("vehicle_confidence", .3))
                vehicle_min_area = float(source.get("alert", {}).get("vehicle_min_area", 1.0)) / 100
                with inference_lock:
                    result = model.predict(frame, device=DEVICE, imgsz=int(source.get("imgsz", 640)),
                                           conf=min(person_confidence, vehicle_confidence),
                                           classes=[0, 2, 3, 5, 7], verbose=False)[0]
                boxes = result.boxes
                class_ids = boxes.cls.int().tolist() if boxes is not None else []
                confidences = boxes.conf.tolist() if boxes is not None else []
                count = sum(class_id == 0 and confidence >= person_confidence
                            for class_id, confidence in zip(class_ids, confidences))
                vehicle_matches = []
                if boxes is not None:
                    frame_area = max(1, frame.shape[0] * frame.shape[1])
                    for xyxy, class_id, confidence in zip(boxes.xyxy.tolist(), class_ids, confidences):
                        x1, y1, x2, y2 = xyxy
                        area_ratio = max(0, x2 - x1) * max(0, y2 - y1) / frame_area
                        if class_id in (2, 3, 5, 7) and confidence >= vehicle_confidence and area_ratio >= vehicle_min_area:
                            vehicle_matches.append((confidence, area_ratio, class_id, xyxy))
                vehicle_count = len(vehicle_matches)
                detections = []
                if boxes is not None:
                    for xyxy, class_id, confidence in zip(boxes.xyxy.tolist(), class_ids, confidences):
                        threshold = person_confidence if class_id == 0 else vehicle_confidence
                        if confidence < threshold:
                            continue
                        detections.append({"box": xyxy, "class_id": class_id, "confidence": confidence,
                                           "width": frame.shape[1], "height": frame.shape[0]})
                runtime.setdefault(self.source_id, {})["_detections"] = detections
                full_preview = result.plot()
                media_mode = source.get("alert", {}).get("media_mode", "photo")
                need_full_frame = (media_mode == "video" or pending_videos or count or vehicle_count
                                   or time.time() - last_full_encode >= 1)
                video_ok, video_encoded = (cv2.imencode(".jpg", full_preview, [cv2.IMWRITE_JPEG_QUALITY, 86])
                                             if need_full_frame else (False, None))
                if video_ok:
                    last_full_encode = time.time()
                preview = full_preview
                if preview.shape[1] > 1280:
                    ratio = 1280 / preview.shape[1]
                    preview = cv2.resize(preview, (1280, round(preview.shape[0] * ratio)))
                encoded_ok, encoded = cv2.imencode(".jpg", preview, [cv2.IMWRITE_JPEG_QUALITY, 76])
                if encoded_ok:
                    jpeg = encoded.tobytes()
                    # Browser preview is written only by PreviewWorker. Writing this second RTSP timeline
                    # into the same slot makes camera timestamps jump backwards and forwards.
                    if video_ok:
                        runtime[self.source_id]["alert_frame"] = video_encoded.tobytes()
                    frame_time = time.time()
                    if media_mode == "video" or pending_videos:
                        video_buffer.append((frame_time, video_encoded.tobytes() if video_ok else jpeg))
                        keep_seconds = max(1, min(15, int(source.get("alert", {}).get("video_before", 5))))
                        while video_buffer and frame_time - video_buffer[0][0] > keep_seconds:
                            video_buffer.popleft()
                    elif video_buffer:
                        video_buffer.clear()
                    completed = []
                    for pending in pending_videos:
                        pending["frames"].append((frame_time, video_encoded.tobytes() if video_ok else jpeg))
                        if frame_time >= pending["end"]:
                            completed.append(pending)
                    for pending in completed:
                        pending_videos.remove(pending)
                        threading.Thread(target=create_and_send_alert_video,
                                         args=(self.source_id, pending["frames"], pending["message"]),
                                         daemon=True).start()
                runtime[self.source_id].update(status="检测中", online=True, people=count, vehicles=vehicle_count,
                                               vehicle_confidence=round(max((v[0] for v in vehicle_matches), default=0) * 100),
                                               vehicle_area=round(max((v[1] for v in vehicle_matches), default=0) * 100, 2),
                                               vehicle_boxes=[{"class_id": v[2], "confidence": round(v[0] * 100),
                                                               "area": round(v[1] * 100, 2),
                                                               "box": [round(x) for x in v[3]]}
                                                              for v in vehicle_matches],
                                               inference_ms=round((time.time() - started) * 1000), updated=time.time())
                rule = source.get("alert", {})
                schedule_ok = schedule_active(rule) and time.time() >= alert_warmup_until
                person_hold = max(0, float(rule.get("hold_seconds", 2)))
                vehicle_hold = max(0, float(rule.get("vehicle_hold_seconds", 0)))
                cooldown = float(rule.get("cooldown_minutes", 5)) * 60
                for kind, amount, enabled, title, hold in (
                    ("person", count, rule.get("enabled"), "人员", person_hold),
                    ("vehicle", vehicle_count, rule.get("vehicle_enabled"), "车辆", vehicle_hold),
                ):
                    if amount and enabled and schedule_ok:
                        first_seen[kind] = first_seen[kind] or time.time()
                    else:
                        first_seen[kind] = None
                    elapsed = time.time() - first_seen[kind] if first_seen[kind] else 0
                    cooldown_left = max(0, cooldown - (time.time() - last_alert[kind]))
                    if kind == "vehicle":
                        if not enabled:
                            state["vehicle_alert_state"] = "车辆告警未启用"
                        elif not schedule_ok:
                            state["vehicle_alert_state"] = "当前不在告警时段或系统刚启动"
                        elif not amount:
                            state["vehicle_alert_state"] = "等待车辆"
                        elif elapsed < hold:
                            state["vehicle_alert_state"] = f"车辆确认中（{elapsed:.1f}/{hold:.1f}秒）"
                        elif cooldown_left > 0:
                            state["vehicle_alert_state"] = f"车辆告警冷却中（剩余{int(cooldown_left)}秒）"
                        else:
                            state["vehicle_alert_state"] = "车辆达到告警条件"
                    if first_seen[kind] and time.time() - first_seen[kind] >= hold and time.time() - last_alert[kind] >= cooldown:
                        name = source.get("name", "摄像头")
                        amount_label = "人数" if kind == "person" else "车辆数"
                        message = f"⚠️ 检测到{title}\n位置：{name}\n时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n{amount_label}：{amount}"
                        if kind == "vehicle" and vehicle_matches:
                            message += (f"\n置信度：{max(v[0] for v in vehicle_matches):.0%}"
                                        f"\n画面占比：{max(v[1] for v in vehicle_matches):.2%}")
                        media_mode = rule.get("media_mode", "photo")
                        source_device = config.get("devices", {}).get(source.get("device_id"), {})
                        if media_mode == "text":
                            sent, error = telegram_send(message)
                            record_event(self.source_id, kind, message)
                        elif media_mode in ("video", "nvr_video", "nvr_photo_video"):
                            before = max(1, min(15, int(rule.get("video_before", 5))))
                            after = max(1, min(30, int(rule.get("video_after", 10))))
                            now = datetime.now()
                            if source_device.get("type") == "nvr":
                                threading.Thread(target=retrieve_and_send_nvr_video,
                                                 args=(self.source_id, now - timedelta(seconds=before),
                                                       now + timedelta(seconds=after), message,
                                                       media_mode == "nvr_photo_video"),
                                                 daemon=True).start()
                            else:
                                pending_videos.append({"end": time.time() + after,
                                                       "frames": list(video_buffer), "message": message})
                            sent, error = True, ""
                            runtime[self.source_id]["alert_result"] = "等待录像机生成历史录像"
                        else:
                            if source_device.get("type") == "nvr":
                                detection_frame = runtime.get(self.source_id, {}).get("alert_frame")
                                threading.Thread(target=retrieve_and_send_nvr_photo,
                                                 args=(self.source_id, datetime.now(), message, detection_frame),
                                                 daemon=True).start()
                                sent, error = True, ""
                                runtime[self.source_id]["alert_result"] = "正在提取录像机历史截图"
                            else:
                                SNAPSHOTS.mkdir(parents=True, exist_ok=True)
                                filename = f"{self.source_id}-{kind}-{datetime.now().strftime('%Y%m%d-%H%M%S')}.jpg"
                                path = SNAPSHOTS / filename
                                cv2.imwrite(str(path), full_preview)
                                sent, error = telegram_send(message, path)
                                record_event(self.source_id, kind, message, filename)
                        runtime[self.source_id]["last_alert"] = time.time()
                        if media_mode not in ("video", "nvr_video", "nvr_photo_video") and not (
                            media_mode == "photo" and source_device.get("type") == "nvr"
                        ):
                            runtime[self.source_id]["alert_result"] = "已发送" if sent else f"已记录（{error}）"
                        last_alert[kind] = time.time()
            except Exception as exc:
                runtime.setdefault(self.source_id, {}).update(status=f"检测错误：{str(exc)[:80]}", online=True)
            interval = max(.1, float(source.get("interval", .5)) - (time.time() - started))
            self.stop_event.wait(interval)
        if cap is not None:
            cap.release()


class PreviewWorker(threading.Thread):
    """Keep browser preview smooth while YOLO continues at its independent interval."""
    LABELS = {0: "person", 2: "car", 3: "motorcycle", 5: "bus", 7: "truck"}

    def __init__(self, source_id, fps=20):
        super().__init__(daemon=True, name=f"preview-{source_id}")
        self.source_id = source_id
        self.frame_interval = 1 / max(1, min(20, fps))
        self.stop_event = threading.Event()

    def stop(self):
        self.stop_event.set()

    def run(self):
        cap = None
        failures = 0
        while running and not self.stop_event.is_set():
            started = time.time()
            with config_lock:
                source = dict(config["sources"].get(self.source_id, {}))
                valid = source and source.get("enabled") and source.get("device_id") in config["devices"]
                url = source_url(source) if valid else None
            if not valid:
                break
            if cap is None or not cap.isOpened():
                cap = cv2.VideoCapture(url, cv2.CAP_FFMPEG)
                cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
            ok, frame = cap.read()
            if not ok:
                failures += 1
                if cap is not None:
                    cap.release()
                cap = None
                self.stop_event.wait(min(10, 2 ** min(failures, 3)))
                continue
            failures = 0
            state = runtime.setdefault(self.source_id, {})
            state["_raw_frame"] = frame.copy()
            state["_raw_sequence"] = state.get("_raw_sequence", 0) + 1
            detections = list(runtime.get(self.source_id, {}).get("_detections", []))
            for item in detections:
                source_width = max(1, item.get("width", frame.shape[1]))
                source_height = max(1, item.get("height", frame.shape[0]))
                sx, sy = frame.shape[1] / source_width, frame.shape[0] / source_height
                x1, y1, x2, y2 = item["box"]
                p1, p2 = (int(x1 * sx), int(y1 * sy)), (int(x2 * sx), int(y2 * sy))
                cv2.rectangle(frame, p1, p2, (40, 120, 255), 2)
                label = f'{self.LABELS.get(item["class_id"], "object")} {item["confidence"]:.2f}'
                cv2.putText(frame, label, (p1[0], max(18, p1[1] - 6)), cv2.FONT_HERSHEY_SIMPLEX,
                            .55, (40, 120, 255), 2, cv2.LINE_AA)
            if frame.shape[1] > 1280:
                ratio = 1280 / frame.shape[1]
                frame = cv2.resize(frame, (1280, round(frame.shape[0] * ratio)))
            encoded_ok, encoded = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 74])
            if encoded_ok:
                runtime.setdefault(self.source_id, {})["frame"] = encoded.tobytes()
                runtime[self.source_id]["preview_fps"] = 20
            self.stop_event.wait(max(0, self.frame_interval - (time.time() - started)))
        if cap is not None:
            cap.release()


def sync_workers():
    with config_lock:
        desired = {
            sid for sid, source in config["sources"].items()
            if source.get("enabled") and (
                source.get("alert", {}).get("enabled")
                or source.get("alert", {}).get("vehicle_enabled")
            )
        }
    for sid in list(workers):
        if sid not in desired or not workers[sid].is_alive():
            workers[sid].stop()
            workers.pop(sid, None)
    for sid in desired - set(workers):
        workers[sid] = SourceWorker(sid)
        workers[sid].start()
    for sid in desired:
        worker = preview_workers.get(sid)
        if worker is None or not worker.is_alive():
            preview_workers[sid] = PreviewWorker(sid, fps=20)
            preview_workers[sid].start()


def acquire_preview(source_id):
    """Start preview lazily when a browser actually displays this channel."""
    with preview_lock:
        preview_consumers[source_id] = preview_consumers.get(source_id, 0) + 1
        worker = preview_workers.get(source_id)
        if worker is None or not worker.is_alive():
            worker = PreviewWorker(source_id, fps=20)
            preview_workers[source_id] = worker
            worker.start()


def release_preview(source_id):
    with preview_lock:
        preview_consumers[source_id] = max(0, preview_consumers.get(source_id, 1) - 1)

    def stop_if_unused():
        with preview_lock:
            with config_lock:
                source = config.get("sources", {}).get(source_id, {})
                needed_for_detection = bool(source.get("alert", {}).get("enabled") or
                                            source.get("alert", {}).get("vehicle_enabled"))
            if preview_consumers.get(source_id, 0) == 0 and not needed_for_detection:
                worker = preview_workers.pop(source_id, None)
                if worker:
                    worker.stop()

    threading.Timer(2, stop_if_unused).start()


@app.get("/")
def index():
    return render_template("index.html", device=DEVICE.upper())


@app.get("/api/config")
def api_config():
    with config_lock:
        return jsonify({**public_config(config), "models": MODEL_OPTIONS, "device": DEVICE.upper()})


@app.post("/api/devices")
def add_device():
    data = request.get_json(silent=True) or {}
    required = ("name", "type", "ip", "username", "password")
    if any(not str(data.get(k, "")).strip() for k in required):
        return jsonify(error="请完整填写名称、类型、IP、用户名和密码"), 400
    device_id = uuid.uuid4().hex[:10]
    device = {"name": str(data["name"]).strip(), "type": data["type"], "ip": str(data["ip"]).strip(),
              "port": int(data.get("port", 554)), "username": str(data["username"]).strip(),
              "password": str(data["password"]), "rtsp_template": str(data.get("rtsp_template", "")).strip()}
    test_source = {"device_id": device_id, "channel": int(data.get("channel", 1)), "stream": "02"}
    with config_lock:
        config["devices"][device_id] = device
        ok, error = check_rtsp(source_url(test_source))
        if not ok:
            config["devices"].pop(device_id, None)
            return jsonify(error=error), 400
        created = []
        if device["type"] == "nvr" and bool(data.get("auto_add_channels", True)):
            created = scan_nvr_channels(device_id, data.get("max_channels", 16))
        save(config)
    sync_workers()
    return jsonify(ok=True, id=device_id, added_sources=len(created))


@app.delete("/api/devices/<device_id>")
def remove_device(device_id):
    with config_lock:
        config["devices"].pop(device_id, None)
        for sid in [sid for sid, source in config["sources"].items() if source["device_id"] == device_id]:
            config["sources"].pop(sid, None)
        save(config)
    sync_workers()
    return jsonify(ok=True)


@app.post("/api/sources")
def add_source():
    data = request.get_json(silent=True) or {}
    if data.get("device_id") not in config["devices"]:
        return jsonify(error="设备不存在"), 404
    source_id = uuid.uuid4().hex[:10]
    source = new_source(data["device_id"], str(data.get("name") or "监控通道"),
                        data.get("channel", 1), data.get("stream", "02"))
    with config_lock:
        ok, error = check_rtsp(source_url(source))
        if not ok:
            return jsonify(error=error), 400
        config["sources"][source_id] = source
        save(config)
    sync_workers()
    return jsonify(ok=True, id=source_id)


@app.put("/api/sources/<source_id>")
def update_source(source_id):
    data = request.get_json(silent=True) or {}
    with config_lock:
        if source_id not in config["sources"]:
            return jsonify(error="通道不存在"), 404
        source = config["sources"][source_id]
        for key in ("name", "model", "confidence", "enabled", "interval", "stream"):
            if key in data:
                source[key] = data[key]
        if "alert" in data:
            source["alert"].update(data["alert"])
        save(config)
    if source_id in workers:
        workers[source_id].stop(); workers.pop(source_id, None)
    if source_id in preview_workers:
        preview_workers[source_id].stop(); preview_workers.pop(source_id, None)
    sync_workers()
    return jsonify(ok=True)


@app.delete("/api/sources/<source_id>")
def remove_source(source_id):
    with config_lock:
        config["sources"].pop(source_id, None); save(config)
    sync_workers()
    return jsonify(ok=True)


@app.get("/api/runtime")
def api_runtime():
    clean = {sid: {k: v for k, v in state.items()
                   if k not in ("frame", "alert_frame", "_detections", "_raw_frame", "_raw_sequence")}
             for sid, state in runtime.items()}
    return jsonify(clean)


@app.get("/api/performance")
def api_performance():
    memory = psutil.virtual_memory()
    process_memory = PROCESS.memory_info().rss
    states = list(runtime.values())
    online = sum(bool(state.get("online")) for state in states)
    inference = [state.get("inference_ms") for state in states if state.get("inference_ms")]
    return jsonify(
        cpu=round(psutil.cpu_percent(interval=None), 1),
        process_cpu=round(PROCESS.cpu_percent(interval=None), 1),
        memory=round(memory.percent, 1),
        memory_used_gb=round(memory.used / 1024 ** 3, 1),
        memory_total_gb=round(memory.total / 1024 ** 3, 1),
        process_memory_gb=round(process_memory / 1024 ** 3, 1),
        online=online,
        channels=len(config.get("sources", {})),
        main_streams=sum(int(state.get("hd_clients", 0)) for state in states),
        inference_ms=round(sum(inference) / len(inference), 1) if inference else 0,
        device=DEVICE.upper(),
    )


@app.get("/video/<source_id>")
def video(source_id):
    high_definition = request.args.get("quality") == "hd"

    def frames():
        if high_definition:
            with config_lock:
                source = dict(config.get("sources", {}).get(source_id, {}))
                url = source_url(source, "01") if source else None
            if not url:
                return
            stop_hd = threading.Event()
            latest = {"frame": None}

            def read_main_stream():
                cap = cv2.VideoCapture(url, cv2.CAP_FFMPEG)
                cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
                try:
                    while running and not stop_hd.is_set() and cap.isOpened():
                        ok, image = cap.read()
                        if not ok:
                            break
                        detections = list(runtime.get(source_id, {}).get("_detections", []))
                        for item in detections:
                            sw = max(1, item.get("width", image.shape[1]))
                            sh = max(1, item.get("height", image.shape[0]))
                            sx, sy = image.shape[1] / sw, image.shape[0] / sh
                            x1, y1, x2, y2 = item["box"]
                            p1, p2 = (int(x1 * sx), int(y1 * sy)), (int(x2 * sx), int(y2 * sy))
                            cv2.rectangle(image, p1, p2, (40, 120, 255), 3)
                            label = f'{PreviewWorker.LABELS.get(item["class_id"], "object")} {item["confidence"]:.2f}'
                            cv2.putText(image, label, (p1[0], max(24, p1[1] - 8)), cv2.FONT_HERSHEY_SIMPLEX,
                                        .8, (40, 120, 255), 2, cv2.LINE_AA)
                        if image.shape[1] > 1920:
                            ratio = 1920 / image.shape[1]
                            image = cv2.resize(image, (1920, round(image.shape[0] * ratio)))
                        ok, encoded = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 82])
                        if ok:
                            latest["frame"] = encoded.tobytes()
                finally:
                    cap.release()

            producer = threading.Thread(target=read_main_stream, daemon=True, name=f"hd-{source_id}")
            runtime.setdefault(source_id, {})["hd_clients"] = runtime.get(source_id, {}).get("hd_clients", 0) + 1
            producer.start()
            previous_hd = None
            try:
                while running:
                    frame = latest["frame"]
                    if frame and frame is not previous_hd:
                        previous_hd = frame
                        yield b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + frame + b"\r\n"
                    time.sleep(.02)
            finally:
                stop_hd.set()
                runtime.setdefault(source_id, {})["hd_clients"] = max(
                    0, runtime.get(source_id, {}).get("hd_clients", 1) - 1
                )
            return
        acquire_preview(source_id)
        previous = None
        try:
            while running:
                frame = runtime.get(source_id, {}).get("frame")
                if frame and frame is not previous:
                    previous = frame
                    yield b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + frame + b"\r\n"
                time.sleep(.02)
        finally:
            release_preview(source_id)
    return Response(frames(), mimetype="multipart/x-mixed-replace; boundary=frame")


@app.get("/snapshot/<source_id>")
def source_snapshot(source_id):
    frame = runtime.get(source_id, {}).get("alert_frame") or runtime.get(source_id, {}).get("frame")
    if not frame:
        return Response(status=204, headers={"Cache-Control": "no-store"})
    return Response(frame, mimetype="image/jpeg", headers={"Cache-Control": "no-store, max-age=0"})


@app.get("/api/events")
def api_events():
    return jsonify(recent_events())


@app.get("/snapshots/<name>")
def snapshot(name):
    return send_from_directory(SNAPSHOTS, name)


@app.put("/api/telegram")
def update_telegram():
    data = request.get_json(silent=True) or {}
    with config_lock:
        tg = config["telegram"]
        tg["enabled"] = bool(data.get("enabled"))
        tg["chat_id"] = str(data.get("chat_id", "")).strip()
        if data.get("bot_token"):
            token = str(data["bot_token"]).strip()
            if "api.telegram.org/bot" in token:
                token = token.split("api.telegram.org/bot", 1)[1].split("/", 1)[0]
            elif token.lower().startswith("bot"):
                token = token[3:]
            tg["bot_token"] = token
        save(config)
    return jsonify(ok=True)


@app.post("/api/telegram/test")
def test_telegram():
    data = request.get_json(silent=True) or {}
    message = str(data.get("message", "")).strip()
    if not message:
        message = "✅ YOLO告警中心测试消息发送成功"
    if len(message) > 4000:
        return jsonify(error="测试消息不能超过4000个字符"), 400
    ok, error = telegram_send(message)
    return (jsonify(ok=True) if ok else (jsonify(error=error), 400))


@app.post("/api/telegram/test-photo")
def test_telegram_photo():
    data = request.get_json(silent=True) or {}
    source_id = str(data.get("source_id", ""))
    source = config.get("sources", {}).get(source_id)
    frame = runtime.get(source_id, {}).get("alert_frame") or runtime.get(source_id, {}).get("frame")
    if not source:
        return jsonify(error="请选择有效的识别通道"), 400
    if not frame:
        return jsonify(error="该通道暂时没有可用画面，请等待通道上线后再试"), 400
    message = str(data.get("message", "")).strip()
    if not message:
        message = f"📷 YOLO告警图片测试\n位置：{source.get('name', '摄像头')}\n时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
    if len(message) > 1000:
        return jsonify(error="图片说明不能超过1000个字符"), 400
    SNAPSHOTS.mkdir(parents=True, exist_ok=True)
    path = SNAPSHOTS / f"telegram-test-{source_id}-{datetime.now().strftime('%Y%m%d-%H%M%S')}.jpg"
    path.write_bytes(frame)
    ok, error = telegram_send(message, path)
    return (jsonify(ok=True) if ok else (jsonify(error=error), 400))


@app.post("/api/telegram/test-video")
def test_telegram_video():
    data = request.get_json(silent=True) or {}
    source_id = str(data.get("source_id", ""))
    source = config.get("sources", {}).get(source_id)
    if not source:
        return jsonify(error="请选择有效的识别通道"), 400
    if not runtime.get(source_id, {}).get("frame"):
        return jsonify(error="该通道暂时没有可用画面，请等待通道上线后再试"), 400
    seconds = max(3, min(30, int(data.get("seconds", 10))))
    message = str(data.get("message", "")).strip()
    if not message:
        message = f"🎬 YOLO告警视频测试\n位置：{source.get('name', '摄像头')}\n时长：{seconds}秒\n时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
    if len(message) > 1000:
        return jsonify(error="视频说明不能超过1000个字符"), 400
    threading.Thread(target=record_and_send_test_video,
                     args=(source_id, seconds, message), daemon=True).start()
    return jsonify(ok=True, recording_seconds=seconds)


@app.get("/api/export")
def export_config():
    safe = public_config(config)
    return Response(json.dumps(safe, ensure_ascii=False, indent=2), mimetype="application/json",
                    headers={"Content-Disposition": "attachment; filename=yolo-alert-settings.json"})


def main():
    sync_workers()
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "8878")), threaded=True, debug=False)


if __name__ == "__main__":
    main()
