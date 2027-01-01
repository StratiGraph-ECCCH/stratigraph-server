"""I ruoli che seguono le persone, e la corsia degli accessi (E.D., 1 gen 2027).

«Io sarei per aggiornare i ruoli sull'istituzionale se sul campo vengono
modificati… son delle cose che francamente potrebbero viaggiare con una certa
priorità». Due cose, misurate prima di toccarle e tenute qui:

1. **i ruoli seguono** — misurato: un ruolo cambiato sul campo (editor →
   viewer, o viewer → editor) restava com'era sull'istituzionale, e il
   resoconto della consegna non diceva niente. Adesso un membro il cui ruolo
   qui è ARRIVATO da chi manda, e che nessuno qui ha toccato, prende il ruolo
   che chi manda dichiara; uno dato qui, o di prima del 1 gennaio, resta e si
   dice (`kept`, con `role_here` e `role_there`). E la provenienza cade quando
   un gestore dà un ruolo qui: col cambio di ruolo della stanza cadeva già,
   con l'invito (`POST /v1/join`) no — misurato, e sistemato;
2. **la corsia degli accessi** — misurato: le persone viaggiavano solo con la
   stanza, dopo i byte (un byte che non passava fermava anche l'accesso) e
   dietro il 409 di una stanza con qualcuno dentro. Adesso `POST
   /v1/sync/access` porta soltanto le persone, parte per prima in ogni modo,
   non rifiuta con qualcuno dentro, non crea stanze, e usa la stessa fusione.

Nessuna password e nessun gettone veri: gli iD sono quelli d'esempio di ORCID.
"""

from __future__ import annotations

import asyncio
import datetime as dt
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import delivery, peers, transfer
from app import main as main_module
from app import ws as ws_module
from app.access import Acl, Role

from tests.test_il_guidatore_consegna import (  # noqa: F401 — le fixture si usano per nome
    STANZA, _Fonte, _Trasporto, _documento, ricevente,
)
from tests.test_la_porta_del_nodo_di_prova import AUTH, nodo  # noqa: F401
from tests.test_il_biglietto_e_il_ritiro import (  # noqa: F401
    CARLA as CARLA_CENTRO, STANZA as STANZA_CENTRO, _gemella, _giro, coppia,
)

ED = "0000-0002-1825-0097"       # il proprietario
BEA = "0000-0001-5109-3700"      # arrivata dal campo
LUCA = "0000-0002-1694-233X"     # il suo ruolo è stato dato qui


def _busta_stanza(acl: dict, sender: str = "nodo-mittente") -> dict:
    return transfer.sealed(delivery.ROOM, sender, room=STANZA, title="Scavo",
                           container_refs=[STANZA], created_by=None, acl=acl,
                           document=_documento(), absent=[])


def _stanza(acl: dict, sender: str = "nodo-mittente") -> dict:
    r = TestClient(main_module.app).post("/v1/sync/room", json=_busta_stanza(acl, sender))
    assert r.status_code == 200, r.text
    return r.json()


def _busta_accessi(rooms: list, sender: str = "nodo-mittente") -> dict:
    return transfer.sealed(delivery.ACCESS, sender, rooms=rooms)


def _corsia(acl: dict, room: str = STANZA, sender: str = "nodo-mittente") -> dict:
    r = TestClient(main_module.app).post(
        "/v1/sync/access", json=_busta_accessi([{"room": room, "acl": acl}], sender))
    assert r.status_code == 200, r.text
    return r.json()["rooms"][0]


def _ruolo(orcid: str):
    got = ws_module.load_acl(STANZA).members.get(orcid)
    return got.value if got is not None else None


# ══════════════════════════════════════════════════════════════════════════════
# 1 · I RUOLI SEGUONO
# ══════════════════════════════════════════════════════════════════════════════

def test_un_ruolo_tolto_sul_campo_segue_in_discesa(ricevente):
    """Il caso che conta: sul campo da redattore a lettore. Prima restava
    redattore qui, e nessuno lo sapeva (il resoconto era vuoto)."""
    _stanza({"owner": ED, "members": {BEA: "editor"}})
    dopo = _stanza({"owner": ED, "members": {BEA: "viewer"}})
    assert _ruolo(BEA) == "viewer"
    assert dopo["people"]["role_changed"] == [{"orcid": BEA, "before": "editor",
                                               "after": "viewer"}]
    assert dopo["acl_filled"] is True
    # la provenienza resta: è ancora un ruolo di quel nodo, e segue ancora
    assert ws_module.load_acl(STANZA).arrived == {BEA: "nodo-mittente"}


def test_un_ruolo_dato_sul_campo_segue_in_salita(ricevente):
    _stanza({"owner": ED, "members": {BEA: "viewer"}})
    dopo = _stanza({"owner": ED, "members": {BEA: "admin"}})
    assert _ruolo(BEA) == "admin"
    assert dopo["people"]["role_changed"][0]["after"] == "admin"


def test_lo_stesso_ruolo_non_e_un_cambio(ricevente):
    _stanza({"owner": ED, "members": {BEA: "editor"}})
    dopo = _stanza({"owner": ED, "members": {BEA: "editor"}})
    assert dopo["people"]["role_changed"] == [] and dopo["acl_filled"] is False


def test_un_ruolo_dato_qui_non_segue_e_si_dice(ricevente):
    """Arrivata dal campo, poi cambiata qui da un gestore: il ruolo è di questo
    nodo. Il campo la retrocede: qui resta, e il resoconto lo dice coi due ruoli."""
    _stanza({"owner": ED, "members": {BEA: "viewer"}})
    acl = ws_module.load_acl(STANZA)
    acl.members[BEA] = Role.EDITOR
    acl.granted_here(BEA)
    ws_module.save_acl(STANZA, acl)
    dopo = _stanza({"owner": ED, "members": {BEA: "viewer"}})
    assert _ruolo(BEA) == "editor"
    assert dopo["people"]["role_changed"] == []
    [k] = dopo["people"]["kept"]
    assert k["orcid"] == BEA and k["role_here"] == "editor" and k["role_there"] == "viewer"
    assert "does not know where their role came from" in k["why"]


def test_un_ruolo_di_prima_del_primo_gennaio_non_segue(ricevente):
    """Il limite dichiarato, lo stesso delle assenze: senza provenienza non si
    sa se il ruolo è di qui, e meglio un ruolo da sistemare a mano."""
    ws_module.save_acl(STANZA, Acl(owner=ED, members={LUCA: "admin"}))
    dopo = _stanza({"owner": ED, "members": {LUCA: "viewer"}})
    assert _ruolo(LUCA) == "admin"
    assert dopo["people"]["kept"][0]["orcid"] == LUCA


def test_un_ruolo_arrivato_da_un_altro_nodo_non_segue_un_terzo(ricevente):
    transfer.trust("altro-campo", transfer.public_b64(), by="prova")
    _stanza({"owner": ED, "members": {BEA: "editor"}}, sender="nodo-mittente")
    dopo = _stanza({"owner": ED, "members": {BEA: "viewer"}}, sender="altro-campo")
    assert _ruolo(BEA) == "editor"
    assert "nodo-mittente" in dopo["people"]["kept"][0]["why"]


def test_una_persona_tolta_qui_non_rientra_per_un_cambio_di_ruolo(ricevente):
    _stanza({"owner": ED, "members": {BEA: "viewer"}})
    acl = ws_module.load_acl(STANZA)
    acl.take_out(BEA, by=ED)
    ws_module.save_acl(STANZA, acl)
    dopo = _stanza({"owner": ED, "members": {BEA: "editor"}})
    assert _ruolo(BEA) is None
    assert dopo["people"]["not_readded"] == [BEA] and dopo["people"]["role_changed"] == []


def test_il_proprietario_non_cambia_mai(ricevente):
    _stanza({"owner": ED, "members": {BEA: "editor"}})
    dopo = _stanza({"owner": BEA, "members": {ED: "viewer", BEA: "owner"}})
    acl = ws_module.load_acl(STANZA)
    assert acl.owner == ED and _ruolo(BEA) == "editor"
    assert dopo["people"]["role_changed"] == []


def test_la_provenienza_cade_quando_un_gestore_cambia_il_ruolo_qui(nodo, ricevente):
    """Misurato: col cambio di ruolo della stanza cadeva già (`granted_here`
    dal 1 gennaio); con l'invito no, e il giro dopo avrebbe rimesso il ruolo
    di prima. Le due strade, con la rotta vera e poi una consegna."""
    nodo["be"](ED)
    c = nodo["c"]
    _stanza({"owner": ED, "members": {BEA: "viewer", LUCA: "viewer"}})
    assert c.put(f"/v1/rooms/{STANZA}/members/{BEA}", headers=AUTH,
                 json={"role": "editor"}).status_code == 200
    invito = c.post(f"/v1/rooms/{STANZA}/invites", headers=AUTH, json={"role": "editor"})
    assert invito.status_code == 201, invito.text
    nodo["be"](LUCA)
    entrato = c.post("/v1/join", headers=AUTH, json={"token": invito.json()["token"]})
    assert entrato.status_code == 200 and entrato.json()["role"] == "editor"
    assert ws_module.load_acl(STANZA).arrived == {}, "tutte e due di questo nodo, adesso"
    dopo = _stanza({"owner": ED, "members": {BEA: "viewer", LUCA: "viewer"}})
    assert _ruolo(BEA) == "editor" and _ruolo(LUCA) == "editor"
    assert {k["orcid"] for k in dopo["people"]["kept"]} == {BEA, LUCA}


# ══════════════════════════════════════════════════════════════════════════════
# 2 · LA CORSIA DEGLI ACCESSI
# ══════════════════════════════════════════════════════════════════════════════

def test_la_corsia_passa_con_qualcuno_collegato_nella_stanza(ricevente):
    """Il contrario della porta del grafo: con una persona dentro, la stanza
    torna 409 e la corsia passa — e il ruolo tolto vale subito, perché ogni
    scrittura rilegge il ruolo (`ws._role_now`)."""
    _stanza({"owner": ED, "members": {BEA: "editor"}})
    room = asyncio.run(ws_module.ROOMS.get(STANZA))
    room.sockets["c1"] = object()
    porta = TestClient(main_module.app).post(
        "/v1/sync/room", json=_busta_stanza({"owner": ED, "members": {BEA: "viewer"}}))
    assert porta.status_code == 409
    riga = _corsia({"owner": ED, "members": {}, "removed": {BEA: {"by": ED}}})
    assert riga["taken"] is True and riga["people"]["taken_out"] == [BEA]
    assert _ruolo(BEA) is None
    bea = SimpleNamespace(dev_mode=False, author=BEA)
    assert ws_module._role_now(room, bea) is None


def test_un_ruolo_tolto_dalla_corsia_non_rinnova_la_sessione_di_apri_con(ricevente, monkeypatch):
    """L'incastro già costruito: la sessione di «Apri con EMStudio» si rinnova
    solo con un ruolo riletto adesso. Tolto dalla corsia, il passo non arriva."""
    import time
    from app import handoff_tickets
    _stanza({"owner": ED, "members": {BEA: "editor"}})
    room = asyncio.run(ws_module.ROOMS.get(STANZA))
    rinnovi = []
    monkeypatch.setattr(handoff_tickets.SESSIONS, "renew",
                        lambda *a, **k: rinnovi.append(a) or time.time() + 600)
    mandati = []

    async def manda(_ws, frame):
        mandati.append(frame)
    monkeypatch.setattr(ws_module, "_send", manda)
    bea = SimpleNamespace(dev_mode=False, author=BEA, session_id="s1",
                          token_exp=time.time() + 60, session_until=time.time() + 8 * 3600)
    asyncio.run(ws_module._renew_session(room, bea, None))
    assert len(rinnovi) == 1, "col ruolo, il passo arriva"
    _corsia({"owner": ED, "members": {}, "removed": {BEA: {}}})
    bea.token_exp = time.time() + 60
    asyncio.run(ws_module._renew_session(room, bea, None))
    assert len(rinnovi) == 1, "senza ruolo, nessun passo: alla scadenza la porta si chiude"


def test_la_corsia_non_crea_la_stanza_che_manca(ricevente):
    riga = _corsia({"owner": ED, "members": {BEA: "editor"}}, room="mai-vista")
    assert riga["taken"] is False and riga["missing"] is True
    assert "does not create rooms" in riga["why"]
    assert ws_module.ROOMS.exists("mai-vista") is False
    assert ws_module.load_acl("mai-vista").owner is None


def test_la_corsia_usa_la_stessa_fusione_della_stanza(ricevente):
    _stanza({"owner": ED, "members": {BEA: "editor"}})
    acl = ws_module.load_acl(STANZA)
    acl.members[LUCA] = Role.ADMIN
    acl.granted_here(LUCA)
    ws_module.save_acl(STANZA, acl)
    riga = _corsia({"owner": ED, "members": {BEA: "viewer", LUCA: "viewer"}})
    assert riga["people"]["role_changed"] == [{"orcid": BEA, "before": "editor",
                                               "after": "viewer"}]
    assert [k["orcid"] for k in riga["people"]["kept"]] == [LUCA]
    assert _ruolo(LUCA) == "admin"


def test_la_corsia_vuole_la_firma_di_un_nodo_fidato(ricevente):
    c = TestClient(main_module.app)
    estraneo = _busta_accessi([{"room": STANZA, "acl": {"owner": BEA}}], sender="sconosciuto")
    assert c.post("/v1/sync/access", json=estraneo).status_code == 403
    # una parola di un'altra porta non apre questa
    stanza = _busta_stanza({"owner": BEA})
    assert c.post("/v1/sync/access", json=stanza).status_code == 403


def test_la_corsia_dice_riga_per_riga_e_un_nome_sbagliato_non_ferma_le_altre(ricevente):
    _stanza({"owner": ED, "members": {BEA: "editor"}})
    r = TestClient(main_module.app).post("/v1/sync/access", json=_busta_accessi([
        {"room": "../fuori", "acl": {}},
        {"room": STANZA, "acl": {"owner": ED, "members": {BEA: "viewer"}}}]))
    assert r.status_code == 200
    righe = r.json()["rooms"]
    assert righe[0]["taken"] is False and righe[1]["taken"] is True
    assert _ruolo(BEA) == "viewer"


class _TrasportoConCorsia(_Trasporto):
    def send_access(self, rooms):
        self.chiamate.append("access")
        r = self.client.post("/v1/sync/access", json=_busta_accessi(rooms))
        return (r.json(), "") if r.status_code == 200 else ({}, f"answered {r.status_code}")


class _FonteConPersone(_Fonte):
    def __init__(self, acl):
        super().__init__()
        self.acl = acl

    def access_record(self):
        return dict(self.acl)

    def room_record(self):
        return {**super().room_record(), "acl": dict(self.acl)}


@pytest.mark.parametrize("mode", ["all", "graph"])
def test_la_corsia_parte_prima_dei_byte_in_ogni_modo(ricevente, mode):
    _stanza({"owner": ED, "members": {BEA: "editor"}})
    via = _TrasportoConCorsia(TestClient(main_module.app))
    report = delivery.drive(_FonteConPersone({"owner": ED, "members": {BEA: "viewer"}}), via,
                            room_id=STANZA, mode=mode)
    assert via.chiamate[0] == "access", via.chiamate
    assert report["access"]["done"] is True
    assert report["access"]["room"]["people"]["role_changed"][0]["after"] == "viewer"
    if mode == "graph":
        assert "bytes" not in via.chiamate


def test_la_rete_che_cade_sui_byte_non_ferma_l_accesso(ricevente):
    """Misurato prima: un byte che non passava fermava la stanza, e con lei le
    persone. Adesso l'accesso è già passato."""
    _stanza({"owner": ED, "members": {BEA: "editor"}})
    via = _TrasportoConCorsia(TestClient(main_module.app), rompi_al=1)
    report = delivery.drive(_FonteConPersone({"owner": ED, "members": {BEA: "viewer"}}), via,
                            room_id=STANZA)
    assert report["done"] is False and report["failed"]
    assert "room" not in via.chiamate
    assert report["access"]["done"] is True and _ruolo(BEA) == "viewer"


def test_la_rete_che_cade_sulla_corsia_non_ferma_il_resto(ricevente):
    """Nel verso opposto: la corsia non passa, il giro va avanti, e le persone
    arrivano con la stanza come prima (la fusione è la stessa, e idempotente)."""
    _stanza({"owner": ED, "members": {BEA: "editor"}})

    class Rotta(_TrasportoConCorsia):
        def send_access(self, rooms):
            self.chiamate.append("access")
            return {}, "http://centro.invalid did not answer: timed out"
    via = Rotta(TestClient(main_module.app))
    report = delivery.drive(_FonteConPersone({"owner": ED, "members": {BEA: "viewer"}}), via,
                            room_id=STANZA)
    assert report["access"]["done"] is False and "did not answer" in report["access"]["why"]
    assert report["done"] is True and _ruolo(BEA) == "viewer"


def test_un_pari_piu_vecchio_della_corsia_riceve_le_persone_con_la_stanza(ricevente):
    class Vecchio(_TrasportoConCorsia):
        def send_access(self, rooms):
            self.chiamate.append("access")
            return {}, "http://centro.invalid answered 404: Not Found"
    _stanza({"owner": ED, "members": {BEA: "editor"}})
    report = delivery.drive(_FonteConPersone({"owner": ED, "members": {BEA: "viewer"}}),
                            Vecchio(TestClient(main_module.app)), room_id=STANZA)
    assert "older than 1 Jan 2027" in report["access"]["old_peer"]
    assert report["done"] is True and _ruolo(BEA) == "viewer"


def test_una_fonte_senza_elenco_non_manda_la_corsia(ricevente):
    """Le fonti di prima (uno script, le prove vecchie): niente corsia, niente voce."""
    via = _TrasportoConCorsia(TestClient(main_module.app))
    report = delivery.drive(_Fonte(), via, room_id=STANZA)
    assert "access" not in via.chiamate and "access" not in report


def test_fuori_finestra_parte_solo_la_corsia(ricevente, monkeypatch):
    """La finestra dice «niente»: i byte aspettano, l'accesso no."""
    _stanza({"owner": ED, "members": {BEA: "editor"}})
    monkeypatch.setattr(delivery, "_MEMORY", {})
    monkeypatch.setattr(delivery, "_path", lambda: None)
    peers.remember("nodo-mittente", "https://pi-isn.invalid/em", by="prova")
    guidati = []

    async def finto(room_id, peer, mode="all"):
        guidati.append(mode)
        return {}
    monkeypatch.setattr(main_module, "_drive_room", finto)
    mandate = []

    def corsia(self, rooms):
        mandate.append(rooms)
        return {"rooms": [{"room": r["room"], "taken": True} for r in rooms]}, ""
    monkeypatch.setattr(peers.Transport, "send_access", corsia)
    monkeypatch.setattr(delivery, "mode_at", lambda *a, **k: "nothing")
    delivery.set_auto_policy(enabled=True, peer="nodo-mittente", rooms=[STANZA, "mai-vista"],
                             every=60, by=None, at="")
    giro = asyncio.run(main_module._auto_sync_round(now=dt.datetime.now(dt.timezone.utc)))
    assert guidati == [], "nessun byte, nessun grafo"
    assert [r["room_id"] for r in giro] == [STANZA], "la stanza che qui non c'è non ha riga"
    assert giro[0]["mode"] == "access" and giro[0]["done"] is True
    assert mandate[0][0]["acl"]["members"] == {BEA: "editor"}


# ── il ritiro: gli accessi per primi anche lì ───────────────────────────────

def test_nel_ritiro_gli_accessi_passano_per_primi_anche_se_i_byte_cadono(coppia):
    """Il campo chiama il centro. Al centro il ruolo di Carla scende a lettrice;
    al giro dopo la linea cade sui byte — e sul campo Carla è già lettrice."""
    centro, campo = coppia["centro"], coppia["campo"]
    _gemella(coppia)
    assert _giro(coppia)["pull"]["done"] is True
    with campo.attivo():
        acl = main_module.load_acl(STANZA_CENTRO)
        assert acl.members[CARLA_CENTRO] == Role.EDITOR and acl.arrived[CARLA_CENTRO] == "centro"
    with centro.attivo():
        acl = main_module.load_acl(STANZA_CENTRO)
        acl.members[CARLA_CENTRO] = Role.VIEWER
        acl.granted_here(CARLA_CENTRO)
        main_module.save_acl(STANZA_CENTRO, acl)
        centro.store.put(b"una foto nuova del centro" * 9, "image/jpeg")
        nuova = "sha256:" + __import__("hashlib").sha256(
            b"una foto nuova del centro" * 9).hexdigest()
        centro.homes.record(nuova, STANZA_CENTRO, CARLA_CENTRO)
        doc = centro.snapshots.get(STANZA_CENTRO)
        doc["graphs"][STANZA_CENTRO]["nodes"].append(
            {"id": "docN", "node_type": "document", "name": "nuova",
             "data": {"checksum": nuova}})
        centro.snapshots.put(STANZA_CENTRO, doc)
        centro.rooms.forget(STANZA_CENTRO)
    coppia["rete"].chiamate.clear()
    coppia["rete"].rompi = lambda path, payload: (
        "the line dropped" if payload.get("step") in ("bytes", "piece") else "")
    giro = _giro(coppia)
    assert giro["pull"]["done"] is False and giro["pull"]["failed"]
    taken = giro["pull"]["access"]
    assert taken["done"] is True
    assert taken["room"]["people"]["role_changed"] == [
        {"orcid": CARLA_CENTRO, "before": "editor", "after": "viewer"}]
    with campo.attivo():
        assert main_module.load_acl(STANZA_CENTRO).members[CARLA_CENTRO] == Role.VIEWER
    # l'ordine: le due metà degli accessi prima di qualunque altra chiamata
    primi = [(path, step) for (_n, path, step) in coppia["rete"].chiamate][:2]
    assert primi == [("/v1/sync/access", None), ("/v1/sync/pull", "access")], primi
    # e la spinta del campo, che diceva ancora «editor», al centro non ha
    # toccato un ruolo dato lì: resta, e si dice
    kept = giro["access"]["room"]["people"]["kept"]
    assert [k["orcid"] for k in kept] == [CARLA_CENTRO] and kept[0]["role_here"] == "viewer"
    with centro.attivo():
        assert main_module.load_acl(STANZA_CENTRO).members[CARLA_CENTRO] == Role.VIEWER


def test_nel_ritiro_la_corsia_non_crea_sul_campo_la_stanza_che_non_c_e_ancora(coppia):
    """Il primo giro del campo: la stanza qui non c'è. La corsia lo dice e non
    la crea; la stanza, e le sue persone con lei, arrivano col ritiro vero."""
    _gemella(coppia)
    giro = _giro(coppia)
    taken = giro["pull"]["access"]
    assert taken["done"] is False and taken["room"]["missing"] is True
    assert "does not create rooms" in taken["room"]["why"]
    assert "access" not in giro, "niente da spingere: la stanza qui non c'era"
    assert giro["pull"]["done"] is True
    with coppia["campo"].attivo():
        acl = main_module.load_acl(STANZA_CENTRO)
        assert acl.members[CARLA_CENTRO] == Role.EDITOR, "arrivata con la stanza"
