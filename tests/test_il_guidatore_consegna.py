"""Il guidatore: un nodo consegna all'altro quello che gli manca (24 dic 2026).

Che cosa si difende qui, e perché (le ragioni lunghe in `app/delivery.py`):

* **le tre porte** si aprono solo con la busta firmata da un nodo fidato, e
  ciascuna con la SUA parola: una busta di domanda non consegna byte;
* **i byte sono il digest**: un corpo diverso da quello che la busta nomina
  non entra; consegnarli due volte non è un errore e non duplica niente;
* **l'ordine è della porta**, non della buona educazione: una stanza che cita
  byte che qui mancano e che chi manda non dichiara assenti si rifiuta;
* **il grafo si fonde nodo per nodo** e porta i timbri di chi ha lavorato, mai
  quelli di chi consegna; fondere due volte non sposta niente;
* **ripetibile dopo un guasto**, senza registro: un trasferimento interrotto
  non manda corpus né stanza, e rilanciato manda solo la differenza;
* **l'automatismo** è spento finché un operatore non lo accende, e un pari
  muto non abbatte niente.

Il «secondo nodo» è lo stesso processo con store suoi: il ricevente usa gli
store dell'app, chi manda ne ha di propri. Il trasporto passa davvero dalle
porte HTTP, con buste firmate vere.
"""

from __future__ import annotations

import base64
import copy
import hashlib
import json

import pytest
from fastapi.testclient import TestClient

from app import delivery, main as main_module, peers, transfer
from app import ws as ws_module
from app.access import InMemoryAclStore
from app.assets import InMemoryAssetStore
from app.corpus import InMemoryCorpusStore, ResidentCorpus
from app.rooms import RoomRegistry
from app.store import InMemoryRoomStore, InMemorySnapshotStore

ANNA = "0000-0002-1825-0097"      # proprietaria della stanza, sul campo
CARLA = "0000-0003-1415-9265"     # ha lavorato sul grafo
FOTO = b"\xff\xd8\xff" + b"la parete nord " * 40
MODELLO = b"glTF" + b"\x00" * 300 + b"la mesh"
STANZA = "scavo-campo"


def _ref(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


@pytest.fixture()
def ricevente(monkeypatch):
    """Gli store del nodo che riceve: quelli che l'app usa davvero."""
    store = InMemoryAssetStore()
    corpus = ResidentCorpus(InMemoryCorpusStore())
    snapshots = InMemorySnapshotStore()
    monkeypatch.setattr(main_module, "ASSET_STORE", store)
    monkeypatch.setattr(main_module, "RESIDENT", corpus)
    monkeypatch.setattr(ws_module, "SNAPSHOT_STORE", snapshots)
    monkeypatch.setattr(ws_module, "ROOMS", RoomRegistry(snapshots, InMemoryRoomStore()))
    monkeypatch.setattr(ws_module, "ACL_STORE", InMemoryAclStore())
    for name in list(transfer.trusted()):
        transfer.distrust(name)
    for name in list(peers.all()):
        peers.forget(name)
    # questo nodo si fida della propria chiave sotto il nome del campo: la firma
    # è la stessa che il nodo da campo produrrebbe
    transfer.trust("nodo-mittente", transfer.public_b64(), by="prova")
    return {"store": store, "corpus": corpus, "snapshots": snapshots}


def _documento(*refs: str) -> dict:
    nodes = [{"id": "US1", "node_type": "US", "name": "US1",
              "data": {"created_by": CARLA, "created_at": "2026-12-20T10:00:00Z",
                       "modified_by": CARLA, "modified_at": "2026-12-20T10:00:00Z"}}]
    for i, r in enumerate(refs):
        nodes.append({"id": f"doc{i}", "node_type": "document", "name": f"foto {i}",
                      "data": {"checksum": r, "created_by": CARLA,
                               "created_at": "2026-12-20T10:05:00Z",
                               "modified_by": CARLA, "modified_at": "2026-12-20T10:05:00Z"}})
    return {"header": {"format": "em.json", "version": "1.0"},
            "graphs": {STANZA: {"graph_id": STANZA, "name": "Scavo", "nodes": nodes,
                                "edges": [{"id": "e1", "edge_type": "has_documentation",
                                           "source": "US1", "target": "doc0"}] if refs else []}},
            "active_graph_id": STANZA}


def _busta_byte(ref: str, size: int, fmt: str = delivery.BYTES) -> str:
    env = transfer.sealed(fmt, "nodo-mittente", room=STANZA, ref=ref, size=size,
                          media_type="image/jpeg")
    return base64.b64encode(json.dumps(env).encode()).decode()


# ── le porte ─────────────────────────────────────────────────────────────────

def test_i_byte_entrano_solo_se_sono_il_digest_e_due_volte_non_e_un_errore(ricevente):
    client = TestClient(main_module.app)
    ref = _ref(FOTO)
    head = {delivery.ENVELOPE_HEADER: _busta_byte(ref, len(FOTO))}
    falso = client.post("/v1/sync/bytes", headers=head, content=FOTO[:-1] + b"X")
    assert falso.status_code == 422 and ricevente["store"].head(ref) is None
    primo = client.post("/v1/sync/bytes", headers=head, content=FOTO)
    assert primo.status_code == 200 and primo.json()["stored"] is True
    assert ricevente["store"].get(ref) == FOTO
    di_nuovo = client.post("/v1/sync/bytes", headers=head, content=FOTO)
    assert di_nuovo.json() == {"ref": ref, "stored": False, "already": True}


def test_la_busta_di_un_altra_porta_o_di_uno_sconosciuto_non_apre(ricevente):
    client = TestClient(main_module.app)
    ref = _ref(FOTO)
    sbagliata = {delivery.ENVELOPE_HEADER: _busta_byte(ref, len(FOTO), fmt="stratigraph-sync-ask")}
    assert client.post("/v1/sync/bytes", headers=sbagliata, content=FOTO).status_code == 403
    assert client.post("/v1/sync/bytes", content=FOTO).status_code == 400
    transfer.distrust("nodo-mittente")
    buona = {delivery.ENVELOPE_HEADER: _busta_byte(ref, len(FOTO))}
    assert client.post("/v1/sync/bytes", headers=buona, content=FOTO).status_code == 403
    assert ricevente["store"].head(ref) is None


def test_la_stanza_senza_i_suoi_byte_si_rifiuta_e_i_nowhere_si_dicono(ricevente):
    client = TestClient(main_module.app)
    ref = _ref(FOTO)
    doc = _documento(ref)
    env = transfer.sealed(delivery.ROOM, "nodo-mittente", room=STANZA, title="Scavo",
                          container_refs=[STANZA], created_by=ANNA,
                          acl={"owner": ANNA, "members": {CARLA: "editor"}},
                          document=doc, absent=[])
    rifiuto = client.post("/v1/sync/room", json=env)
    assert rifiuto.status_code == 409 and "bytes first" in rifiuto.json()["detail"]
    # gli stessi byte assenti anche da chi manda: una stanza che parla di file
    # spariti si accetta, e il numero si dice
    env = transfer.sealed(delivery.ROOM, "nodo-mittente", room=STANZA, title="Scavo",
                          container_refs=[STANZA], created_by=ANNA,
                          acl={"owner": ANNA, "members": {CARLA: "editor"}},
                          document=doc, absent=[ref])
    ok = client.post("/v1/sync/room", json=env).json()
    assert ok["created"] is True and ok["absent"] == 1


def test_la_stanza_nasce_con_le_sue_persone_e_si_fonde_senza_ritimbrare(ricevente):
    client = TestClient(main_module.app)
    ref = _ref(FOTO)
    ricevente["store"].put(FOTO, "image/jpeg")
    doc = _documento(ref)

    def manda(document):
        return client.post("/v1/sync/room", json=transfer.sealed(
            delivery.ROOM, "nodo-mittente", room=STANZA, title="Scavo", container_refs=[STANZA],
            created_by=ANNA, acl={"owner": ANNA, "members": {CARLA: "editor"}},
            document=document, absent=[])).json()

    nata = manda(doc)
    assert nata["created"] is True and nata["acl_filled"] is True
    acl = main_module.load_acl(STANZA)
    assert acl.owner == ANNA and acl.members[CARLA].value == "editor"
    scritto = ricevente["snapshots"].get(STANZA)
    assert scritto["graphs"][STANZA]["nodes"] == doc["graphs"][STANZA]["nodes"]

    # di nuovo lo stesso: niente si muove
    di_nuovo = manda(doc)
    assert di_nuovo["created"] is False
    assert not delivery.document_changed(di_nuovo["report"])

    # CARLA ha cambiato un nome sul campo: arriva col SUO timbro
    dopo = copy.deepcopy(doc)
    us1 = dopo["graphs"][STANZA]["nodes"][0]
    us1["name"] = "US1 — riempimento"
    us1["data"]["modified_at"] = "2026-12-21T09:00:00Z"
    us1["data"]["field_clocks"] = {"name": {"ts": "2026-12-21T09:00:00Z", "by": CARLA}}
    fusa = manda(dopo)
    assert fusa["report"]["changed_nodes"] == 1
    room = ws_module.ROOMS.peek(STANZA)
    arrivato = next(n for n in room.document["graphs"][STANZA]["nodes"] if n["id"] == "US1")
    assert arrivato["name"] == "US1 — riempimento"
    assert arrivato["data"]["created_by"] == CARLA
    testo = json.dumps(room.document)
    assert "nodo-mittente" not in testo, "il nome del nodo che consegna non entra nel grafo"
    assert ricevente["snapshots"].get(STANZA)["graphs"][STANZA]["nodes"][0]["name"] \
        == "US1 — riempimento", "la fusione è salvata, non solo in memoria"


def test_un_ruolo_dato_qui_non_lo_cambia_chi_consegna(ricevente):
    client = TestClient(main_module.app)
    from app.access import Acl
    main_module.save_acl(STANZA, Acl(owner="0000-0001-0000-0001",
                                     members={CARLA: "viewer"}))
    client.post("/v1/sync/room", json=transfer.sealed(
        delivery.ROOM, "nodo-mittente", room=STANZA, title="Scavo", container_refs=[STANZA],
        created_by=ANNA, acl={"owner": ANNA, "members": {CARLA: "editor"}},
        document=_documento(), absent=[]))
    acl = main_module.load_acl(STANZA)
    assert acl.owner == "0000-0001-0000-0001" and acl.members[CARLA].value == "viewer"


def test_con_qualcuno_dentro_la_stanza_non_si_fonde(ricevente):
    import asyncio
    client = TestClient(main_module.app)
    env = lambda: transfer.sealed(delivery.ROOM, "nodo-mittente", room=STANZA, title="Scavo",  # noqa: E731
                                  container_refs=[STANZA], created_by=ANNA, acl={},
                                  document=_documento(), absent=[])
    assert client.post("/v1/sync/room", json=env()).status_code == 200
    room = asyncio.run(ws_module.ROOMS.get(STANZA))
    room.sockets["c1"] = object()
    rifiuto = client.post("/v1/sync/room", json=env())
    assert rifiuto.status_code == 409 and "connection" in rifiuto.json()["detail"]


def test_la_fusione_di_un_documento_con_se_stesso_e_un_punto_fisso():
    doc = _documento(_ref(FOTO), _ref(MODELLO))
    t = copy.deepcopy(doc)
    report = delivery.merge_document(t, copy.deepcopy(doc))
    again = delivery.merge_document(t, copy.deepcopy(t))
    assert not delivery.document_changed(again)
    assert report["merged_nodes"] == 3


# ── il guidatore, da un capo all'altro ──────────────────────────────────────

class _Fonte:
    """Il nodo da campo: store suoi, un documento, un corpus."""

    def __init__(self):
        self.store = InMemoryAssetStore()
        self.refs = [self.store.put(FOTO, "image/jpeg")["ref"],
                     self.store.put(MODELLO, "model/gltf-binary")["ref"]]
        self.document = _documento(*self.refs)
        self.corpus = ResidentCorpus(InMemoryCorpusStore())
        self.corpus.append("resource", {"checksum": self.refs[0]}, author=CARLA)
        self.corpus.append("attribution", {"checksum": self.refs[0], "license": "CC-BY-4.0",
                                           "author": ANNA}, author=CARLA)
        self.letture = 0

    def inventory(self):
        from app import reconcile
        return reconcile.inventory(main_module._digests_in(self.document), self.store.head)

    def read(self, ref):
        self.letture += 1
        return self.store.get(ref)

    def corpus_slice(self, refs):
        from app.corpus import slice_for
        return slice_for(self.corpus.read(), refs)

    def room_record(self):
        return {"room": STANZA, "title": "Scavo", "container_refs": [STANZA],
                "created_by": ANNA, "acl": {"owner": ANNA, "members": {}},
                "document": self.document}


class _Trasporto:
    """Le porte vere, via HTTP di prova, con buste firmate vere."""

    def __init__(self, client, rompi_al=0):
        self.client = client
        self.rompi_al = rompi_al
        self.mandati = 0
        self.chiamate = []

    def ask(self, refs):
        self.chiamate.append("ask")
        got = self.client.post("/v1/sync/ask", json=transfer.sealed(
            "stratigraph-sync-ask", "nodo-mittente", refs=refs)).json()
        out = {r: True for r in got["held"]}
        out.update({r: False for r in got["missing"]})
        return out, ""

    def send_bytes(self, *, room_id, ref, size, media_type, data):
        self.chiamate.append("bytes")
        self.mandati += 1
        if self.rompi_al and self.mandati == self.rompi_al:
            return {}, "the line dropped"
        env = transfer.sealed(delivery.BYTES, "nodo-mittente", room=room_id, ref=ref, size=size,
                              media_type=media_type)
        r = self.client.post("/v1/sync/bytes", content=data, headers={
            delivery.ENVELOPE_HEADER: base64.b64encode(json.dumps(env).encode()).decode()})
        return (r.json(), "") if r.status_code == 200 else ({}, r.text)

    def send_corpus(self, section):
        self.chiamate.append("corpus")
        r = self.client.post("/v1/sync/corpus", json=transfer.sealed(
            delivery.CORPUS, "nodo-mittente", section=section))
        return (r.json(), "") if r.status_code == 200 else ({}, r.text)

    def send_room(self, record):
        self.chiamate.append("room")
        r = self.client.post("/v1/sync/room", json=transfer.sealed(
            delivery.ROOM, "nodo-mittente", **record))
        return (r.json(), "") if r.status_code == 200 else ({}, r.text)


def test_byte_poi_corpus_poi_stanza_e_dopo_non_resta_niente_da_mandare(ricevente):
    fonte = _Fonte()
    via = _Trasporto(TestClient(main_module.app))
    report = delivery.drive(fonte, via, room_id=STANZA)
    assert report["done"] is True, report
    assert via.chiamate == ["ask", "bytes", "bytes", "corpus", "room", "ask"]
    assert report["plan_before"]["to_send"] == 2
    assert report["plan_after"]["to_send"] == 0 and report["plan_after"]["both"] == 2
    assert report["bytes_sent"] == len(FOTO) + len(MODELLO)
    # dal più leggero: il modello è più piccolo della foto
    assert report["sent"][0] == _ref(MODELLO) if len(MODELLO) < len(FOTO) else True
    # la provenienza arriva col nome di chi ha attribuito
    corpus = json.dumps(ricevente["corpus"].read())
    assert CARLA in corpus and "nodo-mittente" not in corpus
    assert ricevente["snapshots"].get(STANZA) is not None


def test_un_guasto_a_meta_non_manda_la_stanza_e_rilanciato_riprende_dalla_differenza(ricevente):
    fonte = _Fonte()
    client = TestClient(main_module.app)
    rotto = _Trasporto(client, rompi_al=2)
    primo = delivery.drive(fonte, rotto, room_id=STANZA)
    assert primo["done"] is False and len(primo["failed"]) == 1
    assert "corpus" not in rotto.chiamate and "room" not in rotto.chiamate
    assert primo["plan_after"]["to_send"] == 1
    assert ricevente["snapshots"].get(STANZA) is None, "nessuna stanza che cita byte assenti"

    fonte.letture = 0
    secondo = delivery.drive(fonte, _Trasporto(client), room_id=STANZA)
    assert secondo["done"] is True
    assert secondo["plan_before"]["to_send"] == 1 and fonte.letture == 1, \
        "rilanciato manda SOLO quello che manca, chiesto di nuovo al pari"
    assert secondo["plan_after"]["to_send"] == 0


def test_un_pari_muto_non_e_un_pari_che_non_ha_niente(ricevente):
    class Muto(_Trasporto):
        def ask(self, refs):
            return {}, "https://pi-isn.local:8443/em did not answer: timed out"
    report = delivery.drive(_Fonte(), Muto(None), room_id=STANZA)
    assert report["peer_reached"] is False and report["sent"] == []
    assert "did not answer" in report["why"]


# ── la politica: l'automatismo e il suo interruttore ────────────────────────

def test_l_automatismo_e_spento_finche_qualcuno_non_lo_accende(ricevente, monkeypatch):
    import asyncio
    monkeypatch.setattr(delivery, "_MEMORY", {})
    monkeypatch.setattr(delivery, "_path", lambda: None)
    assert delivery.auto_policy()["enabled"] is False
    assert asyncio.run(main_module._auto_sync_round()) == []

    client = TestClient(main_module.app)
    rifiuto = client.put("/v1/admin/sync/auto", json={"enabled": True, "peer": "nessuno",
                                                       "rooms": [STANZA]})
    assert rifiuto.status_code == 409
    peers.remember("nodo-mittente", "https://pi-isn.invalid/em", by="prova")
    acceso = client.put("/v1/admin/sync/auto", json={"enabled": True, "peer": "nodo-mittente",
                                                      "rooms": [STANZA], "every": 60})
    assert acceso.status_code == 200 and acceso.json()["enabled"] is True
    spento = client.put("/v1/admin/sync/auto", json={"enabled": False})
    assert spento.json()["enabled"] is False
    assert spento.json()["rooms"] == [STANZA] and spento.json()["peer"] == "nodo-mittente", \
        "spegnere non dimentica a chi e che cosa: riaccendere ritrova le stesse stanze"
    assert client.put("/v1/admin/sync/auto", json={"enabled": True}).json()["enabled"] is True
    client.put("/v1/admin/sync/auto", json={"enabled": False})
    assert asyncio.run(main_module._auto_sync_round()) == []


def test_un_giro_automatico_verso_un_pari_muto_racconta_e_non_cade(ricevente, monkeypatch):
    import asyncio
    monkeypatch.setattr(delivery, "_MEMORY", {})
    monkeypatch.setattr(delivery, "_path", lambda: None)
    client = TestClient(main_module.app)
    ricevente["store"].put(FOTO, "image/jpeg")
    assert client.post("/v1/sync/room", json=transfer.sealed(
        delivery.ROOM, "nodo-mittente", room=STANZA, title="Scavo", container_refs=[STANZA],
        created_by=ANNA, acl={}, document=_documento(_ref(FOTO)), absent=[])).status_code == 200
    peers.remember("nodo-mittente", "http://127.0.0.1:9/em", by="prova")   # nessuno ascolta
    delivery.set_auto_policy(enabled=True, peer="nodo-mittente", rooms=[STANZA, "zeta-dopo"],
                             every=60, by=None, at="")
    giro = asyncio.run(main_module._auto_sync_round())
    assert len(giro) == 1, "un pari muto: le altre stanze aspettano il giro dopo"
    assert giro[0]["peer_reached"] is False and "did not answer" in giro[0]["why"]
