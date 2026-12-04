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


from mutagen.id3 import ID3

from app.services.tagging import _write_flac, _write_id3


class FakeFlac(dict):
    def __init__(self):
        super().__init__()
        self.pictures = []

    def clear_pictures(self):
        self.pictures.clear()

    def add_picture(self, picture):
        self.pictures.append(picture)


def _full_info():
    return {
        "name": "黄昏",
        "singer": ["周传雄"],
        "album": "Transfer",
        "track": 8,
        "year": "2000",
        "album_artist": "周传雄",
        "track_total": 12,
        "disc_no": 1,
        "disc_total": 2,
        "release_date": "2000-12-25",
        "label": "索尼音乐",
        "composer": "周传雄",
        "lyricist": "陈信荣",
        "bpm": 90,
        "comment": "电视剧主题曲",
        "album_type": "录音室专辑",
        "cover_url": "",
    }


def test_flac_writes_extended_tags():
    audio = FakeFlac()
    _write_flac(audio, _full_info(), b"jpg")
    assert audio["albumartist"] == "周传雄"
    assert audio["tracknumber"] == "8"
    assert audio["tracktotal"] == "12"
    assert audio["discnumber"] == "1"
    assert audio["disctotal"] == "2"
    assert audio["date"] == "2000-12-25"
    assert audio["label"] == "索尼音乐"
    assert audio["composer"] == "周传雄"
    assert audio["lyricist"] == "陈信荣"
    assert audio["bpm"] == "90"
    assert audio["comment"] == "电视剧主题曲"
    assert len(audio.pictures) == 1
    assert "metadata_block_picture" in audio


def test_id3_writes_extended_tags():
    audio = ID3()
    _write_id3(audio, _full_info(), None)
    assert audio["TPE2"].text == ["周传雄"]
    assert audio["TRCK"].text == ["8/12"]
    assert audio["TPOS"].text == ["1/2"]
    assert str(audio["TDRC"].text[0]) == "2000-12-25"
    assert audio["TPUB"].text == ["索尼音乐"]
    assert audio["TCOM"].text == ["周传雄"]
    assert audio["TEXT"].text == ["陈信荣"]
    assert audio["TBPM"].text == ["90"]
    comm = next(frame for frame in audio.values() if frame.FrameID == "COMM")
    assert comm.text == ["电视剧主题曲"]
