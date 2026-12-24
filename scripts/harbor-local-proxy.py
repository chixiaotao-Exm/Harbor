#!/usr/bin/env python3
"""Local same-origin reverse proxy for Harbor development.

Routes the Harbor UI and main API to the Go service, while routing
/api/oauth/* to the Python OAuth sidecar. It uses only Python's standard
library and keeps both upstream services bound to loopback by default.
"""

from __future__ import annotations

import argparse
import http.client
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Final
from urllib.parse import urlsplit


HOP_BY_HOP: Final = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailer",
    "transfer-encoding",
    "upgrade",
}
MAX_BODY_BYTES: Final = 64 * 1024 * 1024


def parse_endpoint(raw: str, default_host: str = "127.0.0.1") -> tuple[str, int]:
    value = str(raw or "").strip()
    if not value:
        raise ValueError("empty endpoint")
    if "://" in value:
        parsed = urlsplit(value)
        host = parsed.hostname or default_host
        port = parsed.port
    elif value.startswith("[") and "]" in value:
        host, _, port_text = value[1:].partition("]")
        port_text = port_text.removeprefix(":")
        port = int(port_text)
    elif value.isdigit():
        host, port = default_host, int(value)
    elif value.count(":") == 1:
        host, port_text = value.rsplit(":", 1)
        port = int(port_text)
    else:
        raise ValueError(f"invalid endpoint {raw!r}; use HOST:PORT")
    if not host or port is None or not 1 <= port <= 65535:
        raise ValueError(f"invalid endpoint {raw!r}; use HOST:PORT")
    return host, port


def format_host(host: str, port: int) -> str:
    if ":" in host and not host.startswith("["):
        return f"[{host}]:{port}"
    return f"{host}:{port}"


class ProxyHandler(BaseHTTPRequestHandler):
    """Forward HTTP requests to the configured Go or OAuth upstream."""

    protocol_version = "HTTP/1.1"
    server_version = "HarborLocalProxy/1"

    def log_message(self, fmt: str, *args: object) -> None:
        print(fmt % args, flush=True)

    def do_GET(self) -> None:
        self.forward()

    def do_HEAD(self) -> None:
        self.forward()

    def do_POST(self) -> None:
        self.forward()

    def do_PUT(self) -> None:
        self.forward()

    def do_PATCH(self) -> None:
        self.forward()

    def do_DELETE(self) -> None:
        self.forward()

    def do_OPTIONS(self) -> None:
        self.forward()

    def forward(self) -> None:
        request_path = urlsplit(self.path).path
        upstream_host, upstream_port = self.server.target_for(request_path)  # type: ignore[attr-defined]

        transfer_encoding = self.headers.get("Transfer-Encoding", "").lower()
        if transfer_encoding and transfer_encoding != "identity":
            self.send_error(501, "chunked request bodies are not supported")
            return

        try:
            body_length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            body_length = 0
        if body_length < 0 or body_length > MAX_BODY_BYTES:
            self.send_error(413, "request body is too large")
            return
        body = self.rfile.read(body_length) if body_length else None

        headers: dict[str, str] = {}
        for key, value in self.headers.items():
            lower = key.lower()
            if lower not in HOP_BY_HOP and lower != "host":
                headers[key] = value
        headers["Host"] = format_host(upstream_host, upstream_port)
        headers["Connection"] = "close"
        forwarded_for = self.headers.get("X-Forwarded-For", "").strip()
        headers["X-Forwarded-For"] = f"{forwarded_for}, {self.client_address[0]}" if forwarded_for else self.client_address[0]
        headers["X-Forwarded-Proto"] = "http"

        connection = http.client.HTTPConnection(upstream_host, upstream_port, timeout=60)
        response_started = False
        try:
            connection.request(self.command, self.path, body=body, headers=headers)
            upstream = connection.getresponse()
            response_started = True
            chunked = upstream.getheader("Transfer-Encoding", "").lower() == "chunked"
            content_length = upstream.getheader("Content-Length")

            self.send_response(upstream.status, upstream.reason)
            for key, value in upstream.getheaders():
                lower = key.lower()
                if lower in HOP_BY_HOP:
                    continue
                self.send_header(key, value)
            if chunked or not content_length:
                self.send_header("Connection", "close")
                self.close_connection = True
            self.end_headers()

            if self.command != "HEAD":
                # read1 returns currently available bytes so SSE events stay live.
                read_chunk = getattr(upstream, "read1", upstream.read)
                while True:
                    chunk = read_chunk(64 * 1024)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
        except Exception as exc:
            print(f"proxy error {self.command} {self.path}: {exc}", file=sys.stderr, flush=True)
            if not response_started:
                self.send_error(502, f"upstream unavailable: {exc}")
            self.close_connection = True
        finally:
            connection.close()


class HarborProxyServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        listen: tuple[str, int],
        go_target: tuple[str, int],
        oauth_target: tuple[str, int],
    ) -> None:
        self.go_target = go_target
        self.oauth_target = oauth_target
        super().__init__(listen, ProxyHandler)

    def target_for(self, path: str) -> tuple[str, int]:
        if path == "/api/oauth" or path.startswith("/api/oauth/"):
            return self.oauth_target
        return self.go_target


def main() -> int:
    parser = argparse.ArgumentParser(description="Harbor local same-origin reverse proxy")
    parser.add_argument("--listen", default=os.environ.get("HARBOR_LOCAL_PROXY_ADDR", "127.0.0.1:18080"))
    parser.add_argument("--go", dest="go_addr", default=os.environ.get("HARBOR_MAIN_ADDR", "127.0.0.1:1321"))
    parser.add_argument("--oauth", dest="oauth_addr", default=os.environ.get("HARBOR_OAUTH_ADDR", "127.0.0.1:1324"))
    args = parser.parse_args()

    try:
        listen = parse_endpoint(args.listen)
        go_target = parse_endpoint(args.go_addr)
        oauth_target = parse_endpoint(args.oauth_addr)
    except ValueError as exc:
        print(f"harbor-local-proxy: {exc}", file=sys.stderr)
        return 2

    server = HarborProxyServer(listen, go_target, oauth_target)
    print(
        "Harbor local proxy listening on "
        f"http://{format_host(*listen)} "
        f"(Go {format_host(*go_target)}, OAuth {format_host(*oauth_target)})",
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
