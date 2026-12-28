#!/usr/bin/env python3
"""Il tetto di memoria del mittente con un file grande, misurato (28 dic 2026).

MICRO «i file grandi nella sincronizzazione». Senza la pila e senza il Pi:

* scrive un file sintetico di `--gb` GB in `--dir` (controlla PRIMA lo spazio),
  lo mette in una casa dei byte `DirectoryAssetStore` (un rename, non una copia);
* avvia un **ricevente finto** in un ALTRO processo, che parla le due porte nuove
  (`POST /v1/sync/bytes/offset`, `PATCH /v1/sync/bytes`): butta via i byte, ma li
  conta e ne fa lo sha256 man mano, e alla fine dice se l'hash torna;
* manda il file col **guidatore vero** (`delivery.drive`) e il **trasporto vero**
  (`peers.Transport.send_file`), con una fonte che legge dalla casa dei byte con
  `read_range` come `_LocalSource` del server;
* campiona l'RSS del processo mittente ogni 0,2 s durante l'invio;
* con `--cut-at GB` il ricevente chiude la connessione UNA volta a quel punto
  (la linea tagliata): il primo giro fallisce, il secondo riparte dall'offset;
* alla fine **cancella il file** (sempre, anche se qualcosa va storto) e stampa
  un JSON con le misure.

Uso:  .venv/bin/python dev-stack/misura_file_grande.py --gb 7 --cut-at 3
"""

from __future__ import annotations

import argparse
import hashlib
import http.server
import json
import multiprocessing
import os
import pathlib
import shutil
import socket
import sys
import threading
import time

REPO = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))


# ── il ricevente finto, in un altro processo ────────────────────────────────

def _ricevente(port: int, ref: str, size: int, cut_at: int, ready) -> None:
    state = {"offset": 0, "hasher": hashlib.sha256(), "cut_done": cut_at <= 0,
             "stored": False}
    hex_digest = ref.split(":", 1)[1]

    class H(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def _json(self, code, obj):
            body = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            self.rfile.read(n)
            if state["stored"]:
                return self._json(200, {"held": True, "offset": size, "size": size})
            return self._json(200, {"held": False, "offset": state["offset"], "size": size,
                                    "keeps_days": 7})

        def do_PATCH(self):
            n = int(self.headers.get("Content-Length") or 0)
            claimed = int(self.headers.get("Upload-Offset") or -1)
            if claimed != state["offset"]:
                self.rfile.read(n)
                return self._json(409, {"offset": state["offset"]})
            left = n
            while left:
                want = min(1 << 20, left)
                if not state["cut_done"] and state["offset"] + want >= cut_at:
                    want = cut_at - state["offset"]
                    chunk = self.rfile.read(want) if want > 0 else b""
                    state["hasher"].update(chunk)
                    state["offset"] += len(chunk)
                    state["cut_done"] = True
                    self.connection.shutdown(socket.SHUT_RDWR)   # la linea cade
                    self.close_connection = True
                    return
                chunk = self.rfile.read(want)
                if not chunk:
                    return
                state["hasher"].update(chunk)
                state["offset"] += len(chunk)
                left -= len(chunk)
            if state["offset"] < size:
                return self._json(200, {"offset": state["offset"], "complete": False,
                                        "stored": False})
            good = state["hasher"].hexdigest() == hex_digest
            state["stored"] = good
            if not good:
                return self._json(422, {"detail": "the hash does not match"})
            return self._json(200, {"offset": size, "complete": True, "stored": True,
                                    "hash_ok": True})

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), H)
    ready.set()
    srv.serve_forever()


# ── l'RSS del mittente ───────────────────────────────────────────────────────

def _rss_mb() -> float:
    import subprocess
    out = subprocess.run(["ps", "-o", "rss=", "-p", str(os.getpid())],
                         capture_output=True, text=True).stdout.strip()
    return int(out or 0) / 1024.0


class Campionatore(threading.Thread):
    def __init__(self, every: float = 0.2):
        super().__init__(daemon=True)
        self.every = every
        self.samples: list = []
        self.stop = threading.Event()

    def run(self):
        while not self.stop.is_set():
            self.samples.append(_rss_mb())
            time.sleep(self.every)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--gb", type=float, default=7.0)
    ap.add_argument("--cut-at", type=float, default=0.0, help="GB at which the line drops once")
    ap.add_argument("--dir", default="/tmp/em-misura-file-grande")
    ap.add_argument("--keep-free-gb", type=float, default=20.0)
    args = ap.parse_args()

    size = int(args.gb * 1_000_000_000)
    root = pathlib.Path(args.dir)
    root.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(root).free
    if free < size + args.keep_free_gb * 1e9:
        print(json.dumps({"refused": f"{free/1e9:.1f} GB free, {args.gb} GB asked + "
                                     f"{args.keep_free_gb} GB margin"}))
        return 2
    out: dict = {"file_bytes": size, "free_gb_before": round(free / 1e9, 1)}
    try:
        # ── il file sintetico, e il suo digest mentre si scrive ─────────────
        t = time.monotonic()
        blob = root / "sintetico.bin"
        h = hashlib.sha256()
        block = os.urandom(16 << 20)
        with open(blob, "wb") as fh:
            written = 0
            i = 0
            while written < size:
                piece = (i.to_bytes(8, "big") + block)[:min(len(block), size - written)]
                fh.write(piece)
                h.update(piece)
                written += len(piece)
                i += 1
        out["write_seconds"] = round(time.monotonic() - t, 1)
        ref = "sha256:" + h.hexdigest()

        os.environ.pop("EM_REGISTRY_DIR", None)
        from app import delivery, peers, transfer
        from app.assets import DirectoryAssetStore
        store = DirectoryAssetStore(root / "store")
        store.put_file(blob, h.hexdigest(), size, "application/octet-stream")

        # ── il ricevente finto ───────────────────────────────────────────────
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        ready = multiprocessing.Event()
        rx = multiprocessing.Process(target=_ricevente, daemon=True, args=(
            port, ref, size, int(args.cut_at * 1e9), ready))
        rx.start()
        ready.wait(10)
        transfer.trust("finto", transfer.public_b64(), by="misura")
        peers.remember("finto", f"http://127.0.0.1:{port}", by="misura")

        class Fonte:
            def inventory(self):
                return [{"ref": ref, "size": size, "media_type": "application/octet-stream",
                         "here": True}]

            def read(self, r):
                raise AssertionError("the whole file is never read")

            def read_range(self, r, start, length):
                return store.read_range(r, start, length)

            def corpus_slice(self, refs):
                return {"nodes": []}

            def room_record(self):
                return {"room": "misura", "document": {"graphs": {}}}

        class Trasporto(peers.Transport):
            # il ricevente finto sa solo dei byte: la domanda dice «non ho
            # niente», e corpus e stanza si accettano senza guardarli
            def ask_plan(self, refs):
                return {r: False for r in refs}, [], ""

            def ask_stamps(self, pairs, digests):
                return None, ""

            def send_corpus(self, section):
                return {}, ""

            def send_room(self, record):
                return {}, ""

        out["rss_mb_before"] = round(_rss_mb(), 1)
        rounds = []
        for n in (1, 2):
            sampler = Campionatore()
            sampler.start()
            t = time.monotonic()
            report = delivery.drive(Fonte(), Trasporto("finto", sender="misura"), room_id="misura")
            sampler.stop.set()
            sampler.join()
            secs = time.monotonic() - t
            line = (report.get("large") or [{}])[0]
            rounds.append({"round": n, "done": report["done"], "seconds": round(secs, 1),
                           "bytes_sent": report["bytes_sent"],
                           "mb_per_s": round(report["bytes_sent"] / 1e6 / secs, 1) if secs else 0,
                           "rss_mb_max": round(max(sampler.samples), 1),
                           "rss_mb_min": round(min(sampler.samples), 1),
                           "samples": len(sampler.samples), "large": line,
                           "why": report.get("why", "")})
            if report["done"]:
                break
        out["rounds"] = rounds
        # the kernel's own peak for this process, over its whole life (file
        # writing and hashing included): what a sample every 0.2 s can miss
        import resource
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        out["ru_maxrss_mb"] = round(peak / (1024 * 1024 if sys.platform == "darwin" else 1024), 1)
        rx.terminate()
    finally:
        shutil.rmtree(root, ignore_errors=True)
        out["deleted"] = not root.exists()
        out["free_gb_after"] = round(shutil.disk_usage("/tmp").free / 1e9, 1)
    print(json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
