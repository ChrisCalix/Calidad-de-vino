"""Servidor de DESARROLLO de la interfaz. No se usa en la demo: allí la UI corre en el
clúster detrás de nginx (ui/Dockerfile, k8s/ui/).

Sirve ui/static y reenvía /api/ y /monitor/ igual que ui/nginx.conf, para editar la
interfaz sin reconstruir la imagen:

    kubectl -n wine-mlops port-forward svc/wine-monitor 8001:8000 &
    python ui/dev_server.py            # http://localhost:8082

Variables: API_URL (por defecto http://localhost:8080, el Service wine-api publicado),
MONITOR_URL (por defecto http://localhost:8001) y PORT (8082).
"""

from __future__ import annotations

import os
import urllib.error
import urllib.request
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

STATIC = Path(__file__).resolve().parent / "static"
API_URL = os.environ.get("API_URL", "http://localhost:8080").rstrip("/")
MONITOR_URL = os.environ.get("MONITOR_URL", "http://localhost:8001").rstrip("/")
PORT = int(os.environ.get("PORT", "8082"))


def upstream_for(path: str) -> str | None:
    """URL de destino de una ruta, o None si es un archivo estático."""
    if path.startswith("/api/"):
        return API_URL + path.removeprefix("/api")
    if path.startswith("/monitor/"):
        return MONITOR_URL + path
    return None


class Handler(SimpleHTTPRequestHandler):
    def _proxy(self) -> bool:
        target = upstream_for(self.path)
        if target is None:
            return False
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else None
        request = urllib.request.Request(target, data=body, method=self.command)
        if self.headers.get("Content-Type"):
            request.add_header("Content-Type", self.headers["Content-Type"])
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                status, payload = response.status, response.read()
        except urllib.error.HTTPError as error:
            status, payload = error.code, error.read()
        except (urllib.error.URLError, OSError) as error:
            status = 502
            payload = f'{{"detail":"dev_server no pudo conectar con {target}: {error}","trace":[]}}'.encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(payload)
        return True

    def do_GET(self) -> None:
        if not self._proxy():
            super().do_GET()

    def _proxy_only(self) -> None:
        if not self._proxy():
            self.send_error(405)

    do_POST = do_PUT = do_DELETE = _proxy_only

    def end_headers(self) -> None:
        if upstream_for(self.path) is None:
            self.send_header("Cache-Control", "no-cache")
        super().end_headers()


def main() -> None:
    server = ThreadingHTTPServer(("127.0.0.1", PORT), partial(Handler, directory=str(STATIC)))
    print(f"UI de desarrollo en http://localhost:{PORT}  (/api -> {API_URL}, /monitor -> {MONITOR_URL})")
    server.serve_forever()


if __name__ == "__main__":
    main()
