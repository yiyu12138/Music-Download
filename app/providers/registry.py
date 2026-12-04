"""Provider 注册表。"""

from __future__ import annotations

import logging
from pathlib import Path

from app.core.config import ConfigManager
from app.providers.base import Account, Provider
from app.providers.netease import NeteaseProvider
from app.providers.qq import QQProvider

logger = logging.getLogger(__name__)


class ProviderRegistry:
    def __init__(self, config: ConfigManager, data_dir: Path) -> None:
        self.config = config
        self.data_dir = Path(data_dir)
        self.providers: dict[str, Provider] = {
            "qq": QQProvider(config, self.data_dir),
            "netease": NeteaseProvider(config, self.data_dir),
        }

    def get(self, platform: str) -> Provider:
        provider = self.providers.get(platform)
        if provider is None:
            raise KeyError(f"未知平台：{platform}")
        return provider

    def platform_name(self, platform: str) -> str:
        return self.get(platform).display_name

    async def restore_all(self) -> dict[str, Account | None]:
        result: dict[str, Account | None] = {}
        for name, provider in self.providers.items():
            try:
                result[name] = await provider.restore_session()
            except Exception as exc:
                logger.warning("恢复 %s 登录态失败：%s", name, exc)
                result[name] = None
        return result

    async def close(self) -> None:
        for provider in self.providers.values():
            try:
                await provider.close()
            except Exception:
                pass
