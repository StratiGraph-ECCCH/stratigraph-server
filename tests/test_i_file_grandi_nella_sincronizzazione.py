"""I file grandi nella sincronizzazione: a flusso, a pezzi, ripresi dentro il file (28 dic 2026).

MICRO «i file grandi nella sincronizzazione». Che cosa si difende qui:

* **le due porte nuove** (`POST /v1/sync/bytes/offset`, `PATCH /v1/sync/bytes`)
  imitano gli upload riprendibili della stanza: l'offset è la lunghezza del
  mezzo file, un pezzo fuori posto è 409 con l'offset vero, oltre la dimensione
  413, alla fine lo sha256 — e se non torna 422 e il mezzo file si scarta;
* **ciascuna con la sua parola**: una busta del file intero non apre il pezzo, e
  un pari vecchio non scambia un pezzo per un file;
* **il mittente non tiene mai il file intero**: legge a fette (`read_range`) e
  le scrive sul filo, attraverso un server HTTP VERO (uvicorn in un thread),
  perché è il trasporto `http.client` che si prova;
* **la linea tagliata a metà** lascia di là i byte arrivati, e il giro dopo
  riparte da lì (`resumed_from`) e finisce con l'hash che torna;
* **il silenzio, non la durata**: un pari che non risponde per N secondi è una
  linea caduta, detta con una frase;
* **un pari vecchio** (404 alla domanda) riceve il file intero a flusso dalla
  porta di sempre, che verifica il digest; un pari vecchio che riceve un pezzo
  (405) fa fallire con una frase, senza scrivere niente;
* **i mezzi file** si tengono `EM_SYNC_PARTIAL_DAYS` giorni e li pulisce il
  ricevente stesso, alle porte.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import socket
import threading
import time

import pytest
from fastapi.testclient import TestClient

from app import delivery, main as main_module, peers, transfer, uploads
from app import ws as ws_module
from app.access import InMemoryAclStore
from app.assets import DirectoryAssetStore, InMemoryAssetStore
from app.corpus import InMemoryCorpusStore, ResidentCorpus
from app.rooms import RoomRegistry
from app.store import InMemoryRoomStore, InMemorySnapshotStore

STANZA = "scavo-grande"
MITTENTE = "nodo-mittente"


def _ref(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def _hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _dati(n: int, seme: int = 7) -> bytes:
    """Byte che non si ripetono a ogni pezzo: un errore di offset cambia l'hash."""
    out = bytearray()
    blocco = hashlib.sha256(bytes([seme])).digest()
    while len(out) < n:
        blocco = hashlib.sha256(blocco).digest()
        out += blocco
    return bytes(out[:n])


@pytest.fixture()
def ricevente(monkeypatch, tmp_path):
    store = DirectoryAssetStore(str(tmp_path / "store"))
    snapshots = InMemorySnapshotStore()
    monkeypatch.setattr(main_module, "ASSET_STORE", store)
    monkeypatch.setattr(main_module, "RESIDENT", ResidentCorpus(InMemoryCorpusStore()))
    monkeypatch.setattr(ws_module, "SNAPSHOT_STORE", snapshots)
    monkeypatch.setattr(ws_module, "ROOMS", RoomRegistry(snapshots, InMemoryRoomStore()))
    monkeypatch.setattr(ws_module, "ACL_STORE", InMemoryAclStore())
    partials = uploads.SyncPartials(tmp_path / "uploads")
    monkeypatch.setattr(uploads, "SYNC_PARTIALS", partials)
    monkeypatch.setattr(uploads, "SESSIONS", uploads.UploadSessions(tmp_path / "uploads"))
    for name in list(transfer.trusted()):
        transfer.distrust(name)
    for name in list(peers.all()):
        peers.forget(name)
    transfer.trust(MITTENTE, transfer.public_b64(), by="prova")
    return {"store": store, "partials": partials}


def _busta(fmt: str, ref: str, size: int, **campi) -> dict:
    return transfer.sealed(fmt, MITTENTE, room=STANZA, ref=ref, size=size,
                           media_type="application/octet-stream", **campi)


def _testa(fmt: str, ref: str, size: int, **campi) -> dict:
    env = _busta(fmt, ref, size, **campi)
    return {delivery.ENVELOPE_HEADER: base64.b64encode(json.dumps(env).encode()).decode()}


# ── le porte, una per una ────────────────────────────────────────────────────

def test_la_domanda_dice_zero_poi_quanto_e_arrivato_poi_held(ricevente):
    client = TestClient(main_module.app)
    data = _dati(3000)
    ref = _ref(data)
    q = lambda: client.post("/v1/sync/bytes/offset",  # noqa: E731
                            json=_busta(delivery.BYTES_AT, ref, len(data))).json()
    assert q()["offset"] == 0 and q()["held"] is False
    r = client.patch("/v1/sync/bytes", headers=_testa(delivery.BYTES_PIECE, ref, len(data),
                                                      offset=0), content=data[:1000])
    assert r.status_code == 200 and r.json()["offset"] == 1000 and r.json()["complete"] is False
    assert q()["offset"] == 1000
    r = client.patch("/v1/sync/bytes", headers=_testa(delivery.BYTES_PIECE, ref, len(data),
                                                      offset=1000), content=data[1000:])
    assert r.status_code == 200 and r.json()["stored"] is True and r.json()["complete"] is True
    assert ricevente["store"].get(ref) == data
    assert q()["held"] is True
    assert ricevente["partials"].listing() == [], "il mezzo file se ne va quando il file c'è"


def test_un_pezzo_fuori_posto_e_409_con_l_offset_vero(ricevente):
    client = TestClient(main_module.app)
    data = _dati(2000)
    ref = _ref(data)
    client.patch("/v1/sync/bytes", headers=_testa(delivery.BYTES_PIECE, ref, len(data),
                                                  offset=0), content=data[:700])
    r = client.patch("/v1/sync/bytes", headers=_testa(delivery.BYTES_PIECE, ref, len(data),
                                                      offset=500), content=data[500:])
    assert r.status_code == 409
    assert r.json()["offset"] == 700 and r.headers["Upload-Offset"] == "700"
    assert ricevente["store"].head(ref) is None


def test_oltre_la_dimensione_e_413_e_niente_oltre_tocca_il_disco(ricevente):
    client = TestClient(main_module.app)
    data = _dati(1000)
    ref = _ref(data)
    r = client.patch("/v1/sync/bytes", headers=_testa(delivery.BYTES_PIECE, ref, len(data),
                                                      offset=0), content=data + b"in piu")
    assert r.status_code == 413 and r.json()["offset"] == 1000


def test_un_file_che_non_e_il_digest_si_scarta_alla_fine(ricevente):
    client = TestClient(main_module.app)
    data = _dati(2000)
    ref = _ref(data)
    falso = data[:1500] + b"X" * 500
    client.patch("/v1/sync/bytes", headers=_testa(delivery.BYTES_PIECE, ref, len(data),
                                                  offset=0), content=falso[:1000])
    r = client.patch("/v1/sync/bytes", headers=_testa(delivery.BYTES_PIECE, ref, len(data),
                                                      offset=1000), content=falso[1000:])
    assert r.status_code == 422 and "discarded" in r.json()["detail"]
    assert ricevente["store"].head(ref) is None
    assert ricevente["partials"].listing() == [], "finirlo finirebbe la cosa sbagliata"
    q = client.post("/v1/sync/bytes/offset", json=_busta(delivery.BYTES_AT, ref, len(data)))
    assert q.json()["offset"] == 0


def test_ogni_porta_la_sua_parola_e_upload_offset_deve_dire_lo_stesso(ricevente):
    client = TestClient(main_module.app)
    data = _dati(500)
    ref = _ref(data)
    # la busta del file intero non apre il pezzo, e il pezzo non apre il file intero
    assert client.patch("/v1/sync/bytes", headers=_testa(delivery.BYTES, ref, len(data), offset=0),
                        content=data).status_code == 403
    assert client.post("/v1/sync/bytes", headers=_testa(delivery.BYTES_PIECE, ref, len(data),
                                                        offset=0), content=data).status_code == 403
    assert client.post("/v1/sync/bytes/offset",
                       json=_busta(delivery.BYTES, ref, len(data))).status_code == 403
    testa = _testa(delivery.BYTES_PIECE, ref, len(data), offset=0)
    testa["Upload-Offset"] = "10"
    assert client.patch("/v1/sync/bytes", headers=testa, content=data).status_code == 400
    transfer.distrust(MITTENTE)
    assert client.patch("/v1/sync/bytes", headers=_testa(delivery.BYTES_PIECE, ref, len(data),
                                                         offset=0), content=data).status_code == 403
    assert ricevente["store"].head(ref) is None


def test_un_mezzo_file_con_un_altra_dimensione_non_e_l_inizio_di_questo(ricevente):
    client = TestClient(main_module.app)
    data = _dati(2000)
    ref = _ref(data)
    client.patch("/v1/sync/bytes", headers=_testa(delivery.BYTES_PIECE, ref, len(data),
                                                  offset=0), content=data[:800])
    q = client.post("/v1/sync/bytes/offset", json=_busta(delivery.BYTES_AT, ref, 9999))
    assert q.json()["offset"] == 0


def test_i_mezzi_file_vecchi_li_pulisce_il_ricevente_alle_porte(ricevente, monkeypatch):
    # sette giorni sono la finestra dell'istituzionale (e di un nodo che non
    # dichiara il tipo): il campo ne tiene meno, in test_il_mezzo_file_sul_nodo_da_campo
    monkeypatch.delenv("EM_NODE_KIND", raising=False)
    monkeypatch.delenv("EM_NODE_PROFILE", raising=False)
    monkeypatch.delenv("EM_SYNC_PARTIAL_DAYS", raising=False)
    client = TestClient(main_module.app)
    data = _dati(2000)
    ref = _ref(data)
    client.patch("/v1/sync/bytes", headers=_testa(delivery.BYTES_PIECE, ref, len(data),
                                                  offset=0), content=data[:800])
    part = ricevente["partials"].part(_hex(data))
    otto_giorni_fa = time.time() - 8 * 86400
    os.utime(part, (otto_giorni_fa, otto_giorni_fa))
    altro = _dati(100, seme=9)
    q = client.post("/v1/sync/bytes/offset", json=_busta(delivery.BYTES_AT, _ref(altro), 100))
    assert q.json()["keeps_days"] == 7.0
    assert not part.exists(), "più vecchio di sette giorni: via, alla prima domanda"
    # e il tempo si dichiara
    monkeypatch.setenv("EM_SYNC_PARTIAL_DAYS", "10")
    client.patch("/v1/sync/bytes", headers=_testa(delivery.BYTES_PIECE, ref, len(data),
                                                  offset=0), content=data[:800])
    os.utime(part, (otto_giorni_fa, otto_giorni_fa))
    q = client.post("/v1/sync/bytes/offset", json=_busta(delivery.BYTES_AT, ref, len(data)))
    assert q.json()["offset"] == 800 and q.json()["keeps_days"] == 10.0


def test_il_file_intero_di_sempre_resta_accolto(ricevente):
    """Un mittente vecchio (dev181) manda il file intero alla porta di sempre."""
    client = TestClient(main_module.app)
    data = _dati(4000)
    ref = _ref(data)
    r = client.post("/v1/sync/bytes", headers=_testa(delivery.BYTES, ref, len(data)), content=data)
    assert r.status_code == 200 and r.json()["stored"] is True


# ── il trasporto vero, contro un server vero ─────────────────────────────────

def _porta_libera() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class _Server:
    def __init__(self, app):
        import uvicorn
        self.port = _porta_libera()
        self.server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=self.port,
                                                    log_level="warning", lifespan="off"))
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    def __enter__(self):
        self.thread.start()
        for _ in range(200):
            if self.server.started:
                return self
            time.sleep(0.02)
        raise RuntimeError("uvicorn did not start")

    def __exit__(self, *exc):
        self.server.should_exit = True
        self.thread.join(timeout=10)


@pytest.fixture()
def pari(ricevente):
    with _Server(main_module.app) as srv:
        transfer.trust("il-pari", transfer.public_b64(), by="prova")
        peers.remember("il-pari", f"http://127.0.0.1:{srv.port}", by="prova")
        yield srv


class _Fonte:
    """La casa dei byte di chi manda: conta le letture e la fetta più grande."""

    def __init__(self, data: bytes, rompi_dopo: int = 0):
        self.data = data
        self.letture = 0
        self.fetta_max = 0
        self.letti = 0
        self.rompi_dopo = rompi_dopo

    def read_range(self, start: int, length: int) -> bytes:
        if self.rompi_dopo and self.letti >= self.rompi_dopo:
            raise ConnectionResetError("la linea è caduta")
        self.letture += 1
        piece = self.data[start:start + length]
        self.fetta_max = max(self.fetta_max, len(piece))
        self.letti += len(piece)
        return piece


def test_send_file_a_pezzi_legge_a_fette_e_l_hash_torna(pari, ricevente):
    data = _dati(1_000_000)
    ref = _ref(data)
    fonte = _Fonte(data)
    via = peers.Transport("il-pari", sender=MITTENTE)
    out, why = via.send_file(room_id=STANZA, ref=ref, size=len(data), media_type="x/y",
                             reader=fonte.read_range, piece=300_000, slice_size=64_000)
    assert why == "", why
    assert out["stored"] is True and out["arrived"] == len(data) and out["resumed_from"] is None
    assert out["bytes_moved"] == len(data)
    assert fonte.fetta_max <= 64_000, "mai più di una fetta in mano"
    assert ricevente["store"].get(ref) == data
    # di nuovo: niente da mandare
    out, why = via.send_file(room_id=STANZA, ref=ref, size=len(data), media_type="x/y",
                             reader=fonte.read_range, piece=300_000, slice_size=64_000)
    assert why == "" and out["stored"] is False and out["bytes_moved"] == 0


def test_la_linea_tagliata_a_meta_riprende_dall_offset(pari, ricevente):
    data = _dati(1_000_000)
    ref = _ref(data)
    via = peers.Transport("il-pari", sender=MITTENTE)
    # la fonte smette a 450 000 byte, a metà del secondo pezzo: il primo pezzo
    # è confermato, del secondo arriva quello che il filo ha portato
    rotta = _Fonte(data, rompi_dopo=450_000)
    out, why = via.send_file(room_id=STANZA, ref=ref, size=len(data), media_type="x/y",
                             reader=rotta.read_range, piece=300_000, slice_size=50_000)
    assert why, "una linea caduta è una frase"
    assert out["stored"] is False and out["arrived"] >= 300_000
    assert ricevente["store"].head(ref) is None
    # il ricevente si accorge del taglio un attimo dopo: si misura quando ha
    # lasciato il mezzo file
    for _ in range(250):
        if _hex(data) not in ricevente["partials"]._busy:
            break
        time.sleep(0.02)
    tenuti = ricevente["partials"].offset(_hex(data), len(data))
    assert 300_000 <= tenuti <= 450_000
    # il giro dopo chiede dove è arrivato, e riparte da lì
    fonte = _Fonte(data)
    out, why = via.send_file(room_id=STANZA, ref=ref, size=len(data), media_type="x/y",
                             reader=fonte.read_range, piece=300_000, slice_size=50_000)
    assert why == "", why
    assert out["resumed_from"] == tenuti and out["stored"] is True
    assert out["bytes_moved"] == len(data) - tenuti
    assert fonte.letti == len(data) - tenuti, "riletto solo quello che mancava"
    assert ricevente["store"].get(ref) == data, "l'hash torna"


def test_il_guidatore_scrive_nel_resoconto_quanto_e_arrivato_e_da_dove(pari, ricevente,
                                                                         monkeypatch):
    monkeypatch.setattr(delivery, "LARGE", 100_000)
    monkeypatch.setattr(peers, "PIECE", 200_000)
    monkeypatch.setattr(peers, "READ_SLICE", 32_000)
    grande = _dati(700_000)
    piccolo = _dati(5_000, seme=3)

    class Fonte:
        def __init__(self, rompi=0):
            self.store = InMemoryAssetStore()
            self.refs = [self.store.put(grande, "x/y")["ref"], self.store.put(piccolo, "x/z")["ref"]]
            self.rompi = rompi
            self.letti = 0

        def inventory(self):
            from app import reconcile
            return reconcile.inventory(self.refs, self.store.head)

        def read(self, ref):
            raise AssertionError("il file intero non si legge mai")

        def read_range(self, ref, start, length):
            if self.rompi and ref == self.refs[0] and start >= self.rompi:
                raise ConnectionResetError("la linea è caduta")
            return self.store.read_range(ref, start, length)

        def corpus_slice(self, refs):
            return {"nodes": []}

        def room_record(self):
            return {"room": STANZA, "title": "Scavo", "container_refs": [STANZA],
                    "created_by": None, "acl": {"owner": None, "members": {}},
                    "document": {"graphs": {}}}

    via = peers.Transport("il-pari", sender=MITTENTE)
    primo = delivery.drive(Fonte(rompi=400_000), via, room_id=STANZA)
    assert primo["done"] is False
    assert primo["sent"] == [_ref(piccolo)], "dal più piccolo al più grande"
    [riga] = primo["large"]
    assert riga["ref"] == _ref(grande) and riga["done"] is False and riga["resumed_from"] is None
    assert riga["arrived"] == 400_000 and riga["why"]
    assert primo["failed"][0]["arrived"] == 400_000

    secondo = delivery.drive(Fonte(), via, room_id=STANZA)
    [riga] = secondo["large"]
    assert riga["done"] is True and riga["resumed_from"] == 400_000
    assert riga["arrived"] == len(grande)
    assert secondo["bytes_sent"] == len(grande) - 400_000
    assert ricevente["store"].get(_ref(grande)) == grande


def test_il_silenzio_della_linea_e_una_frase(ricevente):
    """Un pari che accetta la connessione e poi tace: dopo `silence` secondi, la frase."""
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(5)
    port = srv.getsockname()[1]
    tenute = []

    def accetta():
        try:
            while True:
                conn, _ = srv.accept()
                tenute.append(conn)        # mai una risposta
        except OSError:
            pass

    threading.Thread(target=accetta, daemon=True).start()
    try:
        code, _h, _b, why = peers._stream_request(
            f"http://127.0.0.1:{port}", "/v1/sync/bytes", None, "PATCH", {}, [b"x" * 10], 10,
            silence=1, answer_wait=1)
        assert code == 0 and "went silent" in why and "1 s" in why
    finally:
        srv.close()
        for c in tenute:
            c.close()


# ── il contratto fra versioni ────────────────────────────────────────────────

def _app_vecchia():
    """Un pari di prima del 28 dic: la porta del file intero e la domanda dei
    digest, nient'altro — le stesse funzioni dell'app, montate da sole."""
    from fastapi import FastAPI
    vecchia = FastAPI()
    vecchia.add_api_route("/v1/sync/bytes", main_module.sync_bytes, methods=["POST"])
    return vecchia


def test_un_pari_vecchio_riceve_il_file_intero_a_flusso_e_lo_dice(ricevente):
    data = _dati(500_000)
    ref = _ref(data)
    with _Server(_app_vecchia()) as srv:
        transfer.trust("vecchio", transfer.public_b64(), by="prova")
        peers.remember("vecchio", f"http://127.0.0.1:{srv.port}", by="prova")
        fonte = _Fonte(data)
        out, why = peers.Transport("vecchio", sender=MITTENTE).send_file(
            room_id=STANZA, ref=ref, size=len(data), media_type="x/y",
            reader=fonte.read_range, piece=100_000, slice_size=40_000)
    assert why == "", why
    assert out["resumable"] is False and "older than 28 Dec 2026" in out["note"]
    assert out["stored"] is True and ricevente["store"].get(ref) == data
    assert fonte.fetta_max <= 40_000, "anche verso un pari vecchio, a fette"


def test_un_pari_vecchio_con_la_linea_tagliata_non_conserva_niente_e_lo_dice(ricevente):
    data = _dati(500_000)
    ref = _ref(data)
    with _Server(_app_vecchia()) as srv:
        transfer.trust("vecchio", transfer.public_b64(), by="prova")
        peers.remember("vecchio", f"http://127.0.0.1:{srv.port}", by="prova")
        rotta = _Fonte(data, rompi_dopo=200_000)
        out, why = peers.Transport("vecchio", sender=MITTENTE).send_file(
            room_id=STANZA, ref=ref, size=len(data), media_type="x/y",
            reader=rotta.read_range, piece=100_000, slice_size=40_000)
    assert why and "starts it again from zero" in why
    assert out["stored"] is False and ricevente["store"].head(ref) is None


def test_un_pari_che_ha_la_domanda_ma_rifiuta_il_pezzo_fallisce_con_la_frase(ricevente):
    """Un 405 al pezzo (una porta che non conosce PATCH): la frase, e niente scritto."""
    from fastapi import FastAPI
    strana = FastAPI()
    strana.add_api_route("/v1/sync/bytes/offset", main_module.sync_bytes_offset, methods=["POST"])
    strana.add_api_route("/v1/sync/bytes", main_module.sync_bytes, methods=["POST"])
    data = _dati(50_000)
    ref = _ref(data)
    with _Server(strana) as srv:
        transfer.trust("strano", transfer.public_b64(), by="prova")
        peers.remember("strano", f"http://127.0.0.1:{srv.port}", by="prova")
        out, why = peers.Transport("strano", sender=MITTENTE).send_file(
            room_id=STANZA, ref=ref, size=len(data), media_type="x/y",
            reader=_Fonte(data).read_range, piece=10_000)
    assert "does not know the delivery in pieces" in why and "Nothing was written" in why
    assert out["resumable"] is False and ricevente["store"].head(ref) is None


def test_un_mittente_vecchio_verso_un_pari_nuovo_passa_dalla_porta_di_sempre(pari, ricevente):
    """dev181 non ha `send_file`: il guidatore di prima manda `send_bytes`, e il
    pari nuovo lo accoglie."""
    data = _dati(20_000)
    ref = _ref(data)
    out, why = peers.Transport("il-pari", sender=MITTENTE).send_bytes(
        room_id=STANZA, ref=ref, size=len(data), media_type="x/y", data=data)
    assert why == "" and out["stored"] is True


def test_un_pezzo_appeso_su_una_linea_muta_si_libera_e_il_mittente_riparte(pari, ricevente,
                                                                           monkeypatch):
    """La linea cade senza chiudere la connessione: il ricevente smette di
    aspettare dopo il suo silenzio, tiene quello che è arrivato, e il mittente
    che torna (e trova il pezzo «in scrittura») aspetta e poi finisce."""
    monkeypatch.setenv("EM_SYNC_SILENCE", "1")
    data = _dati(300_000)
    ref = _ref(data)
    env = _busta(delivery.BYTES_PIECE, ref, len(data), offset=0)
    head = base64.b64encode(json.dumps(env).encode()).decode()
    muto = socket.create_connection(("127.0.0.1", pari.port))
    try:
        muto.sendall((f"PATCH /v1/sync/bytes HTTP/1.1\r\nHost: x\r\n"
                      f"Content-Length: {len(data)}\r\n{delivery.ENVELOPE_HEADER}: {head}\r\n"
                      f"Content-Type: application/octet-stream\r\n\r\n").encode() + data[:120_000])
        for _ in range(100):
            if ricevente["partials"].offset(_hex(data), len(data)) == 120_000:
                break
            time.sleep(0.02)
        # subito: il pezzo è ancora «in scrittura», il mittente aspetta e poi va
        fonte = _Fonte(data)
        out, why = peers.Transport("il-pari", sender=MITTENTE).send_file(
            room_id=STANZA, ref=ref, size=len(data), media_type="x/y",
            reader=fonte.read_range, piece=100_000, slice_size=20_000, silence=5)
        assert why == "", why
        assert out["resumed_from"] == 120_000 and out["stored"] is True
        assert ricevente["store"].get(ref) == data
    finally:
        muto.close()


def test_un_file_piu_piccolo_di_un_pezzo_va_intero_in_una_richiesta(pari, ricevente, monkeypatch):
    """Ottomila foto non pagano una domanda ciascuna: sotto un pezzo, una POST a
    flusso alla porta di sempre, letta a fette."""
    chiamate = []
    vero = peers._stream_request

    def conta(where, path, context, method, *a, **k):
        chiamate.append((method, path))
        return vero(where, path, context, method, *a, **k)

    monkeypatch.setattr(peers, "_stream_request", conta)
    data = _dati(90_000)
    fonte = _Fonte(data)
    out, why = peers.Transport("il-pari", sender=MITTENTE).send_file(
        room_id=STANZA, ref=_ref(data), size=len(data), media_type="x/y",
        reader=fonte.read_range, piece=100_000, slice_size=20_000)
    assert why == "" and out["stored"] is True and "note" not in out
    assert chiamate == [("POST", "/v1/sync/bytes")]
    assert fonte.fetta_max <= 20_000
    assert ricevente["store"].get(_ref(data)) == data
