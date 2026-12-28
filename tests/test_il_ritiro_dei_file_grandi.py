"""Il ritiro regge i file grandi come l'invio (28 dicembre 2026).

MICRO «il ritiro dei file grandi». Il verso in cui il campo chiama il centro e
si porta a casa ciò che l'istituzionale tiene per lui teneva il file intero in
memoria (`pull_bytes` → `bytes` → `put`): un `.3tz` da 6,58 GB su un Raspberry
non passa. Che cosa si difende qui:

* **il ritiro a pezzi**: il campo chiede `step: piece` con `offset` e `length`,
  scrive a fette nel mezzo file (`sync-<hex>.part`, lo stesso dell'invio, con
  `via: pull`), e alla fine lo sha256 e la casa dei byte;
* **la ripresa**: una linea tagliata a metà di un pezzo lascia sul campo i byte
  arrivati; il giro dopo — anche dopo un «riavvio», un `SyncPartials` nuovo
  sulla stessa cartella — riparte da lì (`resumed_from`) e l'hash torna;
* **le stesse parole dell'invio** nel resoconto del ritiro: `large`, `arrived`,
  `resumed_from`, `resumable`, `old_peer`;
* **un istituzionale di prima** (400 al passo `piece`): il file scende intero, a
  flusso, dal passo `bytes`, e il resoconto lo dice;
* **la porta** dà i byte a fette (`read_range`, mai `get`), rifiuta un pezzo
  fuori dal file (416) o troppo grande (413), e non dà un file non concesso;
* **il difetto della rotta**: `POST /v1/rooms/{id}/sync` lascia passare `large`
  e `old_peer` (prima `SyncRunOut` li scartava in silenzio) — provato dalla
  ROTTA, non dalla funzione;
* **i `put-*.part` orfani** li guarda lo stesso giro di pulizia, con la loro
  finestra (un giorno), e uno che si sta scrivendo non si tocca;
* **il trasporto vero** (`http.client`, un server HTTP in un thread): le fette,
  la linea tagliata, il pari di prima.
"""

from __future__ import annotations

import hashlib
import http.server
import json
import os
import socket
import threading
import time

import pytest

from app import delivery, peers, transfer, uploads
from app import main as main_module
from tests.test_il_biglietto_e_il_ritiro import (  # noqa: F401 — fixture e aiuti
    ALTRA, CARLA, STANZA, _documento, _gemella, _giro, _ref, coppia)

PEZZO = 4096
FETTA = 1024


def _dati(n: int, seme: int = 3) -> bytes:
    out = bytearray()
    blocco = hashlib.sha256(bytes([seme])).digest()
    while len(out) < n:
        blocco = hashlib.sha256(blocco).digest()
        out += blocco
    return bytes(out[:n])


GRANDE = _dati(3 * PEZZO + 777)          # quattro pezzi, l'ultimo corto


@pytest.fixture()
def piccoli(monkeypatch, tmp_path):
    """Pezzi e fette piccoli, perché un file «grande» stia in una prova; il
    mezzo file in una cartella della prova."""
    monkeypatch.setattr(peers, "PIECE", PEZZO)
    monkeypatch.setattr(peers, "READ_SLICE", FETTA)
    monkeypatch.setattr(delivery, "LARGE", PEZZO)
    partials = uploads.SyncPartials(tmp_path / "uploads")
    monkeypatch.setattr(uploads, "SYNC_PARTIALS", partials)
    monkeypatch.setattr(uploads, "SESSIONS", uploads.UploadSessions(tmp_path / "uploads"))
    return {"dir": tmp_path / "uploads", "partials": partials}


def _con_il_grande(coppia):
    """Al centro un file grande nella stanza del biglietto, con casa lì."""
    centro = coppia["centro"]
    with centro.attivo():
        ref = centro.store.put(GRANDE, "model/vnd.3tz")["ref"]
        centro.homes.record(ref, STANZA, CARLA)
        doc = centro.snapshots.get(STANZA)
        doc["graphs"][STANZA]["nodes"] += _documento(ref, extra="g")["graphs"][STANZA]["nodes"][1:]
        centro.snapshots.put(STANZA, doc)
        centro.rooms.forget(STANZA)
    return ref


def _passi(coppia):
    return [(path, step) for (_n, path, step) in coppia["rete"].chiamate
            if path == "/v1/sync/pull"]


class _Taglio:
    """Sul filo del ritiro: alla chiamata `quale` del passo `piece`, scrive
    solo `dopo` byte e poi «la linea cade»."""

    def __init__(self, monkeypatch, quale: int, dopo: int):
        self.vero = peers._stream_answer
        self.quale, self.dopo, self.visti = quale, dopo, 0
        monkeypatch.setattr(peers, "_stream_answer", self)

    def __call__(self, where, path, context, headers, body, write, *, silence, slice_size):
        payload = json.loads(body)
        if payload.get("step") == "piece":
            self.visti += 1
            if self.visti == self.quale:
                scritti = [0]

                def corto(data):
                    resto = self.dopo - scritti[0]
                    if resto > 0:
                        write(data[:resto])
                        scritti[0] += min(resto, len(data))

                self.vero(where, path, context, headers, body, corto, silence=silence,
                          slice_size=slice_size)
                return 0, {}, b"", scritti[0], f"{where} stopped in the middle of the answer"
        return self.vero(where, path, context, headers, body, write, silence=silence,
                         slice_size=slice_size)


# ── il ritiro a pezzi, dentro la coppia ──────────────────────────────────────

def test_il_file_grande_scende_a_pezzi_e_l_hash_torna(coppia, piccoli):
    ref = _con_il_grande(coppia)
    _gemella(coppia)
    ritiro = _giro(coppia)["pull"]
    assert ritiro["done"] is True, ritiro
    assert ref in ritiro["taken"]
    righe = [r for r in ritiro["large"] if r["ref"] == ref]
    assert len(righe) == 1
    riga = righe[0]
    assert riga["done"] is True and riga["arrived"] == len(GRANDE)
    assert riga["resumed_from"] is None and riga["resumable"] is True
    pezzi = [s for (_p, s) in _passi(coppia) if s == "piece"]
    assert len(pezzi) == 4, "quattro pezzi da 4096, l'ultimo corto"
    assert "old_peer" not in ritiro
    with coppia["campo"].attivo():
        assert coppia["campo"].store.get(ref) == GRANDE
        assert coppia["campo"].homes.home(ref) == STANZA
    assert piccoli["partials"].listing() == [], "il mezzo file se ne va quando il file c'è"


def test_la_linea_tagliata_a_meta_di_un_pezzo_riprende_anche_dopo_un_riavvio(
        coppia, piccoli, monkeypatch):
    ref = _con_il_grande(coppia)
    _gemella(coppia)
    taglio = _Taglio(monkeypatch, quale=2, dopo=1500)     # a metà del secondo pezzo
    primo = _giro(coppia)["pull"]
    assert primo["done"] is False
    fallito = [f for f in primo["failed"] if f["ref"] == ref][0]
    assert fallito["arrived"] == PEZZO + 1500 and fallito["resumed_from"] is None
    riga = [r for r in primo["large"] if r["ref"] == ref][0]
    assert riga["done"] is False and riga["arrived"] == PEZZO + 1500
    assert "keeps 5596 bytes" in riga["why"] and "resumes from there" in riga["why"]
    assert "the corpus and the room were NOT taken" in primo["why"]
    mezzo = piccoli["partials"].listing()
    assert len(mezzo) == 1 and mezzo[0]["arrived"] == PEZZO + 1500
    assert mezzo[0]["via"] == "pull" and mezzo[0]["from"] == "centro"

    # il computer si spegne: un processo nuovo trova il mezzo file sul disco
    monkeypatch.setattr(peers, "_stream_answer", taglio.vero)
    monkeypatch.setattr(uploads, "SYNC_PARTIALS", uploads.SyncPartials(piccoli["dir"]))
    coppia["rete"].chiamate.clear()
    secondo = _giro(coppia)["pull"]
    assert secondo["done"] is True, secondo
    riga = [r for r in secondo["large"] if r["ref"] == ref][0]
    assert riga["done"] is True and riga["resumed_from"] == PEZZO + 1500
    assert secondo["bytes_taken"] == len(GRANDE) - (PEZZO + 1500), \
        "scende solo il resto, non il file da capo"
    with coppia["campo"].attivo():
        assert coppia["campo"].store.get(ref) == GRANDE, "e l'hash torna"
    assert uploads.SYNC_PARTIALS.listing() == []


def test_un_istituzionale_di_prima_da_il_file_intero_e_il_resoconto_lo_dice(
        coppia, piccoli, monkeypatch):
    ref = _con_il_grande(coppia)
    _gemella(coppia)
    vero = peers._stream_answer

    def vecchio(where, path, context, headers, body, write, *, silence, slice_size):
        if json.loads(body).get("step") == "piece":
            detail = ("a pull step is one of plan, stamps, bytes, corpus, room — "
                      "not 'piece'")
            return 400, {}, json.dumps({"detail": detail}).encode(), 0, ""
        return vero(where, path, context, headers, body, write, silence=silence,
                    slice_size=slice_size)

    monkeypatch.setattr(peers, "_stream_answer", vecchio)
    ritiro = _giro(coppia)["pull"]
    assert ritiro["done"] is True, ritiro
    riga = [r for r in ritiro["large"] if r["ref"] == ref][0]
    assert riga["done"] is True and riga["resumable"] is False
    assert "does not know the pull in pieces" in riga["note"]
    assert "does not know the pull in pieces" in ritiro["old_peer"]
    with coppia["campo"].attivo():
        assert coppia["campo"].store.get(ref) == GRANDE


def test_byte_che_non_sono_il_digest_si_scartano_e_non_si_conservano(coppia, piccoli,
                                                                      monkeypatch):
    ref = _con_il_grande(coppia)
    _gemella(coppia)
    vero = peers._stream_answer

    def sporco(where, path, context, headers, body, write, *, silence, slice_size):
        def storto(data):
            write(bytes([data[0] ^ 1]) + data[1:])
        return vero(where, path, context, headers, body,
                    storto if json.loads(body).get("step") == "piece" else write,
                    silence=silence, slice_size=slice_size)

    monkeypatch.setattr(peers, "_stream_answer", sporco)
    ritiro = _giro(coppia)["pull"]
    fallito = [f for f in ritiro["failed"] if f["ref"] == ref][0]
    assert "discarded" in fallito["why"]
    assert piccoli["partials"].listing() == [], "finirlo finirebbe la cosa sbagliata"
    with coppia["campo"].attivo():
        assert coppia["campo"].store.head(ref) is None


def test_un_file_che_qui_si_sta_scrivendo_non_si_tocca_e_si_dice(coppia, piccoli):
    ref = _con_il_grande(coppia)
    _gemella(coppia)
    hex_digest = ref.split(":", 1)[1]
    assert piccoli["partials"].claim(hex_digest)
    try:
        ritiro = _giro(coppia)["pull"]
    finally:
        piccoli["partials"].release(hex_digest)
    fallito = [f for f in ritiro["failed"] if f["ref"] == ref][0]
    assert "being written on this node right now" in fallito["why"]


def test_i_file_piccoli_scendono_interi_in_una_richiesta(coppia, piccoli):
    _gemella(coppia)
    ritiro = _giro(coppia)["pull"]
    assert ritiro["done"] is True and len(ritiro["taken"]) == 2
    assert ritiro["large"] == []
    passi = [s for (_p, s) in _passi(coppia)]
    assert passi.count("bytes") == 2 and "piece" not in passi


# ── la porta: a fette, nei confini, solo il concesso ─────────────────────────

def _chiedi(coppia, **campi):
    with coppia["campo"].attivo():
        busta = transfer.sealed(delivery.PULL, "campo", room=STANZA, **campi)
    with coppia["centro"].attivo():
        return coppia["c"].post("/v1/sync/pull", json=busta)


def test_la_porta_da_un_pezzo_a_fette_senza_mai_prendere_il_file_intero(coppia, piccoli,
                                                                          monkeypatch):
    ref = _con_il_grande(coppia)
    _gemella(coppia)
    centro = coppia["centro"]

    def mai(_ref):
        raise AssertionError("la porta non prende mai il file intero")

    monkeypatch.setattr(centro.store, "get", mai)
    letture = []
    vero = centro.store.read_range

    def conta(r, start, length):
        letture.append(length)
        return vero(r, start, length)

    monkeypatch.setattr(centro.store, "read_range", conta)
    r = _chiedi(coppia, step="piece", ref=ref, size=len(GRANDE), offset=PEZZO, length=PEZZO)
    assert r.status_code == 200, r.text
    assert r.content == GRANDE[PEZZO:2 * PEZZO]
    assert r.headers["X-EM-Size"] == str(len(GRANDE)) and r.headers["X-EM-Offset"] == str(PEZZO)
    letture.clear()
    r = _chiedi(coppia, step="bytes", ref=ref)
    assert r.status_code == 200 and r.content == GRANDE, "anche il passo di sempre, a fette"
    assert letture and max(letture) <= 4 * 1024 * 1024


def test_la_porta_rifiuta_un_pezzo_fuori_dal_file_o_troppo_grande_o_non_concesso(coppia,
                                                                                piccoli):
    ref = _con_il_grande(coppia)
    _gemella(coppia)
    fuori = _chiedi(coppia, step="piece", ref=ref, offset=len(GRANDE) - 10, length=100)
    assert fuori.status_code == 416 and f"is {len(GRANDE)} bytes here" in fuori.json()["detail"]
    vuoto = _chiedi(coppia, step="piece", ref=ref, offset=0, length=0)
    assert vuoto.status_code == 416
    senza = _chiedi(coppia, step="piece", ref=ref)
    assert senza.status_code == 400 and "offset" in senza.json()["detail"]
    troppo = _chiedi(coppia, step="piece", ref=ref, offset=0,
                     length=main_module._PULL_PIECE_MAX + 1)
    assert troppo.status_code == 416, "oltre il file, prima ancora che oltre il tetto"
    # un file che il centro tiene per sé (casa in un'altra stanza) non si dà a pezzi
    with coppia["centro"].attivo():
        riservato = [r for r in coppia["centro"].store._blobs
                     if coppia["centro"].homes.home(r) == ALTRA][0]
    no = _chiedi(coppia, step="piece", ref=riservato, offset=0, length=10)
    assert no.status_code == 403 and "is not given to «campo»" in no.json()["detail"]


def test_il_tetto_del_pezzo_e_detto(coppia, piccoli, monkeypatch):
    ref = _con_il_grande(coppia)
    _gemella(coppia)
    monkeypatch.setattr(main_module, "_PULL_PIECE_MAX", 1000)
    r = _chiedi(coppia, step="piece", ref=ref, offset=0, length=2000)
    assert r.status_code == 413 and "at most 1000 bytes" in r.json()["detail"]


def test_un_passo_sconosciuto_nomina_anche_piece(coppia, piccoli):
    _gemella(coppia)
    r = _chiedi(coppia, step="boh")
    assert r.status_code == 400 and "bytes, piece, corpus" in r.json()["detail"]


# ── il difetto della rotta: large e old_peer escono dalla porta ──────────────

def _una_foto_grande_sul_campo(coppia):
    campo = coppia["campo"]
    with campo.attivo():
        ref = campo.store.put(GRANDE, "image/tiff")["ref"]
        doc = campo.snapshots.get(STANZA)
        doc["graphs"][STANZA]["nodes"] += _documento(ref, extra="c")["graphs"][STANZA]["nodes"][1:]
        campo.snapshots.put(STANZA, doc)
        campo.rooms.forget(STANZA)
    return ref


def _sync_dalla_rotta(coppia):
    with coppia["campo"].attivo():
        r = coppia["c"].post(f"/v1/rooms/{STANZA}/sync?peer=centro")
    assert r.status_code == 200, r.text
    return r.json()


def test_la_rotta_della_sincronizzazione_lascia_passare_large(coppia, piccoli, monkeypatch):
    _gemella(coppia)
    _giro(coppia)                                   # la stanza scende al campo
    ref = _una_foto_grande_sul_campo(coppia)
    vero = peers._stream_request
    rotti = [0]

    def taglia_il_secondo_pezzo(where, path, context, method, headers, chunks, length, **kw):
        if method == "PATCH" and "Upload-Offset" in headers and headers["Upload-Offset"] != "0" \
                and not rotti[0]:
            rotti[0] = 1
            return 0, {}, b"", "the line dropped"
        return vero(where, path, context, method, headers, chunks, length, **kw)

    monkeypatch.setattr(peers, "_stream_request", taglia_il_secondo_pezzo)
    primo = _sync_dalla_rotta(coppia)
    assert "large" in primo, "SyncRunOut scartava large in silenzio"
    riga = [r for r in primo["large"] if r["ref"] == ref][0]
    assert riga["done"] is False and riga["arrived"] == PEZZO and riga["resumed_from"] is None
    secondo = _sync_dalla_rotta(coppia)
    riga = [r for r in secondo["large"] if r["ref"] == ref][0]
    assert riga["done"] is True and riga["resumed_from"] == PEZZO
    assert secondo["old_peer"] == ""


def test_la_rotta_della_sincronizzazione_lascia_passare_old_peer(coppia, piccoli, monkeypatch):
    _gemella(coppia)
    _giro(coppia)
    ref = _una_foto_grande_sul_campo(coppia)
    vero = peers._stream_request

    def senza_domanda(where, path, context, method, headers, chunks, length, **kw):
        if path == "/v1/sync/bytes/offset":
            return 404, {}, b'{"detail": "Not Found"}', ""
        return vero(where, path, context, method, headers, chunks, length, **kw)

    monkeypatch.setattr(peers, "_stream_request", senza_domanda)
    out = _sync_dalla_rotta(coppia)
    assert out["done"] is True, out
    assert "does not know the delivery in pieces" in out["old_peer"], \
        "SyncRunOut scartava old_peer in silenzio"
    riga = [r for r in out["large"] if r["ref"] == ref][0]
    assert riga["resumable"] is False and riga["done"] is True


# ── la pulizia: i mezzi file ritirati, e i put-*.part orfani ─────────────────

def test_un_mezzo_file_ritirato_lo_pulisce_lo_stesso_giro(coppia, piccoli, monkeypatch):
    ref = _con_il_grande(coppia)
    _gemella(coppia)
    _Taglio(monkeypatch, quale=1, dopo=100)
    _giro(coppia)
    part = piccoli["partials"].part(ref.split(":", 1)[1])
    assert part.is_file()
    vecchio = time.time() - 3 * 86400
    os.utime(part, (vecchio, vecchio))
    monkeypatch.setenv("EM_NODE_KIND", "field")
    assert f"sha256:{ref.split(':', 1)[1]}" in uploads.sweep_round()
    assert not part.exists()


def test_i_put_part_orfani_li_guarda_il_giro_e_uno_vivo_non_si_tocca(piccoli, monkeypatch):
    sessions = uploads.SESSIONS
    vivo = sessions.temp_file()
    vivo.write_bytes(b"si sta scrivendo")
    orfano = sessions.root / "put-1ccc740d0000000000000000000000ff.part"
    orfano.write_bytes(b"un docker stop a meta")
    fresco = sessions.root / "put-2ccc740d0000000000000000000000ff.part"
    fresco.write_bytes(b"morto da poco")
    vecchio = time.time() - 25 * 3600
    for p in (vivo, orfano):
        os.utime(p, (vecchio, vecchio))
    # la finestra è sua: EM_SYNC_PARTIAL_DAYS non la sposta
    monkeypatch.setenv("EM_SYNC_PARTIAL_DAYS", "30")
    via = uploads.sweep_round()
    assert orfano.name in via
    assert not orfano.exists(), "oltre un giorno dall'ultimo byte, e nessuno lo scrive"
    assert vivo.exists(), "un file che questo processo sta scrivendo non si tocca"
    assert fresco.exists(), "dentro la finestra resta"
    sessions.drop_temp(vivo)
    assert not vivo.exists() and vivo.name not in sessions._live


def test_le_porte_che_scrivono_un_put_part_lo_lasciano_andare(piccoli, monkeypatch):
    from fastapi.testclient import TestClient

    from app.assets import InMemoryAssetStore
    monkeypatch.setattr(main_module, "ASSET_STORE", InMemoryAssetStore())
    c = TestClient(main_module.app)
    c.post("/v1/rooms", json={"room_id": "temp-prova", "title": "t"})
    r = c.put("/v1/rooms/temp-prova/asset", content=b"qualche byte",
              headers={"Content-Type": "application/octet-stream"})
    assert r.status_code == 200, r.text
    assert uploads.SESSIONS._live == set(), "nessun file temporaneo resta vivo dopo la porta"
    assert list(piccoli["dir"].glob("put-*.part")) == []


# ── il trasporto vero: http.client, a fette, contro un server in un thread ───

class _Centro(http.server.BaseHTTPRequestHandler):
    """Un istituzionale finto che parla solo la porta del ritiro (senza firme:
    qui si prova il filo). `taglia` chiude la connessione dopo tanti byte UNA
    volta; `vecchio` risponde 400 al passo `piece`."""

    protocol_version = "HTTP/1.1"
    data = b""
    taglia = 0
    vecchio = False
    chieste: list = []

    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        payload = json.loads(self.rfile.read(n))
        step = payload.get("step")
        type(self).chieste.append((step, payload.get("offset"), payload.get("length")))
        if step == "piece" and type(self).vecchio:
            body = json.dumps({"detail": "a pull step is one of plan, stamps, bytes, corpus, "
                                         "room — not 'piece'"}).encode()
            self.send_response(400)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        start = int(payload.get("offset") or 0) if step == "piece" else 0
        length = int(payload.get("length") or 0) if step == "piece" else len(self.data)
        chunk = self.data[start:start + length]
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(len(chunk)))
        self.end_headers()
        if type(self).taglia:
            quanto = type(self).taglia
            type(self).taglia = 0
            self.wfile.write(chunk[:quanto])
            self.wfile.flush()
            self.connection.shutdown(socket.SHUT_RDWR)
            self.close_connection = True
            return
        self.wfile.write(chunk)


@pytest.fixture()
def centro_vero(monkeypatch, tmp_path):
    from app.assets import DirectoryAssetStore
    _Centro.data, _Centro.taglia, _Centro.vecchio, _Centro.chieste = GRANDE, 0, False, []
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Centro)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(peers, "_channel",
                        lambda name: (f"http://127.0.0.1:{srv.server_address[1]}", None, ""))
    store = DirectoryAssetStore(str(tmp_path / "store"))
    partials = uploads.SyncPartials(tmp_path / "uploads")
    yield {"store": store, "partials": partials, "dir": tmp_path / "uploads"}
    srv.shutdown()


def _custode(centro_vero, partials=None):
    ref = _ref(GRANDE)
    store = centro_vero["store"]

    def conserva(path, digest, size, media_type):
        store.put_file(path, digest, size, media_type)

    scritture = []
    keeper = uploads.PartialKeeper(partials or centro_vero["partials"], ref, len(GRANDE),
                                   "model/vnd.3tz", room_id=STANZA, sender="centro",
                                   store=conserva)
    vero = keeper.write

    def conta(data):
        scritture.append(len(data))
        vero(data)

    keeper.write = conta
    return ref, keeper, scritture


def test_take_file_sul_filo_vero_scende_a_fette_e_l_hash_torna(centro_vero):
    ref, keeper, scritture = _custode(centro_vero)
    via = peers.Transport("centro", sender="campo")
    out, why = via.take_file(room_id=STANZA, ref=ref, size=len(GRANDE), media_type="x/y",
                             keeper=keeper, piece=PEZZO, slice_size=FETTA)
    assert why == "", why
    assert out["stored"] is True and out["arrived"] == len(GRANDE)
    assert out["bytes_moved"] == len(GRANDE) and out["resumed_from"] is None
    assert max(scritture) <= FETTA, "mai più di una fetta in mano"
    assert [s for s, _o, _l in _Centro.chieste] == ["piece"] * 4
    assert centro_vero["store"].get(ref) == GRANDE


def test_take_file_sul_filo_vero_tagliato_riprende_dal_mezzo_file(centro_vero):
    ref, keeper, _ = _custode(centro_vero)
    _Centro.taglia = 2500                          # dentro il primo pezzo
    via = peers.Transport("centro", sender="campo")
    out, why = via.take_file(room_id=STANZA, ref=ref, size=len(GRANDE), media_type="x/y",
                             keeper=keeper, piece=PEZZO, slice_size=FETTA)
    assert why and "line dropped" in why and out["stored"] is False
    assert out["arrived"] == 2500, out
    assert centro_vero["store"].head(ref) is None
    # un processo nuovo
    ref, keeper, _ = _custode(centro_vero, uploads.SyncPartials(centro_vero["dir"]))
    _Centro.chieste = []
    out, why = via.take_file(room_id=STANZA, ref=ref, size=len(GRANDE), media_type="x/y",
                             keeper=keeper, piece=PEZZO, slice_size=FETTA)
    assert why == "", why
    assert out["resumed_from"] == 2500 and out["bytes_moved"] == len(GRANDE) - 2500
    assert _Centro.chieste[0] == ("piece", 2500, PEZZO)
    assert centro_vero["store"].get(ref) == GRANDE


def test_take_file_sul_filo_vero_da_un_centro_di_prima_scende_intero(centro_vero):
    ref, keeper, scritture = _custode(centro_vero)
    _Centro.vecchio = True
    via = peers.Transport("centro", sender="campo")
    out, why = via.take_file(room_id=STANZA, ref=ref, size=len(GRANDE), media_type="x/y",
                             keeper=keeper, piece=PEZZO, slice_size=FETTA)
    assert why == "", why
    assert out["stored"] is True and out["resumable"] is False
    assert "does not know the pull in pieces" in out["note"]
    assert [s for s, _o, _l in _Centro.chieste] == ["piece", "bytes"]
    assert max(scritture) <= FETTA, "anche intero, scende a fette"
    assert centro_vero["store"].get(ref) == GRANDE


def test_take_file_un_centro_che_non_risponde_e_una_frase(monkeypatch, tmp_path):
    port = socket.socket()
    port.bind(("127.0.0.1", 0))
    numero = port.getsockname()[1]
    port.close()
    monkeypatch.setattr(peers, "_channel", lambda name: (f"http://127.0.0.1:{numero}", None, ""))
    partials = uploads.SyncPartials(tmp_path / "u")
    keeper = uploads.PartialKeeper(partials, _ref(GRANDE), len(GRANDE), "x/y", room_id=STANZA,
                                   sender="centro", store=lambda *a: None)
    out, why = peers.Transport("centro", sender="campo").take_file(
        room_id=STANZA, ref=_ref(GRANDE), size=len(GRANDE), media_type="x/y", keeper=keeper,
        piece=PEZZO, slice_size=FETTA)
    assert why and out["stored"] is False and out["arrived"] == 0
    assert partials.claim(_ref(GRANDE).split(":", 1)[1]), "il custode ha lasciato il file"
