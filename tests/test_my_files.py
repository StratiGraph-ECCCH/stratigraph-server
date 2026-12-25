"""The files I may read, and the search by descriptors — MICRO-DTC2.

What these defend (E.D., 25 Dec 2026):

* **a file nobody lets you read does not appear and is not counted** — not in
  the rows, not in the totals, not in a `matched`;
* the one exception: **a file under embargo cited by a room of yours appears
  CLOSED, with its date**;
* what a row says about units, documents, sites and studies comes **only from
  the rooms you can read** — a room of somebody else is never named;
* **the permission is computed at the question**, not read from the index: a
  role taken away and an embargo put on between two requests are obeyed by the
  second;
* one case per boundary (point 9): a person of another room, a viewer, who
  brought the file, an author, a licensed file, a file under embargo, a file in
  the bin, a room that does not read;
* the search: every word, accents and case ignored, the start of a word, and
  where it was found; filters, orders and a cursor that stays put;
* `…/readers` counts without naming; `…/address` signs only big open files.
"""

from __future__ import annotations

import hashlib

import pytest
from fastapi.testclient import TestClient

from app import asset_homes
from app import ws as ws_module
from app.access import Acl, InMemoryAclStore
from app.asset_homes import InMemoryAssetHomes
from app.corpus import InMemoryCorpusStore, ResidentCorpus
from app.rooms import RoomRegistry
from app.store import InMemorySnapshotStore

ANNA = "0000-0002-1825-0097"     # owner of scavo
CARLA = "0000-0003-1415-9265"    # editor of scavo
BRUNO = "0000-0001-5109-3700"    # viewer of scavo
ELENA = "0000-0002-7183-4567"    # owner of altra, nothing in scavo
DARIO = "0000-0002-9079-593X"    # in no room: an author, at most
FRANCO = "0000-0001-2345-6789"   # brought a file, in no room

HEAD = {"Authorization": "Bearer t"}


def blob(name: str) -> bytes:
    return f"bytes of {name}".encode()


def ref(name: str) -> str:
    return "sha256:" + hashlib.sha256(blob(name)).hexdigest()


NORD, SUD, EMB, LIC, ALTRA, PORTATO, CESTINO, AUTORE = (
    "nord", "sud", "emb", "lic", "altra", "portato", "cestino", "autore")


def resource(node_id: str, name: str, title: str, description: str = "",
             media_type: str = "image/png", **data) -> dict:
    return {"id": node_id, "node_type": "resource", "name": title,
            "data": {"checksum": ref(name), "description": description,
                     "media_type": media_type, "url": f"foto/{name}.png", **data}}


def scavo_doc() -> dict:
    nodes = [
        resource("r-nord", NORD, "Pòdere nord", "Fronte nord, muro di cinta",
                 created_at="2026-05-02T10:00:00Z"),
        resource("r-sud", SUD, "Sezione sud", "", media_type="model/gltf-binary",
                 created_at="2026-06-10T10:00:00Z"),
        resource("r-emb", EMB, "Ortofoto in studio", "Sotto embargo",
                 created_at="2026-07-01T10:00:00Z"),
        resource("r-cestino", CESTINO, "Nel cestino"),
        {"id": "us101", "node_type": "US", "name": "US 101"},
        {"id": "d1", "node_type": "document", "name": "Rilievo di campagna"},
    ]
    edges = [
        {"id": "e1", "source": "us101", "target": "d1", "edge_type": "has_documentation"},
        {"id": "e2", "source": "d1", "target": "r-nord", "edge_type": "has_linked_resource"},
        {"id": "e3", "source": "us101", "target": "r-sud", "edge_type": "has_linked_resource"},
        {"id": "e4", "source": "us101", "target": "r-emb", "edge_type": "has_linked_resource"},
    ]
    return {"header": {"format": "em.json", "version": "1.0",
                       "visibility": "restricted", "owner": ANNA},
            "graphs": {"podere": {"graph_id": "podere", "name": "Podere Sette",
                                  "nodes": nodes, "edges": edges}},
            "active_graph_id": "podere"}


def altra_doc() -> dict:
    nodes = [resource("r-altra", ALTRA, "Segreto di Elena", "Ceramica"),
             resource("r-lic", LIC, "Pianta pubblicata", "Pianta generale"),
             {"id": "us900", "node_type": "US", "name": "US 900 Zebra"}]
    edges = [{"id": "e1", "source": "us900", "target": "r-altra",
              "edge_type": "has_linked_resource"},
             {"id": "e2", "source": "us900", "target": "r-lic",
              "edge_type": "has_linked_resource"}]
    return {"header": {"format": "em.json", "version": "1.0",
                       "visibility": "restricted", "owner": ELENA},
            "graphs": {"altro-sito": {"graph_id": "altro-sito", "name": "Sito Zebra",
                                      "nodes": nodes, "edges": edges}},
            "active_graph_id": "altro-sito"}


@pytest.fixture(autouse=True, params=["memory", "postgres"])
def archive(request, monkeypatch):
    """Every test here runs on both archives of the derived index (point 5)."""
    from app import files_index as fx
    if request.param == "memory":
        made = fx.InMemoryFilesIndex()
    else:
        dsn = request.getfixturevalue("documents_dsn")
        from app import documents as docs
        pool = docs.open_pool(dsn)
        made = fx.PostgresFilesIndex(pool)
        made.clear()
        request.addfinalizer(pool.close)
    monkeypatch.setattr(fx, "INDEX", made)
    return made


@pytest.fixture()
def node(monkeypatch):
    from app.assets import InMemoryAssetStore
    from app import main as main_module

    assets = InMemoryAssetStore()
    for name in (NORD, SUD, EMB, LIC, ALTRA, PORTATO, CESTINO, AUTORE):
        assets.put(blob(name), "model/gltf-binary" if name == SUD else "image/png")
    monkeypatch.setattr(main_module, "ASSET_STORE", assets)
    corpus = ResidentCorpus(InMemoryCorpusStore())
    monkeypatch.setattr(main_module, "RESIDENT", corpus)
    homes = InMemoryAssetHomes()
    monkeypatch.setattr(asset_homes, "ASSET_HOMES", homes)

    store = InMemorySnapshotStore()
    store.put("scavo", scavo_doc())
    store.put("altra", altra_doc())
    acls = InMemoryAclStore()
    acls.put("scavo", Acl(owner=ANNA, members={CARLA: "editor", BRUNO: "viewer"}).as_dict())
    acls.put("altra", Acl(owner=ELENA).as_dict())
    monkeypatch.setattr(ws_module, "SNAPSHOT_STORE", store)
    monkeypatch.setattr(ws_module, "ROOMS", RoomRegistry(store))
    monkeypatch.setattr(ws_module, "ACL_STORE", acls)

    # homes: every file at home where it is cited; one brought by FRANCO
    for name in (NORD, SUD, EMB, CESTINO):
        homes.record(ref(name), "scavo", ANNA)
    for name in (ALTRA, LIC):
        homes.record(ref(name), "altra", ELENA)
    homes.record(ref(PORTATO), "scavo", FRANCO)
    homes.trash(ref(CESTINO), {"trashed_at": "2026-12-20T10:00:00Z", "trashed_by": ANNA,
                               "media_type": "image/png", "size": 10})
    # the register: a licence on LIC, an embargo on EMB, DARIO author of AUTORE
    corpus.append("resource", {"checksum": ref(LIC), "name": "Pianta pubblicata"}, author=ELENA)
    corpus.append("attribution", {"checksum": ref(LIC), "license": "CC-BY-4.0"}, author=ELENA)
    corpus.append("resource", {"checksum": ref(EMB), "name": "Ortofoto in studio"}, author=ANNA)
    corpus.append("attribution", {"checksum": ref(EMB), "embargo": "2099-01-01"}, author=ANNA)
    corpus.append("resource", {"checksum": ref(AUTORE), "name": "Disegno di Dario",
                               "media_type": "application/pdf"}, author=ANNA)
    corpus.append("attribution", {"checksum": ref(AUTORE), "author": DARIO,
                                  "author_name": "Dario Neri"}, author=ANNA)
    return {"assets": assets, "corpus": corpus, "homes": homes, "store": store,
            "acls": acls}


@pytest.fixture()
def whoever(monkeypatch):
    from app import main as main_module

    class Enforcing:
        enforcing = True

        def describe(self):
            return "keycloak"

    holders = {id(ws_module.authenticator): ws_module.authenticator,
               id(main_module.authenticator): main_module.authenticator}.values()
    for holder in holders:
        monkeypatch.setattr(holder, "settings", Enforcing())

    def be(orcid):
        claims = {"orcid": orcid} if orcid else {}
        for holder in holders:
            monkeypatch.setattr(holder, "verify", lambda token: claims)
            monkeypatch.setattr(holder, "require_token", lambda request: claims)
    return be


@pytest.fixture()
def client():
    from app import main as main_module
    return TestClient(main_module.app)


def mine(client, **params):
    answer = client.get("/v1/me/files", params=params, headers=HEAD)
    assert answer.status_code == 200, answer.text
    return answer.json()


def digests(body) -> set:
    return {f["digest"] for f in body["files"]}


def leaks(body, room: str) -> bool:
    """Whether a room's name appears anywhere a person could read it."""
    import json
    return room in json.dumps(body)


# ── the boundaries, one case each (point 9) ──────────────────────────────────

def test_a_person_of_another_room_sees_nothing_of_it_and_no_name(client, node, whoever):
    whoever(ELENA)
    body = mine(client, limit=500)
    assert ref(NORD) not in digests(body) and ref(SUD) not in digests(body)
    assert ref(EMB) not in digests(body), "an embargo in a room not hers: not even closed"
    assert ref(ALTRA) in digests(body) and ref(LIC) in digests(body)
    assert not leaks(body, "scavo"), "nobody else's room is named, not even by a count"
    assert body["total"] == len(body["files"]) == 2


def test_a_viewer_sees_the_room_and_the_embargoed_file_closed_with_its_date(
        client, node, whoever):
    whoever(BRUNO)
    body = mine(client, limit=500)
    rows = {f["digest"]: f for f in body["files"]}
    assert rows[ref(NORD)]["may_open"] is True and rows[ref(NORD)]["here"] is True
    closed = rows[ref(EMB)]
    assert closed["may_open"] is False and closed["embargo"] == "2099-01-01"
    assert closed["here"] is None and closed["stamps"] == 0
    assert ref(ALTRA) not in rows, "Elena's file, no licence: not his"
    assert ref(LIC) in rows, "a licence publishes"
    assert not leaks({k: v for k, v in rows[ref(LIC)].items() if k != "home"}, "altra"), \
        "the licensed file's words from a room he cannot read are not shown"
    assert rows[ref(LIC)]["units"] == [] and rows[ref(LIC)]["rooms"] == []
    assert body["closed"] == 1
    assert "altra" not in body["by_room"]


def test_the_editor_opens_the_embargoed_file(client, node, whoever):
    whoever(CARLA)
    rows = {f["digest"]: f for f in mine(client, limit=500)["files"]}
    assert rows[ref(EMB)]["may_open"] is True and rows[ref(EMB)]["embargo"] == "2099-01-01"


def test_who_brought_a_file_sees_it_without_a_room(client, node, whoever):
    whoever(FRANCO)
    body = mine(client)
    assert digests(body) == {ref(PORTATO), ref(LIC)}
    row = next(f for f in body["files"] if f["digest"] == ref(PORTATO))
    assert row["may_open"] and row["home"] == "scavo" and row["rooms"] == []


def test_an_author_sees_their_file(client, node, whoever):
    whoever(DARIO)
    body = mine(client)
    assert ref(AUTORE) in digests(body)
    row = next(f for f in body["files"] if f["digest"] == ref(AUTORE))
    assert row["title"] == "Disegno di Dario" and row["kind"] == "document"
    assert {a["orcid"] for a in row["authors"]} == {DARIO}


def test_a_file_in_the_bin_is_not_offered(client, node, whoever):
    whoever(ANNA)
    assert ref(CESTINO) not in digests(mine(client, limit=500))


def test_a_room_that_does_not_read_silences_its_files_and_the_answer_says_so(
        client, node, whoever, monkeypatch):
    whoever(ANNA)
    store = node["store"]
    real_get = store.get

    def broken(room_id):
        if room_id == "scavo":
            raise OSError("disk says no")
        return real_get(room_id)
    monkeypatch.setattr(store, "get", broken)
    from app import main as main_module
    main_module.rooms().forget("scavo")
    body = mine(client, limit=500)
    assert ref(NORD) not in digests(body)
    assert body["complete"] is False and body["note"]
    assert body["unread_rooms"] == ["scavo"], "her room: named to her"
    whoever(ELENA)
    other = mine(client, limit=500)
    assert other["complete"] is False
    assert other["unread_rooms"] == [] and not leaks(other, "scavo")


def test_no_name_of_a_room_leaks_through_a_search(client, node, whoever):
    whoever(ELENA)
    for q in ("US 101", "rilievo", "podere", "pòdere nord"):
        body = mine(client, q=q)
        assert body["total"] == 0 and body["files"] == [] and body["by_room"] == {}
        assert not leaks(body, "scavo")
    whoever(BRUNO)
    body = mine(client, q="zebra")
    assert body["total"] == 0, "the unit and site of Elena's room are not his to search"


# ── the permission at the question, never from the index (point 5) ──────────

def test_a_role_taken_away_and_an_embargo_put_on_between_two_requests(
        client, node, whoever):
    whoever(BRUNO)
    first = mine(client, limit=500)
    assert ref(NORD) in digests(first)
    # the index is warm now; take Bruno out of scavo, put an embargo on LIC
    node["acls"].put("scavo", Acl(owner=ANNA, members={CARLA: "editor"}).as_dict())
    node["corpus"].append("attribution", {"checksum": ref(LIC), "embargo": "2099-06-30"},
                          author=ELENA)
    second = mine(client, limit=500)
    assert ref(NORD) not in digests(second), "the role is read at the question"
    assert ref(LIC) not in digests(second), \
        "embargo on a file no room of his cites: gone, not even closed"
    assert second["total"] == 0 and not leaks(second, "scavo")


# ── the room's list ──────────────────────────────────────────────────────────

def test_the_room_list_has_the_same_shape_inside_its_perimeter(client, node, whoever):
    whoever(BRUNO)
    body = client.get("/v1/rooms/scavo/files", params={"limit": 500}, headers=HEAD).json()
    assert body["scope"] == "room" and body["room_id"] == "scavo"
    assert digests(body) == {ref(NORD), ref(SUD), ref(EMB), ref(PORTATO)}
    assert set(mine(client)["files"][0]) == set(body["files"][0])
    whoever(ELENA)
    refused = client.get("/v1/rooms/scavo/files", headers=HEAD)
    assert refused.status_code == 403


def test_a_row_says_where_it_lives_and_who_cites_it(client, node, whoever):
    whoever(ANNA)
    rows = {f["digest"]: f for f in mine(client, limit=500)["files"]}
    nord = rows[ref(NORD)]
    assert nord["title"] == "Pòdere nord" and nord["filename"] == "nord.png"
    assert nord["kind"] == "photo" and nord["home"] == "scavo" and nord["rooms"] == ["scavo"]
    assert nord["site"] == "Podere Sette"
    assert [d["name"] for d in nord["documents"]] == ["Rilievo di campagna"]
    assert [u["name"] for u in nord["units"]] == ["US 101"], "unit → document → file"
    assert rows[ref(SUD)]["kind"] == "model"
    assert nord["size"] == len(blob(NORD)) and nord["here"] is True


# ── the search ───────────────────────────────────────────────────────────────

def test_every_word_without_accents_or_case_also_the_start_of_a_word(client, node, whoever):
    whoever(ANNA)
    for q in ("pòdere nord", "PODERE NORD", "pod nor", "muro cinta"):
        body = mine(client, q=q)
        assert digests(body) == {ref(NORD)}, q
    assert mine(client, q="podere ceramica")["total"] == 0, "every word, not any"


def test_each_result_says_where_it_found(client, node, whoever):
    whoever(ANNA)
    row = mine(client, q="rilievo")["files"][0]
    assert row["digest"] == ref(NORD) and row["matched"] == ["document"]
    row = mine(client, q="nord muro")["files"][0]
    assert row["matched"] == ["title", "description", "filename"]
    hits = mine(client, q="101")
    assert digests(hits) == {ref(NORD), ref(SUD), ref(EMB)}
    assert all(f["matched"] == ["unit"] for f in hits["files"])
    assert mine(client, q="sette")["files"][0]["matched"] == ["site"]


def test_filters(client, node, whoever):
    whoever(ANNA)
    assert digests(mine(client, kind="model")) == {ref(SUD)}
    assert ref(SUD) in digests(mine(client, without_description="true", limit=500))
    assert ref(NORD) not in digests(mine(client, without_description="true", limit=500))
    assert digests(mine(client, license="cc-by-4.0")) == {ref(LIC)}
    assert digests(mine(client, date_from="2026-06-01", date_to="2026-06-30")) == {ref(SUD)}
    assert digests(mine(client, site="podere", limit=500)) == {ref(NORD), ref(SUD), ref(EMB)}
    whoever(DARIO)
    assert digests(mine(client, author=DARIO)) == {ref(AUTORE)}
    assert digests(mine(client, author="neri")) == {ref(AUTORE)}


def test_totals_by_kind_and_by_room_count_only_what_you_may_read(client, node, whoever):
    whoever(BRUNO)
    body = mine(client, limit=1)
    assert body["total"] == 5 and len(body["files"]) == 1
    assert body["by_kind"] == {"model": 1, "photo": 4}
    assert body["by_room"] == {"scavo": 4}


def test_orders_and_a_cursor_that_stays_put(client, node, whoever):
    whoever(ANNA)
    everything = mine(client, sort="name", limit=500)["files"]
    from app.files_index import fold
    names = [fold(f["title"] or f["filename"] or f["digest"]) for f in everything]
    assert names == sorted(names)
    seen, cursor = [], None
    while True:
        params = {"sort": "name", "limit": 2}
        if cursor:
            params["cursor"] = cursor
        page = mine(client, **params)
        seen.extend(f["digest"] for f in page["files"])
        cursor = page["next_cursor"]
        if not cursor:
            break
    assert seen == [f["digest"] for f in everything], "no row twice, none lost"
    dated = mine(client, limit=500)["files"]
    stamps = [f["date"] for f in dated if f["date"]]
    assert stamps == sorted(stamps, reverse=True), "by date, newest first"
    wrong = client.get("/v1/me/files", params={"cursor": cursor or page_cursor(client),
                                               "sort": "date"}, headers=HEAD)
    assert wrong.status_code == 400


def page_cursor(client):
    return client.get("/v1/me/files", params={"sort": "name", "limit": 1},
                      headers=HEAD).json()["next_cursor"]


def test_a_cursor_survives_a_new_file(client, node, whoever):
    whoever(ANNA)
    first = mine(client, sort="name", limit=2)
    node["homes"].record(ref("aaa-nuovo"), "scavo", ANNA)
    node["assets"].put(blob("aaa-nuovo"), "image/png")
    second = mine(client, sort="name", limit=2, cursor=first["next_cursor"])
    assert not set(digests(first)) & set(digests(second))


def test_a_stamp_gives_software_and_technique_and_says_if_two_disagree(
        client, node, whoever):
    from app import stamp_index
    whoever(ANNA)
    stamp = ('{"stamp":1,"self":{"digest":"%s"},"how":{"dtc_kind":"photo",'
             '"technique":"fotogrammetria","software":[{"name":"Metashape"}]}}' % ref(NORD))
    other = ('{"stamp":1,"self":{"digest":"%s"},"how":{"dtc_kind":"download"}}' % ref(NORD))
    stamp_index.dissolve(stamp.encode(), room="scavo", who=ANNA, via="upload")
    row = mine(client, q="metashape")["files"][0]
    assert row["digest"] == ref(NORD) and row["matched"] == ["software"]
    assert row["software"] == ["Metashape"] and row["technique"] == "fotogrammetria"
    assert row["stamps"] == 1 and row["stamps_agree"] is None
    stamp_index.dissolve(other.encode(), room="scavo", who=CARLA, via="upload")
    row = mine(client, q="metashape")["files"][0]
    assert row["stamps"] == 2 and row["stamps_agree"] is False


def test_the_description_act_is_found_at_the_next_question(client, node, whoever):
    whoever(ANNA)
    assert mine(client, q="anfora")["total"] == 0
    node["corpus"].append("resource", {"checksum": ref(SUD), "name": "x"}, author=ANNA)
    node["corpus"].append("description", {"checksum": ref(SUD), "name": "Sezione sud",
                                          "description": "Anfora nel taglio"}, author=ANNA)
    row = mine(client, q="anfora")["files"][0]
    assert row["digest"] == ref(SUD) and row["matched"] == ["description"]


# ── readers: how many could not, never who ───────────────────────────────────

def test_readers_counts_without_names(client, node, whoever):
    whoever(ANNA)
    body = client.get(f"/v1/rooms/scavo/files/{ref(EMB)}/readers", headers=HEAD).json()
    assert body["participants"] == 3 and body["cannot_read"] == 1, body  # the viewer
    assert BRUNO not in str(body)
    ok = client.get(f"/v1/rooms/scavo/files/{ref(NORD)}/readers", headers=HEAD).json()
    assert ok["cannot_read"] == 0 and ok["home_is_here"] is True
    # Elena's unlicensed file, seen from scavo: not scavo's, not Anna's → 404
    probe = client.get(f"/v1/rooms/scavo/files/{ref(ALTRA)}/readers", headers=HEAD)
    assert probe.status_code == 404


def test_readers_warns_before_a_colleague_finds_an_empty_model(client, node, whoever):
    whoever(ELENA)
    # Elena cites her own file in a room she shares with Carla: Carla cannot read it
    node["acls"].put("insieme", Acl(owner=ELENA, members={CARLA: "editor"}).as_dict())
    doc = altra_doc()
    doc["header"]["owner"] = ELENA
    node["store"].put("insieme", doc)
    body = client.get(f"/v1/rooms/insieme/files/{ref(ALTRA)}/readers", headers=HEAD).json()
    assert body["home"] == "altra" and body["home_is_here"] is False
    assert body["participants"] == 2 and body["cannot_read"] == 1
    assert "another room" in body["note"]


# ── the address ──────────────────────────────────────────────────────────────

def test_a_small_file_gets_the_nodes_address(client, node, whoever):
    whoever(ANNA)
    body = client.post(f"/v1/rooms/scavo/objects/{ref(NORD)}/address", headers=HEAD,
                       json={}).json()
    assert body["signed_by"] == "node" and body["url"].endswith(f"/asset/{ref(NORD)}")
    assert "small" in body["reason"]


def test_a_big_open_file_gets_a_signed_address_and_an_embargo_never(
        client, node, whoever, monkeypatch):
    from app import recordings
    monkeypatch.setenv("EM_SIGNED_ADDRESS_MIN_BYTES", "1")
    monkeypatch.setattr(recordings, "signed_by_store",
                        lambda store, r, s: f"https://bucket.example/{r}?X-Expires={s}")
    whoever(CARLA)
    body = client.post(f"/v1/rooms/scavo/objects/{ref(NORD)}/address", headers=HEAD,
                       json={"seconds": 99999}).json()
    assert body["signed_by"] == "store" and body["expires_in"] == 900
    assert body["url"].startswith("https://bucket.example/")
    emb = client.post(f"/v1/rooms/scavo/objects/{ref(EMB)}/address", headers=HEAD,
                      json={}).json()
    assert emb["signed_by"] == "node" and "embargo" in emb["reason"]
    whoever(BRUNO)
    refused = client.post(f"/v1/rooms/scavo/objects/{ref(EMB)}/address", headers=HEAD,
                          json={})
    assert refused.status_code == 403, "the viewer may not have it at all"


def test_a_store_that_does_not_sign_gives_the_nodes_address(client, node, whoever, monkeypatch):
    monkeypatch.setenv("EM_SIGNED_ADDRESS_MIN_BYTES", "1")
    whoever(ANNA)
    body = client.post(f"/v1/rooms/scavo/objects/{ref(SUD)}/address", headers=HEAD,
                       json={}).json()
    assert body["signed_by"] == "node" and "does not sign" in body["reason"]


# ── the event loop is not held (point 8, small) ──────────────────────────────

def test_the_listing_hands_the_loop_back(node, whoever, monkeypatch):
    """`/health` answers while a listing walks: the listing yields every
    `YIELD_EVERY` files (the full measure is `scripts/misura_i_miei_file.py`)."""
    import asyncio
    import httpx
    from app import main as main_module, my_files

    monkeypatch.setattr(my_files, "YIELD_EVERY", 1)
    whoever(ANNA)
    for n in range(300):
        node["homes"].record(ref(f"extra-{n}"), "scavo", ANNA)

    async def run():
        transport = httpx.ASGITransport(app=main_module.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
            listing = asyncio.create_task(c.get("/v1/me/files", headers=HEAD))
            await asyncio.sleep(0)
            health = await c.get("/health")
            done_before = listing.done()
            body = (await listing).json()
            return health.status_code, done_before, body
    status, done_before, body = asyncio.run(run())
    assert status == 200
    assert body["total"] >= 300
    assert done_before is False, "/health answered while the listing was still walking"
