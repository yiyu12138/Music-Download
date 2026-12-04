import pytest

from app.core.config import ConfigManager
from app.core.db import Database
from app.providers.base import Account, Track
from app.repositories.tasks import TaskRepo
from app.services.library import Library
from app.services.recommend import Recommender


class FakeProvider:
    platform = "qq"
    display_name = "QQ 音乐"

    async def account(self):
        return Account(platform="qq", nickname="测试")

    async def get_recommendations(self, limit=20):
        return [
            Track(id="daily1", name="每日推荐歌", artists=["甲"]),
            Track(id="existing", name="已入库歌", artists=["乙"]),
            Track(id="local1", name="本地已有歌", artists=["丁"]),
        ]

    async def get_similar_tracks(self, track_id, limit=10):
        return [
            Track(id=f"sim-{track_id}", name=f"相似{track_id}", artists=["丙"]),
            Track(id="daily1", name="每日推荐歌", artists=["甲"]),
        ]


class FakeProviders:
    def __init__(self):
        self.providers = {"qq": FakeProvider()}

    def get(self, platform):
        return self.providers[platform]

    def platform_name(self, platform):
        return "QQ 音乐"


@pytest.fixture
async def env(tmp_path):
    db = Database(tmp_path / "music.db")
    await db.connect()
    config = ConfigManager(tmp_path / "data")
    downloads = tmp_path / "music"
    downloads.mkdir()
    config.update({"download": {"downloads_root": str(downloads), "default_dir": str(downloads)}})
    tasks = TaskRepo(db)
    seed = await tasks.create(platform="qq", track_id="seed", song_name="种子歌 - 手")
    await tasks.set_status(seed, "completed", file_path=str(downloads / "种子歌 - 手.flac"))
    existing = await tasks.create(platform="qq", track_id="existing", song_name="已入库歌 - 乙")
    await tasks.set_status(existing, "completed")
    (downloads / "本地已有歌 - 丁.flac").write_bytes(b"x")
    rec = Recommender(
        config=config,
        db=db,
        providers=FakeProviders(),
        tasks=tasks,
        library=Library(config),
    )
    yield rec, downloads
    await db.close()


async def test_recommend_filters_and_dedupes(env):
    rec, downloads = env
    data = await rec.feed(limit=10)
    names = [item["track"]["name"] for item in data["items"]]
    assert "每日推荐歌" in names
    assert "相似seed" in names
    assert "已入库歌" not in names  # 任务表已有
    # 理由来自种子
    sim = next(item for item in data["items"] if item["track"]["name"] == "相似seed")
    assert "种子歌" in sim["reason"]


async def test_recommend_filters_local_file(env):
    rec, _ = env
    data = await rec.feed(limit=10)
    names = [item["track"]["name"] for item in data["items"]]
    assert "本地已有歌" not in names


async def test_recommend_cache(env):
    rec, _ = env
    first = await rec.feed(limit=5)
    second = await rec.feed(limit=5)
    assert first["generated_at"] == second["generated_at"]
    refreshed = await rec.feed(limit=5, refresh=True)
    assert refreshed["generated_at"] >= first["generated_at"]
