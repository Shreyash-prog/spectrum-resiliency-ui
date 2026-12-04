"""SPA-aware static server with /api proxy passthrough."""
import http.server
import os
import socketserver
import sys
import urllib.error
import urllib.request
from urllib.parse import urljoin, urlsplit

ROOT = os.environ.get("COX_EH_DIST_DIR", os.getcwd())
HOST = os.environ.get("COX_EH_HOST", "0.0.0.0")
PORT = int(os.environ.get("COX_EH_FRONTEND_PORT", "8080"))
BACKEND = os.environ.get(
    "COX_EH_BACKEND_URL",
    f"http://127.0.0.1:{os.environ.get('COX_EH_PORT', '8000')}",
)


class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=ROOT, **kw)

    # ---- /api -> backend ----
    def _proxy(self) -> None:
        target = urljoin(BACKEND.rstrip("/") + "/", self.path.lstrip("/"))
        body = None
        if "Content-Length" in self.headers:
            length = int(self.headers["Content-Length"])
            body = self.rfile.read(length) if length > 0 else None

        req = urllib.request.Request(target, data=body, method=self.command)
        for h, v in self.headers.items():
            if h.lower() in ("host", "content-length", "connection", "x-forwarded-for"):
                continue
            req.add_header(h, v)
        # Real client IP for the backend's sign-in audit (studio-v2)
        fwd = self.headers.get("X-Forwarded-For")
        req.add_header("X-Forwarded-For", f"{fwd}, {self.client_address[0]}" if fwd else self.client_address[0])

        try:
            with urllib.request.urlopen(req, timeout=1800) as resp:  # trending-timeout-v1
                self.send_response(resp.status)
                for h, v in resp.headers.items():
                    if h.lower() in ("transfer-encoding", "connection"):
                        continue
                    self.send_header(h, v)
                self.end_headers()
                self.wfile.write(resp.read())
        except urllib.error.HTTPError as exc:
            self.send_response(exc.code)
            for h, v in exc.headers.items():
                if h.lower() in ("transfer-encoding", "connection"):
                    continue
                self.send_header(h, v)
            self.end_headers()
            self.wfile.write(exc.read() or b"")
        except Exception as exc:                                # noqa: BLE001
            self.send_response(502)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(f"Bad gateway: {exc}".encode())

    def do_GET(self):                                            # noqa: N802
        path = urlsplit(self.path).path
        if path.startswith("/api/") or path == "/api":
            return self._proxy()
        # Static file?
        candidate = os.path.join(ROOT, path.lstrip("/"))
        if os.path.isfile(candidate) or path == "/" or os.path.isdir(candidate):
            return super().do_GET()
        # SPA fallback to index.html for unknown routes
        self.path = "/index.html"
        return super().do_GET()

    def do_POST(self): return self._proxy() if self.path.startswith("/api") else self._method_not_allowed()       # noqa: N802,E501
    def do_PUT(self):  return self._proxy() if self.path.startswith("/api") else self._method_not_allowed()       # noqa: N802
    def do_PATCH(self):return self._proxy() if self.path.startswith("/api") else self._method_not_allowed()       # noqa: N802,E501
    def do_DELETE(self):return self._proxy() if self.path.startswith("/api") else self._method_not_allowed()      # noqa: N802,E501

    def end_headers(self):
        # studio-v2: index.html must never be cached (new releases show up on
        # reload); hashed /assets/* files can be cached forever.
        path = urlsplit(self.path).path
        if path.startswith("/assets/"):
            self.send_header("Cache-Control", "public, max-age=31536000, immutable")
        elif not path.startswith("/api"):
            self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def _method_not_allowed(self):
        self.send_response(405); self.end_headers()

    def log_message(self, fmt, *args):
        # Pipe to stderr so nohup writes them to backend.out
        sys.stderr.write("[frontend] %s - - %s\n" % (self.address_string(), fmt % args))


class ThreadedTCPServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    allow_reuse_address = True
    daemon_threads = True


def main() -> int:
    print(f"[frontend] serving {ROOT} at http://{HOST}:{PORT}/  (api -> {BACKEND})")
    with ThreadedTCPServer((HOST, PORT), Handler) as httpd:
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            httpd.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
