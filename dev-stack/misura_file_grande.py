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

**Il ritiro** (28 dic 2026, MICRO «il ritiro dei file grandi»): con
`--direction pull` il verso si rovescia. Il processo misurato è il CAMPO che
ritira: un **istituzionale finto** in un altro processo parla il passo `piece`
(e `bytes`) di `POST /v1/sync/pull` e legge il file dal disco a fette; il campo
ritira col **guidatore vero** (`delivery.pull`), il **trasporto vero**
(`peers.Transport.take_file`) e il **custode vero** del mezzo file
(`uploads.PartialKeeper` su un `SyncPartials`), e conserva in una
`DirectoryAssetStore`. Con `--cut-at` l'istituzionale chiude la connessione una
volta; fra il primo e il secondo giro il `SyncPartials` si ricrea sulla stessa
cartella, come dopo un riavvio. Con `--old-peer` l'istituzionale risponde 400 al
passo `piece` (un nodo di prima): il file scende intero, a flusso.

Uso:  .venv/bin/python dev-stack/misura_file_grande.py --direction pull --gb 7 --cut-at 3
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


# ── l'istituzionale finto del ritiro, in un altro processo ──────────────────

def _istituzionale(port: int, blob: str, size: int, cut_at: int, old_peer: bool, ready) -> None:
    state = {"cut_done": cut_at <= 0}

    class H(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def _json(self, code, obj):
            body = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            payload = json.loads(self.rfile.read(n) or b"{}")
            step = payload.get("step")
            if step == "piece" and old_peer:
                return self._json(400, {"detail": "a pull step is one of plan, stamps, bytes, "
                                                  "corpus, room — not 'piece'"})
            if step == "piece":
                start, length = int(payload["offset"]), int(payload["length"])
            elif step == "bytes":
                start, length = 0, size
            else:
                return self._json(400, {"detail": "only piece and bytes here"})
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(length))
            self.end_headers()
            at, stop = start, start + length
            with open(blob, "rb") as fh:
                fh.seek(at)
                while at < stop:
                    want = min(1 << 20, stop - at)
                    if not state["cut_done"] and at + want >= cut_at:
                        want = cut_at - at
                        if want > 0:
                            self.wfile.write(fh.read(want))
                        self.wfile.flush()
                        state["cut_done"] = True
                        self.connection.shutdown(socket.SHUT_RDWR)   # la linea cade
                        self.close_connection = True
                        return
                    data = fh.read(want)
                    if not data:
                        return
                    self.wfile.write(data)
                    at += len(data)

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), H)
    ready.set()
    srv.serve_forever()


def _misura_ritiro(args, root: pathlib.Path, blob: pathlib.Path, ref: str, size: int,
                   out: dict) -> None:
    os.environ.pop("EM_REGISTRY_DIR", None)
    from app import delivery, peers, uploads
    from app.assets import DirectoryAssetStore

    store = DirectoryAssetStore(root / "campo-store")
    half_dir = root / "campo-uploads"

    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    ready = multiprocessing.Event()
    tx = multiprocessing.Process(target=_istituzionale, daemon=True, args=(
        port, str(blob), size, int(args.cut_at * 1e9), args.old_peer, ready))
    tx.start()
    ready.wait(10)
    peers._channel = lambda name: (f"http://127.0.0.1:{port}", None, "")

    class Pozzo:
        def __init__(self, partials):
            self.partials = partials

        def has(self, r):
            return store.head(r) is not None

        def put(self, r, data, media_type):
            raise AssertionError("the whole file is never put")

        def keeper(self, r, sz, media_type):
            return uploads.PartialKeeper(self.partials, r, sz, media_type, room_id="misura",
                                         sender="finto",
                                         store=lambda p, d, n, m: store.put_file(p, d, n, m))

        def stamps_held(self, refs):
            return [], {}

        def take_stamps(self, records, words):
            return {}

        def take_corpus(self, section):
            return {}

        def take_room(self, record, excused, travelling):
            return {}, ""

    class Trasporto(peers.Transport):
        # l'istituzionale finto sa solo dei byte: il piano dice il file, il
        # resto torna vuoto senza firme
        def pull(self, step, room_id, **fields):
            if step == "plan":
                return {"files": [{"ref": ref, "size": size, "state": "open",
                                   "media_type": "application/octet-stream"}]}, ""
            if step == "corpus":
                return {"section": {"nodes": []}}, ""
            if step == "room":
                return {"record": {"room": "misura", "document": {"graphs": {}}}}, ""
            return {}, ""

        def pull_bytes(self, room_id, r, sz=0):
            raise AssertionError("the whole-file pull is never used")

    out["direction"] = "pull"
    out["old_peer"] = bool(args.old_peer)
    out["rss_mb_before"] = round(_rss_mb(), 1)
    rounds = []
    for n in (1, 2):
        # a new SyncPartials on the same directory each round: what a restart finds
        sampler = Campionatore()
        sampler.start()
        t = time.monotonic()
        report = delivery.pull(Pozzo(uploads.SyncPartials(half_dir)),
                               Trasporto("finto", sender="misura"), room_id="misura")
        sampler.stop.set()
        sampler.join()
        secs = time.monotonic() - t
        line = (report.get("large") or [{}])[0]
        half = uploads.SyncPartials(half_dir).listing()
        rounds.append({"round": n, "done": report["done"], "seconds": round(secs, 1),
                       "bytes_taken": report["bytes_taken"],
                       "mb_per_s": round(report["bytes_taken"] / 1e6 / secs, 1) if secs else 0,
                       "rss_mb_max": round(max(sampler.samples), 1),
                       "rss_mb_min": round(min(sampler.samples), 1),
                       "samples": len(sampler.samples), "large": line,
                       "half_file_after": half[0] if half else None,
                       "old_peer": report.get("old_peer", ""),
                       "why": report.get("why", "")})
        if report["done"]:
            break
    out["rounds"] = rounds
    out["stored_size"] = (store.head(ref) or {}).get("size")
    t = time.monotonic()
    path = store._path(ref) if hasattr(store, "_path") else None
    if path is not None and pathlib.Path(path).is_file():
        from app.uploads import sha256_of_file
        out["stored_hash_ok"] = "sha256:" + sha256_of_file(pathlib.Path(path)) == ref
        out["rehash_seconds"] = round(time.monotonic() - t, 1)
    tx.terminate()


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
    ap.add_argument("--direction", choices=("push", "pull"), default="push",
                    help="push: the sender is measured; pull: the field that takes")
    ap.add_argument("--old-peer", action="store_true",
                    help="pull only: the institutional answers 400 to the step `piece`")
    args = ap.parse_args()

    size = int(args.gb * 1_000_000_000)
    root = pathlib.Path(args.dir)
    root.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(root).free
    # the pull keeps two copies at the end: the institutional's file and the field's
    need = size * (2 if args.direction == "pull" else 1)
    if free < need + args.keep_free_gb * 1e9:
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

        if args.direction == "pull":
            _misura_ritiro(args, root, blob, ref, size, out)
            import resource
            peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            out["ru_maxrss_mb"] = round(peak / (1024 * 1024 if sys.platform == "darwin"
                                                else 1024), 1)
            return 0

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
