"""应用服务容器：构造与生命周期。"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from pathlib import Path

from app.core.config import ConfigManager
from app.core.db import Database
from app.core.events import EventBus, bus
from app.core.security import AuthStore
from app.core.supervisor import Supervisor
from app.providers.registry import ProviderRegistry
from app.repositories.playlists import PlaylistRepo
from app.repositories.state import AccountRepo, BatchRepo, NotificationRepo
from app.repositories.tasks import TaskRepo
from app.services.cleanup import DailyCleanup
from app.services.downloader import Downloader
from app.services.library import Library
from app.services.lxsource import SourceManager
from app.services.metadata import MetadataService
from app.services.monitor import MonitorService
from app.services.notifier import Notifier
from app.services.recommend import Recommender

logger = logging.getLogger(__name__)


@dataclass
class Services:
    data_dir: Path
    config: ConfigManager
    db: Database
    auth: AuthStore
    providers: ProviderRegistry
    tasks: TaskRepo
    playlists: PlaylistRepo
    batches: BatchRepo
    accounts: AccountRepo
    notifications: NotificationRepo
    library: Library
    lx: SourceManager
    notifier: Notifier
    downloader: Downloader
    monitor: MonitorService
    recommender: Recommender
    metadata: MetadataService
    supervisor: Supervisor
    bus: EventBus


async def build_services(data_dir: Path) -> Services:
    data_dir = Path(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    config = ConfigManager(data_dir)
    db = Database(data_dir / "music.db")
    await db.connect()
    auth = AuthStore(data_dir)
    providers = ProviderRegistry(config, data_dir)
    tasks = TaskRepo(db)
    playlists = PlaylistRepo(db)
    batches = BatchRepo(db)
    accounts = AccountRepo(db)
    notifications = NotificationRepo(db)
    library = Library(config)
    lx = SourceManager(config, data_dir)
    notifier = Notifier(config, notifications, library)
    downloader = Downloader(
        config=config,
        db=db,
        tasks=tasks,
        accounts=accounts,
        batches=batches,
        providers=providers,
        lx=lx,
        library=library,
        notifier=notifier,
        bus=bus,
        data_dir=data_dir,
    )
    monitor = MonitorService(
        config=config,
        db=db,
        playlists=playlists,
        tasks=tasks,
        batches=batches,
        accounts=accounts,
        providers=providers,
        downloader=downloader,
        library=library,
        notifier=notifier,
        bus=bus,
    )
    supervisor = Supervisor(db)
    supervisor.register("monitor", monitor.tick, 30)
    supervisor.register("download.retry", downloader.retry_waiting, 60)
    recommender = Recommender(
        config=config, db=db, providers=providers, tasks=tasks, library=library
    )
    metadata = MetadataService(
        config=config, db=db, tasks=tasks, providers=providers, library=library
    )
    services = Services(
        data_dir=data_dir,
        config=config,
        db=db,
        auth=auth,
        providers=providers,
        tasks=tasks,
        playlists=playlists,
        batches=batches,
        accounts=accounts,
        notifications=notifications,
        library=library,
        lx=lx,
        notifier=notifier,
        downloader=downloader,
        monitor=monitor,
        recommender=recommender,
        metadata=metadata,
        supervisor=supervisor,
        bus=bus,
    )
    config.add_listener(lambda cfg: downloader.resize(cfg.download.max_concurrent))
    return services


async def start_services(services: Services) -> None:
    # 启动自检：只告警，不阻止启动
    try:
        await services.library.count_library()
    except Exception as exc:
        logger.warning("下载目录不可读：%s", exc)
    if services.lx.available:
        try:
            await services.lx.startup()
        except Exception as exc:
            logger.warning("下载源初始化失败：%s", exc)
    else:
        logger.warning("未安装 quickjs，自定义下载源不可用")
    await services.downloader.start()
    services.supervisor.register(
        "cleanup.daily",
        DailyCleanup(services.db, services.tasks, services.data_dir, services.metadata).tick,
        3600,
    )
    services.supervisor.start_all()

    async def restore_accounts() -> None:
        try:
            result = await asyncio.wait_for(services.providers.restore_all(), timeout=30)
            for platform, account in result.items():
                if account:
                    await services.accounts.upsert(
                        platform,
                        display_name=account.nickname,
                        avatar_url=account.avatar_url,
                        logged_in=True,
                    )
                else:
                    await services.accounts.upsert(platform, logged_in=False)
            logger.info("账号登录态恢复完成：%s", {k: bool(v) for k, v in result.items()})
        except TimeoutError:
            logger.warning("恢复账号登录态超时，稍后可由页面刷新触发")
        except Exception as exc:
            logger.warning("恢复账号登录态失败：%s", exc)

    asyncio.create_task(restore_accounts(), name="restore-accounts")


async def stop_services(services: Services) -> None:
    await services.supervisor.stop()
    await services.downloader.stop()
    await services.notifier.close()
    await services.providers.close()
    await services.db.close()
