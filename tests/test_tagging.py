from app.services.tagging import write_lrc_file


def test_write_lrc_next_to_audio(tmp_path):
    audio = tmp_path / "晴天 - 周杰伦.flac"
    audio.write_bytes(b"x")
    assert write_lrc_file(str(audio), {"lyrics": "[00:00.00]歌词"}) is True
    assert (tmp_path / "晴天 - 周杰伦.lrc").read_text(encoding="utf-8") == "[00:00.00]歌词"


def test_write_lrc_to_separate_dir(tmp_path):
    audio = tmp_path / "songs" / "晴天 - 周杰伦.flac"
    audio.parent.mkdir()
    audio.write_bytes(b"x")
    lrc_dir = tmp_path / "lyrics"
    assert write_lrc_file(str(audio), {"lyrics": "[00:00.00]歌词"}, str(lrc_dir)) is True
    assert (lrc_dir / "晴天 - 周杰伦.lrc").read_text(encoding="utf-8") == "[00:00.00]歌词"
    assert not (audio.parent / "晴天 - 周杰伦.lrc").exists()
