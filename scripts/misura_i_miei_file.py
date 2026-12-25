"""Misura di MICRO-DTC2, punto 8: 10 000 file, 165 stanze.

Costruisce un nodo di prova IN PROCESSO (store in memoria, nessuna pila
toccata), con una persona che ha un ruolo in 40 stanze, e misura:

* la prima pagina di `GET /v1/me/files` a freddo (l'indice derivato si
  costruisce) e a caldo;
* una ricerca a caldo, e la pagina di una stanza;
* la latenza di `/health` MENTRE un elenco cammina: il loop non si ferma.

    python scripts/misura_i_miei_file.py            # indice in memoria
    python scripts/misura_i_miei_file.py --postgres # indice su un database
                                                    # temporaneo, creato e tolto

Con `--postgres` si collega al Postgres di sviluppo con le variabili di
`tests/conftest.py` (EM_TEST_PG_*), crea `em_misura_<casuale>` e lo cancella
alla fine: le tabelle vive non vengono mai aperte.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import os
import statistics
import sys
import time
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

ROOMS = 165
FILES = 10_000
MINE = 40
ME = "0000-0002-1825-0097"
OTHER = "0000-0003-1415-9265"


def build(files: int = FILES, rooms_n: int = ROOMS):
    from app import asset_homes, main as m, ws
    from app.access import Acl, InMemoryAclStore
    from app.asset_homes import InMemoryAssetHomes
    from app.assets import InMemoryAssetStore
    from app.corpus import InMemoryCorpusStore, ResidentCorpus
    from app.rooms import RoomRegistry
    from app.store import InMemorySnapshotStore
    from app import stamp_index

    assets = InMemoryAssetStore()
    store = InMemorySnapshotStore()
    acls = InMemoryAclStore()
    homes = InMemoryAssetHomes()
    corpus = ResidentCorpus(InMemoryCorpusStore())
    stamps = stamp_index.InMemoryStampIndex()
    per_room = files // rooms_n + 1
    n = 0
    words = ["muro", "pavimento", "ceramica", "anfora", "sezione", "pianta",
             "ortofoto", "nuvola", "rilievo", "tegola", "moneta", "intonaco"]
    for r in range(rooms_n):
        room_id = f"stanza-{r:03d}"
        nodes, edges = [], []
        for k in range(per_room):
            if n >= files:
                break
            blob = f"file {n}".encode()
            ref = "sha256:" + hashlib.sha256(blob).hexdigest()
            kind = ("model/gltf-binary", "image/jpeg", "application/pdf", "text/csv")[n % 4]
            assets.put(blob, kind)
            homes.record(ref, room_id, OTHER)
            rid, us = f"r{k}", f"us{k}"
            nodes.append({"id": rid, "node_type": "resource",
                          "name": f"{words[n % len(words)]} {n} di {room_id}",
                          "data": {"checksum": ref, "media_type": kind,
                                   "description": f"{words[(n * 7) % len(words)]} lato {k % 4}",
                                   "created_at": f"2026-{1 + n % 12:02d}-{1 + n % 28:02d}T10:00:00Z"}})
            nodes.append({"id": us, "node_type": "US", "name": f"US {100 + k}"})
            edges.append({"id": f"e{k}", "source": us, "target": rid,
                          "edge_type": "has_linked_resource"})
            if n % 10 == 0:
                stamps.put(ref[7:], hashlib.sha256(blob + b"s").hexdigest(),
                           ('{"stamp":1,"self":{"digest":"%s"},"how":{"dtc_kind":"photo",'
                            '"software":[{"name":"Metashape"}]}}' % ref).encode(),
                           covers="artifact", members=[], room=room_id, by=OTHER,
                           via="upload")
            n += 1
        store.put(room_id, {"header": {"format": "em.json", "version": "1.0",
                                       "visibility": "restricted", "owner": OTHER},
                            "graphs": {room_id: {"graph_id": room_id, "name": f"Sito {r}",
                                                 "nodes": nodes, "edges": edges}},
                            "active_graph_id": room_id})
        members = {ME: "viewer"} if r < MINE else {}
        acls.put(room_id, Acl(owner=OTHER, members=members).as_dict())
    m.ASSET_STORE = assets
    m.RESIDENT = corpus
    asset_homes.ASSET_HOMES = homes
    stamp_index.INDEX = stamps
    ws.SNAPSHOT_STORE = store
    ws.ROOMS = RoomRegistry(store)
    ws.ACL_STORE = acls

    class Enforcing:
        enforcing = True

        def describe(self):
            return "keycloak"

    for holder in {id(ws.authenticator): ws.authenticator,
                   id(m.authenticator): m.authenticator}.values():
        holder.settings = Enforcing()
        holder.verify = lambda token: {"orcid": ME}
        holder.require_token = lambda request: {"orcid": ME}
    return n


async def measure(label: str) -> None:
    import httpx
    from app import main as m

    transport = httpx.ASGITransport(app=m.app)
    head = {"Authorization": "Bearer t"}
    async with httpx.AsyncClient(transport=transport, base_url="http://n", timeout=600) as c:
        async def timed(path, **params):
            t = time.perf_counter()
            r = await c.get(path, params=params, headers=head)
            assert r.status_code == 200, r.text[:300]
            return (time.perf_counter() - t) * 1000, r.json()

        cold, body = await timed("/v1/me/files")
        print(f"[{label}] prima pagina a freddo: {cold:7.0f} ms — total {body['total']}, "
              f"indice {body['index']['refreshed']}")
        warm = []
        for _ in range(5):
            ms, body = await timed("/v1/me/files")
            warm.append(ms)
        print(f"[{label}] prima pagina a caldo: mediana {statistics.median(warm):6.0f} ms, "
              f"max {max(warm):6.0f} ms (server: {body['took_ms']} ms), total {body['total']}")
        searches = []
        for q in ("anfora", "muro lato", "metashape", "us 10", "pav ser"):
            ms, found = await timed("/v1/me/files", q=q)
            searches.append((q, ms, found["total"]))
        for q, ms, total in searches:
            print(f"[{label}] ricerca {q!r:12}: {ms:6.0f} ms, {total} risultati")
        ms, room = await timed("/v1/rooms/stanza-000/files")
        print(f"[{label}] pagina di una stanza: {ms:6.0f} ms, total {room['total']}")
        ms, page2 = await timed("/v1/me/files", cursor=body["next_cursor"])
        print(f"[{label}] seconda pagina col cursore: {ms:6.0f} ms")

        # /health while a listing walks
        lat = []
        stop = asyncio.Event()

        async def poke():
            while not stop.is_set():
                t = time.perf_counter()
                r = await c.get("/health")
                lat.append((time.perf_counter() - t) * 1000)
                assert r.status_code == 200
                await asyncio.sleep(0.005)

        poker = asyncio.create_task(poke())
        await asyncio.sleep(0.02)
        t = time.perf_counter()
        for _ in range(3):
            await c.get("/v1/me/files", params={"q": "lato"}, headers=head)
        walked = (time.perf_counter() - t) * 1000
        stop.set()
        await poker
        print(f"[{label}] /health durante 3 elenchi ({walked:.0f} ms): {len(lat)} risposte, "
              f"mediana {statistics.median(lat):.1f} ms, max {max(lat):.1f} ms")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--postgres", action="store_true")
    args = parser.parse_args()
    os.environ.pop("EM_DOCUMENTS_DSN", None)
    from app import files_index as fx

    made = build()
    print(f"nodo di prova: {made} file, {ROOMS} stanze, la persona è in {MINE}")
    if not args.postgres:
        fx.INDEX = fx.InMemoryFilesIndex()
        asyncio.run(measure("memoria"))
        return 0
    import psycopg
    from tests import conftest as c
    name = "em_misura_" + uuid.uuid4().hex[:12]
    with psycopg.connect(c._dsn(c._MAINTENANCE), autocommit=True) as conn:
        conn.execute(f'CREATE DATABASE "{name}" ENCODING \'UTF8\' TEMPLATE template0')
    pool = None
    try:
        from app import documents as docs
        pool = docs.open_pool(c._dsn(name))
        fx.INDEX = fx.PostgresFilesIndex(pool)
        asyncio.run(measure("postgres"))
    finally:
        if pool is not None:
            pool.close()
        with psycopg.connect(c._dsn(c._MAINTENANCE), autocommit=True) as conn:
            conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        print(f"database temporaneo {name} tolto")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
