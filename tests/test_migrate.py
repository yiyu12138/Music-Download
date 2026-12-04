import asyncio
import json

from app.migrate import migrate


def test_migrate_legacy_json(tmp_path):
    legacy = tmp_path / "legacy"
    legacy.mkdir()
    (legacy / "config.json").write_text(
        json.dumps(
            {
                "download": {
                    "max_concurrent": 4,
                    "channel": "both",
                    "default_dir": "/vol1/1000/music",
                    "downloads_root": "/vol1/1000/music",
                    "playlist_date_folder": True,
                },
                "monitor": {"check_interval_seconds": 120},
            }
        ),
        encoding="utf-8",
    )
    (legacy / "monitored_playlists.json").write_text(
        json.dumps(
            {
                "201": {
                    "title": "我喜欢",
                    "known_song_mids": ["a", "b"],
                    "download_dir": "",
                    "date_folder": False,
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (legacy / "ncm_monitored.json").write_text(
        json.dumps(
            {"9": {"title": "网易歌单", "known_ids": ["x"], "download_dir": "", "date_folder": True}}
        ),
        encoding="utf-8",
    )
    (legacy / "download_tasks.json").write_text(
        json.dumps(
            {
                "a": {
                    "status": "completed",
                    "song_name": "歌A - 手",
                    "quality": "FLAC",
                    "progress": 100,
                    "file_path": "/vol1/1000/music/歌A - 手.flac",
                    "file_size": 123,
                    "playlist_mode": True,
                },
                "b": {"status": "downloading", "song_name": "歌B - 手", "progress": 50},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (legacy / "ncm_tasks.json").write_text(
        json.dumps(
            {
                "x": {
                    "status": "failed",
                    "song_name": "网易歌 - 手",
                    "song": {"name": "网易歌", "singer": [{"name": "手"}], "album": "专辑", "cover": "http://x"},
                    "quality": "无损",
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    stats = asyncio.run(migrate(legacy, tmp_path / "new"))
    assert stats["playlists"] == 2
    assert stats["tracks"] == 3
    assert stats["tasks_qq"] == 2
    assert stats["tasks_netease"] == 1

    config = json.loads((tmp_path / "new" / "config.json").read_text(encoding="utf-8"))
    assert config["download"]["max_concurrent"] == 4
    assert config["download"]["playlist_date_folder"] is True

    # 幂等：再跑一次不报错
    stats2 = asyncio.run(migrate(legacy, tmp_path / "new"))
    assert stats2["tasks_qq"] == 2
