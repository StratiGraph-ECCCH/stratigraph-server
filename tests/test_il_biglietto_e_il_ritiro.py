"""Il biglietto di gemellaggio e il ritiro (E.D., 27 dicembre 2026).

Le decisioni sono quelle dello studio `em-design-gemellaggio-fcn-isn-20261226`
§9: il biglietto vale sette giorni e si consuma all'import; il ritiro si
costruisce subito, e chiama sempre il campo; il gemellaggio scade alla fine
della campagna scritta nel biglietto, e lo dice.

Le prove, nell'ordine del MICRO:

* il biglietto emesso, importato, e il secondo import rifiutato (con quando);
  l'impronta sbagliata che non entra; niente password dentro;
* il biglietto scaduto rifiutato con la frase giusta;
* il gemellaggio oltre la fine campagna che si ferma e lo dice — nel piano,
  nella consegna, alle porte dell'istituzionale e in `GET /v1/admin/peers`;
* la ricevuta che chiude il giro: prima «atteso» e rifiutato, poi «visto»;
* il ritiro che porta a casa ciò che manca, e nulla di ciò che l'istituzionale
  non concede; rilanciato, non raddoppia;
* la spinta riuscita e il ritiro fallito che restano distinti nel resoconto.

Due nodi nello stesso processo, ognuno con TUTTI i suoi registri (file,
corpus, stanze, persone, chiave, fiducia, pari, gemellaggi, politica); il filo
porta le chiamate firmate vere dall'uno all'altro attraverso le porte HTTP.
"""

from __future__ import annotations

import base64
import contextlib
import copy
import datetime as dt
import hashlib
import json

import pytest
from fastapi.testclient import TestClient

from app import asset_homes, delivery, files_index, peers, stamp_index, transfer, twinning
from app import main as main_module
from app import people as people_module
from app import ws as ws_module
from app.access import Acl, InMemoryAclStore, InMemoryGroupStore
from app.assets import InMemoryAssetStore
from app.corpus import InMemoryCorpusStore, ResidentCorpus
from app.digest_index import DigestIndex
from app.rooms import RoomRegistry
from app.store import InMemoryRoomStore, InMemorySnapshotStore

ANNA = "0000-0002-1825-0097"      # proprietaria della stanza
CARLA = "0000-0002-9079-593X"      # ha lavorato sul grafo, verificata al centro
STANZA = "scavo-nord"
ALTRA = "archivio-riservato"      # una stanza del centro che non va al campo
FOTO = b"\xff\xd8\xff" + b"la parete nord " * 40
MODELLO = b"glTF" + b"\x00" * 300 + b"la mesh"
RISERVATO = b"%PDF" + b"relazione riservata " * 30
NUOVA = b"\xff\xd8\xff" + b"scattata in cantiere " * 20
FINE = "2027-03-31"


def _ref(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def _documento(*refs: str, extra: str = "") -> dict:
    nodes = [{"id": "US1", "node_type": "US", "name": "US1",
              "data": {"created_by": CARLA, "created_at": "2026-12-20T10:00:00Z",
                       "modified_by": CARLA, "modified_at": "2026-12-20T10:00:00Z"}}]
    for i, r in enumerate(refs):
        nodes.append({"id": f"doc{extra}{i}", "node_type": "document", "name": f"foto {i}",
                      "data": {"checksum": r, "created_by": CARLA,
                               "created_at": "2026-12-20T10:05:00Z",
                               "modified_by": CARLA, "modified_at": "2026-12-20T10:05:00Z"}})
    return {"header": {"format": "em.json", "version": "1.0"},
            "graphs": {STANZA: {"graph_id": STANZA, "name": "Scavo", "nodes": nodes,
                                "edges": []}},
            "active_graph_id": STANZA}


# ── due nodi in un processo ──────────────────────────────────────────────────

class Nodo:
    def __init__(self, nome: str):
        self.nome = nome
        self.store = InMemoryAssetStore()
        self.corpus = ResidentCorpus(InMemoryCorpusStore())
        self.snapshots = InMemorySnapshotStore()
        self.rooms = RoomRegistry(self.snapshots, InMemoryRoomStore())
        self.acl = InMemoryAclStore()
        self.groups = InMemoryGroupStore()
        self.index = stamp_index.InMemoryStampIndex()
        self.homes = asset_homes.InMemoryAssetHomes()
        self.files = files_index.InMemoryFilesIndex()
        self.digests = DigestIndex()
        self.people = people_module.InMemoryPeopleStore()
        self.log: list = []
        self.key: dict = {}
        self.trust: dict = {}
        self.peers: dict = {}
        self.twins: dict = {}
        self.policy: dict = {}
        self.name_fn = lambda: nome

    _POSTI = ((main_module, "ASSET_STORE", "store"), (main_module, "RESIDENT", "corpus"),
              (ws_module, "SNAPSHOT_STORE", "snapshots"), (ws_module, "ROOMS", "rooms"),
              (ws_module, "ACL_STORE", "acl"), (main_module, "ACL_STORE", "acl"),
              (ws_module, "GROUP_STORE", "groups"),
              (stamp_index, "INDEX", "index"), (asset_homes, "ASSET_HOMES", "homes"),
              (files_index, "INDEX", "files"), (main_module, "DIGEST_INDEX", "digests"),
              (people_module, "PEOPLE_STORE", "people"), (people_module, "_MEMORY_LOG", "log"),
              (transfer, "_MEMORY_KEY", "key"), (transfer, "_MEMORY_TRUST", "trust"),
              (peers, "_MEMORY", "peers"), (twinning, "_MEMORY", "twins"),
              (delivery, "_MEMORY", "policy"), (main_module, "node_name", "name_fn"))

    @contextlib.contextmanager
    def attivo(self):
        prima = [(mod, nome, getattr(mod, nome)) for mod, nome, _ in self._POSTI]
        for mod, nome, mio in self._POSTI:
            setattr(mod, nome, getattr(self, mio))
        try:
            yield self
        finally:
            for mod, nome, valore in prima:
                setattr(mod, nome, valore)


class Rete:
    """Il filo: `peers._post` e `peers._post_raw` vanno al client di prova
    dentro il nodo chiamato (dal nome dell'host), e tornano a chi chiama."""

    def __init__(self, monkeypatch, *nodi: Nodo):
        self.client = TestClient(main_module.app)
        self.nodi = {n.nome: n for n in nodi}
        self.chiamate: list = []
        self.rompi = None          # funzione (path, payload) -> perché, o None
        monkeypatch.setattr(peers, "_post", self._post)
        monkeypatch.setattr(peers, "_post_raw", self._post_raw)
        monkeypatch.setattr(peers, "_stream_request", self._stream)
        monkeypatch.setattr(peers, "_stream_answer", self._answer)

    def _answer(self, where, path, context, headers, body, write, *, silence, slice_size):
        """Il ritiro a flusso (28 dic 2026): la domanda, e i byte della risposta
        passati a `write` a fette, come fa `peers._stream_answer`."""
        r, why = self._chiama(where, path, body, headers)
        if why:
            return 0, {}, b"", 0, why
        if r.status_code != 200:
            return r.status_code, {k.lower(): v for k, v in r.headers.items()}, r.content, 0, ""
        data = r.content
        for at in range(0, len(data), slice_size):
            write(data[at:at + slice_size])
        return 200, {k.lower(): v for k, v in r.headers.items()}, b"", len(data), ""

    def _stream(self, where, path, context, method, headers, chunks, length, *,
                silence, answer_wait):
        """La strada dei file a pezzi (28 dic 2026): la domanda dell'offset e i
        pezzi, sullo stesso filo."""
        data = b"".join(chunks)
        nome = where.split("//", 1)[1].split(".", 1)[0]
        if path == "/v1/sync/bytes":
            payload = json.loads(base64.b64decode(headers[delivery.ENVELOPE_HEADER]))
        else:
            payload = json.loads(data)
        self.chiamate.append((nome, path, payload.get("step")))
        if self.rompi is not None:
            why = self.rompi(path, payload)
            if why:
                return 0, {}, b"", why
        with self.nodi[nome].attivo():
            r = self.client.request(method, path, content=data, headers=headers)
        return r.status_code, {k.lower(): v for k, v in r.headers.items()}, r.content, ""

    def _chiama(self, where, path, data, headers):
        nome = where.split("//", 1)[1].split(".", 1)[0]
        if path == "/v1/sync/bytes":
            payload = json.loads(base64.b64decode(headers[delivery.ENVELOPE_HEADER]))
        else:
            payload = json.loads(data)
        self.chiamate.append((nome, path, payload.get("step")))
        if self.rompi is not None:
            why = self.rompi(path, payload)
            if why:
                return None, why
        with self.nodi[nome].attivo():
            if path == "/v1/sync/bytes":
                return self.client.post(path, content=data, headers=headers), ""
            return self.client.post(path, json=payload), ""

    def _post(self, where, path, context, data, headers, timeout):
        r, why = self._chiama(where, path, data, headers)
        if why:
            return {}, why
        if r.status_code != 200:
            return {}, f"{where} answered {r.status_code}: {r.json().get('detail')}"
        return r.json(), ""

    def _post_raw(self, where, path, context, data, headers, timeout):
        r, why = self._chiama(where, path, data, headers)
        if why:
            return None, why
        if r.status_code != 200:
            return None, f"{where} answered {r.status_code}: {r.json().get('detail')}"
        return r.content, ""


@pytest.fixture()
def coppia(monkeypatch):
    monkeypatch.setattr(delivery, "_path", lambda: None)
    for name in ("EM_NODE_KEY_FILE", "EM_TWINNING_URL", "EM_TWINNING_CA_FILE"):
        monkeypatch.delenv(name, raising=False)
    centro, campo = Nodo("centro"), Nodo("campo")
    rete = Rete(monkeypatch, centro, campo)
    with centro.attivo():
        people_module.registry().put(people_module.Person(
            CARLA, "Carla", "user", orcid_verified_at="2026-12-01T10:00:00+00:00"))
        people_module.registry().put(people_module.Person(ANNA, "Anna", "user"))
        centro.rooms.create(STANZA, title="Scavo nord", container_refs=[STANZA], created_by=ANNA)
        centro.acl.put(STANZA, Acl(owner=ANNA, members={CARLA: "editor"}).as_dict())
        centro.rooms.create(ALTRA, title="Archivio", container_refs=[ALTRA], created_by=ANNA)
        refs = [centro.store.put(b, m)["ref"] for b, m in
                ((FOTO, "image/jpeg"), (MODELLO, "model/gltf-binary"),
                 (RISERVATO, "application/pdf"))]
        centro.homes.record(refs[0], STANZA, CARLA)
        centro.homes.record(refs[1], STANZA, CARLA)
        centro.homes.record(refs[2], ALTRA, ANNA)      # casa altrove: non va al campo
        centro.snapshots.put(STANZA, _documento(*refs))
        centro.corpus.append("resource", {"checksum": refs[0]}, author=CARLA)
        centro.corpus.append("attribution", {"checksum": refs[0], "license": "CC-BY-4.0",
                                             "author": ANNA}, author=CARLA)
    return {"centro": centro, "campo": campo, "rete": rete, "c": rete.client}


def _emetti(coppia, **extra):
    with coppia["centro"].attivo():
        body = {"field": "campo", "rooms": [STANZA], "campaign_ends": FINE,
                "url": "http://centro.invalid/em", **extra}
        return coppia["c"].post("/v1/admin/twinning/ticket", json=body)


def _accetta(coppia, ticket, fingerprint, **extra):
    with coppia["campo"].attivo():
        return coppia["c"].post("/v1/admin/twinning/accept",
                                json={"ticket": ticket, "fingerprint": fingerprint, **extra})


def _gemella(coppia, *, ricevuta=True):
    emesso = _emetti(coppia, policies={"enabled": False, "every": 300}).json()
    preso = _accetta(coppia, emesso["ticket"], emesso["fingerprint_spoken"]).json()
    if ricevuta:
        with coppia["centro"].attivo():
            r = coppia["c"].post("/v1/admin/twinning/receipt", json={"receipt": preso["receipt"]})
            assert r.status_code == 200, r.text
    return emesso, preso


def _giro(coppia, mode="all"):
    with coppia["campo"].attivo():
        r = coppia["c"].post(f"/v1/admin/twinning/peers/centro/round?mode={mode}")
        assert r.status_code == 200, r.text
        return r.json()["rooms"][0]


def _avanti(monkeypatch, giorni):
    vero = twinning._utcnow
    monkeypatch.setattr(twinning, "_utcnow", lambda: vero() + dt.timedelta(days=giorni))


# ── il biglietto ─────────────────────────────────────────────────────────────

def test_il_biglietto_si_emette_si_importa_e_il_secondo_import_si_rifiuta(coppia):
    emesso = _emetti(coppia, policies={"enabled": True, "every": 600,
                                       "window": {"from": "22:00", "to": "06:00",
                                                  "tz": "Europe/Rome", "outside": "graph"}})
    assert emesso.status_code == 200, emesso.text
    e = emesso.json()
    # l'impronta in chiaro, in gruppi di due cifre, da leggere a voce
    assert len(e["fingerprint_spoken"].split(" ")) == 12
    assert all(len(p) == 2 for p in e["fingerprint_spoken"].split(" "))
    t = e["ticket"]
    assert t["format"] == twinning.TICKET and t["to"] == "campo" and t["rooms"] == [STANZA]
    assert t["campaign_ends"] == FINE and t["nonce"] and t["url"] == "http://centro.invalid/em"
    scade = dt.datetime.fromisoformat(t["expires_at"]) - dt.datetime.fromisoformat(t["made_at"])
    assert scade == dt.timedelta(days=7)
    assert {p["orcid"] for p in t["people"]["people"]} == {ANNA, CARLA}
    assert "password" not in json.dumps(t).lower(), "niente password dentro il biglietto, mai"
    with coppia["centro"].attivo():
        lista = coppia["c"].get("/v1/admin/twinning").json()["fields"]
    assert [(f["field"], f["state"]) for f in lista] == [("campo", "expected")]

    preso = _accetta(coppia, t, e["fingerprint_spoken"])
    assert preso.status_code == 200, preso.text
    p = preso.json()
    assert p["peer"] == "centro" and p["rooms"] == [STANZA] and p["campaign_ends"] == FINE
    assert set(p["people"]["added"]) == {ANNA, CARLA}
    assert p["policy"]["peer"] == "centro" and p["policy"]["rooms"] == [STANZA]
    assert p["policy"]["enabled"] is True and p["policy"]["window"]["outside"] == "graph"
    r = p["receipt"]
    assert r["format"] == twinning.RECEIPT and r["to"] == "centro" and r["nonce"] == t["nonce"]
    with coppia["campo"].attivo():
        # fiducia, pari, persone e politiche: in un gesto solo
        assert transfer.trusted()["centro"]["fingerprint"].replace(":", " ") == e["fingerprint_spoken"]
        assert peers.address_of("centro") == "http://centro.invalid/em"
        carla = people_module.registry().get(CARLA)
        assert carla.verified_by == "centro", "attestata dal centro, sotto il nome fidato"
        assert delivery.auto_policy()["enabled"] is True

    di_nuovo = _accetta(coppia, t, e["fingerprint_spoken"])
    assert di_nuovo.status_code == 409
    assert "already used here on" in di_nuovo.json()["detail"]
    assert p["receipt"]["made_at"][:10] in di_nuovo.json()["detail"], "dice quando è stato usato"


def test_l_impronta_sbagliata_o_taciuta_non_entra_e_non_scrive_niente(coppia):
    e = _emetti(coppia).json()
    sbagliata = _accetta(coppia, e["ticket"], "00 11 22 33 44 55 66 77 88 99 aa bb")
    assert sbagliata.status_code == 409 and "is not the ticket's" in sbagliata.json()["detail"]
    taciuta = _accetta(coppia, e["ticket"], "")
    assert taciuta.status_code == 400 and e["fingerprint_spoken"] in taciuta.json()["detail"]
    cambiato = copy.deepcopy(e["ticket"])
    cambiato["rooms"] = [STANZA, ALTRA]
    assert _accetta(coppia, cambiato, e["fingerprint_spoken"]).status_code == 403
    with coppia["campo"].attivo():
        assert transfer.trusted() == {} and peers.all() == {} and twinning.accepted() == {}
    # e poi, con l'impronta giusta, entra: i rifiuti non l'hanno consumato
    assert _accetta(coppia, e["ticket"], e["fingerprint"]).status_code == 200


def test_un_biglietto_con_una_password_dentro_non_si_firma(coppia):
    with coppia["centro"].attivo():
        with pytest.raises(ValueError, match="carries no secret"):
            twinning.issue(sender="centro", field="campo", url="http://centro.invalid/em", ca="",
                           rooms=[STANZA], people={"people": [{"orcid": CARLA, "password": "x"}]},
                           policies={}, campaign_ends=FINE, by=None)


def test_il_biglietto_scaduto_si_rifiuta_dicendo_di_quanto(coppia, monkeypatch):
    e = _emetti(coppia).json()
    _avanti(monkeypatch, 8)
    tardi = _accetta(coppia, e["ticket"], e["fingerprint_spoken"])
    assert tardi.status_code == 409
    d = tardi.json()["detail"]
    assert d.startswith("the ticket expired 1 day(s) ago") and "valid 7 days" in d
    assert "Ask the institutional node for a new one" in d
    with coppia["centro"].attivo():
        stato = coppia["c"].get("/v1/admin/twinning").json()["fields"][0]
    assert stato["state"] == "expired" and "never came back" in stato["why"]


# ── la ricevuta ──────────────────────────────────────────────────────────────

def test_la_ricevuta_chiude_il_giro(coppia):
    e, p = _gemella(coppia, ricevuta=False)
    # prima della ricevuta il campo è atteso, e quello che manda si rifiuta
    giro = _giro(coppia)
    assert giro["pull"]["reached"] is False
    assert "not on this node's trust list" in giro["pull"]["why"]
    with coppia["centro"].attivo():
        c = coppia["c"]
        visto = c.post("/v1/admin/twinning/receipt", json={"receipt": p["receipt"]}).json()
        assert visto["state"] == "seen" and visto["already"] is False
        assert visto["field_fingerprint_spoken"] == p["receipt_fingerprint"]
        assert visto["signs_as"] == "campo"
        di_nuovo = c.post("/v1/admin/twinning/receipt", json={"receipt": p["receipt"]}).json()
        assert di_nuovo["already"] is True, "la stessa ricevuta due volte non raddoppia"
        assert c.get("/v1/admin/twinning").json()["fields"][0]["state"] == "seen"
        falsa = copy.deepcopy(p["receipt"])
        falsa["nonce"] = "0" * 32
        assert c.post("/v1/admin/twinning/receipt", json={"receipt": falsa}).status_code == 403
    assert _giro(coppia)["pull"]["done"] is True


def test_lo_stesso_biglietto_importato_su_due_nodi_e_detto_alla_seconda_ricevuta(coppia, monkeypatch):
    e = _emetti(coppia).json()
    p1 = _accetta(coppia, e["ticket"], e["fingerprint"]).json()
    intruso = Nodo("intruso")
    with intruso.attivo():
        p2 = coppia["c"].post("/v1/admin/twinning/accept",
                              json={"ticket": e["ticket"], "fingerprint": e["fingerprint"]}).json()
    with coppia["centro"].attivo():
        c = coppia["c"]
        assert c.post("/v1/admin/twinning/receipt", json={"receipt": p1["receipt"]}).status_code == 200
        seconda = c.post("/v1/admin/twinning/receipt", json={"receipt": p2["receipt"]})
    assert seconda.status_code == 409 and "imported on two nodes" in seconda.json()["detail"]


# ── il ritiro ────────────────────────────────────────────────────────────────

def test_il_ritiro_porta_a_casa_cio_che_manca_e_nulla_di_cio_che_non_e_concesso(coppia):
    centro, campo = coppia["centro"], coppia["campo"]
    timbro = ('{"stamp": 1, "self": {"digest": "' + _ref(FOTO) + '"}, '
              '"how": {"dtc_kind": "photo"}}\n').encode()
    with centro.attivo():
        stamp_index.dissolve(timbro, room=STANZA, who=CARLA, via="upload",
                             at="2026-12-20T11:00:00Z")
    _gemella(coppia)
    with campo.attivo():
        attesa = coppia["c"].get("/v1/admin/twinning/peers/centro/waiting").json()
    stanza = attesa["rooms_waiting"][0]
    assert stanza["to_take"] == 2 and stanza["room_here"] is False
    assert [w["ref"] for w in stanza["withheld"]] == [_ref(RISERVATO)]
    with centro.attivo():
        offerta = coppia["c"].get("/v1/admin/twinning/fields/campo/waiting").json()
    assert offerta["rooms_waiting"][0]["open"] == 2
    assert offerta["rooms_waiting"][0]["withheld"][0]["ref"] == _ref(RISERVATO)

    giro = _giro(coppia)
    assert giro["done"] is True and giro["push_skipped"], "la stanza qui non c'era: solo da prendere"
    ritiro = giro["pull"]
    assert ritiro["done"] is True, ritiro
    assert sorted(ritiro["taken"]) == sorted([_ref(FOTO), _ref(MODELLO)])
    assert ritiro["bytes_taken"] == len(FOTO) + len(MODELLO)
    assert ritiro["withheld"][0]["ref"] == _ref(RISERVATO)
    assert "another room" in ritiro["withheld"][0]["why"]
    assert ritiro["stamps"]["taken"] == 1
    assert {"plan", "bytes", "corpus", "room", "total"} <= set(ritiro["seconds"])
    passi = [s for (n, path, s) in coppia["rete"].chiamate if path == "/v1/sync/pull"]
    assert passi[0] == "plan" and passi.index("stamps") < passi.index("bytes") \
        < passi.index("corpus") < passi.index("room"), "timbri, byte, corpus, stanza"
    with campo.attivo():
        assert campo.store.get(_ref(FOTO)) == FOTO and campo.store.head(_ref(RISERVATO)) is None
        assert campo.homes.home(_ref(FOTO)) == STANZA
        doc = campo.snapshots.get(STANZA)
        assert doc is not None and len(doc["graphs"][STANZA]["nodes"]) == 4
        assert main_module.load_acl(STANZA).owner == ANNA
        corpus = json.dumps(campo.corpus.read())
        assert CARLA in corpus and "CC-BY-4.0" in corpus
        assert stamp_index.rehydrate(_ref(FOTO)), "il timbro è sceso con la sua foto"
        # la porta dei byte non dà quello che il centro tiene per sé
        busta = transfer.sealed(delivery.PULL, "campo", step="bytes", room=STANZA,
                                ref=_ref(RISERVATO))
    with centro.attivo():
        c = coppia["c"]
        rifiuto = c.post("/v1/sync/pull", json=busta)
        assert rifiuto.status_code == 403 and "is not given to «campo»" in rifiuto.json()["detail"]
    with campo.attivo():
        altra = transfer.sealed(delivery.PULL, "campo", step="plan", room=ALTRA)
    with centro.attivo():
        fuori = c.post("/v1/sync/pull", json=altra)
        assert fuori.status_code == 403 and "not on the ticket" in fuori.json()["detail"]


def test_il_ritiro_rilanciato_non_raddoppia(coppia):
    _gemella(coppia)
    primo = _giro(coppia)["pull"]
    assert len(primo["taken"]) == 2
    secondo = _giro(coppia)
    ritiro = secondo["pull"]
    assert ritiro["done"] is True
    assert ritiro["taken"] == [] and ritiro["bytes_taken"] == 0
    assert sorted(ritiro["already_here"]) == sorted([_ref(FOTO), _ref(MODELLO)])
    assert ritiro["stamps"]["taken"] == 0
    assert not delivery.document_changed(ritiro["room"]["report"]), json.dumps(ritiro["room"]["report"])
    # e la spinta, stavolta con la stanza qui, non ha niente da mandare
    assert secondo["done"] is True and secondo["sent"] == []


def test_solo_il_grafo_porta_la_stanza_e_lascia_i_byte_in_viaggio(coppia):
    _gemella(coppia)
    ritiro = _giro(coppia, mode="graph")["pull"]
    assert ritiro["done"] is True and ritiro["taken"] == [] and len(ritiro["in_transit"]) == 2
    with coppia["campo"].attivo():
        assert coppia["campo"].snapshots.get(STANZA) is not None
        assert coppia["campo"].homes.away(_ref(FOTO)), "segnato in viaggio, con la casa di là"
    assert sorted(_giro(coppia)["pull"]["taken"]) == sorted([_ref(FOTO), _ref(MODELLO)])


def test_la_spinta_riuscita_e_il_ritiro_fallito_restano_distinti(coppia):
    centro, campo = coppia["centro"], coppia["campo"]
    _gemella(coppia)
    _giro(coppia)
    # sul campo una foto nuova; al centro un modello nuovo per il campo
    with campo.attivo():
        nuova = campo.store.put(NUOVA, "image/jpeg")["ref"]
        doc = campo.snapshots.get(STANZA)
        doc["graphs"][STANZA]["nodes"] += _documento(nuova, extra="c")["graphs"][STANZA]["nodes"][1:]
        campo.snapshots.put(STANZA, doc)
        campo.rooms.forget(STANZA)
    with centro.attivo():
        altro = centro.store.put(b"glTF altro modello" * 9, "model/gltf-binary")["ref"]
        centro.homes.record(altro, STANZA, CARLA)
        doc = centro.snapshots.get(STANZA)
        doc["graphs"][STANZA]["nodes"] += _documento(altro, extra="x")["graphs"][STANZA]["nodes"][1:]
        centro.snapshots.put(STANZA, doc)
        centro.rooms.forget(STANZA)
    coppia["rete"].rompi = lambda path, payload: (
        "the line dropped" if payload.get("step") == "bytes" else "")
    giro = _giro(coppia)
    assert giro["done"] is True and giro["sent"] == [nuova], "la spinta è riuscita"
    assert giro["pull"]["done"] is False and len(giro["pull"]["failed"]) == 1
    assert "the corpus and the room were NOT taken" in giro["pull"]["why"]
    with centro.attivo():
        assert centro.store.get(nuova) == NUOVA, "e quello che è salito resta su"
    coppia["rete"].rompi = None
    dopo = _giro(coppia)["pull"]
    assert dopo["done"] is True and dopo["taken"] == [altro], "riparte dalla differenza"


# ── la fine della campagna ───────────────────────────────────────────────────

def test_oltre_la_fine_campagna_il_gemellaggio_si_ferma_e_lo_dice(coppia, monkeypatch):
    centro, campo = coppia["centro"], coppia["campo"]
    _gemella(coppia)
    assert _giro(coppia)["pull"]["done"] is True
    with campo.attivo():
        busta = transfer.sealed("stratigraph-sync-ask", "campo", refs=[])
    giorni = (dt.date.fromisoformat(FINE) - dt.datetime.now(dt.timezone.utc).date()).days + 1
    _avanti(monkeypatch, giorni)
    with campo.attivo():
        c = coppia["c"]
        pari = c.get("/v1/admin/peers").json()
        assert pari[0]["twinning"]["ended"] is True
        assert f"ended on {FINE}" in pari[0]["twinning"]["why"]
        piano = c.get(f"/v1/rooms/{STANZA}/sync-plan?peer=centro").json()
        assert piano["peer_reached"] is False and f"ended on {FINE}" in piano["why"]
    giro = _giro(coppia)
    assert giro["peer_reached"] is False and f"ended on {FINE}" in giro["why"]
    with centro.attivo():
        porta = coppia["c"].post("/v1/sync/ask", json=busta)
        assert porta.status_code == 403
        assert f"the twinning of the field node «campo» ended on {FINE}" in porta.json()["detail"]
        assert coppia["c"].get("/v1/admin/twinning").json()["fields"][0]["state"] == "ended"


def test_un_biglietto_per_una_campagna_finita_non_si_emette_ne_si_accetta(coppia, monkeypatch):
    assert _emetti(coppia, campaign_ends="2020-01-01").status_code == 422
    e = _emetti(coppia).json()
    giorni = (dt.date.fromisoformat(FINE) - dt.datetime.now(dt.timezone.utc).date()).days + 1
    monkeypatch.setattr(twinning, "TICKET_DAYS", giorni + 7)
    _avanti(monkeypatch, giorni)
    # (il biglietto vale sette giorni: qui la sua scadenza si rifiuta prima)
    tardi = _accetta(coppia, e["ticket"], e["fingerprint"])
    assert tardi.status_code == 409 and "expired" in tardi.json()["detail"]


def test_un_nodo_fidato_a_mano_senza_biglietto_non_ritira_niente(coppia):
    centro, campo = coppia["centro"], coppia["campo"]
    with campo.attivo():
        chiave = transfer.public_b64()
        busta = transfer.sealed(delivery.PULL, "campo", step="plan", room=STANZA)
    with centro.attivo():
        transfer.trust("campo", chiave, by="prova")
        r = coppia["c"].post("/v1/sync/pull", json=busta)
    assert r.status_code == 403 and "holds no twinning ticket" in r.json()["detail"]
