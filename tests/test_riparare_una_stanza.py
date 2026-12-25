"""Riparare una stanza (MICRO-RIP2, E.D. 25 dic 2026: «Va implementato strumento
di riparazione del file!»).

Il riparatore è di s3Dgraphy (`s3dgraphy.repair`, MICRO-RIP1); il nodo dice dove
la stanza vive, propone una strada e chiede a una persona di confermarla.

Che cosa si difende qui, punto per punto:

1. la diagnosi di una stanza, per l'operatore e per chi la gestisce: i guasti,
   le revisioni precedenti che si leggono, che cosa si salverebbe e che cosa si
   perderebbe — e chi non ha il permesso non la vede;
2. l'anteprima non scrive niente; l'applicazione la conferma una persona, è una
   revisione NUOVA, la rovinata resta, il libro dice chi, quando e che cosa; se
   la stanza è cambiata nel frattempo la conferma è rifiutata;
3. la copia buona accanto: l'ultima revisione leggibile come riferimento, e il
   registro delle operazioni riapplicato solo quando è sicuro (e il perché no);
4. la stanza viva: due client dentro, la copia in memoria congedata non scrive
   più sopra la riparazione, i client lo sanno e vengono chiusi fuori (4409);
5. l'embargo: i file i cui diritti la riparazione ha perso restano chiusi
   finché una persona non decide, e l'operatore ne vede l'elenco;
6. la pagina dell'operatore: le chiavi nelle due lingue;
7. senza il riparatore (il pin di oggi): una frase chiara.
"""

from __future__ import annotations

import copy
import json
import pathlib
import re
import uuid

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app import main as main_module
from app import room_repair
from app import ws as ws_module
from app.access import Acl, InMemoryAclStore
from app.main import app
from app.rooms import RoomRegistry
from app.store import DirectorySnapshotStore, InMemoryRoomStore
from app.wire import WIRE
from tests.test_asset_rights import ANNA, BRUNO, CARLA, FREE, PIXELS, document

pytest.importorskip("s3dgraphy.repair")

HEAD = {"Authorization": "Bearer t"}
#: l'operatore del nodo, che nella stanza non ha nessun ruolo
OPERA = "0000-0002-9079-593X"
#: chi gestisce la stanza (admin) senza esserne il proprietario
DARIA = "0000-0001-2345-6789"
T = "2026-12-25T21:00:00Z"


# ── il nodo ──────────────────────────────────────────────────────────────────

@pytest.fixture()
def client():
    return TestClient(app)


@pytest.fixture()
def who(monkeypatch):
    """Chi parla, per token: `t` è la persona del momento (`be`), gli altri
    token (`tA`, `tB`…) sono persone fisse — due client nella stessa stanza."""
    class Enforcing:
        enforcing = True

        def describe(self):
            return "keycloak"

    gates = {id(a): a for a in (ws_module.authenticator, main_module.authenticator)}
    for gate in gates.values():
        monkeypatch.setattr(gate, "settings", Enforcing())
    monkeypatch.setenv("EM_OPERATORS", OPERA)
    from app import people as people_module
    monkeypatch.setattr(people_module, "registry_profile", lambda orcid: None)
    fixed = {"tA": CARLA, "tB": ANNA}
    current = {"orcid": None}

    def claims(token):
        orcid = fixed.get(str(token), current["orcid"])
        return {"orcid": orcid} if orcid else {}

    for gate in gates.values():
        monkeypatch.setattr(gate, "verify", claims)
        monkeypatch.setattr(gate, "require_token", lambda request: claims("t"))

    def be(orcid):
        current["orcid"] = orcid
    return be


@pytest.fixture()
def book(monkeypatch, tmp_path):
    """Il libro delle riparazioni della prova: suo, su disco, buttato."""
    fresh = room_repair.RepairBook(tmp_path / "repairs" / "book.json")
    monkeypatch.setattr(main_module, "REPAIR_BOOK", fresh)
    return fresh


def _acls(*rooms):
    acls = InMemoryAclStore()
    for room in rooms:
        acls.put(room, Acl(owner=ANNA, members={CARLA: "editor", BRUNO: "viewer",
                                                 DARIA: "admin"}).as_dict())
    return acls


@pytest.fixture()
def su_disco(tmp_path, monkeypatch, book):
    """Le stanze come file: `scavo` (un file sotto embargo e uno libero) e
    `pozzo`. Rovinare è scrivere byte al posto del file, come può un disco o
    una mano. Il salvataggio differito non scatta durante le prove."""
    from app.assets import InMemoryAssetStore

    assets = InMemoryAssetStore()
    embargoed = assets.put(PIXELS, "image/png")["ref"]
    plain = assets.put(FREE, "text/plain")["ref"]
    monkeypatch.setattr(main_module, "ASSET_STORE", assets)
    store = DirectorySnapshotStore(tmp_path / "docs")
    registry = RoomRegistry(store, InMemoryRoomStore())
    registry.create("scavo", title="Scavo del foro")
    monkeypatch.setattr(ws_module, "SNAPSHOT_STORE", store)
    monkeypatch.setattr(ws_module, "ROOMS", registry)
    monkeypatch.setattr(ws_module, "ACL_STORE", _acls("scavo", "pozzo"))
    monkeypatch.setattr(ws_module.KEEPER, "after_quiet", 3600)
    good = document("scavo", embargoed=embargoed, plain=plain)
    store.put("scavo", good)
    return {"store": store, "registry": registry, "embargoed": embargoed,
            "plain": plain, "good": good, "path": store._path("scavo")}


def _cut_before_the_embargo(path: pathlib.Path) -> bytes:
    """Il file tagliato a metà, prima dell'arco dell'embargo: un salvataggio
    interrotto. Si perdono le relazioni — compresa quella che chiudeva un file."""
    blob = path.read_bytes()
    cut = blob[: blob.index(b'"e1"') - 6]
    path.write_bytes(cut)
    return cut


def _digest(ref: str) -> str:
    return ref.rsplit(":", 1)[-1].lower()


# ── 1 · la diagnosis ─────────────────────────────────────────────────────────

def test_la_diagnosi_dice_guasti_revisioni_e_cosa_si_salverebbe(client, su_disco, who):
    cut = _cut_before_the_embargo(su_disco["path"])
    who(OPERA)
    answer = client.get("/v1/rooms/scavo/repair", headers=HEAD)
    assert answer.status_code == 200, answer.text
    report = answer.json()
    assert report["needs_repair"] is True
    assert report["current"]["reads"] is False and report["current"]["error"]
    assert "file.truncated" in {f["code"] for f in report["findings"]}
    assert report["earlier_revisions"] == [], "una cartella non ha storia"
    assert report["title"] == "Scavo del foro"
    methods = {m["method"]: m for m in report["methods"]}
    assert methods["live"]["available"] is False and "memory" in methods["live"]["why_not"]
    assert methods["replay"]["available"] is False
    assert "no earlier revision" in methods["replay"]["why_not"]
    repair = methods["repair"]
    assert repair["available"] is True
    assert repair["saved"]["scavo"]["nodes"] == 5, "i nodi interi si salvano"
    assert repair["saved"]["scavo"]["edges"] == 0
    assert repair["lost"], "e si dice che cosa si perde"
    assert report["recommended"] == "repair"
    assert report["proposal"]["method"] == "repair" and report["proposal"]["sha256"]
    assert "_document" not in report["proposal"]
    assert report["basis"]["sha256"] and report["basis"]["at"]
    assert su_disco["path"].read_bytes() == cut, "la diagnosi non scrive"


def test_chi_gestisce_la_stanza_la_diagnostica_gli_altri_no(client, su_disco, who):
    _cut_before_the_embargo(su_disco["path"])
    for manager in (ANNA, DARIA):                       # proprietaria, admin
        who(manager)
        assert client.get("/v1/rooms/scavo/repair", headers=HEAD).status_code == 200
    for stranger in (CARLA, BRUNO, "0000-0002-1694-233X"):  # editor, viewer, nessuno
        who(stranger)
        for call in (
                lambda: client.get("/v1/rooms/scavo/repair", headers=HEAD),
                lambda: client.post("/v1/rooms/scavo/repair/preview", headers=HEAD,
                                    json={}),
                lambda: client.post("/v1/rooms/scavo/repair/apply", headers=HEAD,
                                    json={"confirm_room_id": "scavo",
                                          "basis": {"x": 1}, "sha256": "x"}),
                lambda: client.post("/v1/rooms/scavo/repair/release", headers=HEAD,
                                    json={"confirm_room_id": "scavo"}),
                lambda: client.get("/v1/admin/repairs", headers=HEAD)):
            answer = call()
            assert answer.status_code == 403, (stranger, answer.text)
            assert "scavo" not in answer.text.lower() or "operator" in answer.text
    who(ANNA)
    assert client.get("/v1/admin/repairs", headers=HEAD).status_code == 403, (
        "il libro di tutte le stanze è dell'operatore")


def test_una_stanza_che_non_c_e(client, su_disco, who):
    who(OPERA)
    assert client.get("/v1/rooms/mai-esistita/repair", headers=HEAD).status_code == 404


# ── 2 · l'anteprima, poi il gesto ────────────────────────────────────────────

def test_l_anteprima_non_scrive_e_il_gesto_crea_una_revisione_nuova(
        client, su_disco, who, book):
    cut = _cut_before_the_embargo(su_disco["path"])
    who(DARIA)
    preview = client.post("/v1/rooms/scavo/repair/preview", headers=HEAD,
                          json={"method": "repair"}).json()
    assert su_disco["path"].read_bytes() == cut, "l'anteprima non scrive"
    proposal = preview["proposal"]

    # il gesto vuole il nome della stanza, la base e l'impronta vista
    no_name = client.post("/v1/rooms/scavo/repair/apply", headers=HEAD,
                          json={"basis": preview["basis"], "sha256": proposal["sha256"]})
    assert no_name.status_code == 400
    no_basis = client.post("/v1/rooms/scavo/repair/apply", headers=HEAD,
                           json={"confirm_room_id": "scavo"})
    assert no_basis.status_code == 400
    assert su_disco["path"].read_bytes() == cut

    done = client.post("/v1/rooms/scavo/repair/apply", headers=HEAD, json={
        "confirm_room_id": "scavo", "method": "repair",
        "basis": preview["basis"], "sha256": proposal["sha256"]})
    assert done.status_code == 200, done.text
    entry = done.json()
    assert entry["by"] == DARIA and entry["as"] == "admin" and entry["method"] == "repair"
    assert entry["at"] == preview["basis"]["at"]
    assert entry["to"]["sha256"] == proposal["sha256"], "si scrive ciò che si è visto"
    assert entry["lost"] and entry["reads"] is True

    # la rovinata resta, accanto: una cartella non ha revisioni
    kept = pathlib.Path(entry["damaged_copy"])
    assert kept.read_bytes() == cut and kept.parent.name == "damaged"
    assert "scavo" in su_disco["store"].rooms() and len(su_disco["store"].rooms()) == 1
    written = su_disco["path"].read_bytes()
    assert room_repair.sha256(written) == proposal["sha256"]
    assert json.loads(written)["graphs"]["scavo"]["nodes"]

    # chi, quando, che cosa: nel libro
    who(OPERA)
    record = client.get("/v1/admin/repairs", headers=HEAD).json()
    [repair] = record["repairs"]
    assert repair["by"] == DARIA and repair["room"] == "scavo"
    assert repair["from"]["sha256"] == room_repair.sha256(cut)
    assert book.repairs("scavo")[0]["id"] == repair["id"]


def test_se_la_stanza_e_cambiata_la_conferma_e_rifiutata(client, su_disco, who):
    _cut_before_the_embargo(su_disco["path"])
    who(OPERA)
    preview = client.get("/v1/rooms/scavo/repair", headers=HEAD).json()
    # nel frattempo una mano tocca il file
    changed = su_disco["path"].read_bytes() + b" "
    su_disco["path"].write_bytes(changed)
    answer = client.post("/v1/rooms/scavo/repair/apply", headers=HEAD, json={
        "confirm_room_id": "scavo", "basis": preview["basis"],
        "sha256": preview["proposal"]["sha256"]})
    assert answer.status_code == 409 and "changed since the preview" in answer.json()["detail"]
    assert su_disco["path"].read_bytes() == changed, "niente scritto"
    # …e un'impronta che non è quella vista
    again = client.get("/v1/rooms/scavo/repair", headers=HEAD).json()
    answer = client.post("/v1/rooms/scavo/repair/apply", headers=HEAD, json={
        "confirm_room_id": "scavo", "basis": again["basis"], "sha256": "0" * 64})
    assert answer.status_code == 409 and "no longer the one previewed" in answer.json()["detail"]
    assert su_disco["path"].read_bytes() == changed


def test_un_metodo_che_non_c_e_si_dice(client, su_disco, who):
    _cut_before_the_embargo(su_disco["path"])
    who(OPERA)
    assert client.get("/v1/rooms/scavo/repair?method=magia",
                      headers=HEAD).status_code == 400
    preview = client.get("/v1/rooms/scavo/repair?method=replay", headers=HEAD).json()
    answer = client.post("/v1/rooms/scavo/repair/apply", headers=HEAD, json={
        "confirm_room_id": "scavo", "method": "replay", "basis": preview["basis"],
        "sha256": "x"})
    assert answer.status_code == 409 and "not available" in answer.json()["detail"]


# ── 5 · l'embargo: i file chiusi finché una persona non decide ───────────────

def test_i_file_di_cui_la_riparazione_ha_perso_i_diritti_restano_chiusi(
        client, su_disco, who):
    who(ANNA)
    assert client.get(f"/v1/rooms/scavo/asset/{su_disco['plain']}",
                      headers=HEAD).status_code == 200
    su_disco["registry"].forget("scavo")
    _cut_before_the_embargo(su_disco["path"])
    # prima della riparazione: la prudenza di DTC6
    assert client.get(f"/v1/rooms/scavo/asset/{su_disco['embargoed']}",
                      headers=HEAD).status_code == 503

    who(OPERA)
    preview = client.get("/v1/rooms/scavo/repair", headers=HEAD).json()
    held = {h["digest"] for h in preview["proposal"]["held"]}
    assert held == {_digest(su_disco["embargoed"]), _digest(su_disco["plain"])}, (
        "nessuno stato precedente dice che diritti avessero: chiusi tutti")
    client.post("/v1/rooms/scavo/repair/apply", headers=HEAD, json={
        "confirm_room_id": "scavo", "basis": preview["basis"],
        "sha256": preview["proposal"]["sha256"]}).raise_for_status()

    # l'arco dell'embargo è perso: senza la presa il file sarebbe servito a tutti
    for person in (ANNA, BRUNO, CARLA, OPERA):
        who(person)
        for ref in (su_disco["embargoed"], su_disco["plain"]):
            answer = client.get(f"/v1/rooms/scavo/asset/{ref}", headers=HEAD)
            assert answer.status_code == 503, (person, ref)
            assert answer.content not in (PIXELS, FREE)
            assert "scavo" not in answer.json()["detail"].lower()
        assert client.get(f"/v1/assets/{su_disco['embargoed']}",
                          headers=HEAD).status_code == 503

    assert client.get("/v1/health").json()["room_reads"]["held_files"] == 2
    who(OPERA)
    listed = client.get("/v1/admin/repairs", headers=HEAD).json()["held"]
    assert {h["digest"] for h in listed} == held and all(h["why"] for h in listed)
    assert all(h["room"] == "scavo" for h in listed)

    # una persona decide: il file libero si riapre, l'altro resta chiuso
    who(ANNA)
    assert client.post("/v1/rooms/scavo/repair/release", headers=HEAD,
                       json={"digests": [su_disco["plain"]]}).status_code == 400
    released = client.post("/v1/rooms/scavo/repair/release", headers=HEAD, json={
        "confirm_room_id": "scavo", "digests": [su_disco["plain"]],
        "note": "il file è una nota libera"}).json()
    assert released["released"] == [_digest(su_disco["plain"])]
    assert released["still_held"] == [_digest(su_disco["embargoed"])]
    served = client.get(f"/v1/rooms/scavo/asset/{su_disco['plain']}", headers=HEAD)
    assert served.status_code == 200 and served.content == FREE
    assert client.get(f"/v1/rooms/scavo/asset/{su_disco['embargoed']}",
                      headers=HEAD).status_code == 503
    who(OPERA)
    [decision] = client.get("/v1/admin/repairs", headers=HEAD).json()["releases"]
    assert decision["by"] == ANNA and decision["note"]


def test_una_riparazione_che_non_perde_diritti_non_chiude_niente(client, su_disco, who):
    """Un nodo che non è un oggetto messo da parte: niente diritti toccati."""
    doc = copy.deepcopy(su_disco["good"])
    doc["graphs"]["scavo"]["nodes"].append("non un nodo")
    su_disco["store"].put("scavo", doc)
    who(OPERA)
    preview = client.get("/v1/rooms/scavo/repair", headers=HEAD).json()
    assert preview["recommended"] == "repair"
    assert preview["proposal"]["lost"] and preview["proposal"]["held"] == []


# ── 4 · la stanza viva, con due client ───────────────────────────────────────

def _op(node_id):
    return {"v": WIRE, "type": "op", "source": "test",
            "payload": {"op": "add_node", "id": node_id, "ts": T,
                        "node": {"id": node_id, "node_type": "US", "name": node_id}}}


def _join(socket):
    frames = [socket.receive_json() for _ in range(3)]
    assert [f["type"] for f in frames] == ["host_info", "snapshot", "presence"]
    return frames


def _until(socket, kind, limit=12):
    for _ in range(limit):
        frame = socket.receive_json()
        if frame["type"] == kind:
            return frame
    raise AssertionError(f"no {kind} frame")


def _closed_with(socket, limit=12):
    """Reads until the server closes; → the close code."""
    try:
        for _ in range(limit):
            socket.receive_json()
    except WebSocketDisconnect as exc:
        return exc.code
    raise AssertionError("the socket was not closed")


def test_due_client_nella_stanza_la_copia_rotta_non_riscrive_la_riparazione(
        client, su_disco, who):
    """La copia di lavoro È la versione rotta (un nodo d'embargo senza id: il
    cancello la legge, il riparatore no). Due persone dentro. Dopo la
    riparazione la copia vecchia non salva più — né a un'operazione, né a un
    salvataggio chiesto, né all'uscita — e chi c'era lo sa e rientra."""
    who(OPERA)
    with client.websocket_connect("/v1/rooms/scavo/ws?token=tA") as carla, \
            client.websocket_connect("/v1/rooms/scavo/ws?token=tB") as anna:
        _join(carla)
        _join(anna)
        old = su_disco["registry"].peek("scavo")
        # la rottura: nella copia viva, e salvata così
        node = next(n for n in old.document["graphs"]["scavo"]["nodes"]
                    if n["id"] == "emb")
        del node["id"]
        old.touch()
        old.snapshot(su_disco["store"], gc=False)
        broken = su_disco["path"].read_bytes()

        preview = client.get("/v1/rooms/scavo/repair", headers=HEAD).json()
        assert preview["live"]["open"] and preview["live"]["members"] == 2
        live = next(m for m in preview["methods"] if m["method"] == "live")
        assert live["available"] is False and "fault" in live["why_not"]
        assert preview["recommended"] == "repair"
        done = client.post("/v1/rooms/scavo/repair/apply", headers=HEAD, json={
            "confirm_room_id": "scavo", "basis": preview["basis"],
            "sha256": preview["proposal"]["sha256"]})
        assert done.status_code == 200, done.text
        assert done.json()["retired_members"] == 2
        repaired = su_disco["path"].read_bytes()
        assert repaired != broken

        # i due client: la frase, poi la porta (4409)
        for socket in (carla, anna):
            told = _until(socket, "room_repaired")
            assert told["payload"]["room"] == "scavo" and "Open it again" in \
                told["payload"]["detail"]
        carla.send_json(_op("US-dopo"))        # chi scrive ancora sulla copia vecchia
        assert _closed_with(carla) == ws_module.REPAIRED_CLOSE
        assert _closed_with(anna) == ws_module.REPAIRED_CLOSE

    # la copia vecchia non scrive: né il salvataggio chiesto, né l'uscita
    assert old.retired is not None
    info = old.snapshot(su_disco["store"])
    assert info["retired"] and su_disco["path"].read_bytes() == repaired
    assert "US-dopo" not in su_disco["path"].read_text()
    assert su_disco["registry"].peek("scavo") is not old

    # rientrando, lo snapshot è la riparazione; una storia di prima non si rigioca
    with client.websocket_connect(
            "/v1/rooms/scavo/ws?token=tA&since=2026-12-25T00:00:00Z") as carla:
        host, snapshot, _ = _join(carla)
        assert host["payload"]["replay"]["granted"] is False
        assert host["payload"]["replay"]["reason"] == ws_module.REPLAY_UNSAFE
        doc = snapshot["payload"]["doc"]
        assert all("id" in n for n in doc["graphs"]["scavo"]["nodes"])
        carla.send_json(_op("US-nuova"))
        assert _until(carla, "op_result")["payload"]["applied"] is True
    assert su_disco["registry"].peek("scavo").retired is None


def test_una_copia_viva_sana_e_la_strada_migliore_e_la_base_la_segue(
        client, su_disco, who):
    """Il file si rompe SOTTO una copia viva sana: la copia è lo stato più
    recente che c'è. Un'operazione dopo l'anteprima cambia la base: rifiutata."""
    who(OPERA)
    with client.websocket_connect("/v1/rooms/scavo/ws?token=tA") as carla, \
            client.websocket_connect("/v1/rooms/scavo/ws?token=tB") as anna:
        _join(carla)
        _join(anna)
        carla.send_json(_op("US-1"))
        _until(carla, "op_result")
        _until(anna, "op")
        cut = _cut_before_the_embargo(su_disco["path"])

        preview = client.get("/v1/rooms/scavo/repair", headers=HEAD).json()
        assert preview["recommended"] == "live"
        assert preview["proposal"]["lost"] == [] and preview["proposal"]["held"] == []
        assert preview["basis"]["live"]

        anna.send_json(_op("US-2"))                    # la stanza cambia
        _until(anna, "op_result")
        stale = client.post("/v1/rooms/scavo/repair/apply", headers=HEAD, json={
            "confirm_room_id": "scavo", "basis": preview["basis"],
            "sha256": preview["proposal"]["sha256"]})
        assert stale.status_code == 409
        assert su_disco["path"].read_bytes() == cut

        preview = client.get("/v1/rooms/scavo/repair", headers=HEAD).json()
        done = client.post("/v1/rooms/scavo/repair/apply", headers=HEAD, json={
            "confirm_room_id": "scavo", "basis": preview["basis"],
            "sha256": preview["proposal"]["sha256"]})
        assert done.status_code == 200, done.text
        assert done.json()["method"] == "live" and done.json()["held"] == []
        for socket in (carla, anna):
            assert _until(socket, "room_repaired")
    written = json.loads(su_disco["path"].read_text())
    ids = {n["id"] for n in written["graphs"]["scavo"]["nodes"]}
    assert {"US-1", "US-2", "emb"} <= ids, "niente perso: le due operazioni ci sono"
    assert len(written["graphs"]["scavo"]["edges"]) == 3


# ── 3 · la copia buona accanto, e il registro (Postgres) ─────────────────────

@pytest.fixture()
def in_postgres(documents_dsn, tmp_path, monkeypatch, book):
    from app.store import PostgresSnapshotStore

    store = PostgresSnapshotStore(documents_dsn, journal_root=str(tmp_path / "oplog"))
    room = f"scavo-{uuid.uuid4().hex[:8]}"
    registry = RoomRegistry(store, InMemoryRoomStore())
    monkeypatch.setattr(ws_module, "SNAPSHOT_STORE", store)
    monkeypatch.setattr(ws_module, "ROOMS", registry)
    monkeypatch.setattr(ws_module, "ACL_STORE", _acls(room))
    monkeypatch.setattr(ws_module.KEEPER, "after_quiet", 3600)
    good = document(room, embargoed="sha256:" + "a" * 64, plain="sha256:" + "b" * 64)
    store.put(room, good)                                   # revisione 0
    return {"store": store, "registry": registry, "room": room, "good": good}


async def _work(registry, room_id, *node_ids):
    """Operations as the relay makes them: applied, logged, then saved."""
    from app.rooms import now_iso
    room = await registry.get(room_id)
    for node_id in node_ids:
        op = {"op": "add_node", "id": node_id, "ts": now_iso(),
              "node": {"id": node_id, "node_type": "US", "name": node_id}}
        result = room.apply(op)
        assert result["applied"], result
        room.record(op, result["graph_id"])
    return room


def _damaged(document_, room_id, *, by_hand=None):
    broken = copy.deepcopy(document_)
    nodes = broken["graphs"][room_id]["nodes"]
    next(n for n in nodes if n["id"] == "emb").pop("id")
    if by_hand:
        nodes.append({"id": by_hand, "node_type": "US", "name": "scritto a mano"})
    return broken


def test_il_registro_si_riapplica_sulla_revisione_buona_quando_e_sicuro(
        client, in_postgres, who):
    import asyncio
    n = in_postgres
    room_id = n["room"]
    live = asyncio.run(_work(n["registry"], room_id, "US-10", "US-11"))
    # il salvataggio che scrive la versione rotta: le operazioni ci sono, l'embargo no
    n["store"].put(room_id, _damaged(live.document, room_id))     # revisione 1
    n["registry"].forget(room_id)

    who(OPERA)
    report = client.get(f"/v1/rooms/{room_id}/repair", headers=HEAD).json()
    assert report["current"]["revision"] == 1
    assert report["reference_revision"] == 0
    assert [r["revision"] for r in report["earlier_revisions"]] == [0]
    assert report["earlier_revisions"][0]["reads"] is True
    assert "graph.node_without_id" in {f["code"] for f in report["findings"]}
    methods = {m["method"]: m for m in report["methods"]}
    assert methods["replay"]["available"] is True, methods["replay"]["why_not"]
    assert methods["replay"]["replayed"]["operations"] == 2
    assert methods["repair"]["available"] is True
    assert any("reference" in note for note in methods["repair"]["notes"])
    assert report["recommended"] == "replay"
    assert report["proposal"]["held"] == [], "il registro non ha perso niente"

    done = client.post(f"/v1/rooms/{room_id}/repair/apply", headers=HEAD, json={
        "confirm_room_id": room_id, "basis": report["basis"],
        "sha256": report["proposal"]["sha256"]})
    assert done.status_code == 200, done.text
    assert done.json()["from"]["revision"] == 1 and done.json()["to"]["revision"] == 2
    assert [r["revision"] for r in n["store"].revisions(room_id)] == [0, 1, 2], (
        "niente si cancella: la rotta resta")
    written = n["store"].get(room_id)
    ids = {node.get("id") for node in written["graphs"][room_id]["nodes"]}
    assert {"US-10", "US-11", "emb"} <= ids
    assert len(written["graphs"][room_id]["edges"]) == 3


def test_il_registro_non_si_usa_quando_non_spiega_la_stanza(client, in_postgres, who):
    import asyncio
    n = in_postgres
    room_id = n["room"]
    live = asyncio.run(_work(n["registry"], room_id, "US-20"))
    n["store"].put(room_id, _damaged(live.document, room_id, by_hand="US-a-mano"))
    n["registry"].forget(room_id)
    who(OPERA)
    report = client.get(f"/v1/rooms/{room_id}/repair", headers=HEAD).json()
    replay = next(m for m in report["methods"] if m["method"] == "replay")
    assert replay["available"] is False
    assert "US-a-mano" in replay["why_not"] and "another path" in replay["why_not"]
    assert report["recommended"] == "repair"
    # la riparazione ha messo da parte l'embargo: il file sotto embargo resta
    # chiuso (l'arco lo dice), e la revisione 0 dice che aveva un embargo
    held = {h["digest"]: h["why"] for h in report["proposal"]["held"]}
    assert "a" * 64 in held


def test_un_registro_che_non_arriva_alla_revisione_buona_non_si_rigioca(
        client, in_postgres, who):
    import asyncio
    n = in_postgres
    room_id = n["room"]
    live = asyncio.run(_work(n["registry"], room_id, "US-30"))
    # il registro potato: la sua prima riga è di dopo la revisione buona
    from app.oplog import journal_for
    journal = journal_for(n["store"], room_id)
    lines = journal.path.read_text().splitlines()
    rows = [json.loads(l) for l in lines]
    for row in rows:
        if "op" in row:
            row["at"] = "2099-01-01T00:00:00Z"
    journal.path.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    n["store"].put(room_id, _damaged(live.document, room_id))
    n["registry"].forget(room_id)
    who(OPERA)
    report = client.get(f"/v1/rooms/{room_id}/repair", headers=HEAD).json()
    replay = next(m for m in report["methods"] if m["method"] == "replay")
    assert replay["available"] is False and "only reaches back" in replay["why_not"]


# ── 6 · la pagina dell'operatore ─────────────────────────────────────────────

def test_la_pagina_dell_operatore_parla_inglese_e_italiano():
    root = pathlib.Path(main_module.__file__).parent / "node_admin"
    i18n = (root / "i18n.js").read_text(encoding="utf-8")
    page = (root / "modules" / "health.js").read_text(encoding="utf-8")
    keys = set(re.findall(r'"(health\.repair\.[a-z.]*[a-z])"', page))
    keys |= {f"health.repair.method.{m}" for m in room_repair.METHODS}  # built
    assert len(keys) >= 25, sorted(keys)
    for key in keys:
        assert i18n.count(f'"{key}":') == 2, f"{key}: one in English, one in Italian"
    assert "/repair/apply" in page and "/repair/release" in page
    assert "confirmTyped" in page


def test_l_avviso_di_dtc6_porta_alla_diagnosi(client, su_disco, who, monkeypatch):
    monkeypatch.setattr(main_module, "node_health", lambda **_kw: {
        "verdict": "ok", "deadline_s": 0.1, "checks": [], "versions": {}})
    su_disco["registry"].forget("scavo")
    su_disco["path"].write_bytes(b"{ non JSON")
    who(OPERA)
    assert client.get(f"/v1/rooms/scavo/asset/{su_disco['plain']}",
                      headers=HEAD).status_code == 503
    report = client.get("/v1/admin/health", headers=HEAD).json()
    assert report["repair_available"] is True
    [fault] = report["room_faults"]["open"]
    assert "/repair" in fault["what_to_do"]
    diagnosis = client.get("/v1/rooms/scavo/repair", headers=HEAD).json()
    assert diagnosis["fault"]["room"] == "scavo"


# ── 7 · senza il riparatore ──────────────────────────────────────────────────

def test_senza_il_riparatore_una_frase_chiara(client, su_disco, who, monkeypatch):
    monkeypatch.setattr(room_repair, "repairer", lambda: None)
    who(OPERA)
    for answer in (client.get("/v1/rooms/scavo/repair", headers=HEAD),
                   client.post("/v1/rooms/scavo/repair/preview", headers=HEAD, json={}),
                   client.post("/v1/rooms/scavo/repair/apply", headers=HEAD, json={
                       "confirm_room_id": "scavo", "basis": {"a": 1}, "sha256": "x"})):
        assert answer.status_code == 501
        assert "s3dgraphy.repair" in answer.json()["detail"]
    report = client.get("/v1/admin/repairs", headers=HEAD).json()
    assert report["available"] is False and "s3dgraphy.repair" in report["unavailable"]
