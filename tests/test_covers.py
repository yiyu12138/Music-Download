import os
import time

from app.api.covers import _allowed, cleanup_cover_cache


def test_cover_host_allowlist():
    assert _allowed("y.gtimg.cn")
    assert _allowed("p4.music.126.net")
    assert _allowed("music.qq.com")
    assert not _allowed("evil.com")
    assert not _allowed("gtimg.cn.evil.com")


def test_cleanup_cover_cache(tmp_path):
    directory = tmp_path / "cache" / "covers"
    directory.mkdir(parents=True)
    old = directory / "old.jpg"
    old.write_bytes(b"old")
    old_time = time.time() - 8 * 86400
    os.utime(old, (old_time, old_time))
    new = directory / "new.jpg"
    new.write_bytes(b"new")
    assert cleanup_cover_cache(tmp_path, days=7) == 1
    assert not old.exists()
    assert new.exists()
