import pytest

from app.core.config import ConfigManager
from app.services.notifier import Notifier


@pytest.fixture
def notifier(tmp_path):
    config = ConfigManager(tmp_path)
    n = Notifier(config)
    captured = []

    async def fake_send(message, title="音乐监控"):
        captured.append((title, message))
        return {}

    n.send = fake_send
    n.captured = captured
    return n


async def test_batch_all_success(notifier):
    entries = [{"label": f"歌{i} - 手", "status": "completed", "detail": "FLAC"} for i in range(5)]
    await notifier.batch_report("我喜欢", entries, batch_count=5)
    assert "我喜欢：5 首全部完成" in notifier.captured[-1][1]


async def test_batch_with_failures(notifier):
    entries = [{"label": f"歌{i} - 手", "status": "completed", "detail": "FLAC"} for i in range(11)]
    entries.append({"label": "坏歌 - 手", "status": "failed", "detail": "HTTP 403"})
    await notifier.batch_report("我喜欢", entries, batch_count=12)
    text = notifier.captured[-1][1]
    assert "我喜欢：完成 11 · 失败 1（本次新增 12 首）" in text
    assert "❌ 坏歌 - 手（HTTP 403）" in text


async def test_batch_small_lists_names(notifier):
    entries = [
        {"label": "A - 1", "status": "completed", "detail": ""},
        {"label": "B - 2", "status": "local_exists", "detail": ""},
    ]
    await notifier.batch_report("小歌单", entries, batch_count=2)
    text = notifier.captured[-1][1]
    assert "A - 1" in text and "B - 2" in text


async def test_batch_caps_failure_lines(notifier):
    entries = [{"label": f"坏{i}", "status": "failed", "detail": "x"} for i in range(12)]
    await notifier.batch_report("大歌单", entries, batch_count=12, still_running=1)
    text = notifier.captured[-1][1]
    assert "…另有 4 首未完成" in text
    assert "仍有 1 首在下载中" in text
