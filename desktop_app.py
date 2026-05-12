#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Desktop window wrapper for the local web frontend."""

import socket
import threading
from http.server import ThreadingHTTPServer

import webview

from models import APP_TITLE
from server import HOST, Handler, cleanup_old_logs


class ExclusiveThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = False

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def create_server(start: int = 8300, end: int = 8399) -> tuple[ThreadingHTTPServer, int]:
    for port in range(start, end + 1):
        try:
            server = ExclusiveThreadingHTTPServer((HOST, port), Handler)
        except OSError:
            continue
        return server, port
    raise RuntimeError("鏈壘鍒板彲鐢ㄧ鍙ｏ紝璇峰叧闂崰鐢?8300-8399 鐨勭▼搴忓悗閲嶈瘯")


def main():
    cleanup_old_logs()
    server, port = create_server()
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
