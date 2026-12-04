
import pytest

from app.core.paths import atomic_write, is_within, sanitize_component, validate_user_path


def test_sanitize_component():
    assert sanitize_component('a/b\\c:*?"<>|') == "abc"
    assert sanitize_component("  ") == "未命名"
    assert sanitize_component("x" * 300)[:1] == "x"


def test_atomic_write_replaces_and_keeps_old_on_error(tmp_path):
    path = tmp_path / "config.json"
    atomic_write(path, b"first")
    assert path.read_bytes() == b"first"
    with pytest.raises(TypeError):
        atomic_write(path, "not-bytes")  # type: ignore[arg-type]
    assert path.read_bytes() == b"first"
    assert not list(tmp_path.glob("*.tmp"))


def test_is_within(tmp_path):
    root = tmp_path / "music"
    root.mkdir()
    child = root / "a" / "b.mp3"
    child.parent.mkdir()
    child.write_bytes(b"x")
    assert is_within(child, root)
    assert not is_within(tmp_path / "other.mp3", root)


def test_validate_user_path(tmp_path):
    assert validate_user_path(str(tmp_path)) == tmp_path
    with pytest.raises(ValueError):
        validate_user_path("relative/path")
    with pytest.raises(ValueError):
        validate_user_path("/tmp/../etc")
