"""网易云 Provider（移植自 v1.3.10 netease_api.py，weapi/eapi 自实现）。"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import random
import re
import string
import time
from pathlib import Path

import httpx
from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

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

_WEAPI_PRESET_KEY = b"0CoJUm6Qyw8W8jud"
_WEAPI_IV = b"0102030405060708"
_WEAPI_PUB_EXP = 0x010001
_WEAPI_MODULUS = int(
    "00e0b509f6259df8642dbc35662901477df22677ec152b5ff68ace615bb7b725152b3ab17a876aea8a5aa76d2e417629"
    "ec4ee341f56135fccf695280104e0312ecbda92557c93870114af6c9d05c4f7f0c3685b7a46bee255932575cce10b424"
    "d813cfe4875d3e82047b97ddef52741d546b8e289dc6935b3ece0462db0a22b8e7",
    16,
)
_EAPI_KEY = b"e82ckenh8dichen8"
_UA_WEB = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)
_UA_PC = (
    "Mozilla/5.0 (Windows NT 10.0; WOW64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/91.0.4472.164 NeteaseMusicDesktop/3.0.18.203152 Safari/537.36"
)
_PC_APPVER = "3.0.18.203152"

CLIENT_PROFILES = {
    "pc": {
        "ua": _UA_PC,
        "header": {
            "os": "pc",
            "appver": _PC_APPVER,
            "osver": "Microsoft-Windows-10-Professional-build-19045-64bit",
            "channel": "netease",
        },
    },
    "android": {
        "ua": "NeteaseMusic/8.20.20.231215173437(8020020);Dalvik/2.1.0 (Linux; U; Android 14; 23013RK75C Build/UKQ1.230804.001)",
        "header": {
            "os": "android",
            "appver": "8.20.20.231215173437",
            "osver": "14",
            "versioncode": "140",
            "buildver": "1702629277",
            "resolution": "1920x1080",
            "mobilename": "23013RK75C",
            "channel": "xiaomi",
        },
    },
}

RISK_CODES = {8821, -462, 10004}
LOGIN_MESSAGES = {
    400: "参数错误",
    501: "该手机号未注册网易云账号",
    502: "密码错误",
    503: "验证码错误",
    509: "尝试次数过多，请稍后再试",
    8821: "触发网易云风控（需要行为验证），请稍后重试或改用 Cookie 登录",
    -462: "触发网易云安全验证，请稍后重试或改用 Cookie 登录",
    10004: "请求过于频繁，请稍后再试",
}
LEVELS = {
    "jymaster": "超清母带",
    "sky": "沉浸环绕声",
    "jyeffect": "高清环绕声",
    "hires": "Hi-Res",
    "lossless": "无损",
    "exhigh": "极高 (320k)",
    "higher": "较高 (192k)",
    "standard": "标准 (128k)",
}


def _pkcs7(data: bytes) -> bytes:
    padder = padding.PKCS7(128).padder()
    return padder.update(data) + padder.finalize()


def _aes_cbc_b64(data: bytes, key: bytes) -> bytes:
    enc = Cipher(algorithms.AES(key), modes.CBC(_WEAPI_IV)).encryptor()
    return base64.b64encode(enc.update(_pkcs7(data)) + enc.finalize())


def weapi_encrypt(payload: dict) -> dict:
    text = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    sec_key = "".join(random.choices(string.ascii_letters + string.digits, k=16)).encode()
    params = _aes_cbc_b64(_aes_cbc_b64(text, _WEAPI_PRESET_KEY), sec_key).decode()
    rs = pow(int(sec_key[::-1].hex(), 16), _WEAPI_PUB_EXP, _WEAPI_MODULUS)
    return {"params": params, "encSecKey": format(rs, "x").zfill(256)}


def eapi_encrypt(url_path: str, payload: dict) -> dict:
    text = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
    digest = hashlib.md5(f"nobody{url_path}use{text}md5forencrypt".encode()).hexdigest()
    data = f"{url_path}-36cd479b6b5-{text}-36cd479b6b5-{digest}".encode()
    enc = Cipher(algorithms.AES(_EAPI_KEY), modes.ECB()).encryptor()
    return {"params": (enc.update(_pkcs7(data)) + enc.finalize()).hex().upper()}


def _rand(chars: str, n: int) -> str:
    return "".join(random.choices(chars, k=n))


def _track_to_dict(s: dict, privilege: dict | None = None) -> Track:
    al = s.get("al") or {}
    publish = s.get("publishTime") or 0
    year = ""
    if publish and publish > 0:
        try:
            year = time.strftime("%Y", time.localtime(publish / 1000))
        except Exception:
            year = ""
    playable = True
    if privilege is not None:
        playable = (privilege.get("st", 0) or 0) >= 0
    return Track(
        id=str(s.get("id")),
        name=s.get("name", ""),
        artists=[a.get("name", "") for a in (s.get("ar") or [])],
        album=str(al.get("name") or ""),
        album_id=str(al.get("id", "") or ""),
        cover_url=(al.get("picUrl") or "").replace("http://", "https://", 1),
        duration=int((s.get("dt") or 0) / 1000),
        year=year,
        track_no=max(0, int(s.get("no") or 0)),
        playable=playable,
        raw={"fee": s.get("fee", 0)},
    )


class NeteaseProvider:
    platform = "netease"
    display_name = "网易云音乐"

    def __init__(self, config: ConfigManager, data_dir: Path) -> None:
        self.config = config
        self.data_dir = Path(data_dir)
        self.cred_dir = self.data_dir / "credentials"
        self.cred_dir.mkdir(parents=True, exist_ok=True)
        self.cookie_path = self.cred_dir / "netease.json"
        self.cookies: dict = {}
        self._client: httpx.AsyncClient | None = None
        self._account: Account | None = None
        self._account_at = 0.0
        self._qr_key = ""
        self._load_cookies()

    # ---------- cookie ----------
    def _load_cookies(self) -> None:
        if self.cookie_path.exists():
            try:
                self.cookies = json.loads(self.cookie_path.read_text(encoding="utf-8")) or {}
            except Exception as exc:
                logger.error("读取网易云 Cookie 失败：%s", exc)
                self.cookies = {}
        changed = False
        defaults = {
            "_ntes_nuid": lambda: _rand("0123456789abcdef", 32),
            "NMTID": lambda: "00O" + _rand(string.ascii_letters + string.digits, 40),
            "deviceId": lambda: _rand("0123456789ABCDEF", 32),
        }
        for key, make in defaults.items():
            if key not in self.cookies:
                self.cookies[key] = make()
                changed = True
        if changed:
            self._save_cookies()

    def _save_cookies(self) -> None:
        try:
            atomic_write_text(
                self.cookie_path, json.dumps(self.cookies, ensure_ascii=False, indent=2)
            )
            try:
                os.chmod(self.cookie_path, 0o600)
            except OSError:
                pass
        except Exception as exc:
            logger.error("保存网易云 Cookie 失败：%s", exc)

    def set_cookie_string(self, raw: str) -> None:
        raw = (raw or "").strip()
        if not raw:
            raise ValueError("Cookie 为空")
        parsed = {}
        if "=" not in raw:
            parsed["MUSIC_U"] = raw
        else:
            for part in raw.split(";"):
                if "=" in part:
                    key, value = part.split("=", 1)
                    if key.strip():
                        parsed[key.strip()] = value.strip()
        if not parsed.get("MUSIC_U"):
            raise ValueError("Cookie 中没有 MUSIC_U")
        self.cookies.update(parsed)
        self._save_cookies()
        self._account = None
        self._account_at = 0

    def absorb_cookie_text(self, raw: str) -> None:
        parts = {}
        for part in str(raw).split(";"):
            if "=" in part:
                key, value = part.split("=", 1)
                if key.strip() in ("MUSIC_U", "__csrf", "MUSIC_A_T", "MUSIC_R_T"):
                    parts[key.strip()] = value.strip()
        if parts:
            self.cookies.update(parts)
            self._save_cookies()

    @property
    def has_login_cookie(self) -> bool:
        return bool(self.cookies.get("MUSIC_U"))

    # ---------- HTTP ----------
    async def _http(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(timeout=20.0, follow_redirects=True)
        return self._client

    async def close(self) -> None:
        if self._client and not self._client.is_closed:
            await self._client.aclose()

    def _absorb_cookies(self, resp: httpx.Response) -> None:
        changed = False
        for header in resp.headers.get_list("set-cookie"):
            first = header.split(";", 1)[0]
            if "=" not in first:
                continue
            key, value = first.split("=", 1)
            key, value = key.strip(), value.strip()
            if (
                key in ("MUSIC_U", "__csrf", "MUSIC_A_T", "MUSIC_R_T", "NMTID")
                and value
                and self.cookies.get(key) != value
            ):
                self.cookies[key] = value
                changed = True
        if changed:
            self._save_cookies()

    @staticmethod
    def _json(resp: httpx.Response) -> dict:
        try:
            return resp.json()
        except Exception:
            raise RuntimeError(f"接口返回异常 HTTP {resp.status_code}: {resp.text[:200]}") from None

    async def request(self, path: str, data: dict | None = None) -> dict:
        data = dict(data or {})
        data["csrf_token"] = self.cookies.get("__csrf", "")
        cookies = {
            "__remember_me": "true",
            "os": "pc",
            **{k: v for k, v in self.cookies.items() if k != "deviceId"},
        }
        headers = {
            "User-Agent": _UA_WEB,
            "Referer": "https://music.163.com/",
            "Origin": "https://music.163.com",
            "Content-Type": "application/x-www-form-urlencoded",
            "Cookie": "; ".join(f"{k}={v}" for k, v in cookies.items()),
        }
        client = await self._http()
        resp = await client.post(
            f"https://music.163.com/weapi{path}", data=weapi_encrypt(data), headers=headers
        )
        self._absorb_cookies(resp)
        return self._json(resp)

    async def eapi_request(self, api_path: str, data: dict | None = None, profile: str = "pc") -> dict:
        prof = CLIENT_PROFILES.get(profile, CLIENT_PROFILES["pc"])
        header = dict(prof["header"])
        header.update(
            {
                "deviceId": self.cookies.get("deviceId", ""),
                "requestId": f"{int(time.time() * 1000)}_{random.randint(0, 999):04d}",
                "__csrf": self.cookies.get("__csrf", ""),
            }
        )
        if self.cookies.get("MUSIC_U"):
            header["MUSIC_U"] = self.cookies["MUSIC_U"]
        payload = dict(data or {})
        payload["header"] = header
        payload["e_r"] = False
        cookie = {
            **header,
            "NMTID": self.cookies.get("NMTID", ""),
            "_ntes_nuid": self.cookies.get("_ntes_nuid", ""),
        }
        headers = {
            "User-Agent": prof["ua"],
            "Content-Type": "application/x-www-form-urlencoded",
            "Cookie": "; ".join(f"{k}={v}" for k, v in cookie.items() if v),
        }
        url = "https://interface.music.163.com/eapi" + api_path[len("/api"):]
        client = await self._http()
        resp = await client.post(url, data=eapi_encrypt(api_path, payload), headers=headers)
        self._absorb_cookies(resp)
        return self._json(resp)

    async def _with_fallback(
        self, weapi_path: str, eapi_path: str, data: dict, order=("web", "pc", "android")
    ) -> dict:
        res = {"code": -1}
        for channel in order:
            try:
                if channel == "web":
                    res = await self.request(weapi_path, data)
                else:
                    res = await self.eapi_request(eapi_path, data, profile=channel)
            except Exception as exc:
                logger.warning("网易云 %s 通道 %s 请求失败：%s", channel, eapi_path, exc)
                res = {"code": -1, "message": str(exc)}
                continue
            code = res.get("code")
            if code not in RISK_CODES and code != -1:
                return res
            logger.info("网易云 %s 通道触发风控 code=%s，尝试下一个", channel, code)
        return res

    # ---------- 账号 ----------
    async def account(self) -> Account | None:
        now = time.time()
        if self._account and now - self._account_at < 60:
            return self._account
        if not self.has_login_cookie:
            return None
        try:
            res = await self.request("/w/nuser/account/get")
            profile = res.get("profile")
            if res.get("code") != 200 or not profile:
                return self._account if now - self._account_at < 600 else None
            acc = Account(
                platform=self.platform,
                user_id=str(profile.get("userId", "")),
                nickname=profile.get("nickname", ""),
                avatar_url=profile.get("avatarUrl", ""),
            )
            self._account = acc
            self._account_at = now
            return acc
        except Exception as exc:
            logger.warning("获取网易云账号失败：%s", exc)
            return self._account if now - self._account_at < 600 else None

    async def restore_session(self) -> Account | None:
        return await self.account()

    async def logout(self) -> None:
        keep = {k: self.cookies[k] for k in ("_ntes_nuid", "NMTID", "deviceId") if k in self.cookies}
        self.cookies = keep
        self._save_cookies()
        self._account = None
        self._account_at = 0

    # ---------- 登录 ----------
    async def login_qrcode(self, login_type: str = "netease") -> QRCodeData:
        res = await self._with_fallback(
            "/login/qrcode/unikey", "/api/login/qrcode/unikey", {"type": 3}, order=("web", "pc")
        )
        key = res.get("unikey")
        if not key:
            raise RuntimeError(
                LOGIN_MESSAGES.get(res.get("code")) or res.get("message") or f"获取二维码失败（code={res.get('code')}）"
            )
        self._qr_key = key
        return QRCodeData(key=key, url=f"https://music.163.com/login?codekey={key}")

    async def poll_qrcode(self) -> dict:
        if not self._qr_key:
            return {"code": -1, "message": "请先获取二维码"}
        res = await self._with_fallback(
            "/login/qrcode/client/login",
            "/api/login/qrcode/client/login",
            {"key": self._qr_key, "type": 3},
            order=("web", "pc"),
        )
        code = res.get("code")
        if code == 803:
            if res.get("cookie"):
                self.absorb_cookie_text(res["cookie"])
            acc = await self.account()
            return {
                "code": 803,
                "status": "success" if acc else "failed",
                "message": "登录成功" if acc else "已授权，但未能获取账号信息",
                "account": acc.__dict__ if acc else None,
            }
        message = {800: "二维码已过期", 801: "等待扫码", 802: "已扫码，请在手机上确认"}.get(code) or LOGIN_MESSAGES.get(
            code
        ) or res.get("message", "")
        return {"code": code, "message": message, "verify_url": self._verify_url(res)}

    @staticmethod
    def _verify_url(res: dict) -> str:
        data = res.get("data") or {}
        return data.get("url") or data.get("verifyUrl") or ""

    async def send_sms(self, phone: str, country_code: int = 86) -> dict:
        phone = re.sub(r"\D", "", phone or "")
        if len(phone) < 6:
            raise ValueError("请输入正确的手机号")
        res = await self._with_fallback(
            "/sms/captcha/sent",
            "/api/sms/captcha/sent",
            {"cellphone": phone, "ctcode": str(country_code or 86)},
            order=("pc", "web", "android"),
        )
        if res.get("code") == 200:
            return {"status": "success", "message": "验证码已发送"}
        return {
            "status": "risk" if res.get("code") in RISK_CODES else "failed",
            "code": res.get("code"),
            "message": LOGIN_MESSAGES.get(res.get("code")) or res.get("message") or "发送验证码失败",
            "verify_url": self._verify_url(res),
        }

    async def login_phone(self, phone: str, code: str, country_code: int = 86) -> dict:
        phone = re.sub(r"\D", "", phone or "")
        if len(phone) < 6:
            raise ValueError("请输入正确的手机号")
        data = {
            "type": "1",
            "https": "true",
            "phone": phone,
            "countrycode": str(country_code or 86),
            "remember": "true",
            "captcha": str(code).strip(),
        }
        res = await self._with_fallback(
            "/w/login/cellphone", "/api/w/login/cellphone", data, order=("android", "pc", "web")
        )
        raw = res.get("cookie") or ""
        if isinstance(raw, str) and "MUSIC_U=" in raw:
            self.absorb_cookie_text(raw)
        token = res.get("token")
        if res.get("code") == 200 and token and not self.cookies.get("MUSIC_U"):
            self.cookies["MUSIC_U"] = token
            self._save_cookies()
        if res.get("code") == 200:
            acc = await self.account()
            if acc:
                return {"status": "success", "message": f"登录成功，欢迎 {acc.nickname}", "account": acc.__dict__}
            return {"status": "failed", "message": "登录接口返回成功，但未拿到有效登录态，请改用扫码或 Cookie"}
        return {
            "status": "risk" if res.get("code") in RISK_CODES else "failed",
            "code": res.get("code"),
            "message": LOGIN_MESSAGES.get(res.get("code")) or res.get("message") or "登录失败",
            "verify_url": self._verify_url(res),
        }

    async def login_cookie(self, raw: str) -> Account:
        self.set_cookie_string(raw)
        acc = await self.account()
        if not acc:
            raise LoginRequired("Cookie 无效或已过期")
        return acc

    # ---------- 数据 ----------
    async def list_playlists(self) -> list[Playlist]:
        acc = await self.account()
        if not acc:
            raise LoginRequired("网易云未登录")
        res = await self.request(
            "/user/playlist", {"uid": acc.user_id, "limit": 1000, "offset": 0, "includeVideo": True}
        )
        out = []
        for pl in res.get("playlist", []) or []:
            creator = pl.get("creator") or {}
            out.append(
                Playlist(
                    id=str(pl.get("id")),
                    title=pl.get("name", ""),
                    cover_url=(pl.get("coverImgUrl") or "").replace("http://", "https://", 1),
                    track_count=int(pl.get("trackCount", 0)),
                    kind="favorite"
                    if int(pl.get("specialType", 0) or 0) == 5
                    else (
                        "collected"
                        if (bool(pl.get("subscribed")) or str(creator.get("userId")) != str(acc.user_id))
                        else "created"
                    ),
                    is_favorites=int(pl.get("specialType", 0) or 0) == 5,
                )
            )
        return out

    async def _playlist_detail(self, playlist_id: str) -> dict:
        res = await self.request("/v6/playlist/detail", {"id": str(playlist_id), "n": 100000, "s": 0})
        if res.get("code") != 200:
            raise RuntimeError(res.get("message") or res.get("msg") or f"获取歌单失败 code={res.get('code')}")
        pl = res.get("playlist") or {}
        return {
            "name": pl.get("name", ""),
            "cover": (pl.get("coverImgUrl") or "").replace("http://", "https://", 1),
            "ids": [str(t["id"]) for t in pl.get("trackIds", []) or []],
        }

    async def _song_details(self, ids: list[str]) -> list[Track]:
        tracks: list[Track] = []
        for i in range(0, len(ids), 400):
            batch = ids[i : i + 400]
            res = await self.request("/v3/song/detail", {"c": json.dumps([{"id": int(x)} for x in batch])})
            priv = {str(p.get("id")): p for p in res.get("privileges", []) or []}
            for song in res.get("songs", []) or []:
                tracks.append(_track_to_dict(song, priv.get(str(song.get("id")))))
        return tracks

    async def get_playlist(self, playlist_id: str) -> PlaylistDetail:
        detail = await self._playlist_detail(playlist_id)
        tracks = await self._song_details(detail["ids"]) if detail["ids"] else []
        return PlaylistDetail(
            playlist=Playlist(
                id=str(playlist_id),
                title=detail["name"],
                cover_url=detail["cover"],
                track_count=len(tracks),
            ),
            tracks=tracks,
        )

    async def search(self, keyword: str, page: int = 1, num: int = 30) -> list[Track]:
        res = await self.request(
            "/cloudsearch/pc",
            {"s": keyword, "type": 1, "limit": num, "offset": (page - 1) * num, "total": True},
        )
        songs = (res.get("result") or {}).get("songs") or []
        return [_track_to_dict(s, s.get("privilege")) for s in songs]

    async def get_track(self, track_id: str) -> Track | None:
        tracks = await self._song_details([str(track_id)])
        return tracks[0] if tracks else None

    async def get_tag_metadata(self, track_id: str) -> dict:
        """网易云的专辑艺人、发行日期、总曲目、碟号、厂牌等标签增强字段。"""
        res = await self.request("/song/detail", {"ids": json.dumps([int(track_id)])})
        songs = res.get("songs") or []
        if not songs:
            return {}
        song = songs[0]
        album = song.get("album") or {}
        release_ms = song.get("publishTime") or album.get("publishTime") or 0
        release_date = ""
        try:
            if release_ms:
                release_date = time.strftime("%Y-%m-%d", time.localtime(int(release_ms) / 1000))
        except (ValueError, OSError, OverflowError):
            release_date = ""
        disc_raw = song.get("disc")
        try:
            disc_no = max(1, int(str(disc_raw).lstrip("0") or "1"))
        except (TypeError, ValueError):
            disc_no = 1
        return {
            "release_date": release_date,
            "disc_no": disc_no,
            "disc_total": 0,
            "track_total": int(album.get("size") or 0),
            "album_artist": ", ".join(a.get("name", "") for a in (album.get("artists") or [])),
            "label": str(album.get("company") or ""),
            "album_type": str(album.get("subType") or ""),
            "composer": "",
            "lyricist": "",
            "bpm": 0,
            "subtitle": "",
        }

    async def get_download_url(self, track_id: str) -> StreamInfo | None:
        res = await self.request(
            "/song/enhance/player/url/v1",
            {"ids": json.dumps([int(track_id)]), "level": "jymaster", "encodeType": "flac"},
        )
        data = (res.get("data") or [None])[0]
        if not data or not data.get("url"):
            return None
        return StreamInfo(
            url=data["url"],
            quality=LEVELS.get(data.get("level") or "jymaster", data.get("level") or ""),
            extension="." + (data.get("type") or "mp3").lower(),
            trial=bool(data.get("freeTrialInfo")),
            level=data.get("level") or "jymaster",
            source="official",
        )

    async def get_stream_url(self, track_id: str) -> StreamInfo | None:
        res = await self.request(
            "/song/enhance/player/url/v1",
            {"ids": json.dumps([int(track_id)]), "level": "exhigh", "encodeType": "flac"},
        )
        data = (res.get("data") or [None])[0]
        if not data or not data.get("url"):
            return None
        return StreamInfo(
            url=data["url"],
            quality=LEVELS.get(data.get("level") or "exhigh", ""),
            extension="." + (data.get("type") or "mp3").lower(),
            trial=bool(data.get("freeTrialInfo")),
            level=data.get("level") or "exhigh",
        )

    async def get_lyrics(self, track_id: str) -> Lyrics:
        try:
            res = await self.request(
                "/song/lyric", {"id": str(track_id), "lv": -1, "tv": -1, "kv": -1, "rv": -1}
            )
            return Lyrics(
                lyric=((res.get("lrc") or {}).get("lyric")) or "",
                trans=((res.get("tlyric") or {}).get("lyric")) or "",
            )
        except Exception as exc:
            logger.debug("获取网易云歌词失败：%s", exc)
            return Lyrics()

    async def get_favorites_playlist_id(self) -> str | None:
        try:
            for playlist in await self.list_playlists():
                if playlist.is_favorites:
                    return playlist.id
        except Exception:
            pass
        return None

    async def add_to_favorites(self, track_id: str) -> bool:
        res = await self.request("/song/like", {"trackId": str(track_id), "like": "true"})
        return res.get("code") == 200

    async def get_similar_tracks(self, track_id: str, limit: int = 10) -> list[Track]:
        try:
            res = await self.request(
                "/v1/discovery/simiSong",
                {"songid": str(track_id), "limit": max(1, limit), "offset": 0},
            )
        except Exception as exc:
            logger.debug("网易云相似歌曲失败：%s", exc)
            return []
        if res.get("code") != 200:
            return []
        return [_track_to_dict(song) for song in (res.get("songs") or [])][:limit]

    async def get_recommendations(self, limit: int = 20) -> list[Track]:
        try:
            res = await self.request("/v3/discovery/recommend/songs", {})
            songs = ((res.get("data") or {}).get("dailySongs") or [])
            if songs:
                return [_track_to_dict(song) for song in songs][:limit]
        except Exception as exc:
            logger.debug("网易云每日推荐失败：%s", exc)
        try:
            res = await self.request("/personalized/newsong", {"limit": max(1, limit)})
            out = []
            for item in res.get("result") or []:
                song = item.get("song") or {}
                if song:
                    out.append(_track_to_dict(song))
            return out[:limit]
        except Exception as exc:
            logger.debug("网易云新歌推荐失败：%s", exc)
            return []

    async def get_qr_base64(self, login_type: str = "netease") -> str:
        # 网易云二维码由前端用 qrcode 库渲染登录 URL；这里提供兼容占位
        qr = await self.login_qrcode(login_type)
        return qr.url
