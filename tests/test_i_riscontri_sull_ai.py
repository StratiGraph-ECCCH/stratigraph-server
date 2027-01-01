"""I riscontri sull'AI: un pollice in su o in giù, un commento se c'è
(E.D., 29 dic 2026; MICRO del 1 gen 2027).

1 · un posto solo: ogni meccanismo (voce, comando capito, /v1/ask, proposte di
    un assistente, estrazioni, lettura di immagini) nello stesso archivio, e i
    riscontri del frasario dentro;
2 · il commento è facoltativo; lo stesso oggetto giudicato due volte dalla
    stessa persona cambia il riscontro, non lo somma;
3 · pseudonimi con la regola dell'archivio audio: nessun ORCID scritto, lo
    stesso parlante dei due archivi;
4 · toglierlo, cambiarlo, la cancellazione su richiesta;
5 · l'interruttore del nodo e dei meccanismi, detto nella carta;
6 · il riferimento controllato nella forma, la ricevuta letta dal nodo;
7 · il quadro per meccanismo e versione;
8 · l'esportazione: riscontri più audio con consenso, senza stanza;
9 · le righe vecchie del frasario importate, pseudonime;
10 · la console e il contratto.
"""

from __future__ import annotations

import csv
import io
import json
import pathlib
import zipfile

import pytest
from fastapi.testclient import TestClient

from app import ai_feedback as af
from app import main as main_module
from app import phrasebook_feedback as feedback_module
from app import switchboard as sb
from app import voice_archive as va
from app import ws as ws_module
from app.assets import InMemoryAssetStore
from app.rooms import RoomRegistry
from app.store import InMemoryRoomStore, InMemorySnapshotStore

ANNA = "0000-0002-1825-0097"
BRUNO = "0000-0001-5109-3700"
FINTO = b"OggS-finto-non-sono-una-voce"
ROOT = pathlib.Path(main_module.__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def nodo(monkeypatch, tmp_path):
    monkeypatch.setattr(va, "_MEMORY", {})
    monkeypatch.setattr(va, "_EXPORTS_MEMORY", [])
    monkeypatch.setattr(va, "_path", lambda: None)
    monkeypatch.setattr(va, "_exports_path", lambda: None)
    monkeypatch.setattr(va, "_BLOBS", va.InMemoryVoiceBlobs())
    monkeypatch.setattr(af, "_MEMORY", {})
    monkeypatch.setattr(af, "_path", lambda: None)
    monkeypatch.setattr(sb, "RECEIPTS", sb.Receipts(sb.InMemoryUsageStore()))
    monkeypatch.setattr(main_module, "ASSET_STORE", InMemoryAssetStore())
    monkeypatch.setenv("EM_PHRASEBOOK_DIR", str(tmp_path / "frasario"))
    store = InMemorySnapshotStore()
    monkeypatch.setattr(ws_module, "SNAPSHOT_STORE", store)
    monkeypatch.setattr(ws_module, "ROOMS", RoomRegistry(store, InMemoryRoomStore()))
    return tmp_path


@pytest.fixture
def be(monkeypatch):
    """Chi chiama: un iD, o `None` per un gestore (dev mode)."""
    def _be(orcid):
        claims = {"orcid": orcid} if orcid else {"em_dev_mode": True}
        monkeypatch.setattr(main_module.authenticator, "require_token",
                            lambda request: claims)
    return _be


@pytest.fixture
def client():
    return TestClient(main_module.app)


def _pollice(client, **body):
    body.setdefault("mechanism", "voice.understand")
    body.setdefault("verdict", "up")
    return client.post("/v1/ai-feedback", json=body)


def _stanza(room="cantiere"):
    doc = {"header": {"format": "em.json", "version": "1.0"},
           "graphs": {room: {"graph_id": room, "name": room, "nodes": [], "edges": []}},
           "active_graph_id": room}
    ws_module.SNAPSHOT_STORE.put(room, doc)
    ws_module.ROOMS.forget(room)


# ── 1 · un posto solo ────────────────────────────────────────────────────────

def test_ogni_meccanismo_nello_stesso_archivio(client, be):
    be(ANNA)
    for m in af.MECHANISMS:
        got = _pollice(client, mechanism=m, verdict="down", ref={"text": m})
        assert got.status_code == 201, got.text
        assert got.json()["mechanism"] == m and got.json()["verdict"] == "down"
    assert af.count() == len(af.MECHANISMS)


def test_il_riscontro_del_frasario_entra_nell_archivio_unico(client, be):
    be(ANNA)
    kept = client.post("/v1/phrasebook/feedback", json={
        "phrase_id": "A21:it", "worked": False, "note": "ha capito 106",
        "text": "nuova US 105", "engine": "arc-asr"})
    assert kept.status_code == 200, kept.text
    said = kept.json()
    assert said["mechanism"] == "voice.understand" and said["id"].startswith("fb-")
    record = af.get(said["id"])
    assert record["verdict"] == "down" and record["comment"] == "ha capito 106"
    assert record["ref"] == {"phrase": "A21:it", "text": "nuova US 105"}
    # …e si cambia dalla rotta generale
    assert client.patch(f"/v1/ai-feedback/{said['id']}",
                        json={"verdict": "up"}).json()["verdict"] == "up"
    assert client.get("/v1/node").json()["phrasebook"]["feedback"] == 1


# ── 2 · il commento è facoltativo, lo stesso oggetto non si somma ────────────

def test_un_riscontro_senza_commento_vale(client, be):
    be(ANNA)
    got = _pollice(client, ref={"archive": "va-20270101T090000Z-abcdefabcdef"})
    assert got.status_code == 201 and got.json()["comment"] == ""


def test_il_secondo_pollice_sullo_stesso_oggetto_cambia_il_primo(client, be):
    be(ANNA)
    ref = {"proposals": ["p_81f2"], "path": "rules"}
    first = _pollice(client, ref=ref, verdict="up").json()
    second = _pollice(client, ref=ref, verdict="down", comment="era la 106").json()
    assert second["replaced"] is True and second["id"] == first["id"]
    assert af.count() == 1 and af.get(first["id"])["verdict"] == "down"
    # la frase descrive, non identifica: due prove della stessa frase sono due
    _pollice(client, ref={"phrase": "A21:it"})
    _pollice(client, ref={"phrase": "A21:it"})
    assert af.count() == 3
    # un'altra persona sullo stesso oggetto è un altro riscontro
    be(BRUNO)
    _pollice(client, ref=ref)
    assert af.count() == 4


# ── 3 · pseudonimi ───────────────────────────────────────────────────────────

def test_nessun_orcid_nel_registro_e_lo_stesso_parlante_dell_archivio_audio(client, be):
    be(ANNA)
    got = _pollice(client, comment="bene").json()
    assert got["speaker"] == va.speaker_of(ANNA) and got["speaker"].startswith("spk-")
    assert ANNA not in json.dumps(af._MEMORY)
    assert got["pseudonymous"] is True


# ── 4 · togliere, cambiare, dimenticare ──────────────────────────────────────

def test_solo_chi_l_ha_dato_o_un_gestore_lo_cambia_o_lo_toglie(client, be):
    be(ANNA)
    fid = _pollice(client).json()["id"]
    be(BRUNO)
    assert client.patch(f"/v1/ai-feedback/{fid}", json={"comment": "no"}).status_code == 403
    assert client.delete(f"/v1/ai-feedback/{fid}").status_code == 403
    be(ANNA)
    changed = client.patch(f"/v1/ai-feedback/{fid}", json={"comment": "anzi"})
    assert changed.status_code == 200 and changed.json()["changed_at"]
    assert client.delete(f"/v1/ai-feedback/{fid}").status_code == 200
    assert client.delete(f"/v1/ai-feedback/{fid}").status_code == 404
    be(ANNA)
    fid = _pollice(client).json()["id"]
    be(None)
    assert client.delete(f"/v1/ai-feedback/{fid}").status_code == 200


def test_la_cancellazione_su_richiesta(client, be):
    be(ANNA)
    _pollice(client, ref={"text": "uno"})
    _pollice(client, ref={"text": "due"}, mechanism="ask")
    be(BRUNO)
    _pollice(client)
    be(ANNA)
    assert client.get("/v1/me/ai-feedback").json()["total"] == 2
    gone = client.delete("/v1/me/ai-feedback").json()
    assert gone["forgotten"] == 2 and af.count() == 1
    be(None)
    assert client.delete(f"/v1/admin/ai-feedback/people/{BRUNO}").json()["forgotten"] == 1
    assert af.count() == 0


# ── 5 · l'interruttore, detto nella carta ────────────────────────────────────

def test_la_carta_dice_se_e_per_quali_meccanismi(client, be):
    card = client.get("/v1/node").json()["ai_feedback"]
    assert card["on"] is True and card["mechanisms"] == list(af.MECHANISMS)
    assert card["submit"] == "/v1/ai-feedback" and card["comment_required"] is False
    assert card["pseudonymous"] is True and card["anonymous"] is False
    assert client.get("/v1/health").json()["capabilities"]["ai_feedback"] is True

    be(None)
    put = client.put("/v1/admin/ai-feedback", json={"mechanisms": ["voice.understand", "ask"]})
    assert put.status_code == 200, put.text
    assert client.get("/v1/node").json()["ai_feedback"]["mechanisms"] == ["voice.understand", "ask"]
    be(ANNA)
    assert _pollice(client, mechanism="extraction").status_code == 409
    assert _pollice(client, mechanism="ask").status_code == 201

    be(None)
    client.put("/v1/admin/ai-feedback", json={"enabled": False})
    card = client.get("/v1/node").json()["ai_feedback"]
    assert card["on"] is False and card["mechanisms"] == []
    be(ANNA)
    assert _pollice(client).status_code == 409
    assert client.post("/v1/phrasebook/feedback",
                       json={"phrase_id": "A21", "worked": True}).status_code == 409


def test_un_meccanismo_che_non_esiste_non_si_accende(client, be):
    be(None)
    assert client.put("/v1/admin/ai-feedback",
                      json={"mechanisms": ["oroscopo"]}).status_code == 422
    be(ANNA)
    assert client.put("/v1/admin/ai-feedback", json={"enabled": False}).status_code == 403


# ── 6 · la forma, e quello che il nodo verifica ──────────────────────────────

@pytest.mark.parametrize("body", [
    {"mechanism": "oroscopo"},
    {"mechanism": ""},
    {"verdict": "forse"},
    {"verdict": None},
    {"ref": {"archive": "non-un-id"}},
    {"ref": {"recording": "sha256:corto"}},
    {"ref": {"path": "intuito"}},
    {"ref": {"colore": "blu"}},
    {"comment": "x" * (af.COMMENT_MAX + 1)},
])
def test_una_forma_che_non_regge_si_rifiuta(client, be, body):
    be(ANNA)
    payload = {"mechanism": "ask", "verdict": "up", **body}
    if body.get("verdict", "x") is None:
        payload["verdict"] = None
    assert client.post("/v1/ai-feedback", json=payload).status_code == 400
    assert af.count() == 0


def test_la_ricevuta_della_chiamata_dice_il_modello_e_non_il_client(client, be):
    ref = sb.RECEIPTS.put({"model": "qwen-node", "role": "translation",
                           "sovereign": True, "person": BRUNO, "room": ""})
    be(ANNA)
    got = _pollice(client, mechanism="ask", ref={"call": ref},
                   engine="gpt-qualunque").json()
    assert got["engine"] == "qwen-node" and got["role"] == "translation"
    assert got["checks"]["call_known"] is True
    assert BRUNO not in json.dumps(got), "la persona della ricevuta non si copia"
    unknown = _pollice(client, mechanism="ask", ref={"call": "2027-01-01:nessuna"},
                       engine="gpt-qualunque").json()
    assert unknown["checks"]["call_known"] is False and unknown["engine"] == "gpt-qualunque"


def test_una_stanza_vuole_che_ci_sia_e_un_ruolo(client, be, monkeypatch):
    be(None)
    assert _pollice(client, room="nessuna").status_code == 404
    _stanza()
    assert _pollice(client, room="cantiere").status_code == 201
    monkeypatch.setattr(main_module, "authorize", lambda *a, **k: None)
    be(ANNA)
    assert _pollice(client, room="cantiere", ref={"text": "altro"}).status_code == 403


# ── 7 · il quadro ────────────────────────────────────────────────────────────

def test_il_quadro_per_meccanismo_e_per_versione(client, be):
    be(ANNA)
    _pollice(client, ref={"text": "a"}, engine="arc-asr", engine_version="1", verdict="up")
    _pollice(client, ref={"text": "b"}, engine="arc-asr", engine_version="1", verdict="down",
             comment="ha sentito bisaggio")
    _pollice(client, ref={"text": "c"}, engine="arc-asr", engine_version="2", verdict="up")
    _pollice(client, ref={"text": "d"}, mechanism="ask", verdict="down")
    be(None)
    picture = client.get("/v1/admin/ai-feedback").json()["picture"]
    rows = {r["mechanism"]: r for r in picture["mechanisms"]}
    assert rows["voice.understand"]["up"] == 2 and rows["voice.understand"]["down"] == 1
    assert rows["ask"]["down"] == 1 and rows["extraction"]["total"] == 0
    v1 = next(v for v in picture["versions"]
              if v["engine_version"] == "1" and v["mechanism"] == "voice.understand")
    assert v1["up"] == 1 and v1["down"] == 1 and v1["up_share"] == 0.5
    assert picture["comments"][0]["comment"] == "ha sentito bisaggio"
    only = client.get("/v1/admin/ai-feedback/summary", params={"mechanism": "ask"}).json()
    assert only["total"] == 1
    be(ANNA)
    assert client.get("/v1/admin/ai-feedback").status_code == 403


# ── 8 · l'esportazione ───────────────────────────────────────────────────────

def test_l_esportazione_porta_gli_audio_con_consenso_e_la_stanza(client, be):
    _stanza()
    be(ANNA)
    anna_audio = va.keep(FINTO, orcid=ANNA, kind="command")["id"]
    bruno_audio = va.keep(FINTO, orcid=BRUNO, kind="command")["id"]
    _pollice(client, mechanism="voice.transcription", verdict="down",
             ref={"archive": anna_audio}, room="cantiere", comment="bisaggio")
    be(BRUNO)
    # Bruno non ha un ruolo nella stanza di Anna (lei è entrata prima): senza
    assert _pollice(client, mechanism="voice.transcription", verdict="up",
                    ref={"archive": bruno_audio}).status_code == 201
    va.set_consent(BRUNO, False)
    be(None)
    got = client.post("/v1/admin/ai-feedback/export", json={"purpose": "arc"})
    assert got.status_code == 200, got.text
    assert got.headers["X-EM-Export-Count"] == "2" and got.headers["X-EM-Export-Audio"] == "1"
    bundle = zipfile.ZipFile(io.BytesIO(got.content))
    names = set(bundle.namelist())
    assert {"feedback.csv", "feedback.jsonl", "README.txt", "audio-manifest.csv"} <= names
    assert any(n.startswith(f"audio/{anna_audio}") for n in names)
    assert not any(bruno_audio in n for n in names if n.startswith("audio/"))
    text = bundle.read("feedback.csv").decode()
    rows = list(csv.DictReader(io.StringIO(text)))
    assert "room" in rows[0] and "cantiere" in {r["room"] for r in rows}
    assert ANNA not in text and BRUNO not in text
    assert "PSEUDONYMOUS, NOT ANONYMOUS" in bundle.read("README.txt").decode()
    logged = [e for e in va.exports() if e.get("what") == "ai-feedback"]
    assert logged and logged[-1]["purpose"] == "arc" and logged[-1]["ids"] == [anna_audio]
    assert client.post("/v1/admin/ai-feedback/export", json={"purpose": " "}).status_code == 400


# ── 9 · le righe vecchie del frasario ────────────────────────────────────────

def test_le_righe_vecchie_si_importano_pseudonime_e_il_file_resta(client, be, nodo):
    folder = nodo / "frasario"
    folder.mkdir()
    old = folder / "feedback.jsonl"
    lines = [{"phrase_id": "A21", "language": "it", "text": "nuova US", "worked": False,
              "note": "no", "room": "cantiere", "orcid": ANNA, "at": "2026-12-15T10:00:00Z",
              "tool": "create_unit", "engine": "arc-asr"},
             {"phrase_id": "B02", "worked": True, "orcid": BRUNO, "at": "2026-12-16T10:00:00Z"}]
    old.write_text("".join(json.dumps(x) + "\n" for x in lines) + "non json\n")
    before = old.read_bytes()
    assert feedback_module.count() == 2
    assert af.legacy()["rows"] == 2 and af.legacy()["file_carries_orcid"] is True
    assert old.read_bytes() == before, "il file di prima non si tocca"
    assert ANNA not in json.dumps(af._MEMORY["records"])
    assert feedback_module.count() == 2, "una volta sola"
    csv_text = client.get("/v1/phrasebook/feedback.csv").text
    header = csv_text.splitlines()[0]
    assert "speaker" in header and "orcid" not in header and "room" in header
    assert ANNA not in csv_text and va.speaker_of(ANNA) in csv_text
    assert "cantiere" in csv_text, "la stanza resta nel CSV"
    told = {r["phrase_id"]: r for r in feedback_module.rows()}
    assert told["A21"]["worked"] is False and told["B02"]["worked"] is True
    assert "orcid" not in told["A21"]


# ── 10 · la console e il contratto ───────────────────────────────────────────

def test_la_console_ha_la_sua_pagina():
    module = (ROOT / "app" / "node_admin" / "modules" / "ai_feedback.js").read_text("utf-8")
    assert 'api.get("/admin/ai-feedback")' in module
    assert "/admin/ai-feedback/export" in module
    boot = (ROOT / "app" / "node_admin" / "boot.js").read_text("utf-8")
    assert 'import "./modules/ai_feedback.js";' in boot


def test_il_contratto_c_e_e_non_dice_anonimi():
    text = (ROOT / "docs" / "AI-FEEDBACK.md").read_text("utf-8")
    for word in ("POST /v1/ai-feedback", "voice.transcription", "voice.understand",
                 "pseudonymous", "GET /v1/node", "/v1/admin/ai-feedback/export"):
        assert word in text, word
    for m in af.MECHANISMS:
        assert f"`{m}`" in text, m
    assert "anonymised" not in text.lower() and "anonymized" not in text.lower()
