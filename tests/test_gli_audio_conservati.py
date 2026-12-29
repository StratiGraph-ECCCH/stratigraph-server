"""Gli audio che si conservano, e con quale permesso (E.D., 29 dic 2026).

1 · l'archivio: audio, trascrizione, frase, esito, motore, data — accanto alle
    stanze, mai dentro, collegato ai riscontri del frasario per la FRASE;
2 · pseudonimo, e detto per quello che è: niente ORCID né nome, un parlante
    non riconducibile; «anonimizzati» non compare nei testi per l'utente;
3 · la scadenza (24 mesi mobili) sta su ogni oggetto e la pulizia la rispetta;
4 · due interruttori, del nodo e della persona, letti a ogni registrazione;
5 · l'esportazione solo dagli audio con consenso, e resta scritta;
6 · il testo per l'utente, in italiano e inglese, è una bozza dichiarata.

Nessun audio vero: byte finti, piccoli, in memoria, buttati alla fine.
"""

from __future__ import annotations

import datetime as dt
import io
import json
import pathlib
import re
import zipfile

import pytest
from fastapi.testclient import TestClient

from app import main as main_module
from app import phrasebook_feedback as feedback_module
from app import voice_archive as va
from app.assets import InMemoryAssetStore

UTC = dt.timezone.utc
ANNA = "0000-0002-1825-0097"
BRUNO = "0000-0001-5109-3700"
FINTO = b"OggS-finto-non-sono-una-voce"
ROOT = pathlib.Path(main_module.__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def archivio(monkeypatch, tmp_path):
    monkeypatch.setattr(va, "_MEMORY", {})
    monkeypatch.setattr(va, "_EXPORTS_MEMORY", [])
    monkeypatch.setattr(va, "_path", lambda: None)
    monkeypatch.setattr(va, "_exports_path", lambda: None)
    store = va.InMemoryVoiceBlobs()
    monkeypatch.setattr(va, "_BLOBS", store)
    monkeypatch.setattr(main_module, "ASSET_STORE", InMemoryAssetStore())
    monkeypatch.setenv("EM_PHRASEBOOK_DIR", str(tmp_path / "frasario"))
    return store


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


def _registra(client, **params):
    params.setdefault("kind", "command")
    params.setdefault("media_type", "audio/ogg")
    return client.post("/v1/voice/archive", content=FINTO, params=params)


# ── 1 · l'archivio ───────────────────────────────────────────────────────────

def test_un_comando_si_tiene_con_trascrizione_frase_esito_motore_e_data(client, be, archivio):
    be(ANNA)
    got = _registra(client, transcript="nuova US 105", phrase="A21:it",
                    outcome="corretto", engine="arc-streaming-asr", language="it",
                    final_text="nuova US 106")
    assert got.status_code == 201, got.text
    said = got.json()
    assert said["kept"] is True and said["kind"] == "command"
    assert said["outcome"] == "corrected" and said["phrase"] == "A21:it"
    record = va.get(said["id"])
    assert record["transcript"] == "nuova US 105" and record["final_text"] == "nuova US 106"
    assert record["engine"] == "arc-streaming-asr" and record["recorded_at"]
    assert va.audio(said["id"])[0] == FINTO
    # nel suo spazio dei nomi, mai fra i digest degli asset
    assert all(k.startswith(va.PREFIX) for k in archivio.keys())
    assert main_module.ASSET_STORE.count() == 0, "le stanze non si toccano"


def test_il_diario_arriva_e_la_trascrizione_si_completa_dopo(client, be):
    be(ANNA)
    kept = _registra(client, kind="diario").json()
    assert kept["kind"] == "diary" and kept["outcome"] is None
    done = client.patch(f"/v1/voice/archive/{kept['id']}",
                        json={"transcript": "oggi abbiamo aperto il saggio 3",
                              "engine": "arc-asr-offline"})
    assert done.status_code == 200, done.text
    record = va.get(kept["id"])
    assert record["transcript"].startswith("oggi") and record["expires_at"] == kept["expires_at"]
    # un altro non completa la scheda di Anna
    be(BRUNO)
    assert client.patch(f"/v1/voice/archive/{kept['id']}",
                        json={"outcome": "confirmed"}).status_code == 403


def test_un_modo_o_un_esito_che_non_esistono_si_rifiutano(client, be, archivio):
    be(ANNA)
    assert _registra(client, kind="canzone").status_code == 400
    assert _registra(client, outcome="forse").status_code == 400
    assert client.post("/v1/voice/archive", content=b"",
                       params={"kind": "command"}).status_code == 400
    assert list(archivio.keys()) == []


def test_le_frasi_che_sbagliano_si_legano_ai_riscontri_per_la_frase(client, be):
    be(ANNA)
    for esito in ("corrected", "cancelled", "confirmed"):
        _registra(client, phrase="A21:it", outcome=esito)
    _registra(client, phrase="B02:it", outcome="confirmed")
    feedback_module.add({"phrase_id": "A21", "worked": False, "orcid": ANNA})
    be(None)
    phrases = client.get("/v1/admin/voice-archive/phrases").json()["phrases"]
    assert phrases[0]["phrase"] == "A21", "la frase che sbaglia di più viene prima"
    assert phrases[0]["audio"] == 3 and phrases[0]["feedback_failed"] == 1
    assert phrases[0]["outcomes"] == {"confirmed": 1, "corrected": 1, "cancelled": 1}
    ascolta = client.get("/v1/admin/voice-archive/entries", params={"phrase": "A21"}).json()
    assert ascolta["total"] == 3
    one = ascolta["entries"][0]["id"]
    audio = client.get(f"/v1/admin/voice-archive/entries/{one}/audio")
    assert audio.status_code == 200 and audio.content == FINTO
    assert audio.headers["content-type"].startswith("audio/ogg")


# ── 2 · pseudonimo, e detto per quello che è ────────────────────────────────

def test_nell_archivio_non_entrano_ne_orcid_ne_nome_ne_stanza(client, be, archivio):
    be(ANNA)
    kept = _registra(client, transcript="US 3").json()
    blob = b"".join(archivio.get(k) for k in archivio.keys())
    for k in archivio.keys():
        blob += json.dumps(archivio.head(k)["meta"]).encode()
    assert ANNA.encode() not in blob and b"1825" not in blob
    assert kept["speaker"].startswith("spk-") and ANNA not in kept["speaker"]
    assert "room" not in va.get(kept["id"])
    assert va.get(kept["id"])["pseudonymous"] is True


def test_il_parlante_e_lo_stesso_per_la_stessa_voce_e_diverso_per_un_altra():
    assert va.speaker_of(ANNA) == va.speaker_of(ANNA)
    assert va.speaker_of(ANNA) != va.speaker_of(BRUNO)
    assert va.speaker_of(None) is None
    # un altro nodo, un altro segreto, un altro parlante
    first = va.speaker_of(ANNA)
    va._MEMORY.clear()
    assert va.speaker_of(ANNA) != first


_FALSO = re.compile(r"anonimizzat|anonymi[sz]", re.IGNORECASE)


def test_anonimizzati_non_compare_nei_testi_per_l_utente_e_pseudonimi_si():
    for code in ("it", "en"):
        text = json.dumps(va.disclaimer(code), ensure_ascii=False)
        assert not _FALSO.search(text), code
    assert "pseudonimi, non anonimi" in " ".join(va.disclaimer("it")["paragraphs"])
    assert "pseudonymous, not anonymous" in " ".join(va.disclaimer("en")["paragraphs"])
    assert not _FALSO.search(va._export_readme("arc", 1))
    assert "PSEUDONYMOUS, NOT ANONYMOUS" in va._export_readme("arc", 1)


def test_il_codice_ripete_che_la_voce_identifica_chi_parla():
    source = (ROOT / "app" / "voice_archive.py").read_text(encoding="utf-8")
    assert "la voce identifica chi parla" in source.lower()
    assert "PSEUDONIMI, non anonimi" in source


# ── 3 · la scadenza sta sull'oggetto ─────────────────────────────────────────

def test_ventiquattro_mesi_mobili_dal_giorno_della_registrazione_scritti_sull_oggetto(client, be, archivio):
    be(ANNA)
    kept = _registra(client, recorded_at="2026-12-28T10:00:00Z").json()
    assert kept["recorded_at"] == "2026-12-28T10:00:00Z"
    assert kept["expires_at"] == "2028-12-28T10:00:00Z" and kept["retention_months"] == 24
    head = archivio.head(f"{va.PREFIX}{kept['id']}.audio")
    assert head["meta"]["expires-at"] == "2028-12-28T10:00:00Z", "la data sta sull'audio"
    assert va.get(kept["id"])["expires_at"] == "2028-12-28T10:00:00Z", "e sulla scheda"


def test_il_29_febbraio_e_un_ora_nel_futuro():
    leap = dt.datetime(2028, 2, 29, 9, tzinfo=UTC)
    assert va.add_months(leap, 12) == dt.datetime(2029, 2, 28, 9, tzinfo=UTC)
    received = dt.datetime(2027, 1, 1, tzinfo=UTC)
    assert va.recorded_at("2027-03-01T00:00:00Z", received) == received
    assert va.recorded_at("nonsense", received) == received


def test_la_pulizia_butta_lo_scaduto_e_lascia_stare_gli_altri(archivio):
    vecchio = va.keep(FINTO, orcid=ANNA, kind="command",
                      at=dt.datetime(2025, 1, 10, tzinfo=UTC))
    giovane = va.keep(FINTO, orcid=ANNA, kind="command",
                      at=dt.datetime(2026, 12, 1, tzinfo=UTC))
    said = va.purge(at=dt.datetime(2027, 1, 11, tzinfo=UTC))
    assert said["removed"] == [vecchio["id"]] and said["kept"] == 1
    assert va.get(vecchio["id"]) is None and va.audio(vecchio["id"]) is None
    assert va.get(giovane["id"]) is not None and va.audio(giovane["id"])[0] == FINTO


def test_la_pulizia_legge_l_oggetto_non_la_configurazione(archivio):
    """Accorciare il periodo non riscrive le date già scritte: muore quando
    l'oggetto dice. E un audio senza scheda muore con la data nei suoi metadati."""
    kept = va.keep(FINTO, orcid=ANNA, kind="command", at=dt.datetime(2026, 1, 1, tzinfo=UTC))
    va.set_settings(retention_months=1)
    assert va.purge(at=dt.datetime(2026, 6, 1, tzinfo=UTC))["removed"] == []
    archivio.delete(f"{va.PREFIX}{kept['id']}.json")
    said = va.purge(at=dt.datetime(2028, 1, 2, tzinfo=UTC))
    assert said["removed"] == [kept["id"]] and list(archivio.keys()) == []


def test_un_oggetto_senza_data_non_si_butta_e_si_dice(archivio):
    archivio.put(f"{va.PREFIX}va-strano.audio", FINTO, "audio/ogg", {})
    said = va.purge()
    assert said["undated"] == ["va-strano"] and said["removed"] == []


def test_il_periodo_e_un_impostazione_del_nodo(client, be):
    be(None)
    assert client.put("/v1/admin/voice-archive", json={"retention_months": 0}).status_code == 422
    assert client.put("/v1/admin/voice-archive", json={"retention_months": 12}).json()[
        "retention_months"] == 12
    be(ANNA)
    kept = _registra(client, recorded_at="2026-12-05T00:00:00Z").json()
    assert kept["expires_at"] == "2027-12-05T00:00:00Z"
    assert "12 mesi" in " ".join(va.disclaimer("it")["paragraphs"])


def test_la_pulizia_dei_gestori_e_il_giro_in_sottofondo(client, be, monkeypatch):
    be(None)
    assert client.post("/v1/admin/voice-archive/purge").json()["removed"] == []
    import asyncio
    ran = []
    monkeypatch.setenv("EM_VOICE_ARCHIVE_PURGE_DELAY", "0")

    def once(*a, **k):
        ran.append(1)
        raise asyncio.CancelledError()
    monkeypatch.setattr(va, "purge", once)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(va.loop())
    assert ran == [1]


# ── 4 · i due interruttori ───────────────────────────────────────────────────

def test_tutt_e_due_accesi_di_fabbrica():
    assert va.settings()["enabled"] is True and va.settings()["consent_default"] is True
    assert va.consent(ANNA) == {"given": True, "basis": "default", "at": None, "by": None,
                                "disclaimer_version": ""}


def test_un_consenso_tolto_ferma_la_registrazione_successiva(client, be, archivio):
    be(ANNA)
    assert _registra(client).status_code == 201
    tolto = client.put("/v1/me/voice-consent",
                       json={"consent": False, "disclaimer_version": va.DISCLAIMER_VERSION})
    assert tolto.status_code == 200 and tolto.json()["consent"] is False
    assert tolto.json()["said"] is True and tolto.json()["kept"] == 1
    assert tolto.json()["disclaimer_version"] == va.DISCLAIMER_VERSION
    assert tolto.json()["changed_at"]
    dopo = _registra(client)
    assert dopo.status_code == 403, "il consenso tolto ferma la registrazione dopo"
    assert len([k for k in archivio.keys() if k.endswith(".audio")]) == 1
    # Bruno non ha tolto niente: per lui si tiene
    be(BRUNO)
    assert _registra(client).status_code == 201
    # e Anna che lo ridà ricomincia alla registrazione dopo
    be(ANNA)
    client.put("/v1/me/voice-consent", json={"consent": True})
    assert _registra(client).status_code == 201


def test_il_consenso_si_legge_a_ogni_registrazione_e_non_una_volta(archivio):
    assert va.keep(FINTO, orcid=ANNA, kind="command")["kept"] is True
    va.set_consent(ANNA, False)
    assert va.keep(FINTO, orcid=ANNA, kind="command") == {"kept": False,
                                                          "why": "consent_withdrawn"}


def test_l_interruttore_del_nodo_spegne_per_tutti(client, be, archivio):
    be(None)
    off = client.put("/v1/admin/voice-archive", json={"enabled": False})
    assert off.status_code == 200 and off.json()["enabled"] is False
    for who in (ANNA, BRUNO):
        be(who)
        assert _registra(client).status_code == 409
    assert list(archivio.keys()) == []
    assert main_module.node_offers().voice["archive"]["on"] is False


def test_togliere_il_consenso_puo_buttare_subito_quelli_gia_tenuti(client, be, archivio):
    be(ANNA)
    _registra(client)
    _registra(client)
    be(BRUNO)
    _registra(client)
    be(ANNA)
    got = client.put("/v1/me/voice-consent", json={"consent": False, "forget": True}).json()
    assert got["forgotten"] == 2 and got["kept"] == 0
    assert len([k for k in archivio.keys() if k.endswith(".audio")]) == 1, "Bruno resta"


def test_un_gestore_dice_il_consenso_per_chi_glielo_chiede(client, be):
    be(None)
    got = client.put(f"/v1/admin/voice-archive/consents/{ANNA}", json={"consent": False})
    assert got.status_code == 200 and got.json()["consent"] is False
    assert va.may_keep(ANNA) == (False, "consent_withdrawn")


def test_senza_un_id_non_c_e_un_consenso_da_dire(client, be):
    be(None)
    assert client.get("/v1/me/voice-consent").status_code == 400


def test_chi_non_e_gestore_non_apre_l_archivio(client, be):
    be(ANNA)
    for path in ("/v1/admin/voice-archive", "/v1/admin/voice-archive/entries",
                 "/v1/admin/voice-archive/exports"):
        assert client.get(path).status_code == 403, path
    assert client.post("/v1/admin/voice-archive/export",
                       json={"purpose": "arc"}).status_code == 403


# ── 5 · l'esportazione ───────────────────────────────────────────────────────

def test_l_esportazione_porta_solo_chi_ha_il_consenso_e_resta_scritta(client, be):
    be(ANNA)
    anna = _registra(client, phrase="A21:it", outcome="confirmed", transcript="US 1").json()
    be(BRUNO)
    bruno = _registra(client, phrase="A21:it", outcome="corrected").json()
    # Bruno toglie il consenso DOPO aver parlato: il suo audio non esce più
    client.put("/v1/me/voice-consent", json={"consent": False})
    be(None)
    got = client.post("/v1/admin/voice-archive/export",
                      json={"purpose": "phrasebook-task-force", "phrase": "A21"})
    assert got.status_code == 200, got.text
    assert got.headers["content-type"] == "application/zip"
    bundle = zipfile.ZipFile(io.BytesIO(got.content))
    names = bundle.namelist()
    assert f"audio/{anna['id']}.ogg" in names
    assert not any(bruno["id"] in n for n in names)
    manifest = bundle.read("manifest.csv").decode()
    assert anna["id"] in manifest and bruno["id"] not in manifest
    assert ANNA not in manifest and "orcid" not in manifest.lower()
    assert bundle.read(f"audio/{anna['id']}.ogg") == FINTO
    log = client.get("/v1/admin/voice-archive/exports").json()["exports"]
    assert len(log) == 1 and log[0]["purpose"] == "phrasebook-task-force"
    assert log[0]["ids"] == [anna["id"]] and log[0]["count"] == 1 and log[0]["at"]
    assert log[0]["filters"] == {"phrase": "A21"}


def test_un_esportazione_dice_per_chi_e(client, be):
    be(None)
    assert client.post("/v1/admin/voice-archive/export",
                       json={"purpose": "  "}).status_code == 400
    assert client.get("/v1/admin/voice-archive/exports").json()["exports"] == []


def test_chi_esporta_resta_scritto_col_suo_id(be):
    va.keep(FINTO, orcid=ANNA, kind="command")
    _, logged = va.export(by=BRUNO, purpose="arc", filters={})
    assert va.exports()[0]["by"] == BRUNO and logged["count"] == 1


# ── 6 · il testo per l'utente è una bozza ───────────────────────────────────

def test_il_disclaimer_sta_sul_nodo_in_due_lingue_ed_e_una_bozza(client):
    tutto = client.get("/v1/voice/disclaimer").json()
    assert tutto["status"] == "draft" and tutto["approved"] is False
    assert tutto["languages"] == ["en", "it"] and tutto["anonymous"] is False
    it = client.get("/v1/voice/disclaimer", params={"lang": "it"}).json()
    assert it["language"] == "it" and it["draft_notice"].startswith("BOZZA")
    assert "responsabile della protezione dei dati del CNR" in it["draft_notice"]
    testo = " ".join(it["paragraphs"])
    for cosa in ("comandi e il diario", "24 mesi", "Servono soltanto", "togliere il consenso"):
        assert cosa in testo, cosa
    assert client.get("/v1/voice/disclaimer", params={"lang": "de"}).json()["language"] == "en"


def test_la_carta_del_nodo_ha_il_blocco_voice_del_contratto_di_stratifield(client):
    card = client.get("/v1/node").json()["voice"]["archive"]
    assert card["on"] is True and card["retention_months"] == 24
    assert card["retention_days"] == 730 and "until" not in card
    assert card["consent"] == "/v1/me/voice-consent" and card["consent_default"] is True
    # la stanza resta fuori anche dal percorso del deposito
    assert card["deposit"] == "/v1/voice/archive" and "{room}" not in card["deposit"]
    told = card["disclaimer"]
    assert told["version"] == va.DISCLAIMER_VERSION and told["status"] == "draft"
    assert told["approved"] is False and told["url"] == "/v1/voice/disclaimer"
    assert told["text"]["it"].startswith("Gli audio") and "BOZZA" in told["text"]["it"]
    assert "DRAFT" in told["text"]["en"]
    assert card["pseudonymous"] is True and card["anonymous"] is False


def test_la_fine_della_raccolta_si_dichiara_e_non_spegne_niente(client, be):
    be(None)
    assert client.put("/v1/admin/voice-archive", json={"until": "metà 2028"}).status_code == 422
    assert client.put("/v1/admin/voice-archive", json={"until": "2028-06-30"}).status_code == 200
    assert client.get("/v1/node").json()["voice"]["archive"]["until"] == "2028-06-30"
    assert va.may_keep(ANNA) == (True, "")


def test_il_deposito_multipart_del_contratto_di_stratifield(client, be, archivio):
    be(ANNA)
    meta = {"mode": "command", "heard": "crea l'unità 2041 nell'area bisaggio 4",
            "text": "crea l'unità 2041 nell'area B, saggio 4",
            "phrase": "F01.create_unit.it.3", "path": "rules", "outcome": "corrected",
            "proposals": ["p_81f2"], "engine": "arc-asr", "language": "it",
            "recorded_at": "2026-12-28T10:14:03Z", "seconds": 3.84,
            "disclaimer_version": "2026-12-29", "interpreter": "node"}
    got = client.post("/v1/voice/archive",
                      files={"audio": ("voce.wav", b"RIFF-finto-WAVE", "audio/wav")},
                      data={"meta": json.dumps(meta)})
    assert got.status_code == 201, got.text
    said = got.json()
    assert said["expires"] == "2028-12-28" and said["kind"] == "command"
    record = va.get(said["id"])
    assert record["transcript"] == meta["heard"] and record["final_text"] == meta["text"]
    assert record["path"] == "rules" and record["seconds"] == 3.84
    assert record["interpreter"] == "node" and record["disclaimer_version"] == "2026-12-29"
    assert record["media_type"] == "audio/wav" and record["outcome"] == "corrected"
    assert "proposals" not in record, "gli id delle proposte legherebbero la voce alla stanza"
    assert va.audio(said["id"])[0] == b"RIFF-finto-WAVE"
    # un multipart senza `audio` si rifiuta, e non scrive
    before = len(list(archivio.keys()))
    assert client.post("/v1/voice/archive", data={"meta": "{}"},
                       files={"altro": ("x", b"x")}).status_code == 400
    assert len(list(archivio.keys())) == before


def test_l_archivio_su_una_cartella_tiene_data_e_byte(tmp_path):
    store = va.DirectoryVoiceBlobs(tmp_path / "voce")
    va.use(store)
    kept = va.keep(FINTO, orcid=ANNA, kind="diary", at=dt.datetime(2025, 1, 1, tzinfo=UTC))
    assert store.head(f"{va.PREFIX}{kept['id']}.audio")["meta"]["expires-at"] == kept["expires_at"]
    assert va.entries()[0]["id"] == kept["id"]
    assert va.purge(at=dt.datetime(2027, 1, 2, tzinfo=UTC))["removed"] == [kept["id"]]
    assert list((tmp_path / "voce").iterdir()) == []


def test_le_porte_sono_scritte_in_REST_API():
    doc = (ROOT / "docs" / "REST-API.md").read_text(encoding="utf-8")
    for path in ("POST /v1/voice/archive", "GET /v1/voice/disclaimer",
                 "PUT /v1/me/voice-consent", "PUT /v1/admin/voice-archive",
                 "POST /v1/admin/voice-archive/export", "`voice`: `class`"):
        assert path in doc, path
