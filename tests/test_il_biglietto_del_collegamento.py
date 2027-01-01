"""Il biglietto monouso per aprire il collegamento alla stanza (1 gennaio 2027).

Un browser non può mandare intestazioni quando apre un WebSocket, quindi
EMStudio mette il gettone nell'indirizzo, `…/ws?token=…`, e l'indirizzo viene
scritto. Misurato sulla pila di sviluppo il 1 gennaio con un gettone finto: il
nodo lo scrive intero nel suo log, sulla riga di uvicorn
`"WebSocket /v1/rooms/…/ws?token=…" [accepted]` (logger `uvicorn.error`), e
Chrome lo stampa intero nella console quando il collegamento non si apre.

Qui si misura il contratto nuovo: `POST /v1/rooms/{id}/ws-ticket` col gettone
in `Authorization` → `{ticket, expires_in}`; `…/ws?ticket=…` lo consuma una
volta, per quella stanza, entro trenta secondi, con la scadenza del gettone
originale. E la parte che vale anche per chi resta col vecchio indirizzo: il
log del nodo non contiene più né il gettone né il biglietto, misurato su un
uvicorn vero, lanciato come lo lancia il Dockerfile.
"""

from __future__ import annotations

import logging
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

import pytest
from starlette.websockets import WebSocketDisconnect

from app import handoff_tickets as biglietti
from app import main as main_module
from app import problems
from app import ws as ws_module
from tests.test_chi_ce_e_chi_non_ce_piu import (ELISA, ROOM, _drain_join,  # noqa: F401
                                                _op, acls, client, relay)

REPO = Path(__file__).resolve().parents[1]
AUTH = {"Authorization": "Bearer t"}
T0 = 1_790_000_000.0
EXP = T0 + 3600


@pytest.fixture(autouse=True)
def registri(monkeypatch):
    """Registri nuovi a ogni prova: nessun biglietto passa da una all'altra."""
    monkeypatch.setattr(biglietti, "WS_TICKETS",
                        biglietti.Tickets(ttl_seconds=biglietti.WS_TICKET_TTL_SECONDS))
    monkeypatch.setattr(biglietti, "TICKETS", biglietti.Tickets())
    monkeypatch.setattr(biglietti, "SESSIONS", biglietti.Sessions())


@pytest.fixture
def firma(monkeypatch):
    """Una firma con la sua scadenza, e un orologio che si può spostare (la
    stessa forma di `test_il_token_che_scade.py`). L'orologio è quello del
    modulo `time`, quindi sposta anche la vita dei biglietti."""
    class Enforcing:
        enforcing = True

        def describe(self):
            return "keycloak"

    monkeypatch.setattr(ws_module.authenticator, "settings", Enforcing())
    monkeypatch.setattr(main_module.authenticator, "settings", Enforcing())
    orologio = {"now": T0}
    monkeypatch.setattr(ws_module.time, "time", lambda: orologio["now"])
    visti = []

    def be(orcid, *, exp=EXP, **altro):
        claims = {"orcid": orcid, "exp": exp, **altro}

        def verify(token):
            visti.append(token)
            return dict(claims)

        monkeypatch.setattr(ws_module.authenticator, "verify", verify)
        monkeypatch.setattr(main_module.authenticator, "require_token",
                            lambda request: dict(claims))
        return orologio
    be.visti = visti
    return be


def _biglietto(client, room=ROOM):
    dato = client.post(f"/v1/rooms/{room}/ws-ticket", headers=AUTH)
    assert dato.status_code == 200, dato.text
    return dato.json()


def _rifiutato(client, url):
    with pytest.raises(WebSocketDisconnect) as chiusa:
        with client.websocket_connect(url) as s:
            s.receive_json()
    return chiusa.value


# ── la rotta ─────────────────────────────────────────────────────────────────

def test_la_rotta_risponde_ticket_e_trenta_secondi(relay, firma, client):
    firma(ELISA)
    dato = _biglietto(client)
    assert set(dato) == {"ticket", "expires_in"}
    assert dato["expires_in"] == 30 == biglietti.WS_TICKET_TTL_SECONDS
    assert len(dato["ticket"]) >= 32


def test_senza_gettone_nell_intestazione_la_rotta_e_401(relay, client, monkeypatch):
    class Enforcing:
        enforcing = True

        def describe(self):
            return "keycloak"

    monkeypatch.setattr(main_module.authenticator, "settings", Enforcing())
    negato = client.post(f"/v1/rooms/{ROOM}/ws-ticket")
    assert negato.status_code == 401, negato.text


def test_il_registro_tiene_l_impronta_e_mai_il_segreto(relay, firma, client):
    firma(ELISA)
    segreto = _biglietto(client)["ticket"]
    tenuti = biglietti.WS_TICKETS._by_digest
    assert len(tenuti) == 1
    assert segreto not in tenuti
    assert all(segreto not in repr(t) for t in tenuti.values())


# ── il biglietto alla porta ──────────────────────────────────────────────────

def test_il_biglietto_apre_la_stanza_e_host_info_lo_dice(relay, firma, client):
    firma(ELISA)
    biglietto = _biglietto(client)["ticket"]
    prima = len(firma.visti)
    with client.websocket_connect(f"/v1/rooms/{ROOM}/ws?ticket={biglietto}") as s:
        host = _drain_join(s)
        assert host["author"] == ELISA
        assert host["can_write"] is True
        assert host["ws_ticket"] is True
    # la porta non ha verificato nessun gettone: le pretese venivano dal biglietto
    assert len(firma.visti) == prima


def test_il_biglietto_vale_una_volta_sola(relay, firma, client):
    firma(ELISA)
    biglietto = _biglietto(client)["ticket"]
    with client.websocket_connect(f"/v1/rooms/{ROOM}/ws?ticket={biglietto}") as s:
        _drain_join(s)
    chiusa = _rifiutato(client, f"/v1/rooms/{ROOM}/ws?ticket={biglietto}")
    assert chiusa.code == 4401
    assert chiusa.reason == ws_module.TICKET_REFUSED


def test_scaduto_non_vale(relay, firma, client):
    orologio = firma(ELISA)
    biglietto = _biglietto(client)["ticket"]
    orologio["now"] = T0 + biglietti.WS_TICKET_TTL_SECONDS + 1
    chiusa = _rifiutato(client, f"/v1/rooms/{ROOM}/ws?ticket={biglietto}")
    assert chiusa.code == 4401
    assert chiusa.reason == ws_module.TICKET_REFUSED


def test_a_ventinove_secondi_vale_ancora(relay, firma, client):
    orologio = firma(ELISA)
    biglietto = _biglietto(client)["ticket"]
    orologio["now"] = T0 + biglietti.WS_TICKET_TTL_SECONDS - 1
    with client.websocket_connect(f"/v1/rooms/{ROOM}/ws?ticket={biglietto}") as s:
        assert _drain_join(s)["author"] == ELISA


def test_non_vale_su_un_altra_stanza(relay, firma, client):
    firma(ELISA)
    biglietto = _biglietto(client)["ticket"]
    chiusa = _rifiutato(client, f"/v1/rooms/altra-stanza/ws?ticket={biglietto}")
    assert chiusa.code == 4401
    # LA STESSA FRASE dei due casi di sopra: chi tira a indovinare non impara
    # se quel biglietto è esistito, né per quale stanza
    assert chiusa.reason == ws_module.TICKET_REFUSED


def test_uno_sconosciuto_chiude_con_la_stessa_frase(relay, firma, client):
    firma(ELISA)
    chiusa = _rifiutato(client, f"/v1/rooms/{ROOM}/ws?ticket=mai-esistito-ma-lungo")
    assert (chiusa.code, chiusa.reason) == (4401, ws_module.TICKET_REFUSED)


def test_un_biglietto_rifiutato_non_ripiega_sul_gettone_accanto(relay, firma, client):
    firma(ELISA)
    chiusa = _rifiutato(client, f"/v1/rooms/{ROOM}/ws?ticket=falso&token=t")
    assert (chiusa.code, chiusa.reason) == (4401, ws_module.TICKET_REFUSED)


# ── la scadenza del gettone originale ────────────────────────────────────────

def test_non_apre_se_il_gettone_e_scaduto_fra_emissione_e_apertura(relay, firma, client):
    """Il gettone scade fra quindici secondi, il biglietto fra trenta: dopo
    venti secondi il biglietto è vivo ma il gettone no, e la porta rifiuta come
    rifiuterebbe il gettone."""
    orologio = firma(ELISA, exp=T0 + 15)
    biglietto = _biglietto(client)["ticket"]
    orologio["now"] = T0 + 20
    chiusa = _rifiutato(client, f"/v1/rooms/{ROOM}/ws?ticket={biglietto}")
    assert chiusa.code == 4401


def test_non_allunga_un_gettone_la_regola_del_4401_resta(relay, firma, client):
    """Entrati col biglietto, si scrive finché il gettone ORIGINALE vale; un
    secondo dopo la sua scadenza, `denied` e 4401, come per chi entra col
    gettone (`test_il_token_che_scade.py`)."""
    orologio = firma(ELISA, exp=T0 + 60)
    biglietto = _biglietto(client)["ticket"]
    with client.websocket_connect(f"/v1/rooms/{ROOM}/ws?ticket={biglietto}") as s:
        assert _drain_join(s)["can_write"] is True
        membro = next(iter(relay.peek(ROOM).members.values()))
        assert membro.token_exp == T0 + 60
        s.send_json(_op("prima", "2027-01-01T09:00:00Z"))
        assert s.receive_json()["payload"]["applied"] is True

        orologio["now"] = T0 + 61
        s.send_json(_op("dopo", "2027-01-01T09:01:01Z"))
        rifiuto = s.receive_json()
        assert rifiuto["type"] == "denied"
        assert "expired" in rifiuto["payload"]["reason"]
        with pytest.raises(WebSocketDisconnect) as chiusa:
            s.receive_json()
    assert chiusa.value.code == 4401


# ── due riscatti insieme ─────────────────────────────────────────────────────

def test_due_riscatti_insieme_ne_vince_uno_solo():
    """Il lucchetto, sul registro del collegamento: otto fili, un vincitore."""
    biglietto = biglietti.WS_TICKETS.mint(ROOM, ELISA, "Elisa",
                                          claims={"orcid": ELISA, "exp": time.time() + 60})
    esiti = []
    via = threading.Barrier(8)

    def spendi():
        via.wait()
        esiti.append(ws_module._spend_ws_ticket(biglietto, ROOM) is not None)

    fili = [threading.Thread(target=spendi) for _ in range(8)]
    for f in fili:
        f.start()
    for f in fili:
        f.join()
    assert esiti.count(True) == 1, esiti


def test_due_porte_insieme_ne_entra_una_sola(relay, firma, client):
    firma(ELISA)
    biglietto = _biglietto(client)["ticket"]
    with client.websocket_connect(f"/v1/rooms/{ROOM}/ws?ticket={biglietto}") as prima:
        _drain_join(prima)
        chiusa = _rifiutato(client, f"/v1/rooms/{ROOM}/ws?ticket={biglietto}")
        assert chiusa.code == 4401


# ── due registri, non uno ────────────────────────────────────────────────────

def test_il_biglietto_del_collegamento_non_si_riscatta_come_ingresso(relay, firma, client):
    firma(ELISA)
    biglietto = _biglietto(client)["ticket"]
    risposta = client.post("/v1/handoff/redeem", json={"ticket": biglietto, "room": ROOM})
    assert risposta.status_code == 410, risposta.text
    # …e non è stato toccato: apre ancora il collegamento
    with client.websocket_connect(f"/v1/rooms/{ROOM}/ws?ticket={biglietto}") as s:
        assert _drain_join(s)["author"] == ELISA


def test_il_biglietto_d_ingresso_non_apre_il_collegamento(relay, firma, client):
    firma(ELISA)
    ingresso = biglietti.TICKETS.mint(ROOM, ELISA, "Elisa")
    chiusa = _rifiutato(client, f"/v1/rooms/{ROOM}/ws?ticket={ingresso}")
    assert (chiusa.code, chiusa.reason) == (4401, ws_module.TICKET_REFUSED)


def test_un_token_di_sessione_di_un_altra_stanza_non_ottiene_il_biglietto(
        relay, firma, client):
    firma(ELISA, em_room="altra-stanza")
    negato = client.post(f"/v1/rooms/{ROOM}/ws-ticket", headers=AUTH)
    assert negato.status_code == 403, negato.text


# ── la convivenza ────────────────────────────────────────────────────────────

def test_una_pagina_che_non_conosce_il_biglietto_entra_ancora_con_token(
        relay, firma, client):
    firma(ELISA)
    with client.websocket_connect(f"/v1/rooms/{ROOM}/ws?token=t") as s:
        host = _drain_join(s)
        assert host["author"] == ELISA
        assert host["can_write"] is True


def test_health_dichiara_ws_ticket(client):
    capacita = client.get("/v1/health").json()["capabilities"]
    assert capacita["ws_ticket"] is True


# ── niente gettone nei log ───────────────────────────────────────────────────

def test_il_filtro_oscura_token_e_ticket_e_lascia_il_resto():
    riga = '127.0.0.1:1 - "WebSocket /v1/rooms/a/ws?token=AAA.BBB.CCC&since=2027" [accepted]'
    assert problems.hide_in_url(riga) == (
        '127.0.0.1:1 - "WebSocket /v1/rooms/a/ws?token=<hidden>&since=2027" [accepted]')
    assert problems.hide_in_url("/ws?since=x&ticket=segreto") == "/ws?since=x&ticket=<hidden>"
    assert problems.hide_in_url("/v1/health") == "/v1/health"


def test_il_filtro_non_rompe_il_formatter_d_accesso_di_uvicorn():
    """`uvicorn.access` legge i suoi argomenti per posizione: il filtro li
    riscrive uno per uno e la riga esce intera, senza il segreto."""
    from uvicorn.logging import AccessFormatter

    record = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1,
                               '%s - "%s %s HTTP/%s" %d',
                               ("127.0.0.1:5", "GET", "/v1/x?token=SEGRETO", "1.1", 200),
                               None)
    assert problems.URL_SECRET_FILTER.filter(record) is True
    riga = AccessFormatter('%(client_addr)s - "%(request_line)s" %(status_code)s',
                           use_colors=False).format(record)
    assert "SEGRETO" not in riga
    assert "token=<hidden>" in riga


def _porta_libera() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_il_log_del_nodo_vero_non_contiene_il_gettone_ne_il_biglietto(tmp_path):
    """Misurato, non dedotto: uvicorn lanciato come nel Dockerfile, a livello
    INFO (quello della pila), un socket aperto con `?token=` e uno con
    `?ticket=`, e il log del processo letto per intero."""
    import asyncio

    import websockets

    porta = _porta_libera()
    env = {k: v for k, v in os.environ.items()
           if k not in ("OIDC_ISSUER", "TOKEN_ENDPOINT", "CLIENT_ID_em", "OIDC_AUDIENCE")}
    env["PYTHONPATH"] = str(REPO) + os.pathsep + env.get("PYTHONPATH", "")
    env[problems.ENV_SWITCH] = "0"   # nessun registro dei problemi fuori da tmp
    log_path = tmp_path / "nodo.log"
    with open(log_path, "w") as log:
        proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1",
             "--port", str(porta), "--log-level", "info"],
            cwd=str(tmp_path), env=env, stdout=log, stderr=subprocess.STDOUT)
        try:
            base = f"http://127.0.0.1:{porta}"
            for _ in range(200):
                try:
                    urllib.request.urlopen(base + "/health", timeout=1)
                    break
                except Exception:
                    if proc.poll() is not None:
                        raise RuntimeError(log_path.read_text())
                    time.sleep(0.1)
            else:
                raise RuntimeError("il nodo non è salito: " + log_path.read_text())

            gettone = "GETTONEFINTO" + "x" * 20
            biglietto = "BIGLIETTOFINTO" + "y" * 20

            async def apri(query):
                url = f"ws://127.0.0.1:{porta}/v1/rooms/prova-log/ws?{query}"
                try:
                    async with websockets.connect(url, open_timeout=5) as s:
                        await asyncio.wait_for(s.recv(), 5)
                except Exception:
                    pass

            asyncio.run(apri(f"token={gettone}&since=2027-01-01T00:00:00Z"))
            asyncio.run(apri(f"ticket={biglietto}"))
            urllib.request.urlopen(base + f"/v1/health?token={gettone}", timeout=5)
            time.sleep(0.5)
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()

    testo = log_path.read_text()
    # la riga c'è: il log non è muto, ha solo perso il segreto
    assert "WebSocket /v1/rooms/prova-log/ws?token=<hidden>&since=" in testo, testo
    assert "ws?ticket=<hidden>" in testo, testo
    assert "/v1/health?token=<hidden>" in testo, testo
    assert gettone not in testo
    assert biglietto not in testo
