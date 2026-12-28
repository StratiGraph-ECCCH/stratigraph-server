"""Le politiche 3 e 4 del guidatore (E.D., 25 dic 2026; MICRO del 27 dic).

* **4 · solo il grafo, con poca linea** — `mode=graph` consegna corpus e stanza
  SENZA i byte. I file che non sono arrivati sono **in viaggio**, non assenti:
  la porta della stanza li accetta senza 409, li conta, e il riferimento nomina
  la casa del mittente. Al giro pieno successivo i byte arrivano e i
  riferimenti si chiudono da soli — nessun registro: la differenza si richiede.
* **3 · la finestra, con l'ora del campo** — `window: {from, to, tz, outside}`
  in `sync-auto.json`. Il fuso si dichiara (senza `tz` la porta rifiuta la
  finestra con 422, dal 27 dic); la mezzanotte scavalcata è il caso normale;
  fuori finestra `nothing` oppure `graph`.

Il pari si finge come nelle prove del guidatore: lo stesso processo, store
propri per chi manda, porte HTTP vere con buste firmate vere.
"""

from __future__ import annotations

import asyncio
import datetime as dt

import pytest
from fastapi.testclient import TestClient

from app import asset_homes, delivery, main as main_module, transfer

from tests.test_il_guidatore_consegna import (  # noqa: F401 — la fixture si usa per nome
    FOTO, MODELLO, STANZA, _Fonte, _Trasporto, _ref, ricevente,
)

UTC = dt.timezone.utc


def _at(text: str) -> dt.datetime:
    return dt.datetime.fromisoformat(text).replace(tzinfo=UTC)


@pytest.fixture(params=["memoria", "disco"])
def case(monkeypatch, ricevente, request, tmp_path):
    # su disco anche: il 27 dic la prima stesura scriveva un segno che lo store
    # su disco poi non rileggeva (una voce senza `rooms` vale «niente»), e la
    # prova in memoria non lo vedeva — l'ha trovato la misura con due nodi
    homes = (asset_homes.InMemoryAssetHomes() if request.param == "memoria"
             else asset_homes.DirectoryAssetHomes(tmp_path / "homes"))
    monkeypatch.setattr(asset_homes, "ASSET_HOMES", homes)
    monkeypatch.setattr(delivery, "_MEMORY", {})
    monkeypatch.setattr(delivery, "_path", lambda: None)
    return {**ricevente, "homes": homes}


class _FonteConCase(_Fonte):
    """Il nodo da campo sa dire la casa dei suoi file (`asset_homes`)."""

    def home_of(self, ref):
        return "scavo-campo"


class _TrasportoCheVede(_Trasporto):
    """Il trasporto che legge anche i riferimenti in viaggio del pari."""

    def ask_plan(self, refs):
        self.chiamate.append("ask")
        got = self.client.post("/v1/sync/ask", json=transfer.sealed(
            "stratigraph-sync-ask", "nodo-mittente", refs=refs)).json()
        out = {r: True for r in got["held"]}
        out.update({r: False for r in got["missing"]})
        return out, list(got.get("awaited") or []), ""


# ══════════════════════════════════════════════════════════════════════════════
# 3 · LA FINESTRA
# ══════════════════════════════════════════════════════════════════════════════

NOTTE = {"from": "22:00", "to": "06:00", "tz": "Europe/Rome"}


def test_la_finestra_apre_e_chiude_con_il_fuso_del_campo_e_scavalca_la_mezzanotte():
    w = delivery.read_window(NOTTE)
    assert w["on"] is True and w["why"] == ""
    # 27 dicembre: Roma è UTC+1
    assert delivery.in_window(w, _at("2026-12-27T21:30")) is True    # 22:30 a Roma
    assert delivery.in_window(w, _at("2026-12-27T23:59")) is True    # 00:59, dopo mezzanotte
    assert delivery.in_window(w, _at("2026-12-28T04:30")) is True    # 05:30
    assert delivery.in_window(w, _at("2026-12-28T05:00")) is False   # 06:00: chiusa
    assert delivery.in_window(w, _at("2026-12-27T12:00")) is False   # mezzogiorno
    assert delivery.in_window(w, _at("2026-12-27T20:59")) is False   # 21:59
    # l'ora che conta è quella del campo, non quella del server: a New York
    # le 21:30 UTC sono le 16:30, fuori dalla stessa finestra
    ny = delivery.read_window({**NOTTE, "tz": "America/New_York"})
    assert delivery.in_window(ny, _at("2026-12-27T21:30")) is False
    # e d'estate Roma è UTC+2: le 20:30 UTC sono già le 22:30
    assert delivery.in_window(w, _at("2026-07-01T20:30")) is True
    assert delivery.in_window(w, _at("2026-12-27T20:30")) is False
    # una finestra di giorno, che non scavalca niente
    giorno = delivery.read_window({"from": "08:00", "to": "18:00", "tz": "Europe/Rome"})
    assert delivery.in_window(giorno, _at("2026-12-27T06:59")) is False   # 07:59 a Roma
    assert delivery.in_window(giorno, _at("2026-12-27T07:00")) is True    # 08:00: si apre
    assert delivery.in_window(giorno, _at("2026-12-27T16:59")) is True
    assert delivery.in_window(giorno, _at("2026-12-27T17:00")) is False   # 18:00: chiusa


def test_dentro_tutto_fuori_niente_o_solo_il_grafo():
    base = {"enabled": True, "peer": "pi", "rooms": [STANZA], "every": 300}
    notte = _at("2026-12-27T23:00")
    giorno = _at("2026-12-27T11:00")
    nulla = {**base, "window": delivery.read_window({**NOTTE, "outside": "nothing"})}
    grafo = {**base, "window": delivery.read_window({**NOTTE, "outside": "graph"})}
    assert delivery.mode_at(nulla, notte) == "all" and delivery.mode_at(nulla, giorno) == "nothing"
    assert delivery.mode_at(grafo, notte) == "all" and delivery.mode_at(grafo, giorno) == "graph"
    assert delivery.mode_at({**base, "window": None}, giorno) == "all", "senza finestra: sempre tutto"
    assert delivery.mode_at({**grafo, "enabled": False}, notte) == "nothing"
    # `outside` omesso vuol dire «fuori non si fa niente»: è che cos'è una finestra
    assert delivery.read_window(NOTTE)["outside"] == "nothing"


def test_senza_tz_la_finestra_si_rifiuta_e_la_porta_dice_come_scriverlo(case):
    """Fino al 27 dic la finestra senza fuso si scriveva spenta e il giro
    tornava a mandare tutto; E.D. (domanda 1): si rifiuta, niente scritto.
    Il resto è in `test_le_risposte_di_ed.py`."""
    from app import peers
    peers.remember("nodo-mittente", "https://pi-isn.invalid/em", by="prova")
    client = TestClient(main_module.app)
    r = client.put("/v1/admin/sync/auto", json={
        "enabled": True, "peer": "nodo-mittente", "rooms": [STANZA],
        "window": {"from": "22:00", "to": "06:00", "outside": "graph"}})
    assert r.status_code == 422, r.text
    assert "tz" in r.json()["detail"] and "server" in r.json()["detail"]
    # un fuso che non esiste: lo stesso, con la sua frase
    r = client.put("/v1/admin/sync/auto", json={
        "enabled": True, "peer": "nodo-mittente",
        "window": {"from": "22:00", "to": "06:00", "tz": "Europa/Roma"}})
    assert r.status_code == 422 and "Europa/Roma" in r.json()["detail"]
    assert delivery.auto_policy()["enabled"] is False, "niente scritto"
    # in lettura, una finestra di prima senza fuso resta spenta e lo dice
    w = delivery.read_window({"from": "22:00", "to": "06:00"})
    assert w["on"] is False and "tz" in w["why"] and "server" in w["why"]


def test_una_finestra_scritta_male_si_rifiuta_e_non_tocca_niente(case):
    from app import peers
    peers.remember("nodo-mittente", "https://pi-isn.invalid/em", by="prova")
    client = TestClient(main_module.app)
    ok = client.put("/v1/admin/sync/auto", json={
        "enabled": True, "peer": "nodo-mittente", "rooms": [STANZA], "window": NOTTE})
    assert ok.status_code == 200 and ok.json()["window"]["on"] is True
    for cattiva in ({"from": "25:00", "to": "06:00", "tz": "UTC"},
                    {"from": "22:00", "to": "6", "tz": "UTC"},
                    {"from": "22:00", "to": "22:00", "tz": "UTC"},
                    {"from": "22:00", "to": "06:00", "tz": "UTC", "outside": "tutto"}):
        r = client.put("/v1/admin/sync/auto", json={"enabled": True, "window": cattiva})
        assert r.status_code == 422, (cattiva, r.text)
    assert delivery.auto_policy()["window"]["tz"] == "Europe/Rome", "il rifiuto non scrive"
    # omessa resta; `{}` la toglie
    assert client.put("/v1/admin/sync/auto", json={"enabled": False}).json()["window"]["from"] == "22:00"
    assert client.put("/v1/admin/sync/auto", json={"enabled": False, "window": {}}).json()["window"] is None


def test_il_prossimo_giro_dentro_la_finestra_si_vede_senza_aspettare(case):
    policy = {"enabled": True, "peer": "pi", "rooms": [STANZA], "every": 300,
              "window": delivery.read_window({**NOTTE, "outside": "graph"})}
    # mezzogiorno a Roma (11:00 UTC), giri ogni 5 minuti a partire dalle 11:02
    told = delivery.next_rounds(policy, now=_at("2026-12-27T11:00"),
                                first=_at("2026-12-27T11:02"))
    assert told["next_round"]["at"] == "2026-12-27T11:02:00Z"
    assert told["next_round"]["does"] == "graph"
    assert told["next_round"]["at_field"].startswith("2026-12-27T12:02")
    # il primo giro alle 22:00 di Roma o dopo: 21:02 UTC (i giri cadono ai :02)
    assert told["next_in_window"]["at"] == "2026-12-27T21:02:00Z"
    assert told["next_in_window"]["at_field"].startswith("2026-12-27T22:02")
    # e dalla porta: la risposta li porta
    from app import peers
    peers.remember("nodo-mittente", "https://pi-isn.invalid/em", by="prova")
    client = TestClient(main_module.app)
    r = client.put("/v1/admin/sync/auto", json={
        "enabled": True, "peer": "nodo-mittente", "rooms": [STANZA], "every": 60,
        "window": {**NOTTE, "outside": "graph"}}).json()
    assert r["next_round"]["does"] in ("all", "graph") and r["next_in_window"]["at"].endswith("Z")
    assert client.get("/v1/admin/sync/auto").json()["next_in_window"] == r["next_in_window"]


def test_il_giro_automatico_segue_la_finestra(case, monkeypatch):
    from app import peers
    peers.remember("nodo-mittente", "https://pi-isn.invalid/em", by="prova")
    chiamate = []

    async def finto(room_id, peer, mode="all"):
        chiamate.append(mode)
        return {"room_id": room_id, "peer_reached": True, "done": True, "sent": []}
    monkeypatch.setattr(main_module, "_drive_room", finto)

    # l'orologio del campo (28 dic 2026): la finestra vale davanti a un orologio
    # misurato; qui uno in pari col centro, misurato adesso. Senza misura la
    # finestra cede (tests/test_l_orologio_del_campo.py)
    import time as _time
    from app import clock
    adesso = _time.time()
    clock.observe("nodo-mittente", sent=adesso, received=adesso + 0.2,
                  answer={"now": dt.datetime.fromtimestamp(adesso + 0.1, UTC).isoformat()})

    def giro(outside, quando):
        delivery.set_auto_policy(enabled=True, peer="nodo-mittente", rooms=[STANZA], every=60,
                                 by=None, at="", window={**NOTTE, "outside": outside})
        return asyncio.run(main_module._auto_sync_round(now=_at(quando)))

    assert giro("nothing", "2026-12-27T11:00") == [] and chiamate == []
    giro("graph", "2026-12-27T11:00")
    giro("graph", "2026-12-27T23:00")
    assert chiamate == ["graph", "all"], "di giorno solo il grafo, di notte tutto"


# ══════════════════════════════════════════════════════════════════════════════
# 4 · SOLO IL GRAFO
# ══════════════════════════════════════════════════════════════════════════════

def test_solo_il_grafo_consegna_corpus_e_stanza_e_nessun_byte(case):
    fonte = _FonteConCase()
    via = _TrasportoCheVede(TestClient(main_module.app))
    report = delivery.drive(fonte, via, room_id=STANZA, mode="graph")
    assert report["done"] is True, report
    assert via.chiamate == ["ask", "corpus", "room", "ask"], "nessun byte"
    assert fonte.letture == 0 and report["bytes_sent"] == 0 and report["sent"] == []
    assert case["store"].head(fonte.refs[0]) is None and case["store"].head(fonte.refs[1]) is None
    assert report["mode"] == "graph"
    assert sorted(report["in_transit"]) == sorted(fonte.refs)
    assert report["room"]["in_transit"] == 2 and report["room"]["created"] is True
    # il piano dopo: da mandare restano 2, e sono in viaggio (la lista nuova, col suo conto)
    assert report["plan_after"]["to_send"] == 2 and report["plan_after"]["in_transit"] == 2
    assert case["snapshots"].get(STANZA) is not None, "l'istituzionale ha la stanza"


def test_la_porta_accetta_i_riferimenti_in_viaggio_li_conta_e_nomina_la_casa(case):
    client = TestClient(main_module.app)
    ref = _ref(FOTO)
    from tests.test_il_guidatore_consegna import _documento
    env = transfer.sealed(delivery.ROOM, "nodo-mittente", room=STANZA, title="Scavo",
                          container_refs=[STANZA], created_by=None, acl={},
                          document=_documento(ref), absent=[],
                          in_transit=[{"ref": ref, "home": "scavo-campo", "size": len(FOTO),
                                       "media_type": "image/jpeg"}])
    r = client.post("/v1/sync/room", json=env)
    assert r.status_code == 200, r.text
    assert r.json()["in_transit"] == 1 and r.json()["absent"] == 0
    mark = case["homes"].away(ref)[STANZA]
    assert mark["node"] == "nodo-mittente" and mark["home"] == "scavo-campo"
    # chi chiede lo sa: la domanda firmata risponde quali sono in viaggio qui
    asked = client.post("/v1/sync/ask", json=transfer.sealed(
        "stratigraph-sync-ask", "nodo-mittente", refs=[ref])).json()
    assert asked["awaited"] == [ref] and asked["missing"] == [ref]
    # «in viaggio» non è «assente»: il registro dei file lo dice con la sua parola
    assert main_module._in_transit_here(ref, STANZA)["node"] == "nodo-mittente"
    righe = client.get(f"/v1/admin/assets?room={STANZA}").json()["assets"]
    assert [r["state"] for r in righe if r["ref"] == ref] == ["in_transit"]


def test_il_giro_pieno_dopo_chiude_i_riferimenti_in_viaggio(case):
    fonte = _FonteConCase()
    client = TestClient(main_module.app)
    delivery.drive(fonte, _TrasportoCheVede(client), room_id=STANZA, mode="graph")
    assert all(case["homes"].away(r) for r in fonte.refs)
    pieno = delivery.drive(fonte, _TrasportoCheVede(client), room_id=STANZA)
    assert pieno["done"] is True and len(pieno["sent"]) == 2
    assert pieno["plan_before"]["in_transit"] == 2
    assert pieno["plan_after"]["to_send"] == 0 and pieno["plan_after"]["in_transit"] == 0
    assert not any(case["homes"].away(r) for r in fonte.refs), "si chiudono da soli"
    asked = client.post("/v1/sync/ask", json=transfer.sealed(
        "stratigraph-sync-ask", "nodo-mittente", refs=fonte.refs)).json()
    assert not asked.get("awaited")


def test_senza_dichiararli_in_viaggio_la_porta_rifiuta_ancora(case):
    """La politica 4 non apre la porta: un byte che manca e che nessuno
    dichiara né in viaggio né assente resta un ordine sbagliato."""
    client = TestClient(main_module.app)
    from tests.test_il_guidatore_consegna import _documento
    ref, altro = _ref(FOTO), _ref(MODELLO)
    env = transfer.sealed(delivery.ROOM, "nodo-mittente", room=STANZA, title="Scavo",
                          container_refs=[STANZA], created_by=None, acl={},
                          document=_documento(ref, altro), absent=[],
                          in_transit=[{"ref": ref, "home": "scavo-campo"}])
    r = client.post("/v1/sync/room", json=env)
    assert r.status_code == 409 and altro in r.json()["detail"]
    assert not case["homes"].away(ref), "un rifiuto non lascia segni"


def test_il_segno_in_viaggio_non_concede_e_chiuso_non_lascia_niente(tmp_path):
    homes = asset_homes.DirectoryAssetHomes(tmp_path / "homes")
    ref = _ref(FOTO)
    homes.mark_away(ref, STANZA, node="campo", home="scavo-campo", at="2026-12-27T03:00:00Z")
    assert homes.away(ref)[STANZA]["node"] == "campo"
    assert homes.home(ref) is None and homes.homes(ref) == {}, "nessuna stanza, nessuna casa"
    assert homes.arrived(ref) is True and homes.away(ref) == {}
    assert homes.digests() == [], "chiuso, il segno da solo non lascia una voce"
    # su una voce che c'era già, chiudere toglie solo il segno
    homes.record(ref, STANZA, None)
    homes.mark_away(ref, "altra", node="campo", home=None)
    homes.arrived(ref, "altra")
    assert homes.home(ref) == STANZA and homes.away(ref) == {}
