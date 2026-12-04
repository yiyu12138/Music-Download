import logging

import pytest

from app.core.logging_setup import RedactFilter
from app.services.notifier import Notifier, _split_by_bytes, _split_by_utf16, _utf16_units


class FakeLibrary:
    def __init__(self, count=74):
        self.count = count
        self.invalidated = 0

    def invalidate(self):
        self.invalidated += 1

    async def count_library(self):
        return self.count


class FakeConfig:
    def get(self, path, default=None):
        return default


class CaptureNotifier(Notifier):
    def __init__(self, library=None):
        super().__init__(FakeConfig(), library=library)
        self.captured = []

    async def send(self, message, title="音乐监控"):
        self.captured.append((title, message))
        return {}


def make_entries(completed=0, failed=0, waiting=0):
    entries = []
    for index in range(completed):
        entries.append({"label": f"成功{index + 1} - 歌手", "status": "completed"})
    for index in range(failed):
        entries.append(
            {"label": f"稻香{index + 1} - 歌手", "status": "failed", "detail": "HTTP 错误: 403 Forbidden"}
        )
    for index in range(waiting):
        entries.append({"label": f"等待{index + 1} - 歌手", "status": "waiting", "detail": "等待重试"})
    return entries


@pytest.mark.asyncio
async def test_single_download_complete():
    notifier = CaptureNotifier(FakeLibrary())
    await notifier.download_complete("晴天 - 周杰伦", "FLAC", 34078720)
    assert notifier.captured == [
        ("下载完成", "晴天 - 周杰伦\nFLAC · 32.5 MB\n本地：74 首")
    ]
    assert notifier.library.invalidated == 0


@pytest.mark.asyncio
async def test_single_download_complete_omits_missing_detail_and_zero_local():
    notifier = CaptureNotifier(FakeLibrary(0))
    await notifier.download_complete("晴天 - 周杰伦", "", 0)
    assert notifier.captured == [("下载完成", "晴天 - 周杰伦")]


@pytest.mark.asyncio
async def test_single_download_failed_keeps_raw_error():
    notifier = CaptureNotifier()
    await notifier.download_failed("晴天 - 周杰伦", "HTTP 错误: 403 Forbidden")
    assert notifier.captured == [("下载失败", "晴天 - 周杰伦\nHTTP 错误: 403 Forbidden")]


@pytest.mark.asyncio
async def test_playlist_update_three_or_less_lists_tracks():
    notifier = CaptureNotifier()
    await notifier.playlist_update("我喜欢", ["A - 甲", "B - 乙"], total_count=10)
    assert notifier.captured == [
        ("歌单更新", "我喜欢 +2 首（共 10 首）\n· A - 甲\n· B - 乙")
    ]


@pytest.mark.asyncio
async def test_playlist_update_more_than_three_omits_track_list_and_unknown_total():
    notifier = CaptureNotifier()
    await notifier.playlist_update("我喜欢", ["A - 甲", "B - 乙", "C - 丙", "D - 丁"])
    assert notifier.captured == [("歌单更新", "我喜欢 +4 首")]


@pytest.mark.asyncio
async def test_batch_all_success_more_than_three():
    notifier = CaptureNotifier(FakeLibrary())
    entries = make_entries(completed=12)
    await notifier.batch_report("我喜欢", entries, batch_count=12)
    assert notifier.captured == [("下载完成", "我喜欢：12 首全部完成\n本地：74 首")]


@pytest.mark.asyncio
async def test_batch_all_success_three_or_less():
    notifier = CaptureNotifier(FakeLibrary())
    entries = make_entries(completed=2)
    await notifier.batch_report("我喜欢", entries, batch_count=2)
    assert notifier.captured == [("下载完成", "成功1 - 歌手\n成功2 - 歌手\n本地：74 首")]


@pytest.mark.asyncio
async def test_batch_failure_more_than_three():
    notifier = CaptureNotifier(FakeLibrary())
    entries = make_entries(completed=11, failed=1)
    await notifier.batch_report("我喜欢", entries, batch_count=12)
    assert notifier.captured == [
        (
            "下载完成",
            "我喜欢：完成 11 · 失败 1（本次新增 12 首）\n"
            "❌ 稻香1 - 歌手（HTTP 错误: 403 Forbidden）\n"
            "本地：74 首",
        )
    ]


@pytest.mark.asyncio
async def test_batch_failure_three_or_less_lists_success_then_problems():
    notifier = CaptureNotifier(FakeLibrary(0))
    entries = make_entries(completed=2, failed=1)
    await notifier.batch_report("我喜欢", entries, batch_count=3)
    assert notifier.captured == [
        (
            "下载完成",
            "成功1 - 歌手\n成功2 - 歌手\n❌ 稻香1 - 歌手（HTTP 错误: 403 Forbidden）",
        )
    ]


@pytest.mark.asyncio
async def test_batch_folds_more_than_eight_problems_and_includes_running():
    notifier = CaptureNotifier(FakeLibrary(0))
    entries = make_entries(completed=11, failed=9)
    await notifier.batch_report("我喜欢", entries, batch_count=20, still_running=2)
    title, message = notifier.captured[0]
    assert title == "下载完成"
    lines = message.splitlines()
    assert lines[0] == "我喜欢：完成 11 · 失败 9（本次新增 20 首）"
    assert len([line for line in lines if line.startswith("❌")]) == 8
    assert "…另有 1 首未完成" in lines
    assert lines[-1] == "（仍有 2 首在下载中）"


@pytest.mark.asyncio
async def test_batch_dual_platform_title_only_when_requested():
    notifier = CaptureNotifier(FakeLibrary(0))
    entries = make_entries(completed=1)
    await notifier.batch_report(
        "我喜欢", entries, batch_count=1, platform_name="QQ 音乐", dual_platform=True
    )
    assert notifier.captured[0][0] == "QQ 音乐｜下载完成"


@pytest.mark.asyncio
async def test_login_expired_and_monitor_failing():
    notifier = CaptureNotifier()
    await notifier.login_expired("QQ 音乐", "Cookie 已过期")
    await notifier.monitor_failing("网易云", "接口 500", 3)
    assert notifier.captured == [
        ("登录失效", "QQ 音乐 登录已失效，下载暂停。\nCookie 已过期"),
        ("监控异常", "网易云 歌单监控连续失败 3 次。\n接口 500\n请检查登录状态与网络。"),
    ]


@pytest.mark.asyncio
async def test_test_notification():
    notifier = CaptureNotifier()
    await notifier.test_notification()
    assert notifier.captured == [
        ("通知测试", "这是一条测试通知。收到说明通知渠道配置正确。")
    ]


def test_telegram_split_by_utf16_never_breaks_characters():
    text = "汉" * 4000
    chunks = _split_by_utf16(text, 3800)
    assert len(chunks) == 2
    assert all(_utf16_units(chunk) <= 3800 for chunk in chunks)
    assert "".join(chunks) == text
    assert "\ufffd" not in "".join(chunks)


def test_telegram_split_counts_emoji_as_two_units():
    text = "🎵" * 2000
    chunks = _split_by_utf16(text, 3800)
    assert all(_utf16_units(chunk) <= 3800 for chunk in chunks)
    assert "".join(chunks) == text


def test_byte_split_never_breaks_characters():
    text = "汉" * 2000
    chunks = _split_by_bytes(text, 1800)
    assert all(len(chunk.encode("utf-8")) <= 1800 for chunk in chunks)
    assert "".join(chunks) == text


def test_log_redacts_telegram_token():
    record = logging.LogRecord(
        "httpx",
        logging.INFO,
        __file__,
        1,
        "HTTP Request: POST https://api.telegram.org/bot123456:ABC-def_ghi/sendMessage",
        (),
        None,
    )
    assert RedactFilter().filter(record) is True
    message = record.getMessage()
    assert "123456:ABC-def_ghi" not in message
    assert "/bot***" in message
