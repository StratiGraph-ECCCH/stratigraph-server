#!/usr/bin/env python3
"""Il guidatore da riga di comando: una stanza di un nodo, consegnata a un pari.

Serve quando il nodo che ha la stanza gira un'immagine che non ha ancora la
rotta `POST /v1/rooms/{id}/sync` (il 24 dic 2026 la pila di sviluppo del Mac
non si poteva ricostruire), e per misurare il guidatore su stanze vere senza
toccare quel nodo: la stanza si LEGGE dalle sue rotte, con un token, e si
consegna dalle porte firmate del pari con la chiave di QUESTO processo.

Il codice che guida è lo stesso del server (`app.delivery.drive`, il trasporto
`app.peers.Transport`): cambia soltanto la fonte, che qui parla HTTP.

    EM_SNAPSHOT_DIR=/tmp/mittente EM_NODE_NAME=mac-dev-prova \\
      .venv/bin/python scripts/guida-una-stanza.py \\
        --source http://127.0.0.1:8000 --token "$(dev-stack/token.sh)" \\
        --room tavolo-2026-10-12 --peer nodo-b

`--mode graph` (politica 4, 27 dic 2026) manda timbri, corpus e stanza senza i
byte: i file mancanti partono come riferimenti in viaggio. La casa che
nominano è la stanza stessa (questa fonte HTTP non legge `asset_homes` del
nodo da cui legge; dentro il server la legge).

La chiave, la lista di fiducia e l'indirizzo del pari stanno sotto
`EM_SNAPSHOT_DIR` (la convenzione dei registri del server). Il pari deve
fidarsi della chiave stampata da `--key`.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


class HttpSource:
    """La fonte del guidatore, letta dalle rotte di un nodo con un token."""

    def __init__(self, base: str, token: str, room: str):
        self.base = base.rstrip("/")
        self.token = token
        self.room = room
        self._doc = None

    def _get(self, path: str, raw: bool = False):
        req = urllib.request.Request(self.base + path,
                                     headers={"Authorization": f"Bearer {self.token}"})
        with urllib.request.urlopen(req, timeout=600) as r:
            body = r.read()
        return body if raw else json.loads(body)

    def document(self):
        if self._doc is None:
            self._doc = self._get(f"/v1/rooms/{self.room}/document")["doc"]
        return self._doc

    def inventory(self):
        got = self._get(f"/v1/rooms/{self.room}/inventory")
        return [dict(a) for a in got["assets"]]

    def read(self, ref: str):
        return self._get(f"/v1/rooms/{self.room}/asset/{ref}", raw=True)

    def read_range(self, ref: str, start: int, length: int):
        """Una fetta dei byte (`Range`): il guidatore manda a pezzi e non tiene
        mai il file intero in memoria (28 dic 2026)."""
        if length <= 0:
            return b""
        req = urllib.request.Request(
            self.base + f"/v1/rooms/{self.room}/asset/{ref}",
            headers={"Authorization": f"Bearer {self.token}",
                     "Range": f"bytes={start}-{start + length - 1}"})
        with urllib.request.urlopen(req, timeout=600) as r:
            return r.read()

    def corpus_slice(self, refs):
        q = "&".join("sha256=" + urllib.parse.quote(r) for r in refs)
        got = self._get(f"/v1/corpus?{q}")
        return got.get("graph") or got.get("section") or got

    def room_record(self):
        room = self._get(f"/v1/rooms/{self.room}")
        members = {}
        try:
            members = {m["orcid"]: m["role"] for m in
                       self._get(f"/v1/rooms/{self.room}/members").get("members", [])
                       if m.get("role") != "owner"}
        except Exception:          # noqa: BLE001 — chi non gestisce non vede i membri
            pass
        return {"room": self.room, "title": room.get("title") or self.room,
                "container_refs": room.get("container_refs") or [self.room],
                "created_by": room.get("created_by"),
                "acl": {"owner": room.get("owner"), "members": members},
                "document": self.document()}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--source")
    ap.add_argument("--token", default="")
    ap.add_argument("--room")
    ap.add_argument("--peer")
    ap.add_argument("--mode", choices=("all", "graph"), default="all",
                    help="graph: corpus and room without the bytes (policy 4)")
    ap.add_argument("--key", action="store_true", help="print this process's public key and exit")
    args = ap.parse_args()

    from app import delivery, peers, transfer
    from app.identity import node_name

    if args.key:
        print(json.dumps({"node": node_name(), "public_key": transfer.public_b64()}))
        return 0
    source = HttpSource(args.source, args.token, args.room)
    transport = peers.Transport(args.peer, sender=node_name())
    t = time.monotonic()
    report = delivery.drive(source, transport, room_id=args.room, mode=args.mode)
    report["wall_seconds"] = round(time.monotonic() - t, 3)
    report["mb_sent"] = round(report["bytes_sent"] / 1_000_000, 2)
    print(json.dumps(report, indent=1, ensure_ascii=False))
    return 0 if report.get("done") else 1


if __name__ == "__main__":
    raise SystemExit(main())
