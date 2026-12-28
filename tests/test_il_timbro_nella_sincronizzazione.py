"""Il timbro viaggia col registro fra campo e centro (MICRO-DTC5, 25 dic 2026).

Dal MICRO-DTC1 il timbro non è più un oggetto del bucket: la corsia dei byte non
lo porta. Qui si difende che lo porti la corsia del corpus:

* **byte identici** campo → centro e ritorno, con i depositi d'origine (chi,
  quando, stanza) e la strada `sync:<nodo>`;
* **mai fusi**: due timbri in contraddizione arrivano tutti e due;
* **prima dei byte**, e un timbro senza ancora il suo oggetto si accoglie;
* **solo quelli che servono**: rifare la consegna non aggiunge niente, e un
  deposito nuovo su un timbro già di là viaggia da solo;
* **ripresa** dopo una consegna interrotta, nei timbri e nei byte;
* **la firma**: una busta sbagliata non apre, e una sezione che non dice il
  vero non lascia niente;
* **il pari vecchio** nei due versi;
* **la descrizione** corrente vince la più recente nella fusione del registro,
  e la storia delle parole viaggia accanto ai timbri.

I due nodi sono lo stesso processo con store, registro, stanze e indice dei
timbri propri: `Nodo.attivo()` mette i suoi al posto di quelli dell'app. Il
trasporto è il VERO `peers.Transport`, con la sola chiamata HTTP (`_post`)
deviata sul client di prova dentro il nodo che riceve: le buste sono firmate
davvero e le porte sono quelle vere.
"""

from __future__ import annotations

import base64
import contextlib
import copy
import hashlib
import json

import pytest
from fastapi.testclient import TestClient

from app import asset_homes, delivery, files_index, peers, stamp_index, transfer
from app import main as main_module
from app import ws as ws_module
from app.access import InMemoryAclStore
from app.assets import InMemoryAssetStore
from app.corpus import InMemoryCorpusStore, ResidentCorpus
from app.rooms import RoomRegistry
from app.store import InMemoryRoomStore, InMemorySnapshotStore

ANNA = "0000-0002-1825-0097"
CARLA = "0000-0003-1415-9265"
STANZA = "scavo-campo"
FOTO = b"\xff\xd8\xff" + b"la parete nord " * 40
DEPOSITATO = "2026-12-20T10:00:00Z"


def _ref(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def _timbro(ref: str, kind: str = "photo", *, spazi: str = "  ") -> bytes:
    """Un timbro scritto a mano, con spazi e ordine suoi: deve tornare così.
    Due `kind` diversi sono due timbri che si contraddicono."""
    return ("{\n" + spazi + '"stamp": 1, "self": {"digest": "' + ref + '", "label": "Parete nord"},\n'
            + spazi + '"how": {"dtc_kind": "' + kind + '"},\n'
            + spazi + '"nota": "àèì — scritto a mano"\n}\n').encode("utf-8")


# ── due nodi in un processo ──────────────────────────────────────────────────

class Nodo:
    def __init__(self, nome: str):
        self.nome = nome
        self.store = InMemoryAssetStore()
        self.corpus = ResidentCorpus(InMemoryCorpusStore())
        self.snapshots = InMemorySnapshotStore()
        self.rooms = RoomRegistry(self.snapshots, InMemoryRoomStore())
        self.acl = InMemoryAclStore()
        self.index = stamp_index.InMemoryStampIndex()
        self.homes = asset_homes.InMemoryAssetHomes()
        self.files = files_index.InMemoryFilesIndex()

    _POSTI = ((main_module, "ASSET_STORE", "store"), (main_module, "RESIDENT", "corpus"),
              (ws_module, "SNAPSHOT_STORE", "snapshots"), (ws_module, "ROOMS", "rooms"),
              (ws_module, "ACL_STORE", "acl"), (stamp_index, "INDEX", "index"),
              (asset_homes, "ASSET_HOMES", "homes"), (files_index, "INDEX", "files"))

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

    # ── comodità di prova ──
    def timbra(self, raw: bytes, *, by: str = ANNA, room: str = STANZA,
               at: str = DEPOSITATO):
        with self.attivo():
            return stamp_index.dissolve(raw, room=room, who=by, via="upload", at=at)

    def timbri(self, ref: str):
        with self.attivo():
            return stamp_index.rehydrate(ref)

    def stanza(self, document: dict) -> None:
        with self.attivo():
            self.rooms.create(STANZA, title="Scavo", container_refs=[STANZA], created_by=ANNA)
            self.snapshots.put(STANZA, document)

    def documento(self) -> dict:
        return copy.deepcopy(self.snapshots.get(STANZA))


def _documento(*refs: str) -> dict:
    nodes = [{"id": "US1", "node_type": "US", "name": "US1",
              "data": {"created_by": CARLA, "created_at": "2026-12-20T10:00:00Z",
                       "modified_by": CARLA, "modified_at": "2026-12-20T10:00:00Z"}}]
    for i, r in enumerate(refs):
        nodes.append({"id": f"doc{i}", "node_type": "document", "name": f"foto {i}",
                      "data": {"checksum": r, "created_by": CARLA,
                               "created_at": "2026-12-20T10:05:00Z"}})
    return {"header": {"format": "em.json", "version": "1.0"},
            "graphs": {STANZA: {"graph_id": STANZA, "name": "Scavo", "nodes": nodes,
                                "edges": []}},
            "active_graph_id": STANZA}


class Rete:
    """Il filo fra i nodi: il `_post` di `peers` va sul client di prova dentro
    il nodo che riceve. `vecchi` sono i nodi che non conoscono la sezione dei
    timbri (si comportano come il codice di prima del 25 dic 2026)."""

    def __init__(self, monkeypatch, *nodi: Nodo):
        self.client = TestClient(main_module.app)
        self.nodi = {n.nome: n for n in nodi}
        self.vecchi: set = set()
        self.chiamate: list = []
        self.rompi = None          # funzione (path, payload) -> perché, o None
        for n in nodi:
            transfer.trust(n.nome, transfer.public_b64(), by="prova")
            peers.remember(n.nome, f"http://{n.nome}.invalid/em", by="prova")
        monkeypatch.setattr(peers, "_post", self._post)
        monkeypatch.setattr(peers, "_stream_request", self._stream)

    def _stream(self, where, path, context, method, headers, chunks, length, *,
                silence, answer_wait):
        """La strada dei file a pezzi (28 dic 2026): la domanda dell'offset e i
        pezzi, sullo stesso filo. Un nodo `vecchio` non conosce la domanda (404),
        come il codice di prima del 28 dic: il file gli va intero."""
        data = b"".join(chunks)
        nome = where.split("//", 1)[1].split(".", 1)[0]
        nodo = self.nodi[nome]
        if path == "/v1/sync/bytes":
            payload = json.loads(base64.b64decode(headers[delivery.ENVELOPE_HEADER]))
        else:
            payload = json.loads(data)
        self.chiamate.append((nome, path, sorted(k for k in payload if k in (
            "section", "stamps", "words", "refs"))))
        if self.rompi is not None:
            why = self.rompi(path, payload)
            if why:
                return 0, {}, b"", why
        if nome in self.vecchi and path == "/v1/sync/bytes/offset":
            return 404, {}, b'{"detail": "Not Found"}', ""
        with nodo.attivo():
            r = self.client.request(method, path, content=data, headers=headers)
        return r.status_code, {k.lower(): v for k, v in r.headers.items()}, r.content, ""

    def _post(self, where, path, context, data, headers, timeout):
        nome = where.split("//", 1)[1].split(".", 1)[0]
        nodo = self.nodi[nome]
        if path == "/v1/sync/bytes":
            payload = json.loads(base64.b64decode(headers[delivery.ENVELOPE_HEADER]))
        else:
            payload = json.loads(data)
        self.chiamate.append((nome, path, sorted(k for k in payload if k in (
            "section", "stamps", "words", "refs"))))
        if self.rompi is not None:
            why = self.rompi(path, payload)
            if why:
                return {}, why
        if nome in self.vecchi:
            if path == "/v1/sync/corpus" and "section" not in payload:
                return {}, f"{where} answered 400: expected a corpus section with `nodes`"
        with nodo.attivo():
            if path == "/v1/sync/bytes":
                r = self.client.post(path, content=data, headers=headers)
            elif nome in self.vecchi and path == "/v1/sync/corpus":
                r = self._vecchia_porta_del_corpus(json.loads(data))
            else:
                r = self.client.post(path, json=json.loads(data))
        if isinstance(r, tuple):
            return r
        if r.status_code != 200:
            return {}, f"{where} answered {r.status_code}: {r.json().get('detail')}"
        answer = r.json()
        if nome in self.vecchi and path == "/v1/sync/ask":
            answer.pop("stamps", None)
            answer.pop("words", None)
        return answer, ""

    def _vecchia_porta_del_corpus(self, envelope):
        """La porta del corpus di prima: fonde il registro, ignora il resto."""
        good, why, payload = transfer.opened(envelope, delivery.CORPUS)
        if not good:
            return {}, why
        report, version = main_module.RESIDENT.merge(payload["section"], author=None)
        return {"report": report, "version": version}, ""


def consegna(da: Nodo, a: Nodo, document: dict = None):
    with da.attivo():
        doc = document if document is not None else da.documento()
        return delivery.drive(main_module._LocalSource(STANZA, doc),
                              peers.Transport(a.nome, sender=da.nome), room_id=STANZA)


@pytest.fixture()
def due(monkeypatch):
    for name in list(transfer.trusted()):
        transfer.distrust(name)
    for name in list(peers.all()):
        peers.forget(name)
    campo, centro = Nodo("campo"), Nodo("centro")
    rete = Rete(monkeypatch, campo, centro)
    ref = campo.store.put(FOTO, "image/jpeg")["ref"]
    campo.stanza(_documento(ref))
    yield campo, centro, rete, ref
    for name in list(transfer.trusted()):
        transfer.distrust(name)
    for name in list(peers.all()):
        peers.forget(name)


# ── campo → centro e ritorno ─────────────────────────────────────────────────

def test_campo_centro_e_ritorno_byte_identici_e_i_depositi_d_origine(due, monkeypatch):
    campo, centro, rete, ref = due
    raw = _timbro(ref)
    campo.timbra(raw)

    andata = consegna(campo, centro)
    assert andata["done"] is True, andata
    assert andata["stamps"]["offered"] == 1 and andata["stamps"]["sent"] == 1
    arrivati = centro.timbri(ref)
    assert len(arrivati) == 1 and arrivati[0]["raw"] == raw, "i byte, non una riscrittura"
    (dep,) = arrivati[0]["deposits"]
    # MICRO-DTC7: e la strada d'origine, conservata
    assert dep == {"room": STANZA, "by": ANNA, "at": DEPOSITATO, "via": "sync:campo",
                   "origin_via": "upload"}

    # l'ordine: i timbri partono PRIMA dei byte, il registro dopo
    percorsi = [p for _n, p, _k in rete.chiamate]
    primo_corpus = percorsi.index("/v1/sync/corpus")
    assert primo_corpus < percorsi.index("/v1/sync/bytes")
    assert rete.chiamate[primo_corpus][2] == ["stamps", "words"]

    # ritorno al campo: c'è già tutto, non si manda niente
    ritorno = consegna(centro, campo)
    assert ritorno["done"] is True, ritorno
    assert ritorno["stamps"] == {**ritorno["stamps"], "offered": 1, "sent": 0,
                                 "already_there": 1}
    (tornato,) = campo.timbri(ref)
    assert tornato["raw"] == raw and len(tornato["deposits"]) == 1

    # un terzo nodo, nuovo, riceve dal centro: byte identici, depositi d'origine
    terzo = Nodo("campo-b")
    rete.nodi["campo-b"] = terzo
    transfer.trust("campo-b", transfer.public_b64(), by="prova")
    peers.remember("campo-b", "http://campo-b.invalid/em", by="prova")
    verso_terzo = consegna(centro, terzo)
    assert verso_terzo["done"] is True, verso_terzo
    (al_terzo,) = terzo.timbri(ref)
    assert al_terzo["raw"] == raw
    assert al_terzo["deposits"] == [{"room": STANZA, "by": ANNA, "at": DEPOSITATO,
                                     "via": "sync:centro", "origin_via": "upload"}]
    # …e al ritorno il campo tiene la sua, com'era
    assert tornato["deposits"][0]["via"] == tornato["deposits"][0]["origin_via"] == "upload"


def test_rifare_la_consegna_non_aggiunge_niente_e_un_deposito_nuovo_viaggia(due):
    campo, centro, rete, ref = due
    raw = _timbro(ref)
    campo.timbra(raw)
    assert consegna(campo, centro)["stamps"]["sent"] == 1
    prima = centro.index.count()
    di_nuovo = consegna(campo, centro)
    assert di_nuovo["stamps"]["sent"] == 0 and di_nuovo["stamps"]["already_there"] == 1
    assert centro.index.count() == prima
    assert not any(k == ["stamps", "words"] for _n, p, k in rete.chiamate[-6:]
                   if p == "/v1/sync/corpus"), "nessuna busta di timbri se non serve"

    # CARLA deposita lo stesso timbro sul campo da un'altra stanza: il timbro è
    # già al centro, il deposito no — e viaggia
    campo.timbra(raw, by=CARLA, room="altra-stanza", at="2026-12-22T08:00:00Z")
    terzo_giro = consegna(campo, centro)
    assert terzo_giro["stamps"]["sent"] == 1
    (al_centro,) = centro.timbri(ref)
    assert {(d["room"], d["by"]) for d in al_centro["deposits"]} == {
        (STANZA, ANNA), ("altra-stanza", CARLA)}
    assert centro.index.count() == {"stamps": 1, "deposits": 2}


def test_due_timbri_in_contraddizione_arrivano_tutti_e_due(due):
    campo, centro, rete, ref = due
    a, b = _timbro(ref, "photo"), _timbro(ref, "download", spazi="\t")
    campo.timbra(a)
    campo.timbra(b, by=CARLA, at="2026-12-21T10:00:00Z")
    report = consegna(campo, centro)
    assert report["stamps"]["sent"] == 2
    arrivati = centro.timbri(ref)
    assert [e["raw"] for e in arrivati] == [a, b], "mai fusi, nell'ordine del primo deposito"
    with centro.attivo():
        agree, disagreements = stamp_index.agreement(arrivati)
    assert agree is False


def test_un_timbro_senza_ancora_il_suo_oggetto_si_accoglie_e_aspetta(due):
    campo, centro, rete, ref = due
    raw = _timbro(ref)
    campo.timbra(raw)
    # la linea cade al primo byte: i timbri sono già passati, i byte no
    rete.rompi = lambda path, payload: "the line dropped" if path == "/v1/sync/bytes" else ""
    primo = consegna(campo, centro)
    assert primo["done"] is False and primo["stamps"]["sent"] == 1
    assert centro.store.head(ref) is None
    assert centro.timbri(ref)[0]["raw"] == raw, "il timbro è arrivato prima del suo oggetto"
    assert centro.snapshots.get(STANZA) is None, "e la stanza no"

    # ripresa: i timbri non si rimandano, i byte sì
    rete.rompi = None
    secondo = consegna(campo, centro)
    assert secondo["done"] is True
    assert secondo["stamps"]["sent"] == 0 and secondo["stamps"]["already_there"] == 1
    assert centro.store.get(ref) == FOTO


def test_una_consegna_di_timbri_interrotta_riprende_dalla_differenza(due, monkeypatch):
    campo, centro, rete, ref = due
    monkeypatch.setattr(delivery, "STAMPS_PER_ENVELOPE", 1)
    tre = [_timbro(ref, lic) for lic in ("photo", "download", "scan")]
    for i, raw in enumerate(tre):
        campo.timbra(raw, at=f"2026-12-2{i}T10:00:00Z")
    buste = {"n": 0}

    def cade_alla_seconda(path, payload):
        if path == "/v1/sync/corpus" and "stamps" in payload:
            buste["n"] += 1
            if buste["n"] == 2:
                return "the line dropped"
        return ""

    rete.rompi = cade_alla_seconda
    primo = consegna(campo, centro)
    assert primo["done"] is False and primo["stamps"]["sent"] == 1
    assert "stamps were refused" in primo["why"]
    assert not any(p == "/v1/sync/bytes" for _n, p, _k in rete.chiamate), \
        "un gradino che non riesce ferma i successivi"
    assert len(centro.timbri(ref)) == 1

    rete.rompi = None
    secondo = consegna(campo, centro)
    assert secondo["done"] is True
    assert secondo["stamps"]["already_there"] == 1 and secondo["stamps"]["sent"] == 2
    assert [e["raw"] for e in centro.timbri(ref)] == tre


# ── la firma e la verità della sezione ───────────────────────────────────────

def test_la_busta_sbagliata_non_apre_e_la_sezione_falsa_non_lascia_niente(due):
    campo, centro, rete, ref = due
    raw = _timbro(ref)
    rec = {"digest": ref, "stamp_sha256": hashlib.sha256(raw).hexdigest(),
           "covers": "artifact", "raw": base64.b64encode(raw).decode(),
           "deposits": [{"room": STANZA, "by": ANNA, "at": DEPOSITATO, "via": "upload"}]}
    client = rete.client
    with centro.attivo():
        # la parola di un'altra porta
        busta = transfer.sealed(delivery.ROOM, "campo", stamps=[rec], words={}, room=STANZA)
        assert client.post("/v1/sync/corpus", json=busta).status_code == 403
        # una busta firmata e poi toccata
        busta = transfer.sealed(delivery.CORPUS, "campo", stamps=[rec], words={}, room=STANZA)
        toccata = copy.deepcopy(busta)
        toccata_rec = dict(rec, deposits=[{"room": STANZA, "by": CARLA, "at": DEPOSITATO}])
        _riscrivi_payload(toccata, stamps=[toccata_rec])
        assert client.post("/v1/sync/corpus", json=toccata).status_code == 403
        # uno sconosciuto
        estranea = transfer.sealed(delivery.CORPUS, "nessuno", stamps=[rec], words={},
                                   room=STANZA)
        assert client.post("/v1/sync/corpus", json=estranea).status_code == 403
        assert stamp_index.rehydrate(ref) == []

        # firmata bene, ma la sezione mente: un timbro giusto e uno che non è
        # lo sha256 dichiarato → niente entra, nemmeno quello giusto
        falso = dict(rec, raw=base64.b64encode(raw + b" ").decode())
        r = client.post("/v1/sync/corpus", json=transfer.sealed(
            delivery.CORPUS, "campo", stamps=[rec, falso], words={}, room=STANZA))
        assert r.status_code == 422 and "nothing was filed" in r.json()["detail"]
        assert stamp_index.rehydrate(ref) == []
        # …o parla di un altro file
        altro = dict(rec, digest=_ref(b"altro"))
        r = client.post("/v1/sync/corpus", json=transfer.sealed(
            delivery.CORPUS, "campo", stamps=[altro], words={}, room=STANZA))
        assert r.status_code == 422 and stamp_index.rehydrate(ref) == []

        # e la busta buona entra
        r = client.post("/v1/sync/corpus", json=transfer.sealed(
            delivery.CORPUS, "campo", stamps=[rec], words={}, room=STANZA))
        assert r.status_code == 200 and r.json()["stamps"]["created"] == 1
        assert stamp_index.rehydrate(ref)[0]["raw"] == raw


def _riscrivi_payload(envelope: dict, **fields) -> None:
    """Cambia il contenuto di una busta firmata senza rifirmarla."""
    for key in ("payload", "body", "content"):
        if isinstance(envelope.get(key), dict):
            envelope[key].update(fields)
            return
    envelope.update(fields)


# ── il pari vecchio, nei due versi ───────────────────────────────────────────

def test_verso_un_pari_vecchio_la_consegna_riesce_e_i_timbri_restano_a_casa(due):
    campo, centro, rete, ref = due
    campo.timbra(_timbro(ref))
    campo.timbra(_timbro(ref, "download"), by=CARLA)
    rete.vecchi.add("centro")
    report = consegna(campo, centro)
    assert report["done"] is True, report
    assert report["stamps"]["left_home"] == 2 and report["stamps"]["sent"] == 0
    assert "stayed home" in report["stamps"]["why"]
    assert centro.store.get(ref) == FOTO and centro.snapshots.get(STANZA) is not None
    assert centro.timbri(ref) == []
    assert not any(p == "/v1/sync/corpus" and "stamps" in k for _n, p, k in rete.chiamate), \
        "a un pari vecchio non si manda una busta che non sa aprire"


def test_da_un_pari_vecchio_il_timbro_si_prende_dal_bucket_come_la_migrazione(due):
    campo, centro, rete, ref = due
    # il campo «vecchio»: il timbro è un oggetto del bucket, il legame sta nel
    # registro, e la sorgente non sa dare timbri dall'indice
    raw = b'{"self":{"digest":"' + ref.encode() + b'"},"rights":{"license":"CC-BY-4.0"}}'
    stamp_ref = campo.store.put(raw, "application/json")["ref"]
    with campo.attivo():
        campo.corpus.append("resource", {"checksum": ref}, author=ANNA)
        reg = campo.corpus.read()
        for n in reg["nodes"]:
            if (n.get("data") or {}).get("checksum") == ref:
                n["data"]["dtc_stamp"] = stamp_ref
        campo.corpus.store.put(reg)

    class FonteVecchia(main_module._LocalSource):
        stamps_for = None
        words_for = None

        def inventory(self):
            from app import reconcile
            return reconcile.inventory([ref, stamp_ref], main_module.ASSET_STORE.head)

    with campo.attivo():
        report = delivery.drive(FonteVecchia(STANZA, campo.documento()),
                                peers.Transport("centro", sender="campo"), room_id=STANZA)
    assert report["done"] is True, report
    assert report["corpus"]["nodes"] >= 1
    (arrivato,) = centro.timbri(ref)
    assert arrivato["raw"] == raw
    assert arrivato["deposits"][0]["via"] == "sync:campo"
    assert arrivato["deposits"][0]["room"] == STANZA, "la casa dell'oggetto timbro"
    # e di nuovo: niente si aggiunge
    with campo.attivo():
        delivery.drive(FonteVecchia(STANZA, campo.documento()),
                       peers.Transport("centro", sender="campo"), room_id=STANZA)
    assert centro.index.count() == {"stamps": 1, "deposits": 1}


# ── la descrizione corrente e la sua storia ──────────────────────────────────

def test_la_descrizione_piu_recente_vince_e_la_storia_viaggia(due):
    campo, centro, rete, ref = due
    from app import objects
    with campo.attivo():
        campo.corpus.append("resource", {"checksum": ref}, author=ANNA)
    assert consegna(campo, centro)["done"] is True

    def descrivi(nodo, chi, testo, quando):
        with nodo.attivo():
            report, _ = nodo.corpus.append("description", {
                "checksum": ref, "name": testo, "description": testo, "at": quando},
                author=chi)
            objects._note_words(ref, report, chi, via="act")

    descrivi(centro, CARLA, "detto al centro", "2026-12-25T10:00:00Z")
    descrivi(campo, ANNA, "detto sul campo, dopo", "2026-12-25T11:00:00Z")
    assert consegna(campo, centro)["done"] is True

    def parole(nodo):
        node = next(n for n in nodo.corpus.read()["nodes"]
                    if (n.get("data") or {}).get("checksum") == ref)
        return node.get("name"), (node.get("data") or {}).get("description")

    assert parole(centro) == ("detto sul campo, dopo", "detto sul campo, dopo")
    storia = centro.index.descriptions(stamp_index.hex_of(ref))
    assert [(e["by"], e["after"]["description"]) for e in storia] == [
        (CARLA, "detto al centro"), (ANNA, "detto sul campo, dopo")], \
        "la voce del centro resta, quella del campo arriva"
    assert storia[1]["arrived_via"] == "sync:campo"

    # una più vecchia che arriva dopo non vince
    descrivi(centro, CARLA, "ancora più nuovo, al centro", "2026-12-25T12:00:00Z")
    descrivi(campo, ANNA, "più vecchio, dal campo", "2026-12-25T11:30:00Z")
    assert consegna(campo, centro)["done"] is True
    assert parole(centro)[1] == "ancora più nuovo, al centro"
    assert len(centro.index.descriptions(stamp_index.hex_of(ref))) == 4, \
        "chi ha perso resta nella storia"

    # rifare la consegna non duplica la storia, e nemmeno il ritorno
    consegna(campo, centro)
    assert len(centro.index.descriptions(stamp_index.hex_of(ref))) == 4
    centro_doc = centro.documento()
    with centro.attivo():
        delivery.drive(main_module._LocalSource(STANZA, centro_doc),
                       peers.Transport("campo", sender="centro"), room_id=STANZA)
    assert len(campo.index.descriptions(stamp_index.hex_of(ref))) == 4
