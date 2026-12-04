
import pytest

from app.core.config import ConfigManager
from app.core.db import Database
from app.core.events import EventBus
from app.providers.base import Account, Playlist, PlaylistDetail, Track
from app.repositories.playlists import PlaylistRepo
from app.repositories.state import AccountRepo, BatchRepo
from app.repositories.tasks import TaskRepo
from app.services.library import Library
from app.services.monitor import MonitorService


class FakeProvider:
    platform = "qq"
    display_name = "QQ 音乐"

    def __init__(self):
        self.tracks = [Track(id="a", name="旧歌", artists=["歌手"]), Track(id="b", name="新歌", artists=["歌手"])]
        self.fail = False

    async def account(self):
        return Account(platform="qq", nickname="测试")

    async def get_playlist(self, playlist_id):
        if self.fail:
            raise RuntimeError("接口 500")
        return PlaylistDetail(
            playlist=Playlist(id=playlist_id, title="我喜欢", track_count=len(self.tracks)),
            tracks=list(self.tracks),
        )


class FakeProviders:
    def __init__(self, provider):
        self.providers = {"qq": provider}

    def get(self, platform):
        return self.providers[platform]

    def platform_name(self, platform):
        return "QQ 音乐"


class FakeDownloader:
    def __init__(self, tasks):
        self.tasks = tasks
        self.calls = []

    async def enqueue(self, platform, track, **kwargs):
        self.calls.append((track.id, kwargs.get("batch_id")))
        return await self.tasks.create(
            platform=platform,
            track_id=track.id,
            song_name=track.display_name,
            batch_id=kwargs.get("batch_id"),
            playlist_mode=True,
        )


class FakeNotifier:
    def __init__(self):
        self.reports = []
        self.failures = []

    async def batch_report(self, title, entries, *, batch_count, still_running=0, platform_name=""):
        self.reports.append(
            {"title": title, "entries": entries, "batch_count": batch_count, "still_running": still_running}
        )

    async def monitor_failing(self, platform_name, error, failures):
        self.failures.append((platform_name, error, failures))


@pytest.fixture
async def env(tmp_path):
    db = Database(tmp_path / "music.db")
    await db.connect()
    config = ConfigManager(tmp_path / "data")
    tasks = TaskRepo(db)
    playlists = PlaylistRepo(db)
    batches = BatchRepo(db)
    provider = FakeProvider()
    notifier = FakeNotifier()
    downloader = FakeDownloader(tasks)
    monitor = MonitorService(
        config=config,
        db=db,
        playlists=playlists,
        tasks=tasks,
        batches=batches,
        accounts=AccountRepo(db),
        providers=FakeProviders(provider),
        downloader=downloader,
        library=Library(config),
        notifier=notifier,
        bus=EventBus(),
    )
    yield monitor, provider, playlists, tasks, batches, notifier, downloader
    await db.close()


async def test_monitor_discovers_and_reports_batch(env):
    monitor, provider, playlists, tasks, batches, notifier, downloader = env
    row = await playlists.upsert("qq", "201", "我喜欢")
    await playlists.set_monitored(row["id"], True)
    await playlists.add_tracks(row["id"], ["a"])

    await monitor.tick()
    assert [call[0] for call in downloader.calls] == ["b"]
    assert await playlists.known_ids(row["id"]) == {"a", "b"}

    batch = (await batches.running())[0]
    batch_tasks = await tasks.batch_tasks(batch["id"])
    assert len(batch_tasks) == 1
    await tasks.set_status(batch_tasks[0]["id"], "completed", quality="FLAC")

    # 另一条不属于本批的失败任务不能计入本次汇报
    await tasks.create(platform="qq", track_id="z", song_name="别的歌")

    await monitor.settle_batches()
    assert len(notifier.reports) == 1
    report = notifier.reports[0]
    assert report["batch_count"] == 1
    assert [e["label"] for e in report["entries"]] == ["新歌 - 歌手"]
    assert report["entries"][0]["status"] == "completed"


async def test_monitor_failure_does_not_kill_loop(env):
    monitor, provider, playlists, tasks, batches, notifier, _ = env
    row = await playlists.upsert("qq", "201", "我喜欢")
    await playlists.set_monitored(row["id"], True)
    await playlists.add_tracks(row["id"], ["a"])

    provider.fail = True
    await monitor.tick()
    health = await monitor.health()
    assert health["qq"]["consecutive_failures"] == 1
    assert "接口 500" in health["qq"]["last_error"]

    provider.fail = False
    monitor.wake_now()
    await monitor.tick()
    health = await monitor.health()
    assert health["qq"]["consecutive_failures"] == 0
