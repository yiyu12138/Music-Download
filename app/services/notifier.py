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


def _split_by_bytes(text: str, max_bytes: int) -> list[str]:
    if len(text.encode("utf-8")) <= max_bytes:
        return [text]
    chunks, current = [], ""
    for line in text.split("\n"):
        candidate = f"{current}\n{line}" if current else line
        if current and len(candidate.encode("utf-8")) > max_bytes:
            chunks.append(current)
            current = line
        else:
            current = candidate
        while len(current.encode("utf-8")) > max_bytes:
            head = current.encode("utf-8")[:max_bytes].decode("utf-8", "ignore")
            if not head:
                head = current[:1]
            chunks.append(head)
            current = current[len(head):]
    if current:
        chunks.append(current)
    return chunks


def _split_by_chars(text: str, max_chars: int) -> list[str]:
    if len(text) <= max_chars:
        return [text]
    chunks, current = [], ""
    for line in text.split("\n"):
        candidate = f"{current}\n{line}" if current else line
        if current and len(candidate) > max_chars:
            chunks.append(current)
            current = line
        else:
            current = candidate
        while len(current) > max_chars:
            chunks.append(current[:max_chars])
            current = current[max_chars:]
    if current:
        chunks.append(current)
    return chunks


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
        chunks = _split_by_chars(f"【{title}】\n{message}", 3800)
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
    async def _local_count(self) -> int:
        if not self.library:
            return 0
        try:
            return await self.library.count_library()
        except Exception:
            return 0

    async def download_complete(self, song_name: str, quality: str, size: int = 0, directory: str = "") -> None:
        lines = [song_name]
        detail = " · ".join(part for part in (quality, human_size(size) if size else "") if part)
        if detail:
            lines.append(detail)
        local = await self._local_count()
        if local:
            lines.append(f"本地：{local} 首")
        await self.send("\n".join(lines), "下载完成")

    async def download_failed(self, song_name: str, error: str) -> None:
        await self.send(f"{song_name}\n{error}", "下载失败")

    async def login_expired(self, platform_name: str, message: str) -> None:
        await self.send(f"{platform_name} 登录已失效，下载暂停。\n{message}", "登录失效")

    async def monitor_failing(self, platform_name: str, error: str, failures: int) -> None:
        await self.send(
            f"{platform_name} 歌单监控连续失败 {failures} 次。\n{error}\n请检查登录状态与网络。",
            "监控异常",
        )

    async def batch_report(
        self,
        title: str,
        entries: list[dict],
        *,
        batch_count: int,
        still_running: int = 0,
        platform_name: str = "",
    ) -> None:
        """entries: label/status/detail；只统计本批，口径与交接文档一致。"""
        total = batch_count or len(entries)
        stats: dict[str, int] = {}
        for entry in entries:
            status = entry.get("status") or "unknown"
            stats[status] = stats.get(status, 0) + 1
        problems = [e for e in entries if e.get("status") not in ("completed", "local_exists")]
        prefix = f"{platform_name}｜" if platform_name else ""
        if not problems:
            if total <= 3:
                lines = [e.get("label", "") for e in entries]
            else:
                lines = [f"{title}：{total} 首全部完成"]
        else:
            if total <= 3:
                lines = [e.get("label", "") for e in entries if e.get("status") in ("completed", "local_exists")]
            else:
                lines = [
                    f"{title}：完成 {stats.get('completed', 0)} · 失败 {len(problems)}（本次新增 {total} 首）"
                ]
            for entry in problems[:8]:
                short = STATUS_SHORT.get(entry.get("status"), "⬜")
                detail = entry.get("detail") or ""
                lines.append(f"{short} {entry.get('label', '')}{f'（{detail}）' if detail else ''}")
            if len(problems) > 8:
                lines.append(f"…另有 {len(problems) - 8} 首未完成")
        if still_running:
            lines.append(f"（仍有 {still_running} 首在下载中）")
        local = await self._local_count()
        if local:
            lines.append(f"本地：{local} 首")
        await self.send("\n".join(lines), f"{prefix}下载完成")
