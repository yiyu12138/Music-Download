import time

import pytest

from app.core.db import Database
from app.repositories.playlists import PlaylistRepo
from app.repositories.state import BatchRepo
from app.repositories.tasks import TaskRepo
from app.services.library import DirIndex, human_size, sanitize_component


@pytest.fixture
async def repos(tmp_path):
    db = Database(tmp_path / "music.db")
    await db.connect()
    yield db, TaskRepo(db), PlaylistRepo(db), BatchRepo(db)
    await db.close()


async def test_task_lifecycle(repos):
    db, tasks, _, _ = repos
    task_id = await tasks.create(platform="qq", track_id="m1", song_name="歌 - 手")
    task = await tasks.get(task_id)
    assert task["status"] == "queued"

    await tasks.set_status(task_id, "downloading", progress=42)
    task = await tasks.get(task_id)
    assert task["status"] == "downloading" and task["progress"] == 42

    await tasks.set_status(task_id, "waiting_for_retry", retry_at=int(time.time()) - 1)
    due = await tasks.waiting_due()
    assert len(due) == 1

    # 同一平台 + track_id 幂等 upsert
    same = await tasks.create(platform="qq", track_id="m1", song_name="歌 - 手", force=True)
    assert same == task_id

    await tasks.set_status(task_id, "completed", file_path="/tmp/x.flac", file_size=10)
    assert (await tasks.counts())["completed"] == 1
    await tasks.reset_interrupted()
    assert (await tasks.get(task_id))["status"] == "completed"


async def test_reset_interrupted(repos):
    _, tasks, _, _ = repos
    a = await tasks.create(platform="qq", track_id="a", song_name="A")
    b = await tasks.create(platform="netease", track_id="b", song_name="B")
    assert await tasks.reset_interrupted() == 2
    assert (await tasks.get(a))["status"] == "failed"
    assert (await tasks.get(b))["error"] == "程序重启导致中断"


async def test_playlist_known_tracks(repos):
    _, _, playlists, _ = repos
    row = await playlists.upsert("qq", "123", "我喜欢")
    await playlists.set_monitored(row["id"], True)
    await playlists.add_tracks(row["id"], ["a", "b", "c"])
    assert await playlists.known_ids(row["id"]) == {"a", "b", "c"}
    await playlists.remove_tracks(row["id"], ["b"])
    assert await playlists.known_ids(row["id"]) == {"a", "c"}
    rows = await playlists.monitored("qq")
    assert len(rows) == 1 and rows[0]["title"] == "我喜欢"


async def test_batch_and_annotations(repos):
    _, tasks, playlists, batches = repos
    row = await playlists.upsert("netease", "9", "测试歌单")
    batch = await batches.create(platform="netease", playlist_id=row["id"], title="测试歌单", source="monitor", total=0)
    await tasks.create(platform="netease", track_id="s1", song_name="一 - 甲", batch_id=batch)
    await tasks.create(platform="netease", track_id="s2", song_name="二 - 乙", batch_id=batch)
    await batches.set_total(batch, 2)
    batch_tasks = await tasks.batch_tasks(batch)
    assert len(batch_tasks) == 2
    mapping = await tasks.map_by_keys("netease", ["s1", "s2", "s3"])
    assert set(mapping) == {"s1", "s2"}


def test_library_helpers(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "晴天 - 周杰伦.flac").write_bytes(b"x")
    (tmp_path / "a" / "黄昏 - 周传雄.flac").write_bytes(b"x")
    (tmp_path / "a" / "黄昏 - 罗文.flac").write_bytes(b"x")
    (tmp_path / "a" / "月半小夜曲 – 李克勤.flac").write_bytes(b"x")
    index = DirIndex(str(tmp_path))
    assert index.find("晴天 - 周杰伦") is not None
    assert index.find("晴天") is not None
    # 同名不同歌手必须各找各的，不能互相顶替
    assert index.find("黄昏 - 周传雄").endswith("黄昏 - 周传雄.flac")
    assert index.find("黄昏 - 罗文").endswith("黄昏 - 罗文.flac")
    assert index.find("黄昏 - 陈奕迅") is None
    # 只给歌名、目录里有两首同名歌时不做猜测
    assert index.find("黄昏") is None
    # 全角/长破折号也能拆出歌手
    assert index.find("月半小夜曲 - 李克勤").endswith("月半小夜曲 – 李克勤.flac")
    assert human_size(1024 * 1024 * 3) == "3.0 MB"
    assert sanitize_component('a/b\\c:*?"<>|') == "abc"


async def test_task_create_returns_real_id_after_upsert(repos):
    _, tasks, _, _ = repos
    first = await tasks.create(platform="qq", track_id="same", song_name="一 - 甲")
    other = await tasks.create(platform="qq", track_id="other", song_name="二 - 乙")
    again = await tasks.create(platform="qq", track_id="same", song_name="一 - 甲", force=True)
    # ON CONFLICT DO UPDATE 后必须回查真实 id，不能拿 lastrowid
    assert again == first
    assert other != first
