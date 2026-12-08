"""Generador de carga para la demostración del HPA.

Corre dentro del clúster (Job de k8s/load/job.yaml) y llama a POST /predict por el DNS
interno del Service. Cada petición abre una conexión nueva: así el Service reparte la
carga también entre los pods que el HPA va creando.

Parámetros por entorno: LOAD_URL, LOAD_SECONDS (duración) y LOAD_THREADS (hilos).
"""

from __future__ import annotations

import json
import os
import threading
import time
import urllib.error
import urllib.request

RECORD = {
    "fixed_acidity": 7.4,
    "volatile_acidity": 0.7,
    "citric_acid": 0.0,
    "residual_sugar": 1.9,
    "chlorides": 0.076,
    "free_sulfur_dioxide": 11.0,
    "total_sulfur_dioxide": 34.0,
    "density": 0.9978,
    "ph": 3.51,
    "sulphates": 0.56,
    "alcohol": 9.4,
}
BODY = json.dumps({"records": [RECORD]}).encode()
REPORT_EVERY_SECONDS = 15.0


class Counter:
    """Peticiones correctas y fallidas, compartidas entre hilos."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.ok = 0
        self.failed = 0

    def add(self, success: bool) -> None:
        with self._lock:
            if success:
                self.ok += 1
            else:
                self.failed += 1

    def snapshot(self) -> tuple[int, int]:
        with self._lock:
            return self.ok, self.failed


def worker(url: str, deadline: float, counter: Counter) -> None:
    while time.monotonic() < deadline:
        request = urllib.request.Request(
            url, data=BODY, headers={"Content-Type": "application/json"}, method="POST"
        )
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                response.read()
                counter.add(response.status == 200)
        except (urllib.error.URLError, OSError):
            counter.add(False)
            time.sleep(0.2)


def main() -> None:
    url = os.environ["LOAD_URL"]
    seconds = float(os.environ.get("LOAD_SECONDS", "150"))
    threads = int(os.environ.get("LOAD_THREADS", "8"))
    print(f"carga: {threads} hilos durante {seconds:.0f} s contra {url}", flush=True)

    counter = Counter()
    start = time.monotonic()
    deadline = start + seconds
    pool = [
        threading.Thread(target=worker, args=(url, deadline, counter), daemon=True)
        for _ in range(threads)
    ]
    for thread in pool:
        thread.start()

    while time.monotonic() < deadline:
        time.sleep(min(REPORT_EVERY_SECONDS, max(deadline - time.monotonic(), 0.1)))
        ok, failed = counter.snapshot()
        elapsed = time.monotonic() - start
        print(
            f"  t={elapsed:4.0f}s ok={ok} fallidas={failed} ritmo={(ok + failed) / elapsed:.1f} pet/s",
            flush=True,
        )
    for thread in pool:
        thread.join(timeout=15)

    ok, failed = counter.snapshot()
    print(f"carga terminada: {ok + failed} peticiones, {failed} fallidas", flush=True)


if __name__ == "__main__":
    main()
