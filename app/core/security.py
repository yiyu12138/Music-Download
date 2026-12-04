"""单用户密码、签名会话与 CSRF。"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import secrets
import time
from pathlib import Path

from app.core.paths import atomic_write_text

logger = logging.getLogger(__name__)

COOKIE_NAME = "mm_session"
CSRF_COOKIE = "mm_csrf"
SCRYPT_N = 2**14
SCRYPT_R = 8
SCRYPT_P = 1


class AuthError(Exception):
    pass


def _b64e(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _b64d(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


class AuthStore:
    def __init__(self, data_dir: Path) -> None:
        self.path = Path(data_dir) / "auth.json"
        self._data: dict = {}
        self._load()

    def _load(self) -> None:
        if self.path.exists():
            try:
                self._data = json.loads(self.path.read_text(encoding="utf-8"))
            except Exception as exc:
                logger.error("读取 auth.json 失败：%s", exc)
                self._data = {}
        if not self._data:
            self._data = {
                "password_hash": "",
                "salt": "",
                "secret": secrets.token_hex(32),
                "session_version": 1,
                "created_at": int(time.time()),
            }
            self._save()

    def _save(self) -> None:
        atomic_write_text(self.path, json.dumps(self._data, ensure_ascii=False, indent=2))
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass

    @property
    def has_password(self) -> bool:
        return bool(self._data.get("password_hash"))

    def setup(self, password: str) -> None:
        if self.has_password:
            raise AuthError("应用密码已设置")
        if len(password or "") < 8:
            raise AuthError("密码至少 8 位")
        salt = secrets.token_bytes(16)
        digest = hashlib.scrypt(
            password.encode("utf-8"), salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P, dklen=32
        )
        self._data.update(
            password_hash=digest.hex(),
            salt=salt.hex(),
            secret=secrets.token_hex(32),
            session_version=int(self._data.get("session_version", 0)) + 1,
            created_at=int(time.time()),
        )
        self._save()

    def verify(self, password: str) -> bool:
        if not self.has_password:
            return False
        try:
            salt = bytes.fromhex(self._data["salt"])
            expected = bytes.fromhex(self._data["password_hash"])
            digest = hashlib.scrypt(
                (password or "").encode("utf-8"), salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P, dklen=32
            )
            return hmac.compare_digest(digest, expected)
        except Exception:
            return False

    def change_password(self, old_password: str, new_password: str) -> None:
        if not self.verify(old_password):
            raise AuthError("原密码不正确")
        if len(new_password or "") < 8:
            raise AuthError("新密码至少 8 位")
        salt = secrets.token_bytes(16)
        digest = hashlib.scrypt(
            new_password.encode("utf-8"), salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P, dklen=32
        )
        self._data.update(
            password_hash=digest.hex(),
            salt=salt.hex(),
            session_version=int(self._data.get("session_version", 0)) + 1,
        )
        self._save()

    # ---------- 会话 ----------
    def create_token(self, days: int = 30) -> str:
        now = int(time.time())
        payload = {
            "v": int(self._data.get("session_version", 1)),
            "iat": now,
            "exp": now + max(1, days) * 86400,
            "sid": secrets.token_hex(8),
        }
        body = _b64e(json.dumps(payload, separators=(",", ":")).encode())
        sig = _b64e(hmac.new(bytes.fromhex(self._data["secret"]), body.encode(), hashlib.sha256).digest())
        return f"{body}.{sig}"

    def verify_token(self, token: str) -> dict | None:
        if not token or "." not in token:
            return None
        body, sig = token.rsplit(".", 1)
        expected = _b64e(hmac.new(bytes.fromhex(self._data["secret"]), body.encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(sig, expected):
            return None
        try:
            payload = json.loads(_b64d(body))
        except Exception:
            return None
        if int(payload.get("exp", 0)) < int(time.time()):
            return None
        if int(payload.get("v", -1)) != int(self._data.get("session_version", 1)):
            return None
        return payload

    def logout_all(self) -> None:
        self._data["session_version"] = int(self._data.get("session_version", 0)) + 1
        self._save()


def new_csrf_token() -> str:
    return secrets.token_urlsafe(32)
