"""L'indirizzo a scadenza, l'elenco delle registrazioni, i riscontri, il finto.

NIGHT MCP3, 15 dicembre 2026, dopo la riunione T7.3 con ARC. Quello che si
tiene fermo qui è il contratto con un partner che non ha un token di questo
nodo e non deve averne uno: legge un audio da un indirizzo che scade, e il
nodo sa dire chi gliel'ha dato.
"""

from __future__ import annotations

import importlib.util
import pathlib

import pytest
from fastapi.testclient import TestClient

from app import main as main_module                       # noqa: E402
from app import phrasebook_feedback as feedback_module    # noqa: E402
from app import proposals as proposals_module             # noqa: E402
from app import recordings as recordings_module           # noqa: E402
from app import ws as ws_module                           # noqa: E402
from app.access import InMemoryAclStore                   # noqa: E402
from app.assets import InMemoryAssetStore                 # noqa: E402
from app.main import app                                  # noqa: E402
from app.rooms import RoomRegistry                        # noqa: E402
from app.store import InMemoryRoomStore, InMemorySnapshotStore  # noqa: E402

AUDIO = b"non sono davvero un'onda, ma basto"
ANNA = "0000-0002-1825-0097"
BRUNO = "0000-0001-5109-3700"
AUTH = {"Authorization": "Bearer t"}


@pytest.fixture(autouse=True)
def nodo(monkeypatch, tmp_path):
    store = InMemorySnapshotStore()
    registry = RoomRegistry(store, InMemoryRoomStore())
    monkeypatch.setattr(ws_module, "SNAPSHOT_STORE", store)
    monkeypatch.setattr(ws_module, "ROOMS", registry)
    monkeypatch.setattr(ws_module, "ACL_STORE", InMemoryAclStore())
    monkeypatch.setattr(main_module, "ASSET_STORE", InMemoryAssetStore())
    monkeypatch.setattr(recordings_module, "ADDRESSES", recordings_module.Addresses())
    monkeypatch.setenv("EM_PHRASEBOOK_DIR", str(tmp_path / "frasario"))
    monkeypatch.delenv("EM_PUBLIC_BASE", raising=False)
    return registry


@pytest.fixture
def client():
    return TestClient(app)


def _deposita(client, room="cantiere"):
    """Una stanza con un audio dentro, agganciato a una US, con una
    trascrizione: il minimo che l'elenco deve saper raccontare."""
    put = client.put(f"/v1/rooms/{room}/asset", content=AUDIO,
                     params={"media_type": "audio/ogg"})
    assert put.status_code in (200, 201), put.text
    ref = put.json()["ref"]
    digest = ref.split(":", 1)[1]
    doc = {"header": {"format": "em.json", "version": "1.0"},
           "graphs": {room: {"graph_id": room, "name": room, "nodes": [
               {"id": "rec1", "node_type": "resource", "name": "diario di Anna",
                "data": {"checksum": digest, "mode": "diario",
                         "duration_seconds": 420, "author": ANNA,
                         "created": "2026-12-15T09:30:00Z",
                         "media_type": "audio/ogg"}},
               {"id": "US1", "node_type": "US", "name": "US 1", "data": {}},
               {"id": "tr1", "node_type": "resource", "name": "trascrizione v1",
                "data": {"checksum": "bb", "transcript_of": digest,
                         "engine": "arc-asr-offline", "version": 1}}],
               "edges": [{"source": "US1", "target": "rec1",
                          "edge_type": "has_documentation"}]}},
           "active_graph_id": room}
    ws_module.SNAPSHOT_STORE.put(room, doc)
    ws_module.ROOMS.forget(room)
    return ref


def test_l_elenco_dice_modo_unita_e_trascrizioni(client):
    ref = _deposita(client)
    answer = client.get("/v1/rooms/cantiere/recordings", headers=AUTH)
    assert answer.status_code == 200, answer.text
    rows = answer.json()["recordings"]
    assert len(rows) == 1, rows
    row = rows[0]
    assert row["ref"] == ref
    assert row["mode"] == "diary", "il modo si legge, non si indovina"
    assert row["duration_seconds"] == 420
    assert row["held"] is True and row["media_type"] == "audio/ogg"
    assert [u["id"] for u in row["units"]] == ["US1"]
    assert row["transcripts"][0]["engine"] == "arc-asr-offline"


def test_una_registrazione_senza_modo_dichiarato_e_unknown(client):
    put = client.put("/v1/rooms/muta/asset", content=AUDIO,
                     params={"media_type": "audio/ogg"})
    digest = put.json()["ref"].split(":", 1)[1]
    ws_module.SNAPSHOT_STORE.put("muta", {
        "header": {"format": "em.json", "version": "1.0"},
        "graphs": {"muta": {"graph_id": "muta", "nodes": [
            {"id": "r", "node_type": "resource",
             "data": {"checksum": digest, "media_type": "audio/ogg"}}],
            "edges": []}}, "active_graph_id": "muta"})
    ws_module.ROOMS.forget("muta")
    rows = client.get("/v1/rooms/muta/recordings", headers=AUTH).json()["recordings"]
    assert rows[0]["mode"] == "unknown"


def test_l_indirizzo_scade_vale_per_quell_oggetto_e_si_scrive(client):
    ref = _deposita(client)
    given = client.post(f"/v1/rooms/cantiere/recordings/{ref}/address",
                        json={"engine": "arc-asr-offline", "seconds": 120},
                        headers=AUTH)
    assert given.status_code == 200, given.text
    body = given.json()
    assert body["signed_by"] == "node", "senza object store firma il nodo"
    assert body["expires_in"] == 120
    assert body["max_seconds"] == recordings_module.MAX_SECONDS

    # il rilascio è scritto: chi, quale motore, quando, fino a quando
    rilasci = recordings_module.ADDRESSES.released(ref=ref, room_id="cantiere")
    assert len(rilasci) == 1 and rilasci[0]["engine"] == "arc-asr-offline"
    assert rilasci[0]["expires_at"] > rilasci[0]["issued_at"]

    # e l'indirizzo apre i byte, SENZA token: è il punto
    opened = client.get(body["url"])
    assert opened.status_code == 200, opened.text
    assert opened.content == AUDIO

    # lo stesso lasciapassare su un altro oggetto non apre niente
    altrove = body["url"].replace(ref.split(":", 1)[1], "a" * 64)
    assert client.get(altrove).status_code in (403, 404)


def test_un_indirizzo_scaduto_non_apre(client):
    """La scadenza si prova invecchiando il lasciapassare, non l'orologio del
    processo: un test che sposta `time.time` sposta anche tutto il resto."""
    ref = _deposita(client)
    url = client.post(f"/v1/rooms/cantiere/recordings/{ref}/address",
                      json={"seconds": 30}, headers=AUTH).json()["url"]
    assert client.get(url).status_code == 200, "appena dato, apre"
    for lasciapassare in recordings_module.ADDRESSES._passes.values():
        lasciapassare.expires_at = 0.0
    assert client.get(url).status_code == 403


def test_un_diario_lungo_si_legge_a_pezzi(client):
    """Un'ora di diario non passa intera dalla memoria del nodo.

    Il lettore chiede un pezzo per volta, come fa EMStudio con i `.3tz`: la
    rotta risponde 206 con il pezzo giusto, dice quanto è grande il tutto, e
    dichiara di saper rispondere a pezzi anche quando nessuno lo chiede.
    """
    ref = _deposita(client)
    url = client.post(f"/v1/rooms/cantiere/recordings/{ref}/address",
                      json={"seconds": 120}, headers=AUTH).json()["url"]

    intero = client.get(url)
    assert intero.status_code == 200
    assert intero.headers["accept-ranges"] == "bytes"

    pezzo = client.get(url, headers={"Range": "bytes=2-5"})
    assert pezzo.status_code == 206, pezzo.text
    assert pezzo.content == AUDIO[2:6]
    assert pezzo.headers["content-range"] == f"bytes 2-5/{len(AUDIO)}"

    coda = client.get(url, headers={"Range": "bytes=-3"})
    assert coda.status_code == 206 and coda.content == AUDIO[-3:]


def test_un_pezzo_fuori_dall_oggetto_si_dice(client):
    ref = _deposita(client)
    url = client.post(f"/v1/rooms/cantiere/recordings/{ref}/address",
                      json={"seconds": 120}, headers=AUTH).json()["url"]
    oltre = client.get(url, headers={"Range": f"bytes={len(AUDIO) + 10}-"})
    assert oltre.status_code == 416
    assert oltre.headers["content-range"] == f"bytes */{len(AUDIO)}"


def test_un_pezzo_senza_indirizzo_non_si_prende(client):
    """La scadenza vale anche per chi chiede un pezzo: il controllo viene
    prima, e un lasciapassare morto non apre nemmeno il primo chilobyte."""
    ref = _deposita(client)
    url = client.post(f"/v1/rooms/cantiere/recordings/{ref}/address",
                      json={"seconds": 30}, headers=AUTH).json()["url"]
    for lasciapassare in recordings_module.ADDRESSES._passes.values():
        lasciapassare.expires_at = 0.0
    assert client.get(url, headers={"Range": "bytes=0-9"}).status_code == 403


def test_l_indirizzo_vuole_byte_che_ci_sono(client):
    _deposita(client)
    manca = client.post(f"/v1/rooms/cantiere/recordings/sha256:{'c' * 64}/address",
                        headers=AUTH, json={})
    assert manca.status_code == 404, manca.text


def test_il_riscontro_si_tiene_anche_per_una_frase_sconosciuta(client):
    kept = client.post("/v1/phrasebook/feedback", headers=AUTH, json={
        "phrase_id": "ZZ99", "language": "it", "text": "prova prova",
        "worked": False, "note": "ha capito un'altra unità", "room": "cantiere"})
    assert kept.status_code == 200, kept.text
    assert kept.json()["kept"] is True
    assert kept.json()["phrase_known"] is False, "ZZ99 non è del frasario"
    assert kept.json()["total"] == 1

    csv_text = client.get("/v1/phrasebook/feedback.csv", headers=AUTH).text
    assert "phrase_id,language,family,tool" in csv_text
    assert "ha capito un'altra unità" in csv_text
    assert "name" not in csv_text.splitlines()[0], "niente nomi di persona"


def test_il_nodo_conta_i_riscontri(client):
    client.post("/v1/phrasebook/feedback", headers=AUTH,
                json={"phrase_id": "A21", "worked": True})
    said = client.get("/v1/node").json()["phrasebook"]
    assert said["feedback"] == 1


def test_un_riscontro_senza_frase_si_rifiuta(client):
    answer = client.post("/v1/phrasebook/feedback", headers=AUTH, json={})
    assert answer.status_code == 400


def _proposta(room, ops, risk="ordinary"):
    made = proposals_module.PROPOSALS.add(room, ops=ops, person=ANNA,
                                          graph_id=room, risk=risk)
    return made["id"] if isinstance(made, dict) else made


def test_una_selezione_si_conferma_in_un_gesto(client):
    _deposita(client, "lavoro")
    nodo = {"id": "US9", "node_type": "US", "name": "US 9", "data": {}}
    first = _proposta("lavoro", [{"op": "add_node", "id": "US9", "node": nodo,
                                  "ts": "2026-12-15T10:00:00Z"}])
    second = _proposta("lavoro", [{"op": "add_node", "id": "US10",
                                   "node": {**nodo, "id": "US10", "name": "US 10"},
                                   "ts": "2026-12-15T10:00:01Z"}])
    answer = client.post("/v1/rooms/lavoro/proposals", headers=AUTH,
                         json={"action": "confirm", "ids": [first, second],
                               "gesture": "touch"})
    assert answer.status_code == 200, answer.text
    assert answer.json()["applied"] == 2
    assert proposals_module.PROPOSALS.waiting("lavoro") == []


def test_una_selezione_con_una_delicata_senza_gesto_si_rifiuta_intera(client):
    _deposita(client, "delicata")
    buona = _proposta("delicata", [{"op": "add_node", "id": "US11",
                                    "node": {"id": "US11", "node_type": "US",
                                             "name": "US 11", "data": {}},
                                    "ts": "2026-12-15T10:00:00Z"}])
    rischiosa = _proposta("delicata", [{"op": "remove_node", "node_id": "US1",
                                        "ts": "2026-12-15T10:00:01Z"}],
                          risk="delicate")
    answer = client.post("/v1/rooms/delicata/proposals", headers=AUTH,
                         json={"action": "confirm", "ids": [buona, rischiosa],
                               "gesture": "voice"})
    assert answer.status_code == 409, answer.text
    # NESSUNA è stata presa: una conferma a metà è la cosa che non si disfa
    restano = {p["id"] for p in proposals_module.PROPOSALS.waiting("delicata")}
    assert restano == {buona, rischiosa}


def test_tieni_solo_il_diario_butta_tutte_le_proposte(client):
    _deposita(client, "solo-diario")
    _proposta("solo-diario", [{"op": "add_node", "id": "US12",
                               "node": {"id": "US12", "node_type": "US",
                                        "name": "US 12", "data": {}},
                               "ts": "2026-12-15T10:00:00Z"}])
    answer = client.post("/v1/rooms/solo-diario/proposals", headers=AUTH,
                         json={"action": "discard"})
    assert answer.status_code == 200, answer.text
    assert answer.json()["applied"] == 0
    assert proposals_module.PROPOSALS.waiting("solo-diario") == []


# ── il finto ARC ────────────────────────────────────────────────────────────

MOCK = (pathlib.Path(__file__).resolve().parent.parent
        / "dev-stack" / "arc-asr-mock" / "app.py")


def _mock_app():
    spec = importlib.util.spec_from_file_location("arc_asr_mock", MOCK)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module.app


def test_il_finto_dichiara_di_essere_finto():
    with TestClient(_mock_app()) as mock:
        said = mock.get("/health").json()
        assert said["mock"] is True and said["engine"] == "arc-asr-mock"


def test_il_finto_offline_legge_un_indirizzo_e_rende_i_tempi():
    with TestClient(_mock_app()) as mock:
        answer = mock.post("/transcribe", json={
            "url": "https://nodo/v1/rooms/r/recordings/sha256:aa/bytes?pass=x",
            "language": "it", "text": "US 105 marrone scuro"})
        assert answer.status_code == 200, answer.text
        body = answer.json()
        assert body["text"] == "US 105 marrone scuro"
        assert [s["text"] for s in body["segments"]] == ["US", "105", "marrone", "scuro"]
        assert body["segments"][0]["start"] < body["segments"][-1]["end"]
        assert body["read_from"].endswith("pass=x")


def test_il_finto_offline_vuole_un_indirizzo():
    with TestClient(_mock_app()) as mock:
        assert "error" in mock.post("/transcribe", json={}).json()


def test_il_finto_in_streaming_manda_parziali_e_un_finale():
    with TestClient(_mock_app()) as mock:
        with mock.websocket_connect("/stream") as socket:
            socket.send_json({"text": "US 105 compatta"})
            kinds = []
            for _ in range(4):
                message = socket.receive_json()
                kinds.append(message["type"])
                if message["type"] == "final":
                    assert message["text"] == "US 105 compatta"
                    assert message["mock"] is True
                    break
            assert kinds[0] == "partial" and kinds[-1] == "final"
