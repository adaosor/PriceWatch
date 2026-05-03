#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Desktop window wrapper for the local web frontend."""

import contextlib
import socket
import threading
from http.server import ThreadingHTTPServer

import webview

from models import APP_TITLE
from server import HOST, Handler, cleanup_old_logs


def find_available_port(start: int = 8000, end: int = 8099) -> int:
    for port in range(start, end + 1):
        with contextlib.closing(socket.socket(socket.AF_INET, socket.SOCK_STREAM)) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind((HOST, port))
            except OSError:
                continue
            return port
    raise RuntimeError("未找到可用端口，请关闭占用 8000-8099 的程序后重试")


def main():
    cleanup_old_logs()
    port = find_available_port()
    server = ThreadingHTTPServer((HOST, port), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    window = webview.create_window(
        APP_TITLE,
        f"http://{HOST}:{port}",
        width=1500,
        height=920,
        min_size=(1280, 820),
        confirm_close=False,
    )

    def shutdown_server():
        server.shutdown()
        server.server_close()

    window.events.closed += shutdown_server
    webview.start()


if __name__ == "__main__":
    main()
