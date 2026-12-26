"""Una stanza che non si apre lo dice (MICRO-DTC8, punto 3).

All'ingresso un segnale riconoscibile, distinto dalla rete e dai permessi, così
EMStudio può offrire la riparazione a chi può farla:

* il socket manda `room_unreadable` (con `may_repair` e la rotta) e chiude con
  4503 — non 1011, non 4401/4403;
* le rotte HTTP rispondono 503 con `X-EM-Room-Unreadable: true` e
  `code: room_unreadable`;
* chi può riparare è l'operatore o chi gestisce la stanza, letto dalle
  concessioni e mai dal documento; chi non ha nessun ruolo sente quello che
  sentiva prima, come davanti a ogni porta chiusa;
* una stanza che si apre ma ha un guasto aperto lo dice in `host_info`.
"""

from __future__ import annotations

import pytest
from starlette.websockets import WebSocketDisconnect

from app import ws as ws_module
from tests.test_asset_rights import ANNA, BRUNO, CARLA
from tests.test_la_stanza_che_non_si_legge import (  # noqa: F401 — fixtures
    HEAD, client, su_disco, whoever)

ESTRANEO = "0000-0003-1111-2222"
OPERA = "0000-0002-9079-593X"


def _entra(client, room="pozzo"):
    """→ (i frame ricevuti, il codice di chiusura)."""
    frames = []
    with client.websocket_connect(f"/v1/rooms/{room}/ws?token=t") as socket:
        try:
            for _ in range(5):
                frames.append(socket.receive_json())
        except WebSocketDisconnect as exc:
            return frames, exc.code
    return frames, None


@pytest.mark.parametrize("chi,ripara", [(ANNA, True), (CARLA, False), (BRUNO, False)])
def test_il_socket_dice_che_la_stanza_non_si_apre(client, su_disco, whoever, chi, ripara):
    su_disco["rompi"]("pozzo")
    whoever(chi)
    frames, code = _entra(client)
    assert code == ws_module.UNREADABLE_CLOSE == 4503
    [frame] = frames
    assert frame["type"] == "room_unreadable"
    payload = frame["payload"]
    assert payload["code"] == "room_unreadable" and payload["room"] == "pozzo"
    assert payload["may_repair"] is ripara
    assert (payload["repair"] == "/v1/rooms/pozzo/repair") is ripara
    assert "riparato" in payload["detail"]


def test_l_operatore_senza_ruolo_puo_riparare(client, su_disco, whoever, monkeypatch):
    monkeypatch.setenv("EM_OPERATORS", OPERA)
    su_disco["rompi"]("pozzo")
    whoever(OPERA)
    frames, code = _entra(client)
    assert code == 4503 and frames[0]["payload"]["may_repair"] is True


def test_chi_non_ha_ruolo_sente_la_porta_chiusa_di_sempre(client, su_disco, whoever):
    su_disco["rompi"]("pozzo")
    whoever(ESTRANEO)
    frames, code = _entra(client)
    assert code == 4403 and frames == []


def test_le_rotte_http_dicono_lo_stesso(client, su_disco, whoever):
    su_disco["rompi"]("pozzo")
    whoever(ANNA)
    answer = client.get("/v1/rooms/pozzo/document", headers=HEAD)
    assert answer.status_code == 503
    assert answer.headers["X-EM-Room-Unreadable"] == "true"
    body = answer.json()
    assert body["code"] == "room_unreadable" and body["may_repair"] is True
    whoever(CARLA)
    body = client.get("/v1/rooms/pozzo/document", headers=HEAD).json()
    assert body["code"] == "room_unreadable" and body["may_repair"] is False
    whoever(ESTRANEO)
    answer = client.get("/v1/rooms/pozzo/document", headers=HEAD)
    assert answer.status_code == 503
    assert "X-EM-Room-Unreadable" not in answer.headers
    assert "code" not in answer.json()


def test_una_stanza_sana_entra_come_sempre_e_host_info_dice_i_guasti(
        client, su_disco, whoever):
    whoever(CARLA)
    with client.websocket_connect("/v1/rooms/scavo/ws?token=t") as socket:
        host = socket.receive_json()
        assert host["type"] == "host_info" and host["payload"]["room_fault"] is None
    su_disco["registry"].faults.failed("scavo", ValueError("diritti"), origin="rights")
    whoever(ANNA)
    with client.websocket_connect("/v1/rooms/scavo/ws?token=t") as socket:
        host = socket.receive_json()
        assert host["payload"]["room_fault"] == {
            "origin": "rights", "may_repair": True, "repair": "/v1/rooms/scavo/repair"}
