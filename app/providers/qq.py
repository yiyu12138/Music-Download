"""QQ 音乐 Provider（移植自 v1.3.10 qq_music.py）。"""

from __future__ import annotations

import base64
import logging
import os
import re
from pathlib import Path

from qqmusic_api import Client
from qqmusic_api.models.login import PhoneLoginEvents, QRCodeLoginEvents, QRLoginType
from qqmusic_api.modules.login_utils import PhoneLoginSession, QRCodeLoginSession
from qqmusic_api.modules.search import SearchType
from qqmusic_api.modules.song import SongFileInfo, SongFileType

from app.core.config import ConfigManager
from app.core.paths import atomic_write_text
from app.providers.base import (
    Account,
    LoginRequired,
    Lyrics,
    Playlist,
    PlaylistDetail,
    QRCodeData,
    StreamInfo,
    Track,
)

logger = logging.getLogger(__name__)

QUALITY_MAP = {
    SongFileType.MASTER: (".flac", "臻品母带"),
    SongFileType.ATMOS_51: (".flac", "臻品全景声 (5.1)"),
    SongFileType.ATMOS_2: (".flac", "臻品全景声 (Stereo)"),
    SongFileType.FLAC: (".flac", "SQ无损音质"),
    SongFileType.OGG_640: (".ogg", "极高音质"),
    SongFileType.OGG_320: (".ogg", "HQ高品音质"),
    SongFileType.MP3_320: (".mp3", "HQ较高音质"),
    SongFileType.ACC_192: (".m4a", "较高音质"),
    SongFileType.OGG_192: (".ogg", "标准音质"),
    SongFileType.MP3_128: (".mp3", "标准音质"),
    SongFileType.ACC_96: (".m4a", "流畅音质"),
    SongFileType.OGG_96: (".ogg", "流畅音质"),
    SongFileType.ACC_48: (".m4a", "超低音质"),
}
QUALITY_ORDER = list(QUALITY_MAP.keys())
LOSSLESS_TYPES = (SongFileType.MASTER, SongFileType.ATMOS_51, SongFileType.ATMOS_2, SongFileType.FLAC)
MP3_TYPES = (SongFileType.MP3_320, SongFileType.MP3_128)


def _song_to_track(song) -> Track:
    album = getattr(song, "album", None)
    album_name = getattr(album, "name", "") if album else ""
    album_mid = str(getattr(album, "mid", "") or "") if album else ""
    cover_url = f"https://y.gtimg.cn/music/photo_new/T002R500x500M000{album_mid}.jpg" if album_mid else ""
    return Track(
        id=str(song.mid),
        name=song.name,
        artists=[s.name for s in song.singer],
        album=str(album_name or ""),
        album_id=album_mid,
        cover_url=cover_url,
        duration=int(getattr(song, "interval", 0) or 0),
        track_no=max(0, int(getattr(song, "index_album", 0) or 0)),
        raw={"id": getattr(song, "id", 0)},
    )


class QQProvider:
    platform = "qq"
    display_name = "QQ 音乐"

    def __init__(self, config: ConfigManager, data_dir: Path) -> None:
        self.config = config
        self.data_dir = Path(data_dir)
        self.cred_dir = self.data_dir / "credentials"
        self.cred_dir.mkdir(parents=True, exist_ok=True)
        self.cred_path = self.cred_dir / "qq.json"
        self.device_path = self.data_dir / "device.json"
        self.client: Client | None = None
        self._login_client: Client | None = None
        self._login_session: QRCodeLoginSession | None = None
        self._qr_unknown_streak = 0
        self._account: Account | None = None
        self._account_at = 0.0
        self._playlists_cache: tuple[float, list[Playlist]] | None = None
        self._album_meta_cache: dict[str, dict] = {}

    # ---------- 凭证 ----------
    def _load_credential(self):
        if not self.cred_path.exists():
            return None
        try:
            import json

            from qqmusic_api.models.request import Credential

            return Credential.model_validate(json.loads(self.cred_path.read_text(encoding="utf-8")))
        except Exception as exc:
            logger.error("读取 QQ 凭证失败：%s", exc)
            return None

    def _save_credential(self, cred) -> None:
        if not cred:
            return
        try:
            import json

            text = json.dumps(cred.model_dump(mode="json", by_alias=True), ensure_ascii=False, indent=2)
            atomic_write_text(self.cred_path, text)
            try:
                os.chmod(self.cred_path, 0o600)
            except OSError:
                pass
        except Exception as exc:
            logger.error("保存 QQ 凭证失败：%s", exc)

    def _init_client(self, cred=None) -> None:
        self.client = Client(credential=cred, device_path=str(self.device_path))

    def _login_client_get(self) -> Client:
        if self._login_client is None:
            self._login_client = Client(credential=None, device_path=str(self.device_path))
        return self._login_client

    def is_logged_in(self) -> bool:
        cred = self._load_credential()
        return bool(cred and getattr(cred, "musicid", None))

    async def close(self) -> None:
        for client in (self.client, self._login_client):
            if client:
                try:
                    await client.close()
                except Exception:
                    pass
        self.client = None
        self._login_client = None

    # ---------- 会话 ----------
    async def restore_session(self) -> Account | None:
        cred = self._load_credential()
        self._init_client(cred)
        if not cred or not getattr(cred, "musicid", None):
            self._account = None
            return None
        try:
            await self.client.user.get_fav_song(cred.encrypt_uin, num=0)
            try:
                new_cred = await self.client.login.refresh_credential(cred)
                self._save_credential(new_cred)
                self._init_client(new_cred)
            except Exception as exc:
                logger.warning("刷新 QQ Cookie 失败，继续使用现有凭证：%s", exc)
            self._account = await self.account()
            return self._account
        except Exception as exc:
            logger.warning("QQ 凭证已失效：%s", exc)
            try:
                self.cred_path.unlink()
            except OSError:
                pass
            self._init_client()
            self._account = None
            return None

    async def logout(self) -> None:
        try:
            self.cred_path.unlink()
        except OSError:
            pass
        self._init_client()
        self._account = None
        self._playlists_cache = None

    async def account(self) -> Account | None:
        import time

        if self._account and time.time() - self._account_at < 60:
            return self._account
        cred = self._load_credential()
        if not cred or not getattr(cred, "encrypt_uin", None):
            return None
        if self.client is None:
            self._init_client(cred)
        try:
            data = await self.client.user.get_music_gene(cred.encrypt_uin)
            card = data.user_info_card
            acc = Account(
                platform=self.platform,
                user_id=str(getattr(cred, "musicid", "")),
                nickname=card.nick_name,
                avatar_url=card.head_url,
            )
            self._account = acc
            self._account_at = time.time()
            return acc
        except Exception as exc:
            logger.debug("获取 QQ 用户信息失败：%s", exc)
            return self._account

    # ---------- 登录 ----------
    async def login_qrcode(self, login_type: str = "QQ") -> QRCodeData:
        self._qr_unknown_streak = 0
        login_enum = QRLoginType.QQ if login_type == "QQ" else QRLoginType.WX
        self._login_session = QRCodeLoginSession(
            self._login_client_get().login, login_enum, interval=1.5, timeout_seconds=180.0
        )
        qr = await self._login_session.get_qrcode()
        return QRCodeData(data=qr.data, login_type=login_type)

    async def poll_qrcode(self) -> dict:
        if not self._login_session or self._login_session.qrcode is None:
            return {"status": "error", "message": "请先获取二维码"}
        try:
            result = await self._login_session.api.check_qrcode(self._login_session.qrcode)
            event = result.event
            self._qr_unknown_streak = 0
            if event == QRCodeLoginEvents.DONE and result.credential is not None:
                self._save_credential(result.credential)
                self._init_client(result.credential)
                self._account = None
                self._playlists_cache = None
                self._account = await self.account()
                return {"status": "success", "message": "登录成功", "is_success": True}
            messages = {
                QRCodeLoginEvents.SCAN: "等待扫描二维码",
                QRCodeLoginEvents.CONF: "已扫码，请在手机上确认登录",
                QRCodeLoginEvents.TIMEOUT: "二维码已过期",
                QRCodeLoginEvents.REFUSE: "您已拒绝登录",
            }
            return {
                "status": event.name.lower(),
                "message": messages.get(event, "未知状态"),
                "is_success": False,
            }
        except Exception as exc:
            msg = str(exc)
            if "无法识别的二维码登录状态码" in msg:
                self._qr_unknown_streak += 1
                if self._qr_unknown_streak >= 3:
                    return {"status": "expired", "message": "二维码已失效，请重新获取", "is_success": False}
                return {"status": "unknown", "message": "二维码状态异常，正在重试…", "is_success": False}
            logger.warning("检查 QQ 扫码状态失败：%s", exc)
            return {"status": "error", "message": f"登录失败: {exc}", "is_success": False}

    @staticmethod
    def _normalize_phone(phone):
        if isinstance(phone, str):
            digits = re.sub(r"[\s\-]", "", phone)
            if digits.isdigit():
                return int(digits)
        return phone

    async def send_sms(self, phone: str, country_code: int = 86) -> dict:
        try:
            session = PhoneLoginSession(self._login_client_get().login, self._normalize_phone(phone), country_code)
            result = await session.send_authcode()
            if result.event == PhoneLoginEvents.SEND:
                return {"status": "success", "message": "验证码发送成功"}
            if result.event == PhoneLoginEvents.CAPTCHA:
                return {"status": "captcha_required", "message": "需要图形验证码", "captcha_url": result.info}
            if result.event == PhoneLoginEvents.FREQUENCY:
                return {"status": "error", "message": "发送频率过高，请稍后重试"}
            return {"status": "error", "message": "验证码发送失败"}
        except Exception as exc:
            logger.warning("QQ 发送验证码失败：%s", exc)
            return {"status": "error", "message": f"发送验证码失败: {exc}"}

    async def login_phone(self, phone: str, code: str, country_code: int = 86) -> dict:
        try:
            session = PhoneLoginSession(self._login_client_get().login, self._normalize_phone(phone), country_code)
            cred = await session.authorize(code)
            if not cred:
                return {"status": "error", "message": "登录失败，无效的验证码"}
            self._save_credential(cred)
            self._init_client(cred)
            self._account = None
            self._playlists_cache = None
            self._account = await self.account()
            return {"status": "success", "message": "登录成功"}
        except Exception as exc:
            logger.warning("QQ 手机号登录失败：%s", exc)
            return {"status": "error", "message": f"登录失败: {exc}"}

    async def login_cookie(self, raw: str) -> Account:
        raise LoginRequired("QQ 音乐不支持直接粘贴 Cookie 登录，请使用扫码或手机号")

    # ---------- 数据 ----------
    def _require_client(self) -> Client:
        if self.client is None:
            cred = self._load_credential()
            if not cred:
                raise LoginRequired("QQ 音乐未登录")
            self._init_client(cred)
        return self.client

    async def list_playlists(self) -> list[Playlist]:
        import time as _time

        if self._playlists_cache and _time.time() - self._playlists_cache[0] < 60:
            return list(self._playlists_cache[1])
        client = self._require_client()
        cred = self._load_credential()
        if not cred:
            raise LoginRequired("QQ 音乐未登录")
        created = await client.user.get_created_songlist(int(cred.musicid))
        fav_songs = await client.user.get_fav_song(cred.encrypt_uin, num=1)
        fav_lists = await client.user.get_fav_songlist(cred.encrypt_uin, num=100)
        out: list[Playlist] = [
            Playlist(id="201", title="我喜欢", track_count=int(fav_songs.total), kind="favorite", is_favorites=True)
        ]
        seen = {"201"}
        for pl in created.playlists:
            if str(pl.id) in seen or pl.title == "我喜欢":
                continue
            seen.add(str(pl.id))
            out.append(
                Playlist(
                    id=str(pl.id),
                    title=pl.title,
                    cover_url=pl.picurl,
                    track_count=int(pl.songnum),
                    kind="created",
                )
            )
        for pl in fav_lists.playlists:
            if str(pl.id) in seen or pl.title == "我喜欢":
                continue
            seen.add(str(pl.id))
            out.append(
                Playlist(
                    id=str(pl.id),
                    title=pl.title,
                    cover_url=pl.picurl,
                    track_count=int(pl.songnum),
                    kind="collected",
                )
            )
        self._playlists_cache = (_time.time(), out)
        return out

    async def get_playlist(self, playlist_id: str) -> PlaylistDetail:
        client = self._require_client()
        cred = self._load_credential()
        if not cred:
            raise LoginRequired("QQ 音乐未登录")
        songs = []
        if str(playlist_id) == "201":
            pager = client.user.get_fav_song(cred.encrypt_uin, num=100, page=1).paginate()
            async for page in pager:
                songs.extend(page.songs)
        else:
            pager = client.songlist.get_detail(songlist_id=int(playlist_id), num=100, page=1).paginate()
            async for page in pager:
                songs.extend(page.songs)
        tracks = [_song_to_track(s) for s in songs]
        title = f"歌单 {playlist_id}"
        cover = ""
        try:
            for pl in await self.list_playlists():
                if pl.id == str(playlist_id):
                    title, cover = pl.title, pl.cover_url
                    break
        except Exception:
            pass
        return PlaylistDetail(
            playlist=Playlist(id=str(playlist_id), title=title, cover_url=cover, track_count=len(tracks)),
            tracks=tracks,
        )

    async def search(self, keyword: str, page: int = 1, num: int = 20) -> list[Track]:
        client = self._require_client()
        result = await client.search.search_by_type(keyword, SearchType.SONG, page=page, num=num)
        return [_song_to_track(s) for s in result.song]

    async def get_track(self, track_id: str) -> Track | None:
        client = self._require_client()
        try:
            detail = await client.song.get_detail(track_id)
            t = detail.track
            album = t.album
            album_name = getattr(album, "name", "") if album else ""
            cover = ""
            try:
                if album and (album.mid or getattr(album, "pmid", "")):
                    cover = t.cover_url(500)
            except Exception:
                cover = ""
            return Track(
                id=str(t.mid),
                name=t.name,
                artists=[s.name for s in t.singer],
                album=str(album_name or ""),
                album_id=str(getattr(album, "mid", "") or "") if album else "",
                cover_url=cover,
                duration=int(getattr(t, "interval", 0) or 0),
                track_no=max(0, int(getattr(t, "index_album", 0) or 0)),
                year=(t.time_public[:4] if getattr(t, "time_public", "") else ""),
                raw={"id": getattr(t, "id", 0)},
            )
        except Exception as exc:
            logger.warning("获取 QQ 歌曲详情失败 %s：%s", track_id, exc)
            return None

    async def get_tag_metadata(self, track_id: str) -> dict:
        """专辑艺人、发行日期、总曲目、碟号、厂牌、词曲作者等标签增强字段。"""
        client = self._require_client()
        detail = await client.song.get_detail(track_id)
        song = detail.track
        album = getattr(song, "album", None)
        album_mid = str(getattr(album, "mid", "") or getattr(album, "pmid", "") or "")
        data = {
            "release_date": str(getattr(song, "time_public", "") or ""),
            "disc_no": int(getattr(song, "index_cd", 0) or 0) + 1,
            "bpm": int(getattr(song, "bpm", 0) or 0),
            "subtitle": str(getattr(song, "subtitle", "") or ""),
            "album_artist": "",
            "track_total": 0,
            "disc_total": 1,
            "label": "",
            "album_type": "",
            "composer": "",
            "lyricist": "",
        }
        if album_mid:
            try:
                album_meta = await self._album_meta(album_mid)
            except Exception as exc:
                logger.debug("获取 QQ 专辑信息失败 %s：%s", album_mid, exc)
                album_meta = {}
            for key, value in album_meta.items():
                if value:
                    data[key] = value
        try:
            data.update({k: v for k, v in (await self._credits(track_id)).items() if v})
        except Exception as exc:
            logger.debug("获取 QQ 词曲作者失败 %s：%s", track_id, exc)
        return data

    async def _album_meta(self, album_mid: str) -> dict:
        cached = self._album_meta_cache.get(album_mid)
        if cached is not None:
            return cached
        client = self._require_client()
        result = {
            "release_date": "",
            "album_artist": "",
            "track_total": 0,
            "disc_total": 1,
            "label": "",
            "album_type": "",
        }
        try:
            detail = await client.album.get_detail(album_mid)
            album = getattr(detail, "album", None)
            result["release_date"] = str(getattr(album, "time_public", "") or "")
            company = getattr(detail, "company", None)
            result["label"] = str(getattr(company, "name", "") or "")
            singers = [str(getattr(s, "name", "") or "") for s in (getattr(detail, "singers", []) or [])]
            result["album_artist"] = ", ".join(name for name in singers if name)
            result["album_type"] = str(getattr(album, "album_type", "") or "")
        except Exception as exc:
            logger.debug("获取 QQ 专辑详情失败 %s：%s", album_mid, exc)
        try:
            first = await client.album.get_song(album_mid, num=100, page=1)
            songs = list(getattr(first, "song_list", []) or [])
            total = int(getattr(first, "total_num", len(songs)) or len(songs))
            page = 2
            while len(songs) < total and page <= 10:
                more = await client.album.get_song(album_mid, num=100, page=page)
                songs.extend(list(getattr(more, "song_list", []) or []))
                page += 1
            result["track_total"] = total
            if songs:
                result["disc_total"] = max(int(getattr(s, "index_cd", 0) or 0) + 1 for s in songs)
        except Exception as exc:
            logger.debug("获取 QQ 专辑曲目失败 %s：%s", album_mid, exc)
        self._album_meta_cache[album_mid] = result
        return result

    async def _credits(self, track_id: str) -> dict:
        client = self._require_client()
        res = await client.song.get_producer(track_id)
        composer: list[str] = []
        lyricist: list[str] = []
        for group in getattr(res, "data", []) or []:
            title = str(getattr(group, "title", "") or "")
            names = [str(getattr(p, "name", "") or "") for p in (getattr(group, "producers", []) or [])]
            names = [name for name in names if name]
            if title == "作曲":
                composer = names
            elif title == "作词":
                lyricist = names
        return {"composer": ", ".join(composer), "lyricist": ", ".join(lyricist)}

    def _quality_order(self):
        order = self.config.get("download.quality_order") or [q.name for q in QUALITY_ORDER]
        enums = []
        mapping = {q.name: q for q in QUALITY_ORDER}
        for name in order:
            if name in mapping:
                enums.append(mapping[name])
        if self.config.get("download.prefer_mp3", False):
            lossless = [q for q in enums if q in LOSSLESS_TYPES]
            mp3 = [q for q in enums if q in MP3_TYPES]
            others = [q for q in enums if q not in LOSSLESS_TYPES and q not in MP3_TYPES]
            enums = lossless + mp3 + others
        return enums

    async def _cdn_base(self) -> str:
        client = self._require_client()
        try:
            dispatch = await client.song.get_cdn_dispatch()
            return dispatch.sip[0] if dispatch.sip else "https://isure.stream.qqmusic.qq.com/"
        except Exception:
            return "https://isure.stream.qqmusic.qq.com/"

    async def get_download_url(self, track_id: str) -> StreamInfo | None:
        client = self._require_client()
        if not self._load_credential():
            raise LoginRequired("QQ 音乐未登录")
        cdn = await self._cdn_base()
        for quality in self._quality_order():
            try:
                data = await client.song.get_song_urls([SongFileInfo(mid=track_id, file_type=quality)])
                for info in data.data:
                    if info.mid == track_id and info.purl:
                        extension, quality_name = QUALITY_MAP[quality]
                        return StreamInfo(
                            url=cdn + info.purl,
                            quality=quality_name,
                            extension=extension,
                            level=quality.name,
                            source="official",
                        )
            except Exception as exc:
                logger.debug("QQ 音质 %s 获取失败：%s", quality.name, exc)
        return None

    async def get_stream_url(self, track_id: str) -> StreamInfo | None:
        client = self._require_client()
        cdn = await self._cdn_base()
        for quality in (SongFileType.MP3_320, SongFileType.MP3_128):
            try:
                data = await client.song.get_song_urls([SongFileInfo(mid=track_id, file_type=quality)])
                for info in data.data:
                    if info.mid == track_id and info.purl:
                        extension, quality_name = QUALITY_MAP[quality]
                        return StreamInfo(url=cdn + info.purl, quality=quality_name, extension=extension, level=quality.name)
            except Exception:
                continue
        return None

    async def get_lyrics(self, track_id: str) -> Lyrics:
        client = self._require_client()

        def field(obj, name):
            if obj is None:
                return ""
            value = obj.get(name, "") if isinstance(obj, dict) else getattr(obj, name, "")
            return value if isinstance(value, str) else ""

        def plain(value: str) -> str:
            if not value:
                return ""
            if value.lstrip()[:1] in ("[", "<"):
                return value
            try:
                from qqmusic_api.algorithms import qrc_decrypt

                return qrc_decrypt(value)
            except Exception:
                return value

        lyric = trans = qrc = ""
        try:
            normal = await client.lyric.get_lyric(track_id, qrc=False, trans=True)
            lyric = plain(field(normal, "lyric"))
            trans = plain(field(normal, "trans"))
            if not lyric.startswith("[") and not trans:
                normal2 = await client.lyric.get_lyric(track_id, qrc=False, trans=False)
                lyric = plain(field(normal2, "lyric")) or lyric
        except Exception as exc:
            logger.debug("获取 QQ 歌词失败：%s", exc)
        try:
            qrc_data = await client.lyric.get_lyric(track_id, qrc=True, trans=False)
            xml = plain(field(qrc_data, "lyric"))
            if xml.strip().startswith("<"):
                qrc = self._qrc_to_lrc(xml)
        except Exception:
            pass
        return Lyrics(lyric=lyric, qrc=qrc, trans=trans)

    @staticmethod
    def _qrc_to_lrc(xml: str) -> str:
        m = re.search(r'LyricContent="(.*?)"', xml, re.DOTALL)
        if not m:
            return ""
        lines = []
        for line in m.group(1).split("\n"):
            line = line.strip()
            if not line:
                continue
            lm = re.match(r"\[(\d+),\d+\](.*)", line)
            if not lm:
                lines.append(line)
                continue
            start_ms = int(lm.group(1))
            text = re.sub(r"\([^)]*\)", "", lm.group(2))
            mm, ss_ms = divmod(start_ms, 60000)
            ss, ms_rest = divmod(ss_ms, 1000)
            lines.append(f"[{mm:02d}:{ss:02d}.{ms_rest // 10:02d}]{text}")
        return "\n".join(lines)

    async def get_favorites_playlist_id(self) -> str | None:
        return "201"

    async def add_to_favorites(self, track_id: str) -> bool:
        client = self._require_client()
        detail = await client.song.get_detail(track_id)
        song = detail.track
        ok = await client.songlist.like_song([(int(song.id), int(getattr(song, "type", 0) or 0))])
        if ok:
            self._playlists_cache = None
        return bool(ok)

    async def get_similar_tracks(self, track_id: str, limit: int = 10) -> list[Track]:
        client = self._require_client()
        try:
            detail = await client.song.get_detail(track_id)
            numeric_id = int(detail.track.id)
        except Exception:
            numeric_id = int(track_id) if str(track_id).isdigit() else 0
        if not numeric_id:
            return []
        try:
            result = await client.song.get_similar_song(numeric_id)
        except Exception as exc:
            logger.debug("QQ 相似歌曲失败：%s", exc)
            return []
        out: list[Track] = []
        seen: set[str] = set()
        for group in result.song:
            for song in group.song:
                track = _song_to_track(song)
                if track.id and track.id not in seen:
                    seen.add(track.id)
                    out.append(track)
                if len(out) >= limit:
                    return out
        return out

    async def get_recommendations(self, limit: int = 20) -> list[Track]:
        client = self._require_client()
        candidates = []
        for name, call in (
            ("guess", lambda: client.recommend.get_guess_recommend()),
            ("radar", lambda: client.recommend.get_radar_recommend(page=1)),
            ("newsong", lambda: client.recommend.get_recommend_newsong(type=5)),
        ):
            try:
                result = await call()
                candidates.extend(getattr(result, "songs", []) or [])
            except Exception as exc:
                logger.debug("QQ 推荐接口 %s 失败：%s", name, exc)
        out: list[Track] = []
        seen: set[str] = set()
        for song in candidates:
            track = _song_to_track(song)
            if track.id and track.id not in seen:
                seen.add(track.id)
                out.append(track)
            if len(out) >= limit:
                break
        return out

    async def get_qr_base64(self, login_type: str = "QQ") -> str:
        qr = await self.login_qrcode(login_type)
        return "data:image/png;base64," + base64.b64encode(qr.data or b"").decode()
