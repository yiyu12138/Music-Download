import asyncio

import httpx
import pytest

from app.core.config import ConfigManager
from app.core.db import Database
from app.core.events import EventBus
from app.providers.base import Lyrics, StreamInfo, Track
from app.repositories.state import AccountRepo, BatchRepo
from app.repositories.tasks import TaskRepo
from app.services.downloader import Downloader
from app.services.library import Library


class FakeProvider:
    platform = "qq"
    display_name = "QQ 音乐"

    async def get_download_url(self, track_id):
        return StreamInfo(url=f"https://fake.local/{track_id}.mp3", quality="MP3", extension=".mp3")

    async def get_track(self, track_id):
        return Track(id=track_id, name="测试歌", artists=["测试歌手"], album="专辑")

    async def get_lyrics(self, track_id):
        return Lyrics()


class FakeProviders:
    def __init__(self):
        self.providers = {"qq": FakeProvider()}

    def get(self, platform):
        return self.providers[platform]

    def platform_name(self, platform):
        return "QQ 音乐"


class FakeLx:
    def __init__(self):
        self.available = True

    async def resolve(self, platform, info):
        return None


class FakeNotifier:
    def __init__(self):
        self.calls = []

    async def download_complete(self, *args):
        self.calls.append(("complete", args))

    async def download_failed(self, *args):
        self.calls.append(("failed", args))

    async def login_expired(self, *args):
        self.calls.append(("login_expired", args))


def make_downloader(tmp_path):
    data = tmp_path / "data"
    config = ConfigManager(data)
    downloads = tmp_path / "music"
    config.update(
        {
            "download": {
                "channel": "official",
                "default_dir": str(downloads / "single"),
                "downloads_root": str(downloads),
                "write_tags": False,
                "write_lyrics": False,
            }
        }
    )
    return Downloader(
        config=config,
        db=None,
        tasks=None,
        accounts=None,
        batches=None,
        providers=FakeProviders(),
        lx=FakeLx(),
        library=Library(config),
        notifier=FakeNotifier(),
        bus=EventBus(),
        data_dir=data,
    )


async def wait_terminal(downloader, task_id, timeout=5.0):
    for _ in range(int(timeout * 20)):
        task = await downloader.tasks.get(task_id)
        if task and task["status"] not in ("queued", "downloading"):
            return task
        await asyncio.sleep(0.05)
    raise AssertionError("任务未在超时内结束")


@pytest.fixture
async def downloader(tmp_path):
    data = tmp_path / "data"
    db = Database(data / "music.db")
    await db.connect()
    d = make_downloader(tmp_path)
    d.db = db
    d.tasks = TaskRepo(db)
    d.accounts = AccountRepo(db)
    d.batches = BatchRepo(db)
    await d.start()
    if d._http:
        await d._http.aclose()
    d._http = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, content=b"x" * 1000)),
        follow_redirects=True,
        trust_env=False,
    )
    yield d
    await d.stop()
    await db.close()


async def test_download_atomic_and_dedupe(downloader, tmp_path):
    task_id = await downloader.enqueue("qq", Track(id="t1", name="测试歌", artists=["测试歌手"]))
    task = await wait_terminal(downloader, task_id)
    assert task["status"] == "completed"
    assert task["file_size"] == 1000
    path = tmp_path / "music" / "single" / "测试歌 - 测试歌手.mp3"
    assert path.exists()
    assert not (tmp_path / "music" / "single" / "测试歌 - 测试歌手.mp3.part").exists()
    assert ("complete",) == downloader.notifier.calls[0][:1]

    # 已完成任务再次入队应被跳过
    again = await downloader.enqueue("qq", Track(id="t1", name="测试歌", artists=["测试歌手"]))
    assert again is None


async def test_download_local_exists(downloader, tmp_path):
    target = tmp_path / "music" / "single"
    target.mkdir(parents=True, exist_ok=True)
    (target / "已有歌 - 某歌手.mp3").write_bytes(b"already")
    task_id = await downloader.enqueue("qq", Track(id="t2", name="已有歌", artists=["某歌手"]))
    task = await wait_terminal(downloader, task_id)
    assert task["status"] == "local_exists"
    assert task["file_size"] == 7
    assert task["file_path"].endswith("已有歌 - 某歌手.mp3")


async def test_cancel_queued_task(downloader):
    # 暂停 worker 消费，模拟排队中取消
    await downloader.pool.stop()
    task_id = await downloader.enqueue("qq", Track(id="t3", name="取消歌", artists=["某歌手"]))
    assert await downloader.cancel(task_id) is True
    task = await downloader.tasks.get(task_id)
    assert task["status"] == "cancelled"
