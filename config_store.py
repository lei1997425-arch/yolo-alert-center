import json
import os
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
KEY = DATA / "secret.key"
CONFIG = DATA / "config.enc"

DEFAULTS = {
    "devices": {}, "sources": {}, "telegram": {"enabled": False, "bot_token": "", "chat_id": ""},
    "settings": {"timezone": "America/Santiago"}
}


def _cipher():
    DATA.mkdir(parents=True, exist_ok=True, mode=0o700)
    if not KEY.exists():
        KEY.write_bytes(Fernet.generate_key())
        os.chmod(KEY, 0o600)
    return Fernet(KEY.read_bytes().strip())


def load():
    if not CONFIG.exists():
        return json.loads(json.dumps(DEFAULTS))
    try:
        saved = json.loads(_cipher().decrypt(CONFIG.read_bytes()).decode())
        return {**json.loads(json.dumps(DEFAULTS)), **saved}
    except (InvalidToken, ValueError, json.JSONDecodeError):
        return json.loads(json.dumps(DEFAULTS))


def save(data):
    raw = json.dumps(data, ensure_ascii=False, indent=2).encode()
    tmp = CONFIG.with_suffix(".tmp")
    tmp.write_bytes(_cipher().encrypt(raw))
    os.chmod(tmp, 0o600)
    tmp.replace(CONFIG)
    os.chmod(CONFIG, 0o600)


def public_config(data):
    clean = json.loads(json.dumps(data))
    for device in clean["devices"].values():
        device["password_saved"] = bool(device.pop("password", ""))
    telegram = clean["telegram"]
    telegram["token_saved"] = bool(telegram.pop("bot_token", ""))
    return clean
