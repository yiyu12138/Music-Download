"""配置模型与持久化。

- config.json 便于手改；Pydantic 校验 + extra="allow"，保存时保留未知键。
- 敏感字段读取时脱敏，写回时识别脱敏占位符并保留原值。
- 保存走 tmp + fsync + replace，并保留 .bak。
"""

from __future__ import annotations

import copy
import json
import logging
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.core.paths import atomic_write_text, data_dir

logger = logging.getLogger(__name__)

QUALITY_ORDER = [
    "MASTER",
    "ATMOS_51",
    "ATMOS_2",
    "FLAC",
    "OGG_640",
    "OGG_320",
    "MP3_320",
    "ACC_192",
    "OGG_192",
    "MP3_128",
    "ACC_96",
    "OGG_96",
    "ACC_48",
]

MASK = "******"


class Section(BaseModel):
    model_config = ConfigDict(extra="allow")


class AppSection(Section):
    host: str = "0.0.0.0"
    port: int = 6696


class DownloadConfig(Section):
    max_concurrent: int = Field(default=3, ge=1, le=20)
    retry_interval_seconds: int = Field(default=24 * 3600, ge=60)
    channel: Literal["official", "source", "both"] = "both"
    default_dir: str = "downloads/save"
    downloads_root: str = "downloads"
    playlist_subfolder: bool = True
    playlist_date_folder: bool = False
    write_tags: bool = True
    write_cover: bool = True
    write_lyrics: bool = True
    lyric_include_normal: bool = True
    lyric_include_qrc: bool = False
    lyric_include_trans: bool = True
    lyric_write_tag: bool = True
    lyric_write_lrc: bool = True
    prefer_mp3: bool = False
    quality_order: list[str] = Field(default_factory=lambda: list(QUALITY_ORDER))


class MonitorConfig(Section):
    check_interval_seconds: int = Field(default=1800, ge=60)
    settle_timeout_seconds: int = Field(default=1800, ge=60)
    report_max_songs: int = Field(default=50, ge=1, le=500)


class WebhookConfig(Section):
    enabled: bool = False
    url: str = ""


class BarkConfig(Section):
    enabled: bool = False
    server_url: str = "https://api.day.app"
    device_key: str = ""


class WecomConfig(Section):
    enabled: bool = False
    webhook_url: str = ""


class TelegramConfig(Section):
    enabled: bool = False
    bot_token: str = ""
    chat_id: str = ""
    proxy: str = ""
    api_base: str = ""


class NotificationConfig(Section):
    webhook: WebhookConfig = Field(default_factory=WebhookConfig)
    bark: BarkConfig = Field(default_factory=BarkConfig)
    wecom: WecomConfig = Field(default_factory=WecomConfig)
    telegram: TelegramConfig = Field(default_factory=TelegramConfig)


class SecurityConfig(Section):
    session_days: int = Field(default=30, ge=1, le=365)


class AppConfig(Section):
    version: str = "2.0.2"
    app: AppSection = Field(default_factory=AppSection)
    download: DownloadConfig = Field(default_factory=DownloadConfig)
    monitor: MonitorConfig = Field(default_factory=MonitorConfig)
    notification: NotificationConfig = Field(default_factory=NotificationConfig)
    security: SecurityConfig = Field(default_factory=SecurityConfig)


def _deep_merge(base: dict, patch: dict) -> dict:
    for key, value in (patch or {}).items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _deep_merge(base[key], value)
        else:
            base[key] = value
    return base


def _mask_value(value: str) -> str:
    if not value:
        return ""
    if value == MASK or MASK in value:
        return MASK
    text = str(value)
    if len(text) <= 8:
        return MASK
    return f"{text[:4]}{MASK}{text[-4:]}"


def _unmask(value: Any, old: Any) -> Any:
    """前端把脱敏占位符原样传回时，保留旧值。"""
    if isinstance(value, str) and MASK in value:
        return old
    return value


class ConfigManager:
    def __init__(self, base_dir: Path | None = None) -> None:
        self.base_dir = Path(base_dir) if base_dir else data_dir()
        self.path = self.base_dir / "config.json"
        self._config = AppConfig()
        self._listeners: list[Callable[[AppConfig], None]] = []
        self.load()
        if not self.path.exists():
            self.save()

    # ---------- 读取 ----------
    def load(self) -> AppConfig:
        raw: dict[str, Any] = {}
        if self.path.exists():
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                logger.error("读取配置失败，使用默认值：%s", exc)
                raw = {}
        if raw:
            try:
                self._config = AppConfig.model_validate(raw)
            except ValidationError as exc:
                logger.error("配置校验失败，逐字段回退默认值：%s", exc)
                self._config = self._validate_leniently(raw)
        self._apply_env()
        return self._config

    def _validate_leniently(self, raw: dict[str, Any]) -> AppConfig:
        """坏字段回退默认值，但保留其它字段与未知键。"""
        data = AppConfig().model_dump(mode="python")
        _deep_merge(data, raw)
        try:
            return AppConfig.model_validate(data)
        except ValidationError:
            # 逐段尝试，避免一个坏字段拖垮全部配置
            base = AppConfig()
            for section_name in ("app", "download", "monitor", "notification", "security"):
                section_cls = type(getattr(base, section_name))
                try:
                    merged = _deep_merge(copy.deepcopy(getattr(base, section_name).model_dump()), raw.get(section_name, {}))
                    setattr(base, section_name, section_cls.model_validate(merged))
                except (ValidationError, TypeError) as exc:
                    logger.error("配置段 %s 校验失败，使用默认值：%s", section_name, exc)
            return base

    def _apply_env(self) -> None:
        host = os.environ.get("MM_HOST")
        port = os.environ.get("MM_PORT")
        if host:
            self._config.app.host = host
        if port:
            try:
                self._config.app.port = int(port)
            except ValueError:
                logger.warning("MM_PORT 不是数字：%s", port)
        root = (os.environ.get("MM_DOWNLOAD_ROOT") or "").strip().rstrip("/")
        if root:
            dl = self._config.download
            for attr in ("default_dir", "downloads_root"):
                value = getattr(dl, attr)
                if value == "/app/downloads" or value.startswith("/app/downloads/") or value in ("downloads", "downloads/save"):
                    rest = value.split("downloads", 1)[-1].strip("/")
                    setattr(dl, attr, f"{root}/{rest}" if rest else root)

    # ---------- 访问 ----------
    @property
    def config(self) -> AppConfig:
        return self._config

    def get(self, key_path: str, default: Any = None) -> Any:
        value: Any = self._config.model_dump(mode="python")
        for key in key_path.split("."):
            if isinstance(value, dict) and key in value:
                value = value[key]
            else:
                return default
        return value

    def public_dict(self) -> dict[str, Any]:
        data = self._config.model_dump(mode="json")
        notif = data.get("notification", {})
        if isinstance(notif.get("telegram"), dict):
            notif["telegram"]["bot_token"] = _mask_value(notif["telegram"].get("bot_token", ""))
        if isinstance(notif.get("bark"), dict):
            notif["bark"]["device_key"] = _mask_value(notif["bark"].get("device_key", ""))
        if isinstance(notif.get("webhook"), dict):
            notif["webhook"]["url"] = _mask_value(notif["webhook"].get("url", ""))
        if isinstance(notif.get("wecom"), dict):
            notif["wecom"]["webhook_url"] = _mask_value(notif["wecom"].get("webhook_url", ""))
        return data

    # ---------- 写入 ----------
    def save(self) -> None:
        self.base_dir.mkdir(parents=True, exist_ok=True)
        payload = self._config.model_dump(mode="json")
        text = json.dumps(payload, ensure_ascii=False, indent=2)
        if self.path.exists():
            try:
                self.path.with_suffix(".json.bak").write_text(self.path.read_text(encoding="utf-8"), encoding="utf-8")
            except OSError:
                pass
        atomic_write_text(self.path, text)
        for listener in list(self._listeners):
            try:
                listener(self._config)
            except Exception:
                logger.exception("配置热更新回调失败")

    def update(self, patch: dict[str, Any]) -> AppConfig:
        data = self._config.model_dump(mode="python")
        patch = copy.deepcopy(patch or {})
        # 脱敏占位符还原为旧值
        notif = patch.get("notification")
        if isinstance(notif, dict):
            old_notif = data.get("notification", {})
            for channel in ("telegram", "bark", "webhook", "wecom"):
                if isinstance(notif.get(channel), dict):
                    for key, value in list(notif[channel].items()):
                        if isinstance(value, str) and MASK in value:
                            notif[channel][key] = (old_notif.get(channel) or {}).get(key, "")
        _deep_merge(data, patch)
        self._config = AppConfig.model_validate(data)
        self.save()
        return self._config

    def reset(self) -> AppConfig:
        self._config = AppConfig()
        self._apply_env()
        self.save()
        return self._config

    def add_listener(self, fn: Callable[[AppConfig], None]) -> None:
        self._listeners.append(fn)
