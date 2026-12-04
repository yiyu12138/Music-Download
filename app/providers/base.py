"""Provider 协议与统一数据模型。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass
class Track:
    id: str
    name: str
    artists: list[str] = field(default_factory=list)
    album: str = ""
    album_id: str = ""
    cover_url: str = ""
    duration: int = 0
    year: str = ""
    track_no: int = 0
    playable: bool = True
    raw: dict[str, Any] = field(default_factory=dict)
    # 标签增强字段（下载/回填时由 get_tag_metadata 补齐）
    album_artist: str = ""
    track_total: int = 0
    disc_no: int = 0
    disc_total: int = 0
    release_date: str = ""
    label: str = ""
    album_type: str = ""
    composer: str = ""
    lyricist: str = ""
    bpm: int = 0
    subtitle: str = ""

    @property
    def artist_text(self) -> str:
        return ", ".join(a for a in self.artists if a)

    @property
    def display_name(self) -> str:
        return f"{self.name} - {self.artist_text}" if self.artist_text else self.name

    def to_public(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "artists": self.artists,
            "artist_text": self.artist_text,
            "album": self.album,
            "cover": self.cover_url,
            "duration": self.duration,
            "year": self.year,
            "track_no": self.track_no,
            "playable": self.playable,
            "display_name": self.display_name,
        }


@dataclass
class Playlist:
    id: str
    title: str
    cover_url: str = ""
    track_count: int = 0
    kind: str = "created"  # created / favorite / collected
    is_favorites: bool = False


@dataclass
class PlaylistDetail:
    playlist: Playlist
    tracks: list[Track]


@dataclass
class Account:
    platform: str
    user_id: str = ""
    nickname: str = ""
    avatar_url: str = ""


@dataclass
class StreamInfo:
    url: str
    quality: str = ""
    extension: str = ".mp3"
    trial: bool = False
    level: str = ""
    source: str = "official"


@dataclass
class Lyrics:
    lyric: str = ""
    qrc: str = ""
    trans: str = ""


@dataclass
class QRCodeData:
    data: bytes | None = None  # QQ: PNG bytes
    key: str = ""  # 网易云：unikey
    url: str = ""  # 网易云：登录 URL
    login_type: str = ""


class LoginRequired(Exception):
    pass


class Provider(Protocol):
    platform: str
    display_name: str

    async def restore_session(self) -> Account | None: ...
    async def logout(self) -> None: ...
    async def account(self) -> Account | None: ...
    async def login_qrcode(self, login_type: str = "QQ") -> QRCodeData: ...
    async def poll_qrcode(self) -> dict: ...
    async def send_sms(self, phone: str, country_code: int = 86) -> dict: ...
    async def login_phone(self, phone: str, code: str, country_code: int = 86) -> dict: ...
    async def login_cookie(self, raw: str) -> Account: ...
    async def list_playlists(self) -> list[Playlist]: ...
    async def get_playlist(self, playlist_id: str) -> PlaylistDetail: ...
    async def search(self, keyword: str, page: int = 1, num: int = 20) -> list[Track]: ...
    async def get_track(self, track_id: str) -> Track | None: ...
    async def get_tag_metadata(self, track_id: str) -> dict: ...
    async def get_download_url(self, track_id: str) -> StreamInfo | None: ...
    async def get_stream_url(self, track_id: str) -> StreamInfo | None: ...
    async def get_lyrics(self, track_id: str) -> Lyrics: ...
    async def add_to_favorites(self, track_id: str) -> bool: ...
    async def get_favorites_playlist_id(self) -> str | None: ...
    async def get_similar_tracks(self, track_id: str, limit: int = 10) -> list[Track]: ...
    async def get_recommendations(self, limit: int = 20) -> list[Track]: ...
