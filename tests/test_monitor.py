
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
    # 增量模式：a 已在 known_ids（老歌），不会自动补；只下新歌 b
    assert [call[0] for call in downloader.calls] == ["b"]
    assert await playlists.known_ids(row["id"]) == {"a", "b"}

    batch = (await batches.running())[0]
    batch_tasks = await tasks.batch_tasks(batch["id"])
    assert len(batch_tasks) == 1
    for task in batch_tasks:
        await tasks.set_status(task["id"], "completed", quality="FLAC")

    # 另一条不属于本批的失败任务不能计入本次汇报
    await tasks.create(platform="qq", track_id="z", song_name="别的歌")

    await monitor.settle_batches()
    assert len(notifier.reports) == 1
    report = notifier.reports[0]
    assert report["batch_count"] == 1
    assert [e["label"] for e in report["entries"]] == ["新歌 - 歌手"]
    assert [e["status"] for e in report["entries"]] == ["completed"]


async def test_monitor_skips_present_files_and_failed_tasks(env, tmp_path):
    monitor, provider, playlists, tasks, batches, notifier, downloader = env
    row = await playlists.upsert("qq", "201", "我喜欢")
    await playlists.set_monitored(row["id"], True)
    lib = tmp_path / "lib"
    lib.mkdir()
    (lib / "旧歌 - 歌手.flac").write_bytes(b"fake")
    await playlists.update_settings(row["id"], download_dir=str(lib))

    # b 曾经失败过：不要每轮重复入队
    task_id = await tasks.create(platform="qq", track_id="b", song_name="新歌 - 歌手")
    await tasks.set_status(task_id, "failed", error="网络错误")

    await monitor.tick()
    assert downloader.calls == []


async def test_monitor_queues_missing_but_skips_present(env, tmp_path):
    monitor, provider, playlists, tasks, batches, notifier, downloader = env
    row = await playlists.upsert("qq", "202", "我喜欢")
    await playlists.set_monitored(row["id"], True)
    lib = tmp_path / "lib2"
    lib.mkdir()
    (lib / "旧歌 - 歌手.flac").write_bytes(b"fake")
    await playlists.update_settings(row["id"], download_dir=str(lib))

    await monitor.tick()
    assert [call[0] for call in downloader.calls] == ["b"]


async def test_monitor_trusts_existing_task_file_over_stale_index(env, tmp_path):
    monitor, provider, playlists, tasks, batches, notifier, downloader = env
    row = await playlists.upsert("qq", "203", "我喜欢")
    await playlists.set_monitored(row["id"], True)
    lib = tmp_path / "empty-lib"
    lib.mkdir()
    await playlists.update_settings(row["id"], download_dir=str(lib))

    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    existing = elsewhere / "旧歌 - 歌手.flac"
    existing.write_bytes(b"fake")
    task_id = await tasks.create(platform="qq", track_id="a", song_name="旧歌 - 歌手")
    await tasks.set_status(task_id, "completed", file_path=str(existing), file_size=4)

    await monitor.tick()
    assert [call[0] for call in downloader.calls] == ["b"]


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


async def test_monitor_same_title_different_artist_is_new(env, tmp_path):
    monitor, provider, playlists, tasks, batches, notifier, downloader = env
    provider.tracks = [
        Track(id="a", name="黄昏", artists=["周传雄"]),
        Track(id="b", name="黄昏", artists=["罗文"]),
    ]
    row = await playlists.upsert("qq", "201", "我喜欢")
    await playlists.set_monitored(row["id"], True)
    await playlists.add_tracks(row["id"], ["a"])  # a 是监控前就有的老歌
    lib = tmp_path / "dupe-lib"
    lib.mkdir()
    (lib / "黄昏 - 周传雄.flac").write_bytes(b"fake")
    await playlists.update_settings(row["id"], download_dir=str(lib))

    await monitor.tick()
    # 目录里已有周传雄，但罗文是新歌，必须下载
    assert [call[0] for call in downloader.calls] == ["b"]


async def test_backfill_downloads_missing_and_syncs_known(env, tmp_path):
    monitor, provider, playlists, tasks, batches, notifier, downloader = env
    row = await playlists.upsert("qq", "201", "我喜欢")
    await playlists.set_monitored(row["id"], True)
    lib = tmp_path / "backfill-lib"
    lib.mkdir()
    (lib / "旧歌 - 歌手.flac").write_bytes(b"fake")
    await playlists.update_settings(row["id"], download_dir=str(lib))

    result = await monitor.backfill_playlist("qq", "201")
    assert result["added"] == 1
    assert result["skipped"] == 1
    assert [call[0] for call in downloader.calls] == ["b"]
    assert await playlists.known_ids(row["id"]) == {"a", "b"}
