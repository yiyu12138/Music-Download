
from app.api.downloads import LikeBody, like_track
from app.providers.base import Track


class FakeProvider:
    platform = "netease"

    async def add_to_favorites(self, track_id):
        return True

    async def get_favorites_playlist_id(self):
        return "649"

    async def get_track(self, track_id):
        return Track(id=track_id, name="歌", artists=["手"])


class FakeProviders:
    def __init__(self):
        self.provider = FakeProvider()

    def get(self, platform):
        return self.provider


class FakePlaylists:
    def __init__(self, monitored=True):
        self.monitored = monitored

    async def get_by_key(self, platform, playlist_id):
        if playlist_id != "649":
            return None
        return {"id": 1, "monitored": self.monitored, "download_dir": "", "title": "我喜欢的音乐", "date_folder": False}


class FakeLibrary:
    def __init__(self):
        self.dir = "/music"

    def default_playlist_dir(self, title, pid):
        return f"/music/{title}"

    def default_song_dir(self):
        return "/music/single"

    async def find(self, directory, name):
        return None


class FakeDownloader:
    def __init__(self):
        self.calls = []

    async def enqueue(self, platform, track, **kwargs):
        self.calls.append((platform, track, kwargs))
        return 7


class FakeMonitor:
    def __init__(self):
        self.woken = 0

    def wake_now(self):
        self.woken += 1


class FakeServices:
    def __init__(self, monitored=True):
        self.providers = FakeProviders()
        self.playlists = FakePlaylists(monitored)
        self.library = FakeLibrary()
        self.downloader = FakeDownloader()
        self.monitor = FakeMonitor()


async def test_like_enqueues_into_favorites_playlist():
    services = FakeServices(monitored=True)
    result = await like_track("netease", "123", LikeBody(), services)
    assert result["liked"] is True
    assert result["download_status"] == "queued"
    platform, track, kwargs = services.downloader.calls[0]
    assert platform == "netease"
    assert kwargs["playlist_id"] == "649"
    assert kwargs["playlist_mode"] is True
    assert kwargs["download_dir"] == "/music/我喜欢的音乐"
    assert services.monitor.woken == 1


async def test_like_without_monitor_uses_single_dir():
    services = FakeServices(monitored=False)
    result = await like_track("netease", "123", LikeBody(), services)
    assert result["download_status"] == "queued"
    _, _, kwargs = services.downloader.calls[0]
    assert kwargs["playlist_mode"] is False
    assert kwargs["download_dir"] == "/music/single"
    assert kwargs["playlist_id"] == ""
