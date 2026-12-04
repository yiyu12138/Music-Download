"""fnOS 桌面网关用的 Unix Socket → 本机 TCP 代理。

fnOS micro_app 的 gateway 会连接 $TRIM_APPDEST/app.sock；主应用仍监听
127.0.0.1:6696（同时可供局域网访问），这里只做透明字节转发。
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import os
import signal


async def _pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while True:
            data = await reader.read(65536)
            if not data:
                break
            writer.write(data)
            await writer.drain()
    except (ConnectionError, asyncio.CancelledError):
        pass
    finally:
        with contextlib.suppress(Exception):
            writer.close()
            await writer.wait_closed()


async def _handle(client_reader: asyncio.StreamReader, client_writer: asyncio.StreamWriter, host: str, port: int) -> None:
    try:
        upstream_reader, upstream_writer = await asyncio.open_connection(host, port)
    except Exception as exc:
        print(f"[uds-proxy] 连接后端失败：{exc}", flush=True)
        client_writer.close()
        return
    await asyncio.gather(
        _pipe(client_reader, upstream_writer),
        _pipe(upstream_reader, client_writer),
        return_exceptions=True,
    )


async def main() -> None:
    with contextlib.suppress(FileNotFoundError):
        os.remove(args.socket)
    server = await asyncio.start_unix_server(
        lambda reader, writer: _handle(reader, writer, args.host, args.port), path=args.socket
    )
    os.chmod(args.socket, 0o666)
    print(f"[uds-proxy] {args.socket} -> {args.host}:{args.port}", flush=True)

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(sig, stop.set)

    async with server:
        await stop.wait()
    with contextlib.suppress(FileNotFoundError):
        os.remove(args.socket)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("socket", help="Unix socket 路径")
    parser.add_argument("host", nargs="?", default="127.0.0.1")
    parser.add_argument("port", nargs="?", type=int, default=6696)
    args = parser.parse_args()
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
