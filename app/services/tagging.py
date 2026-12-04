"""音频标签写入模块.

下载完成后自动将歌曲信息（标题/歌手/专辑/曲目号/封面等）写入音频文件。
基于 mutagen，支持 mp3/flac/m4a/ogg 等格式。
"""

import asyncio
import os

import httpx
from mutagen import flac, id3, mp4, oggvorbis

# 封面图片类型
APIC_COVER_FRONT = 3  # Front cover

# ID3v2 标签名（v2.4 帧）
ID3 = id3


def _pick_tag_class(file_path: str):
    """根据文件扩展名返回对应的 mutagen 标签类"""
    ext = os.path.splitext(file_path)[1].lower()
    if ext == ".mp3":
        return id3.ID3
    if ext == ".flac":
        return flac.FLAC
    if ext in (".m4a", ".m4b", ".mp4"):
        return mp4.MP4
    if ext in (".ogg", ".opus"):
        return oggvorbis.OggVorbis
    return None


def _download_cover(url: str) -> bytes | None:
    """同步下载封面图片（在 worker 线程中调用）"""
    if not url:
        return None
    try:
        response = httpx.get(url, timeout=15.0, follow_redirects=True)
        response.raise_for_status()
        data = response.content
        if len(data) > 5 * 1024 * 1024:  # 限制封面大小，避免写超大文件
            print(f"封面图片过大，跳过: {len(data)} bytes")
            return None
        return data
    except Exception as e:
        print(f"下载封面失败: {e}")
        return None


def _get_artist(song_info: dict) -> str:
    """从 song_info 提取歌手字符串（兼容字符串列表或对象列表）"""
    singers = song_info.get("singer", [])
    names = [s.name if hasattr(s, "name") else str(s) for s in singers]
    return ", ".join(names)


def _text(song_info: dict, key: str) -> str:
    value = str(song_info.get(key) or "").strip()
    return "" if value.lower() in ("none", "null", "nan") else value


def _number(song_info: dict, key: str) -> int:
    try:
        return int(song_info.get(key) or 0)
    except (TypeError, ValueError):
        return 0


def _get_lyrics(song_info: dict) -> str:
    """按类型合并歌词：优先逐字(qrc)，其次普通(lyric)，翻译附加到末尾"""
    parts = []
    qrc = song_info.get("lyrics_qrc", "")
    lyric = song_info.get("lyrics", "")
    trans = song_info.get("lyrics_trans", "")
    if qrc:
        parts.append(qrc)
    elif lyric:
        parts.append(lyric)
    if trans:
        parts.append(trans)
    return "\n\n".join(p for p in parts if p)


def _write_id3(audio, song_info: dict, cover: bytes | None) -> None:
    """写入 ID3 标签 (mp3)，可重复执行不产生重复帧"""
    title = _text(song_info, "name")
    artist = _get_artist(song_info)
    album = _text(song_info, "album")
    album_artist = _text(song_info, "album_artist")
    track = _number(song_info, "track")
    track_total = _number(song_info, "track_total")
    disc = _number(song_info, "disc_no")
    disc_total = _number(song_info, "disc_total")
    date = _text(song_info, "release_date") or _text(song_info, "year")
    label = _text(song_info, "label")
    composer = _text(song_info, "composer")
    lyricist = _text(song_info, "lyricist")
    bpm = _number(song_info, "bpm")
    comment = _text(song_info, "comment")

    for frame in ("TIT2", "TPE1", "TALB", "TPE2", "TRCK", "TPOS", "TDRC", "TPUB", "TCOM", "TEXT", "TBPM", "COMM"):
        audio.delall(frame)
    if cover:
        audio.delall("APIC")

    audio.add(id3.TIT2(encoding=3, text=[title or ""]))
    if artist:
        audio.add(id3.TPE1(encoding=3, text=[artist]))
    if album_artist:
        audio.add(id3.TPE2(encoding=3, text=[album_artist]))
    if album:
        audio.add(id3.TALB(encoding=3, text=[album]))
    if track > 0:
        audio.add(id3.TRCK(encoding=3, text=[f"{track}/{track_total}" if track_total else str(track)]))
    if disc > 0:
        audio.add(id3.TPOS(encoding=3, text=[f"{disc}/{disc_total}" if disc_total else str(disc)]))
    if date:
        audio.add(id3.TDRC(encoding=3, text=[date]))
    if label:
        audio.add(id3.TPUB(encoding=3, text=[label]))
    if composer:
        audio.add(id3.TCOM(encoding=3, text=[composer]))
    if lyricist:
        audio.add(id3.TEXT(encoding=3, text=[lyricist]))
    if bpm:
        audio.add(id3.TBPM(encoding=3, text=[str(bpm)]))
    if comment:
        audio.add(id3.COMM(encoding=3, lang="zho", desc="", text=[comment]))
    if cover:
        audio.add(
            id3.APIC(
                encoding=3,
                mime="image/jpeg",
                type=APIC_COVER_FRONT,
                desc="Cover",
                data=cover,
            )
        )
    # 歌词：普通/逐字合并进主歌词 USLT，翻译单独一条
    lyric = _get_lyrics(song_info)
    trans = song_info.get("lyrics_trans", "")
    if lyric or trans:
        audio.delall("USLT")
    if lyric:
        audio.add(id3.USLT(encoding=3, lang="zho", desc="", text=lyric))
    if trans:
        audio.add(id3.USLT(encoding=3, lang="zho", desc="trans", text=trans))


def _write_flac(audio, song_info: dict, cover: bytes | None) -> None:
    """写入 FLAC 标签 (VorbisComment)，可重复执行不产生重复封面"""
    audio["title"] = _text(song_info, "name")
    artist = _get_artist(song_info)
    if artist:
        audio["artist"] = artist
    album = _text(song_info, "album")
    if album:
        audio["album"] = album
    else:
        audio.pop("album", None)
    album_artist = _text(song_info, "album_artist")
    if album_artist:
        audio["albumartist"] = album_artist
    else:
        audio.pop("albumartist", None)
    track = _number(song_info, "track")
    if track > 0:
        audio["tracknumber"] = str(track)
        track_total = _number(song_info, "track_total")
        if track_total > 0:
            audio["tracktotal"] = str(track_total)
    else:
        audio.pop("tracknumber", None)
        audio.pop("tracktotal", None)
    disc = _number(song_info, "disc_no")
    if disc > 0:
        audio["discnumber"] = str(disc)
        disc_total = _number(song_info, "disc_total")
        if disc_total > 0:
            audio["disctotal"] = str(disc_total)
    else:
        audio.pop("discnumber", None)
        audio.pop("disctotal", None)
    date = _text(song_info, "release_date") or _text(song_info, "year")
    if date:
        audio["date"] = date
    else:
        audio.pop("date", None)
    for key in ("label", "composer", "lyricist"):
        value = _text(song_info, key)
        if value:
            audio[key] = value
    bpm = _number(song_info, "bpm")
    if bpm:
        audio["bpm"] = str(bpm)
    comment = _text(song_info, "comment")
    if comment:
        audio["comment"] = comment
    album_type = _text(song_info, "album_type")
    if album_type:
        audio["releasetype"] = album_type
    lyric = _get_lyrics(song_info)
    if lyric:
        audio["lyrics"] = lyric
    trans = song_info.get("lyrics_trans", "")
    if trans:
        audio["lyrics-trans"] = trans
    if cover:
        import base64

        from mutagen.flac import Picture

        audio.clear_pictures()
        picture = Picture()
        picture.type = APIC_COVER_FRONT
        picture.mime = "image/jpeg"
        picture.desc = "Cover"
        picture.data = cover
        audio.add_picture(picture)
        # Primuse 的 FLAC 解析器只读 Vorbis comment，不读原生 PICTURE 块；
        # 额外写一份 OGG 风格的 METADATA_BLOCK_PICTURE，兼容 Primuse 等播放器。
        audio["metadata_block_picture"] = [base64.b64encode(picture.write()).decode("ascii")]


def _write_m4a(audio, song_info: dict, cover: bytes | None) -> None:
    """写入 MP4 标签 (m4a)"""
    audio["\xa9nam"] = _text(song_info, "name")
    artist = _get_artist(song_info)
    if artist:
        audio["\xa9ART"] = artist
    album_artist = _text(song_info, "album_artist")
    if album_artist:
        audio["aART"] = album_artist
    album = _text(song_info, "album")
    if album:
        audio["\xa9alb"] = album
    track = _number(song_info, "track")
    if track > 0:
        audio["trkn"] = [(track, _number(song_info, "track_total"))]
    disc = _number(song_info, "disc_no")
    if disc > 0:
        audio["disk"] = [(disc, _number(song_info, "disc_total"))]
    date = _text(song_info, "release_date") or _text(song_info, "year")
    if date:
        audio["\xa9day"] = date
    composer = _text(song_info, "composer")
    if composer:
        audio["\xa9wrt"] = composer
    comment = _text(song_info, "comment")
    if comment:
        audio["\xa9cmt"] = comment
    bpm = _number(song_info, "bpm")
    if bpm:
        audio["tmpo"] = [bpm]
    if cover:
        audio["covr"] = [mp4.MP4Cover(cover, imageformat=mp4.MP4Cover.FORMAT_JPEG)]
    lyric = _get_lyrics(song_info)
    if lyric:
        audio["\xa9lyr"] = lyric


def _write_ogg(audio, song_info: dict, cover: bytes | None) -> None:
    """写入 Ogg Vorbis 标签"""
    audio["title"] = _text(song_info, "name")
    artist = _get_artist(song_info)
    if artist:
        audio["artist"] = artist
    album = _text(song_info, "album")
    if album:
        audio["album"] = album
    else:
        audio.pop("album", None)
    album_artist = _text(song_info, "album_artist")
    if album_artist:
        audio["albumartist"] = album_artist
    else:
        audio.pop("albumartist", None)
    track = _number(song_info, "track")
    if track > 0:
        audio["tracknumber"] = str(track)
        track_total = _number(song_info, "track_total")
        if track_total > 0:
            audio["tracktotal"] = str(track_total)
    else:
        audio.pop("tracknumber", None)
        audio.pop("tracktotal", None)
    disc = _number(song_info, "disc_no")
    if disc > 0:
        audio["discnumber"] = str(disc)
        disc_total = _number(song_info, "disc_total")
        if disc_total > 0:
            audio["disctotal"] = str(disc_total)
    else:
        audio.pop("discnumber", None)
        audio.pop("disctotal", None)
    date = _text(song_info, "release_date") or _text(song_info, "year")
    if date:
        audio["date"] = date
    else:
        audio.pop("date", None)
    for key in ("label", "composer", "lyricist"):
        value = _text(song_info, key)
        if value:
            audio[key] = value
    bpm = _number(song_info, "bpm")
    if bpm:
        audio["bpm"] = str(bpm)
    comment = _text(song_info, "comment")
    if comment:
        audio["comment"] = comment
    lyric = _get_lyrics(song_info)
    if lyric:
        audio["lyrics"] = lyric
    trans = song_info.get("lyrics_trans", "")
    if trans:
        audio["lyrics-trans"] = trans
    if cover:
        import base64

        from mutagen.flac import Picture

        picture = Picture()
        picture.type = APIC_COVER_FRONT
        picture.mime = "image/jpeg"
        picture.desc = "Cover"
        picture.data = cover
        audio["metadata_block_picture"] = [base64.b64encode(picture.write()).decode("ascii")]


def write_tags(file_path: str, song_info: dict) -> bool:
    """写入歌曲标签

    Args:
        file_path: 音频文件路径
        song_info: 歌曲信息 dict，含 name/singer/album/track/year/cover_url

    Returns:
        bool: 是否写入成功
    """
    if not os.path.exists(file_path):
        print(f"标签写入失败: 文件不存在 {file_path}")
        return False

    tag_class = _pick_tag_class(file_path)
    if tag_class is None:
        print(f"标签写入失败: 不支持的格式 {file_path}")
        return False

    try:
        # 下载封面（若有）
        cover = None
        cover_url = song_info.get("cover_url")
        if cover_url:
            cover = _download_cover(cover_url)

        # 打开/创建标签并写入
        if tag_class is id3.ID3:
            try:
                audio = tag_class(file_path)
            except id3.ID3NoHeaderError:
                audio = tag_class()  # 创建新标签
            _write_id3(audio, song_info, cover)
            audio.save(file_path)
        elif tag_class is flac.FLAC:
            audio = tag_class(file_path)
            _write_flac(audio, song_info, cover)
            audio.save()
        elif tag_class is mp4.MP4:
            audio = tag_class(file_path)
            _write_m4a(audio, song_info, cover)
            audio.save()
        elif tag_class is oggvorbis.OggVorbis:
            audio = tag_class(file_path)
            _write_ogg(audio, song_info, cover)
            audio.save()

        print(f"标签写入成功: {os.path.basename(file_path)}")
        return True
    except Exception as e:
        print(f"标签写入失败: {e}")
        return False


async def write_tags_async(file_path: str, song_info: dict) -> bool:
    """异步写入歌曲标签（在 worker 线程中执行，避免阻塞事件循环）"""
    return await asyncio.to_thread(write_tags, file_path, song_info)


def write_cover_sidecar(audio_path: str) -> bool:
    """把内嵌封面导出成与音频同名的 .jpg/.png（Primuse 等播放器可直接读）。"""
    ext = os.path.splitext(audio_path)[1].lower()
    data: bytes | None = None
    suffix = ".jpg"
    try:
        if ext == ".flac":
            from mutagen.flac import FLAC

            audio = FLAC(audio_path)
            if audio.pictures:
                picture = audio.pictures[0]
                data = picture.data
                if "png" in (picture.mime or "").lower():
                    suffix = ".png"
        elif ext == ".mp3":
            from mutagen.id3 import ID3

            audio = ID3(audio_path)
            for frame in audio.getall("APIC"):
                data = frame.data
                if "png" in (frame.mime or "").lower():
                    suffix = ".png"
                break
        elif ext in (".m4a", ".mp4", ".m4b"):
            from mutagen.mp4 import MP4, MP4Cover

            audio = MP4(audio_path)
            covers = audio.tags.get("covr") if audio.tags else None
            if covers:
                data = bytes(covers[0])
                if getattr(covers[0], "imageformat", None) == MP4Cover.FORMAT_PNG:
                    suffix = ".png"
    except Exception as exc:
        print(f"导出封面失败: {exc}")
        return False
    if not data:
        return False
    out_path = os.path.splitext(audio_path)[0] + suffix
    try:
        if os.path.exists(out_path) and os.path.getsize(out_path) == len(data):
            with open(out_path, "rb") as f:
                if f.read() == data:
                    return True
        with open(out_path, "wb") as f:
            f.write(data)
        return True
    except Exception as exc:
        print(f"写封面文件失败: {exc}")
        return False


async def write_cover_sidecar_async(audio_path: str) -> bool:
    return await asyncio.to_thread(write_cover_sidecar, audio_path)


def write_lrc_file(audio_path: str, song_info: dict, lrc_dir: str = "") -> bool:
    """生成 .lrc 歌词文件（默认与音频同目录；配置了歌词目录时统一放过去）

    合并普通/逐字歌词与翻译为标准 LRC 文本。

    Returns:
        bool: 是否生成成功
    """
    content = _get_lyrics(song_info)
    if not content:
        return False
    try:
        if lrc_dir:
            os.makedirs(lrc_dir, exist_ok=True)
            lrc_path = os.path.join(lrc_dir, os.path.splitext(os.path.basename(audio_path))[0] + ".lrc")
        else:
            lrc_path = os.path.splitext(audio_path)[0] + ".lrc"
        with open(lrc_path, "w", encoding="utf-8") as f:
            f.write(content)
        print(f"歌词文件生成成功: {os.path.basename(lrc_path)}")
        return True
    except Exception as e:
        print(f"生成歌词文件失败: {e}")
        return False


async def write_lrc_async(audio_path: str, song_info: dict, lrc_dir: str = "") -> bool:
    """异步生成 .lrc 歌词文件"""
    return await asyncio.to_thread(write_lrc_file, audio_path, song_info, lrc_dir)
