"""生成用于 UI 开发/演示的假数据目录（不含任何真实账号或音乐）。

用法：
  python scripts/seed_demo.py --data-dir ./demo-data --password <至少8位的演示密码>
  MM_DATA_DIR=./demo-data uvicorn app.main:app --port 6696
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.core.config import ConfigManager  # noqa: E402
from app.core.db import Database  # noqa: E402
from app.core.security import AuthStore  # noqa: E402
from app.repositories.playlists import PlaylistRepo  # noqa: E402
from app.repositories.state import AccountRepo, BatchRepo  # noqa: E402
from app.repositories.tasks import TaskRepo  # noqa: E402


PLAYLISTS = [
    ("qq", "201", "我喜欢", 92),
    ("qq", "3629537405", "华语新歌雷达", 326),
    ("netease", "647478659", "深夜驾驶 City Pop", 64),
    ("netease", "860321204", "雨夜爵士", 118),
]


async def seed(data_dir: Path, password: str) -> None:
    downloads = data_dir / "demo-music"
    downloads.mkdir(parents=True, exist_ok=True)
    config = ConfigManager(data_dir)
    config.update(
        {
            "download": {
                "default_dir": str(downloads / "单曲"),
                "downloads_root": str(downloads),
                "playlist_subfolder": True,
                "channel": "both",
                "max_concurrent": 3,
            },
            "monitor": {"check_interval_seconds": 600},
        }
    )
    if not AuthStore(data_dir).has_password:
        AuthStore(data_dir).setup(password)

    db = Database(data_dir / "music.db")
    await db.connect()
    playlists = PlaylistRepo(db)
    tasks = TaskRepo(db)
    batches = BatchRepo(db)
    accounts = AccountRepo(db)
    now = int(time.time())
    try:
        await accounts.upsert("qq", display_name="阿泽", avatar_url="", logged_in=True)
        await accounts.upsert("netease", display_name="夜航西飞", avatar_url="", logged_in=True)

        for platform, pid, title, count in PLAYLISTS:
            row = await playlists.upsert(platform, pid, title)
            await playlists.set_monitored(row["id"], True)
            await playlists.update_settings(row["id"], download_dir="", date_folder=False)
            await playlists.add_tracks(row["id"], [f"demo-{platform}-{i}" for i in range(8)])
            await playlists.record_check(row["id"], success=True)
        # 让其中一个歌单显示「检查失败」状态
        rows = await playlists.monitored()
        if rows:
            await playlists.record_check(rows[-1]["id"], success=False, error="接口超时（演示数据）")

        demo = [
            ("qq", "d1", "晚风心里吹 - 阿梨粤", "FLAC", "completed", 100, None, 0),
            ("qq", "d2", "富士山下 - 陈奕迅", "MASTER", "downloading", 42, None, 0),
            ("qq", "d3", "十面埋伏 - 陈奕迅", "FLAC", "waiting_for_retry", 0, "账号超出下载限制", now + 8100),
            ("netease", "d4", "First Love - 宇多田光", "HI-RES", "failed", 0, "官方无版权，下载源未命中", 0),
            ("netease", "d5", "杀死那个石家庄人 - 万能青年旅店", "FLAC", "local_exists", 100, "本地已存在，已跳过下载", 0),
            ("netease", "d6", "海浪 - deca joins", "FLAC", "completed", 100, None, 0),
            ("qq", "d7", "漠河舞厅 - 柳爽", "MP3 320K", "cancelled", 0, "用户手动取消", 0),
            ("qq", "d8", "晴天 - 周杰伦", "FLAC", "queued", 0, None, 0),
        ]
        target = downloads / "我喜欢"
        target.mkdir(parents=True, exist_ok=True)
        for idx, (platform, tid, name, quality, status, progress, error, retry_at) in enumerate(demo):
            task_id = await tasks.create(
                platform=platform,
                track_id=tid,
                song_name=name,
                artist=name.split(" - ")[-1],
                download_dir=str(target),
                playlist_mode=True,
            )
            fields: dict = {
                "status": status,
                "progress": progress,
                "quality": quality,
                "error": error,
                "retry_at": retry_at or None,
            }
            if status in ("completed", "local_exists"):
                file_path = target / f"{name}.flac"
                if not file_path.exists():
                    file_path.write_bytes(b"demo" * 1024)
                fields.update(file_path=str(file_path), file_size=file_path.stat().st_size)
            await tasks.update(task_id, **fields)
            # 拉开更新时间，便于最近任务排序
            await db.execute(
                "UPDATE download_tasks SET created_at=?, updated_at=? WHERE id=?",
                (now - idx * 7200, now - idx * 300, task_id),
            )

        batch = await batches.create(
            platform="qq", playlist_id=None, title="我喜欢", source="monitor", total=12
        )
        await batches.set_total(batch, 12)
        await batches.finish(batch, {"completed": 11, "failed": 1})

        await db.set_state(
            "monitor.health.qq",
            {
                "platform": "qq",
                "last_check_at": now - 120,
                "last_success_at": now - 120,
                "consecutive_failures": 0,
                "last_error": "",
            },
        )
        await db.set_state(
            "monitor.health.netease",
            {
                "platform": "netease",
                "last_check_at": now - 600,
                "last_success_at": now - 600,
                "consecutive_failures": 0,
                "last_error": "",
            },
        )
    finally:
        await db.close()
    print(f"演示数据已生成：{data_dir}")
    print(f"音乐目录：{downloads}")
    print(f"应用密码：{password}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", default="demo-data")
    parser.add_argument("--password", default="demo" + "demo")
    args = parser.parse_args()
    asyncio.run(seed(Path(args.data_dir).resolve(), args.password))


if __name__ == "__main__":
    main()
