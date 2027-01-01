"""«Apri con EMStudio» dura finché si lavora, fino a otto ore (1 gennaio 2027).

Punto 2 della nota della chat «EMStudio · sviluppo» del 30 dicembre 2026,
deciso da E.D. quel giorno alle 10:05. La sessione che nasce dal biglietto
d'ingresso (`POST /v1/handoff/redeem`, token `emh_…`) durava dieci minuti e
non si rinnovava: chi entrava così si vedeva «accesso scaduto · rientra»
mentre lavorava.

Adesso la porta della stanza la rinnova finché la persona è collegata (manda
frame: il battito `still_here` basta) e ha ancora un ruolo, a passi di dieci
minuti, con un tetto di otto ore dall'ingresso. Qui si misura:

· si rinnova mentre la persona è collegata, anche per REST, e la pagina lo sa
  (`session_renewed`, `host_info.session`);
· non si rinnova oltre le otto ore;
· non si rinnova a ruolo tolto;
· non si rinnova a collegamento caduto;
· una sessione vecchia scade come prima, e un frame dopo la scadenza non la
  riapre;
· il biglietto del collegamento di stamattina, chiesto con un token nato da
  «Apri con…», apre ancora la stanza, e il rinnovo vale anche lì.

Nessun gettone vero: l'orologio è spostato a mano, i token di sessione sono
quelli che il registro in memoria emette nella prova e muoiono con lei.
"""

from __future__ import annotations

import pytest
from starlette.websockets import WebSocketDisconnect

from app import handoff_tickets as biglietti
from app import main as main_module
from app import ws as ws_module
from app.access import Acl
from app.wire import WIRE
from tests.test_chi_ce_e_chi_non_ce_piu import (ANNA, CARLO, ELISA, ROOM,  # noqa: F401
                                                _drain_join, _op, acls, client,
                                                relay)

T0 = 1_790_000_000.0
PASSO = biglietti.SESSION_TTL_SECONDS
TETTO = biglietti.SESSION_MAX_SECONDS


@pytest.fixture(autouse=True)
def registri(monkeypatch):
    """Registri nuovi a ogni prova: nessuna sessione passa da una all'altra."""
    monkeypatch.setattr(biglietti, "WS_TICKETS",
                        biglietti.Tickets(ttl_seconds=biglietti.WS_TICKET_TTL_SECONDS))
    monkeypatch.setattr(biglietti, "TICKETS", biglietti.Tickets())
    monkeypatch.setattr(biglietti, "SESSIONS", biglietti.Sessions())


@pytest.fixture
def orologio(monkeypatch):
    """Il nodo che fa sul serio, con un orologio che si sposta.

    Il verificatore è quello VERO per i token `emh_` (la strada di
    `auth.Authenticator.verify`, che legge il registro delle sessioni): queste
    prove misurano il nodo, non un finto. Un token del realm, qui, è Elisa con
    un'ora davanti."""
    class Enforcing:
        enforcing = True

        def describe(self):
            return "keycloak"

    for module in (ws_module, main_module):
        monkeypatch.setattr(module.authenticator, "settings", Enforcing())
    vero = ws_module.authenticator.verify

    def verify(token):
        if str(token).startswith("emh_"):
            return vero(token)
        return {"orcid": ELISA, "name": "Elisa", "exp": ora["now"] + 3600}

    monkeypatch.setattr(ws_module.authenticator, "verify", verify)
    monkeypatch.setattr(main_module.authenticator, "verify", verify)
    ora = {"now": T0}
    # `time` è un modulo solo: sposta anche il registro delle sessioni
    monkeypatch.setattr(ws_module.time, "time", lambda: ora["now"])
    return ora


def _entra(client):
    """«Apri con EMStudio»: il biglietto d'ingresso, riscattato dalla rotta
    vera. Torna il token di sessione."""
    biglietto = biglietti.TICKETS.mint(ROOM, ELISA, "Elisa")
    dato = client.post("/v1/handoff/redeem", json={"ticket": biglietto, "room": ROOM})
    assert dato.status_code == 200, dato.text
    assert dato.json()["expires_in"] == PASSO
    return dato.json()["access_token"]


def _battito():
    return {"v": WIRE, "type": "still_here", "source": "test", "payload": {}}


def _whoami(client, token):
    return client.get("/v1/whoami", headers={"Authorization": f"Bearer {token}"}).status_code


def _fino_alla_risposta(socket):
    """Legge i frame fino alla risposta a un'operazione; torna (risposta, visti)."""
    visti = []
    while True:
        frame = socket.receive_json()
        visti.append(frame)
        if frame["type"] in ("ack", "denied") or "applied" in (frame.get("payload") or {}):
            return frame, visti


#: quanti frame la porta ha finito di guardare per il rinnovo (vedi `_lavora`)
SENTITI = {"n": 0}


@pytest.fixture(autouse=True)
def conta_i_battiti(monkeypatch):
    vero = ws_module._renew_session

    async def contato(room, member, websocket):
        try:
            await vero(room, member, websocket)
        finally:
            SENTITI["n"] += 1

    monkeypatch.setattr(ws_module, "_renew_session", contato)


def _lavora(socket, ora, fino_a, ogni=60):
    """La persona resta collegata: un battito ogni `ogni` secondi fino a `fino_a`.

    **Un battito alla volta, aspettando che la porta l'abbia guardato** prima
    di spostare l'orologio: il socket della prova gira su un altro filo, e
    senza aspettare l'orologio correva avanti di ore mentre la porta leggeva
    ancora il primo battito (trovato con la batteria intera: la prova delle
    otto ore era rossa una volta su due, con la sessione scaduta fra due
    battiti «di quattro minuti» che la porta vedeva a ore di distanza)."""
    import time as tempo_vero
    t = ora["now"]
    while t + ogni <= fino_a:
        t += ogni
        ora["now"] = t
        prima = SENTITI["n"]
        socket.send_json(_battito())
        limite = tempo_vero.monotonic() + 5
        while SENTITI["n"] == prima:
            assert tempo_vero.monotonic() < limite, "la porta non ha guardato il battito"
            tempo_vero.sleep(0.0002)


def _membro(relay):
    return next(iter(relay.peek(ROOM).members.values()))


# ── si rinnova mentre la persona è collegata ─────────────────────────────────

def test_si_rinnova_mentre_la_persona_e_collegata(relay, orologio, client):
    """Mezz'ora di lavoro con una sessione da dieci minuti: si scrive ancora,
    il REST risponde ancora, e la pagina ha saputo del rinnovo."""
    token = _entra(client)
    with client.websocket_connect(f"/v1/rooms/{ROOM}/ws?token={token}") as s:
        host = _drain_join(s)
        assert host["can_write"] is True
        _lavora(s, orologio, T0 + 1800)
        s.send_json(_op("alle nove e mezza", "2027-01-01T09:30:00Z"))
        risposta, visti = _fino_alla_risposta(s)
        assert risposta["payload"]["applied"] is True
        assert _whoami(client, token) == 200
        rinnovi = [f["payload"] for f in visti if f["type"] == "session_renewed"]
        assert rinnovi, [f["type"] for f in visti]
        ultimo = rinnovi[-1]
        assert 0 < ultimo["expires_in"] <= PASSO
        assert ultimo["until"] == int(T0 + TETTO)
        assert _membro(relay).token_exp > T0 + 1800


def test_il_rinnovo_e_un_passo_di_dieci_minuti_non_un_salto(relay, orologio, client):
    """Dopo un rinnovo la sessione vale al più dieci minuti da adesso: se la
    persona se ne va, la porta si chiude entro dieci minuti, non fra otto ore."""
    token = _entra(client)
    with client.websocket_connect(f"/v1/rooms/{ROOM}/ws?token={token}") as s:
        _drain_join(s)
        _lavora(s, orologio, T0 + 900)
        s.send_json(_op("x", "2027-01-01T09:15:00Z"))
        _fino_alla_risposta(s)
        assert _membro(relay).token_exp <= orologio["now"] + PASSO


def test_host_info_dice_che_la_sessione_si_rinnova_e_fino_a_quando(relay, orologio, client):
    token = _entra(client)
    with client.websocket_connect(f"/v1/rooms/{ROOM}/ws?token={token}") as s:
        sessione = _drain_join(s)["session"]
    assert sessione == {"renews": True, "step": PASSO, "until": int(T0 + TETTO),
                        "expires_in": PASSO}


def test_un_token_del_realm_non_ha_sessione_da_rinnovare(relay, orologio, client):
    """Il rinnovo è della sessione nata da «Apri con…»: un token del realm si
    rinnova col realm, come sempre, e la porta non gli allunga niente."""
    with client.websocket_connect(f"/v1/rooms/{ROOM}/ws?token=t") as s:
        host = _drain_join(s)
        assert host["session"] is None
        exp = _membro(relay).token_exp
        _lavora(s, orologio, T0 + 3000)
        s.send_json(_op("x", "2027-01-01T09:50:00Z"))
        _fino_alla_risposta(s)
        assert _membro(relay).token_exp == exp


# ── non oltre le otto ore ────────────────────────────────────────────────────

def test_non_si_rinnova_oltre_le_otto_ore(relay, orologio, client):
    token = _entra(client)
    with client.websocket_connect(f"/v1/rooms/{ROOM}/ws?token={token}") as s:
        _drain_join(s)
        _lavora(s, orologio, T0 + TETTO - 60, ogni=240)
        s.send_json(_op("l'ultima", "2027-01-01T16:59:00Z"))
        risposta, _ = _fino_alla_risposta(s)
        assert risposta["payload"]["applied"] is True
        assert _membro(relay).token_exp == T0 + TETTO

        _lavora(s, orologio, T0 + TETTO + 60, ogni=30)
        assert _whoami(client, token) == 401
        s.send_json(_op("troppo tardi", "2027-01-01T17:01:00Z"))
        rifiuto, _ = _fino_alla_risposta(s)
        assert rifiuto["type"] == "denied"
        assert rifiuto["payload"]["reason"] == ws_module.TOKEN_LAPSED
        with pytest.raises(WebSocketDisconnect) as chiusa:
            while True:
                s.receive_json()
    assert chiusa.value.code == 4401


def test_il_tetto_sta_in_un_posto_solo_e_vale_otto_ore():
    """Sul registro, senza socket: passi ogni quattro minuti per nove ore, e la
    sessione finisce alle otto dall'ingresso, non un secondo dopo."""
    assert biglietti.SESSION_MAX_SECONDS == 8 * 3600
    registro = biglietti.Sessions()
    token = registro.mint(ROOM, ELISA, "Elisa")
    sid = registro.claims(token)["em_session"]
    nato = registro.claims(token)["exp"] - PASSO
    t = nato
    while t < nato + TETTO + 3600:
        t += 240
        registro.renew(sid, ROOM, now=t)
    assert registro.claims(token, now=nato + TETTO - 1)["exp"] == int(nato + TETTO)
    assert registro.claims(token, now=nato + TETTO + 1) is None


def test_una_sessione_scaduta_non_si_rinnova():
    registro = biglietti.Sessions()
    token = registro.mint(ROOM, ELISA, "Elisa")
    claims = registro.claims(token)
    assert registro.renew(claims["em_session"], ROOM,
                          now=claims["exp"] + 1) is None
    assert registro.claims(token, now=claims["exp"] + 1) is None


def test_il_rinnovo_vale_per_la_sua_stanza_e_basta():
    registro = biglietti.Sessions()
    token = registro.mint(ROOM, ELISA, "Elisa")
    sid = registro.claims(token)["em_session"]
    assert registro.renew(sid, "altra-stanza") is None
    assert registro.renew("sconosciuta", ROOM) is None


# ── non a ruolo tolto ────────────────────────────────────────────────────────

def test_non_si_rinnova_a_ruolo_tolto(relay, orologio, client, acls):
    """Un rinnovo c'è stato; poi il ruolo è tolto mentre la persona lavora: il
    rinnovo successivo non avviene, e alla scadenza la porta si chiude."""
    token = _entra(client)
    with client.websocket_connect(f"/v1/rooms/{ROOM}/ws?token={token}") as s:
        _drain_join(s)
        _lavora(s, orologio, T0 + 420)
        dopo_il_primo = _membro(relay).token_exp
        assert dopo_il_primo > T0 + PASSO           # il primo rinnovo c'è stato

        acls.put(ROOM, Acl(owner=ANNA, members={CARLO: "editor"}).as_dict())
        _lavora(s, orologio, dopo_il_primo - 1, ogni=30)
        assert _membro(relay).token_exp == dopo_il_primo   # nessun altro passo
        assert _whoami(client, token) == 200

        orologio["now"] = dopo_il_primo + 1
        assert _whoami(client, token) == 401
        s.send_json({"v": WIRE, "type": "request_snapshot", "source": "test",
                     "payload": {}})
        with pytest.raises(WebSocketDisconnect) as chiusa:
            while True:
                s.receive_json()
    assert chiusa.value.code == 4401


# ── non a collegamento caduto ────────────────────────────────────────────────

def test_non_si_rinnova_a_collegamento_caduto(relay, orologio, client):
    token = _entra(client)
    with client.websocket_connect(f"/v1/rooms/{ROOM}/ws?token={token}") as s:
        _drain_join(s)
        _lavora(s, orologio, T0 + 420)
        ultimo = _membro(relay).token_exp
    # chiusa la stanza: niente più frame, niente più passi
    orologio["now"] = ultimo - 1
    assert _whoami(client, token) == 200
    orologio["now"] = ultimo + 1
    assert _whoami(client, token) == 401
    with pytest.raises(WebSocketDisconnect) as chiusa:
        with client.websocket_connect(f"/v1/rooms/{ROOM}/ws?token={token}") as s:
            s.receive_json()
    assert chiusa.value.code == 4401


def test_collegato_ma_muto_non_si_rinnova(relay, orologio, client):
    """Il socket è su ma non arriva niente (una scheda congelata): nessun
    battito, nessun passo. La porta chiede il segno di vita dell'applicazione,
    non del sistema operativo."""
    token = _entra(client)
    with client.websocket_connect(f"/v1/rooms/{ROOM}/ws?token={token}") as s:
        _drain_join(s)
        orologio["now"] = T0 + PASSO + 1
        assert _whoami(client, token) == 401
        # …e il primo frame dopo la scadenza non la riapre
        s.send_json(_battito())
        s.send_json(_op("dopo", "2027-01-01T09:11:00Z"))
        rifiuto, _ = _fino_alla_risposta(s)
        assert rifiuto["type"] == "denied"
        with pytest.raises(WebSocketDisconnect) as chiusa:
            while True:
                s.receive_json()
    assert chiusa.value.code == 4401
    assert _whoami(client, token) == 401


# ── una sessione vecchia scade come prima ────────────────────────────────────

def test_una_sessione_vecchia_scade_come_prima(orologio, client):
    """Riscattata e mai collegata: dieci minuti, la frase di sempre."""
    token = _entra(client)
    orologio["now"] = T0 + PASSO - 1
    assert _whoami(client, token) == 200
    orologio["now"] = T0 + PASSO + 1
    assert _whoami(client, token) == 401


def test_chi_torna_domani_rientra_come_oggi(relay, orologio, client):
    """La porta non si apre da sé: lavorato un'ora, chiuso, il giorno dopo il
    token non vale e si rientra dal biglietto o dal login."""
    token = _entra(client)
    with client.websocket_connect(f"/v1/rooms/{ROOM}/ws?token={token}") as s:
        _drain_join(s)
        _lavora(s, orologio, T0 + 3600)
    orologio["now"] = T0 + 86_400
    assert _whoami(client, token) == 401
    assert biglietti.SESSIONS.claims(token) is None


# ── il biglietto del collegamento, accanto ───────────────────────────────────

def test_il_biglietto_del_collegamento_apre_ancora_e_il_rinnovo_vale_anche_li(
        relay, orologio, client):
    token = _entra(client)
    dato = client.post(f"/v1/rooms/{ROOM}/ws-ticket",
                       headers={"Authorization": f"Bearer {token}"})
    assert dato.status_code == 200, dato.text
    with client.websocket_connect(f"/v1/rooms/{ROOM}/ws?ticket={dato.json()['ticket']}") as s:
        host = _drain_join(s)
        assert host["author"] == ELISA
        assert host["session"]["renews"] is True
        _lavora(s, orologio, T0 + 1500)
        s.send_json(_op("col biglietto", "2027-01-01T09:25:00Z"))
        risposta, _ = _fino_alla_risposta(s)
        assert risposta["payload"]["applied"] is True
    assert _whoami(client, token) == 200


def test_health_dichiara_il_rinnovo(client):
    capacita = client.get("/v1/health").json()["capabilities"]
    assert capacita["handoff_renewal"] is True
