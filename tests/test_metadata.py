from app.services.metadata import issues_for_info


def base_info(**overrides):
    info = {
        "title": "默",
        "artist": "周杰伦",
        "album": "中国好声音第四季 第1期",
        "albumartist": "中国好声音",
        "date": "2015-07-17",
        "tracknumber": "1",
        "tracktotal": "1",
        "cover_count": 1,
        "cover_size": 55008,
    }
    info.update(overrides)
    return info


def test_metadata_complete():
    assert issues_for_info(base_info()) == []


def test_metadata_album_empty_and_placeholder_cover():
    assert issues_for_info(base_info(album="", cover_count=1)) == ["album_empty", "suspect_cover"]
    assert issues_for_info(base_info(album="None", cover_count=1)) == ["album_empty", "suspect_cover"]


def test_metadata_missing_fields():
    assert issues_for_info(base_info(albumartist="")) == ["albumartist_empty"]
    assert issues_for_info(base_info(date="")) == ["date_empty"]
    assert issues_for_info(base_info(tracknumber="0")) == ["track_invalid"]
    assert issues_for_info(base_info(tracknumber="")) == ["track_invalid"]


def test_metadata_no_cover():
    assert issues_for_info(base_info(cover_count=0)) == ["no_cover"]
