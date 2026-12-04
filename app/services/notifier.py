"""通知：渠道适配器 + 批次聚合。"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

import httpx

from app.core.config import ConfigManager
from app.repositories.state import NotificationRepo
from app.services.library import human_size

logger = logging.getLogger(__name__)

STATUS_LABELS = {
    "completed": "✅已下载",
    "local_exists": "⏭本地已存在，跳过",
    "failed": "❌下载失败",
    "waiting": "⏳等待重试",
    "pending": "⬇️下载中",
    "cancelled": "🚫已取消",
    "unknown": "⬜未下载",
}
STATUS_SHORT = {"failed": "❌", "waiting": "⏳", "pending": "⬇️", "cancelled": "🚫", "unknown": "⬜"}


def _utf16_units(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def _split_by_bytes(text: str, max_bytes: int) -> list[str]:
    """按 UTF-8 字节切分，按完整字符边界，避免截断半个汉字/emoji。"""
    if len(text.encode("utf-8")) <= max_bytes:
        return [text]
    chunks: list[str] = []
    current = ""
    for line in text.split("\n"):
        candidate = f"{current}\n{line}" if current else line
        if current and len(candidate.encode("utf-8")) > max_bytes:
            chunks.append(current)
            current = line
        else:
            current = candidate
        while len(current.encode("utf-8")) > max_bytes:
            head, used = "", 0
            for char in current:
                size = len(char.encode("utf-8"))
                if used + size > max_bytes:
                    break
                head += char
                used += size
            if not head:
                head = current[:1]
            chunks.append(head)
            current = current[len(head):]
    if current:
        chunks.append(current)
    return chunks


def _split_by_utf16(text: str, max_units: int) -> list[str]:
    """按 UTF-16 码元切分（Telegram 的计数方式），不切断代理对。"""
    if _utf16_units(text) <= max_units:
        return [text]
    chunks: list[str] = []
    current = ""
    for line in text.split("\n"):
        candidate = f"{current}\n{line}" if current else line
        if current and _utf16_units(candidate) > max_units:
            chunks.append(current)
            current = line
        else:
            current = candidate
        while _utf16_units(current) > max_units:
            head, used = "", 0
            for char in current:
                size = _utf16_units(char)
                if used + size > max_units:
                    break
                head += char
                used += size
            if not head:
                head = current[:1]
            chunks.append(head)
            current = current[len(head):]
    if current:
        chunks.append(current)
    return chunks


def _compose(lines: list[str | None]) -> str:
    return "\n".join(str(line).strip() for line in lines if line is not None and str(line).strip())


def _track_label(item: Any) -> str:
    if isinstance(item, str):
        return item
    if not isinstance(item, dict):
        return ""
    label = item.get("label") or item.get("display_name")
    if label:
        return str(label)
    name = str(item.get("name") or item.get("song_name") or "")
    artists = item.get("artists") or []
    if isinstance(artists, str):
        artist_text = artists
    else:
        artist_text = ", ".join(str(a) for a in artists if a)
    return f"{name} - {artist_text}" if name and artist_text else name


class Notifier:
    def __init__(self, config: ConfigManager, repo: NotificationRepo | None = None, library=None) -> None:
        self.config = config
        self.repo = repo
        self.library = library
        self._clients: dict[str, httpx.AsyncClient] = {}

    async def close(self) -> None:
        for client in self._clients.values():
            await client.aclose()
        self._clients.clear()

    def _client(self, key: str, proxy: str = "") -> httpx.AsyncClient:
        cache_key = f"{key}|{proxy}" if proxy else key
        if cache_key not in self._clients:
            kwargs: dict[str, Any] = {"timeout": 15.0}
            if proxy:
                kwargs["proxy"] = proxy
            self._clients[cache_key] = httpx.AsyncClient(**kwargs)
        return self._clients[cache_key]

    async def _send_webhook(self, message: str, title: str) -> bool:
        cfg = self.config.get("notification.webhook") or {}
        if not cfg.get("enabled") or not cfg.get("url"):
            return False
        try:
            resp = await self._client("webhook").post(
                cfg["url"], json={"title": title, "message": message, "timestamp": int(time.time())}
            )
            resp.raise_for_status()
            return True
        except Exception as exc:
            logger.warning("Webhook 通知失败：%s", exc)
            return False

    async def _send_bark(self, message: str, title: str) -> bool:
        cfg = self.config.get("notification.bark") or {}
        if not cfg.get("enabled"):
            return False
        server = (cfg.get("server_url") or "https://api.day.app").strip().rstrip("/")
        device_key = (cfg.get("device_key") or "").strip().strip("/")
        if not device_key:
            return False
        try:
            client = self._client("bark")
            chunks = _split_by_bytes(message, 1800)
            total = len(chunks)
            for index, chunk in enumerate(chunks, 1):
                payload = {
                    "device_key": device_key,
                    "title": title,
                    "body": (f"({index}/{total})\n" if total > 1 else "") + chunk,
                    "group": "音乐监控",
                    "sound": "bell",
                    "isArchive": 1,
                }
                resp = await client.post(f"{server}/push", json=payload)
                resp.raise_for_status()
                data = resp.json()
                if data.get("code") not in (200, None):
                    raise RuntimeError(data.get("message") or f"Bark 返回 {data.get('code')}")
                if index < total:
                    await asyncio.sleep(0.3)
            return True
        except Exception as exc:
            logger.warning("Bark 通知失败：%s", exc)
            return False

    async def _send_wecom(self, message: str, title: str) -> bool:
        cfg = self.config.get("notification.wecom") or {}
        if not cfg.get("enabled") or not cfg.get("webhook_url"):
            return False
        client = self._client("wecom")
        chunks = _split_by_bytes(f"{title}\n{message}", 1750)
        total = len(chunks)
        ok = True
        for index, chunk in enumerate(chunks, 1):
            head = f"({index}/{total})\n" if total > 1 else ""
            try:
                resp = await client.post(
                    cfg["webhook_url"], json={"msgtype": "text", "text": {"content": head + chunk}}
                )
                resp.raise_for_status()
            except Exception as exc:
                logger.warning("企业微信通知失败(%s/%s)：%s", index, total, exc)
                ok = False
            if index < total:
                await asyncio.sleep(0.3)
        return ok

    async def _send_telegram(self, message: str, title: str) -> bool:
        cfg = self.config.get("notification.telegram") or {}
        if not cfg.get("enabled"):
            return False
        token = (cfg.get("bot_token") or "").strip()
        chat_id = str(cfg.get("chat_id") or "").strip()
        if not token or not chat_id:
            return False
        api_base = (cfg.get("api_base") or "").strip().rstrip("/") or "https://api.telegram.org"
        proxy = (cfg.get("proxy") or "").strip()
        url = f"{api_base}/bot{token}/sendMessage"
        client = self._client("telegram", proxy)
        chunks = _split_by_utf16(f"【{title}】\n{message}", 3800)
        total = len(chunks)
        ok = True
        for index, chunk in enumerate(chunks, 1):
            head = f"({index}/{total})\n" if total > 1 else ""
            try:
                resp = await client.post(
                    url,
                    json={"chat_id": chat_id, "text": head + chunk, "disable_web_page_preview": True},
                )
                resp.raise_for_status()
                data = resp.json()
                if not data.get("ok", False):
                    raise RuntimeError(data.get("description") or "Telegram 返回 ok=false")
            except Exception as exc:
                logger.warning("Telegram 通知失败(%s/%s)：%s", index, total, str(exc).replace(token, "***"))
                ok = False
            if index < total:
                await asyncio.sleep(0.4)
        return ok

    async def send(self, message: str, title: str = "音乐监控") -> dict[str, bool]:
        channels = {
            "webhook": self._send_webhook(message, title),
            "bark": self._send_bark(message, title),
            "wecom": self._send_wecom(message, title),
            "telegram": self._send_telegram(message, title),
        }
        results = await asyncio.gather(*channels.values(), return_exceptions=True)
        out: dict[str, bool] = {}
        for name, result in zip(channels.keys(), results, strict=False):
            ok = bool(result) if not isinstance(result, BaseException) else False
            out[name] = ok
            if self.repo:
                try:
                    await self.repo.log(name, ok, "" if ok else str(result) if isinstance(result, BaseException) else "")
                except Exception:
                    logger.debug("写通知日志失败", exc_info=True)
        return out

    # ---------- 业务模板 ----------
    async def _local_count(self, *, refresh: bool = False) -> int:
        if not self.library:
            return 0
        try:
            if refresh:
                # 汇总前强制刷新，刚下载完的歌曲才能算进本地总数
                self.library.invalidate()
            return await self.library.count_library()
        except Exception:
            return 0

    async def download_complete(self, song_name: str, quality: str = "", size: int = 0, directory: str = "") -> None:
        detail = " · ".join(part for part in (quality, human_size(size) if size else "") if part)
        local = await self._local_count()
        lines = [song_name, detail, f"本地：{local} 首" if local > 0 else None]
        await self.send(_compose(lines), "下载完成")

    async def download_failed(self, song_name: str, error: str) -> None:
        await self.send(_compose([song_name, error]), "下载失败")

    async def playlist_update(
        self, playlist_name: str, new_tracks: list[Any], total_count: int | None = None
    ) -> None:
        count = len(new_tracks)
        if count <= 0:
            return
        first = f"{playlist_name} +{count} 首"
        if total_count:
            first += f"（共 {int(total_count)} 首）"
        lines = [first]
        if count <= 3:
            lines.extend(f"· {label}" for label in (_track_label(item) for item in new_tracks) if label)
        await self.send(_compose(lines), "歌单更新")

    async def login_expired(self, platform_name: str, message: str) -> None:
        await self.send(
            _compose([f"{platform_name} 登录已失效，下载暂停。", message]),
            "登录失效",
        )

    async def monitor_failing(self, platform_name: str, error: str, failures: int) -> None:
        await self.send(
            _compose(
                [
                    f"{platform_name} 歌单监控连续失败 {failures} 次。",
                    error,
                    "请检查登录状态与网络。",
                ]
            ),
            "监控异常",
        )

    async def test_notification(self) -> None:
        await self.send("这是一条测试通知。收到说明通知渠道配置正确。", "通知测试")

    async def batch_report(
        self,
        title: str,
        entries: list[dict],
        *,
        batch_count: int,
        still_running: int = 0,
        platform_name: str = "",
        dual_platform: bool = False,
    ) -> None:
        """entries: label/status/detail/platform；只统计本批新增。"""
        total = int(batch_count or len(entries))
        if total <= 0:
            return
        stats: dict[str, int] = {}
        for entry in entries:
            status = entry.get("status") or "unknown"
            stats[status] = stats.get(status, 0) + 1
        success_count = stats.get("completed", 0) + stats.get("local_exists", 0)
        problems = [e for e in entries if e.get("status") not in ("completed", "local_exists")]
        success_labels = [
            str(e.get("label") or "").strip()
            for e in entries
            if e.get("status") in ("completed", "local_exists")
        ]
        success_labels = [label for label in success_labels if label]

        lines: list[str] = []
        if not problems:
            if total <= 3:
                lines.extend(success_labels)
            else:
                lines.append(f"{title}：{total} 首全部完成")
        else:
            if total <= 3:
                lines.extend(success_labels)
            else:
                lines.append(f"{title}：完成 {success_count} · 失败 {len(problems)}（本次新增 {total} 首）")
            for entry in problems[:8]:
                short = STATUS_SHORT.get(entry.get("status"), "⬜")
                label = str(entry.get("label") or "").strip()
                detail = str(entry.get("detail") or "").strip()
                lines.append(f"{short} {label}（{detail}）" if detail else f"{short} {label}")
            if len(problems) > 8:
                lines.append(f"…另有 {len(problems) - 8} 首未完成")
        if still_running:
            lines.append(f"（仍有 {still_running} 首在下载中）")
        local = await self._local_count(refresh=True)
        if local > 0:
            lines.append(f"本地：{local} 首")
        prefix = f"{platform_name}｜" if dual_platform and platform_name else ""
        await self.send(_compose(lines), f"{prefix}下载完成")
