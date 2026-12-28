"""L'orologio del campo è un sistema di riferimento, non una verità (E.D., 28 dic 2026).

«Se il server sa in che orario sta, e manda e registra quell'orario, poi si
riesce a riconciliare come si riconcilia un sistema cartografico.»

1 · il nodo impara l'ora vera quando i due si parlano — nella bussata e nel
    giro, dalla risposta del pari (`now`, o l'intestazione `Date` di un pari di
    prima); registra lo scarto e quando l'ha misurato;
2 · lo scarto si dichiara — nella carta del nodo, nella pagina, nel resoconto
    del giro; «non lo so» quando non si è potuto misurare;
3 · la finestra cede davanti a un orologio incerto (ignoto, o oltre dieci
    minuti fra scarto e incertezza): il giro manda lo stesso e lo dice;
4 · la finestra non si offre al gemellaggio: sulla pagina del campo compare
    dopo il primo giro vero con quel pari.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import re
import time

import pytest
from fastapi.testclient import TestClient

from app import clock, delivery, main as main_module, peers, reconcile, transfer
from tests.test_locales import LOCALES

UTC = dt.timezone.utc
NOTTE = {"from": "22:00", "to": "06:00", "tz": "Europe/Rome"}
ADMIN = main_module.__file__.rsplit("/", 1)[0] + "/node_admin"
MODULE = open(ADMIN + "/modules/sincronizzazione.js", encoding="utf-8").read()


def _iso(seconds: float) -> str:
    return dt.datetime.fromtimestamp(seconds, UTC).isoformat()


def _misura(peer: str, scarto: float, *, viaggio: float = 0.2, quando: float = None) -> dict:
    """Una misura con questo nodo `scarto` secondi avanti (negativo: indietro)."""
    quando = time.time() if quando is None else quando
    return clock.observe(peer, sent=quando, received=quando + viaggio,
                         answer={"now": _iso(quando + viaggio / 2 - scarto)})


def _strada(nome: str) -> None:
    """Un pari fidato con il suo indirizzo: la chiave di questo nodo sotto un
    altro nome, come nelle prove della bussata."""
    transfer.trust(nome, transfer.public_b64(), by="prova")
    peers.remember(nome, f"https://{nome}.invalid/em", by="prova")


@pytest.fixture(autouse=True)
def _senza_disco(monkeypatch):
    monkeypatch.setattr(delivery, "_MEMORY", {})
    monkeypatch.setattr(delivery, "_path", lambda: None)
    monkeypatch.setattr(clock, "_path", lambda: None)


# ══════════════════════════════════════════════════════════════════════════════
# 1 · LA MISURA NASCE DALLE CONVERSAZIONI
# ══════════════════════════════════════════════════════════════════════════════

def test_lo_scarto_e_l_incertezza_vengono_dal_viaggio():
    adesso = 1_800_000_000.0
    # il pari dice le 12:00:00.000 a metà di un viaggio di 2 s; noi a metà
    # viaggio segnavamo 180 s dopo: siamo avanti di tre minuti, ± un secondo
    got = clock.observe("centro", sent=adesso, received=adesso + 2.0,
                        answer={"now": _iso(adesso + 1.0 - 180.0)}, how="knock")
    assert got["offset_seconds"] == pytest.approx(180.0, abs=0.01)
    assert got["uncertainty_seconds"] == pytest.approx(1.0, abs=0.01)
    assert got["source"] == "now" and got["how"] == "knock"
    assert got["measured_at"] == dt.datetime.fromtimestamp(adesso + 1.0, UTC).strftime(
        "%Y-%m-%dT%H:%M:%SZ"), "quando, con l'orologio di questo nodo"


def test_un_pari_di_prima_dice_l_ora_con_date_al_secondo():
    data = "Fri, 15 Jan 2027 08:00:00 GMT"
    pari = dt.datetime(2027, 1, 15, 8, 0, 0, tzinfo=UTC).timestamp()
    got = clock.observe("vecchio", sent=pari, received=pari + 0.4, answer={}, date_header=data)
    # Date tronca: l'ora vera sta in [8:00:00, 8:00:01), si prende il mezzo
    assert got["source"] == "date"
    assert got["offset_seconds"] == pytest.approx(0.2 - 0.5, abs=0.01)
    assert got["uncertainty_seconds"] == pytest.approx(0.2 + 0.5, abs=0.01)


def test_una_risposta_senza_ora_non_scrive_niente():
    assert clock.observe("muto", sent=1.0, received=2.0, answer={"held": []}) is None
    assert clock.declare()["known"] is False


def test_la_porta_firmata_dice_la_sua_ora_e_ascolta_quella_della_busta():
    from app import people
    transfer.trust("campo", transfer.public_b64(), by="prova")
    client = TestClient(main_module.app)
    busta = transfer.sealed(reconcile.ASK, "campo", refs=[])
    prima = time.time()
    r = client.post("/v1/sync/ask", json=busta).json()
    dopo = time.time()
    ora = dt.datetime.fromisoformat(r["now"].replace("Z", "+00:00")).timestamp()
    assert prima - 0.01 <= ora <= dopo + 0.01, "la sua ora, al millesimo"
    sentito = clock.declare()["heard"]["campo"]
    assert sentito["source"] == "envelope" and abs(sentito["offset_seconds"]) < 5
    assert people  # il registro delle persone è quello della prova


def test_la_bussata_misura_e_lo_dice(monkeypatch):
    """La bussata vera, con il viaggio finto: il pari risponde 7 minuti indietro."""
    _strada("centro")

    def risponde(where, path, context, body, headers, timeout):
        return {"held": [], "missing": [], "asked": 0,
                "now": _iso(time.time() - 420.0)}, ""
    monkeypatch.setattr(peers, "_post", risponde)
    monkeypatch.setattr(peers, "resolve", lambda host: {"ok": True, "addresses": []})
    told = peers.knock("centro", sender="campo")
    assert told["reached"] is True
    frame = told["clock"]
    assert frame["known"] and frame["against"] == "centro" and frame["how"] == "knock"
    assert frame["offset_seconds"] == pytest.approx(420.0, abs=2.0)
    assert "7 minutes ahead of «centro»" in frame["words"]
    assert frame["reliable"] is True, "sette minuti stanno sotto la soglia di dieci"


def test_il_giro_misura_alla_prima_domanda(monkeypatch):
    _strada("centro")
    pagine = []

    def risponde(where, path, context, body, headers, timeout):
        pagine.append(1)
        return {"held": [], "missing": json.loads(body)["refs"], "asked": 0,
                "now": _iso(time.time() + 3600.0)}, ""
    monkeypatch.setattr(peers, "_post", risponde)
    monkeypatch.setattr(peers, "_channel", lambda name: ("https://centro.invalid/em", None, ""))
    peers.ask_plan("centro", [f"sha256:{n:064x}" for n in range(5)], sender="campo", chunk=2)
    assert len(pagine) == 3
    frame = clock.declare()
    assert frame["how"] == "round" and frame["offset_seconds"] == pytest.approx(-3600.0, abs=2.0)
    assert "60 minutes behind «centro»" in frame["words"]
    assert frame["reliable"] is False and "cannot be trusted" in frame["why"]


def test_la_misura_sopravvive_al_processo_su_disco(tmp_path, monkeypatch):
    monkeypatch.setattr(clock, "_path", lambda: tmp_path / "clock.json")
    _misura("centro", -12.0)
    clock.round_seen("centro", "2026-12-28T18:00:00Z")
    saved = json.loads((tmp_path / "clock.json").read_text())
    assert saved["measured"]["centro"]["offset_seconds"] == pytest.approx(-12.0, abs=0.01)
    assert clock.rounds() == {"centro": "2026-12-28T18:00:00Z"}
    assert clock.round_seen("centro") == "2026-12-28T18:00:00Z", "il primo si scrive una volta"


# ══════════════════════════════════════════════════════════════════════════════
# 2 · LO SCARTO SI DICHIARA
# ══════════════════════════════════════════════════════════════════════════════

def test_mai_misurato_si_dice_non_lo_so():
    frame = clock.declare(node="campo", tz="Europe/Rome")
    assert frame["known"] is False and frame["offset_seconds"] is None
    assert frame["reliable"] is False and frame["node"] == "campo" and frame["tz"] == "Europe/Rome"
    assert "is not known" in frame["words"] and "never been able" in frame["why"]


def test_in_pari_dentro_l_incertezza():
    _misura("centro", 0.05)
    frame = clock.declare()
    assert frame["reliable"] and "in step with «centro»" in frame["words"]


def test_una_macchina_ripartita_non_sa_piu(monkeypatch):
    monkeypatch.setattr(clock, "boot_id", lambda: "prima")
    _misura("centro", 30.0)
    assert clock.declare()["known"] is True
    monkeypatch.setattr(clock, "boot_id", lambda: "dopo")
    frame = clock.declare()
    assert frame["known"] is False and "restarted" in frame["why"]


def test_un_orologio_spostato_si_riproietta(monkeypatch):
    """Come una carta: lo scarto di prima meno lo spostamento."""
    monkeypatch.setattr(clock, "boot_id", lambda: None)
    monkeypatch.setattr(clock, "anchor", lambda: 1000.0)
    adesso = time.time()
    _misura("centro", -7200.0, quando=adesso)       # due ore indietro
    # qualcuno mette l'ora a mano: l'orologio salta avanti di due ore
    monkeypatch.setattr(clock, "anchor", lambda: 1000.0 + 7200.0)
    frame = clock.declare(now=adesso + 7200.0 + 60.0)
    assert frame["known"] and abs(frame["offset_seconds"]) < 1.0
    assert frame["moved_seconds"] == pytest.approx(7200.0)
    assert frame["age_seconds"] == pytest.approx(60, abs=1), "l'età non salta col salto"
    assert "carried across the move" in frame["words"] and frame["reliable"]


def test_l_incertezza_cresce_con_l_eta():
    adesso = time.time()
    _misura("centro", 0.0, quando=adesso)
    dopo = clock.declare(now=adesso + 10 * 86400)
    assert dopo["uncertainty_seconds"] == pytest.approx(0.1 + 10 * clock.DRIFT_PER_DAY, abs=0.5)
    lontano = clock.declare(now=adesso + 200 * 86400)
    assert lontano["reliable"] is False, "duecento giorni senza confronto: non si crede più"


def test_la_carta_del_nodo_porta_l_orologio():
    _misura("centro", -180.0)
    card = TestClient(main_module.app).get("/v1/node").json()["clock"]
    assert card["known"] and card["against"] == "centro"
    assert card["offset_seconds"] == pytest.approx(-180.0, abs=1)
    assert "heard" not in card, "le buste degli altri nodi non stanno nella carta pubblica"


def test_il_resoconto_del_giro_porta_il_frame(monkeypatch):
    from app.main import SyncRunOut
    assert "clock" in SyncRunOut.model_fields and "window" in SyncRunOut.model_fields
    _misura("centro", 2.0)

    async def finto(*a, **k):
        return {"room_id": "scavo", "mode": "all", "peer_reached": True, "done": True}

    from starlette import concurrency
    monkeypatch.setattr(concurrency, "run_in_threadpool", finto)

    class _Stanze:
        async def find(self, room_id):
            return None
    monkeypatch.setattr(main_module, "rooms", lambda: _Stanze())
    monkeypatch.setattr(main_module, "_pulls_from", lambda peer, room: True)
    report = asyncio.run(main_module._drive_room("scavo", "centro"))
    assert report["clock"]["known"] and report["clock"]["against"] == "centro"
    assert clock.rounds().get("centro"), "il primo giro vero si scrive"


# ══════════════════════════════════════════════════════════════════════════════
# 3 · LA FINESTRA CEDE DAVANTI A UN OROLOGIO INCERTO
# ══════════════════════════════════════════════════════════════════════════════

def _policy(outside="nothing"):
    return {"enabled": True, "peer": "centro", "rooms": ["scavo"], "every": 300,
            "window": delivery.read_window({**NOTTE, "outside": outside})}


GIORNO = dt.datetime(2026, 12, 28, 11, 0, tzinfo=UTC)     # mezzogiorno a Roma


def test_la_soglia_e_dieci_minuti_fra_scarto_e_incertezza():
    assert clock.UNRELIABLE_SECONDS == 600
    _misura("centro", 590.0, viaggio=0.2)
    assert clock.declare()["reliable"] is True
    _misura("centro", 590.0, viaggio=30.0)            # 590 + 15 di incertezza
    assert clock.declare()["reliable"] is False


def test_senza_misura_la_finestra_cede_e_il_giro_manda():
    frame = clock.declare()
    assert delivery.mode_at(_policy(), GIORNO) == "nothing", "senza chiedere: come prima"
    assert delivery.mode_at(_policy(), GIORNO, frame) == "all"
    assert delivery.mode_at(_policy("graph"), GIORNO, frame) == "all"
    assert "never been compared" in delivery.window_yields(frame)


def test_con_un_orologio_buono_la_finestra_regge():
    _misura("centro", 30.0)
    frame = clock.declare()
    assert delivery.window_yields(frame) == ""
    assert delivery.mode_at(_policy(), GIORNO, frame) == "nothing"
    assert delivery.mode_at(_policy("graph"), GIORNO, frame) == "graph"


def test_con_un_orologio_lontano_la_finestra_cede():
    _misura("centro", -3 * 3600.0)
    frame = clock.declare()
    assert delivery.mode_at(_policy(), GIORNO, frame) == "all"
    assert "set aside" in delivery.window_yields(frame)


def test_il_giro_automatico_manda_e_lo_dice(monkeypatch):
    _strada("centro")
    chiamate = []

    async def finto(room_id, peer, mode="all"):
        chiamate.append(mode)
        return {"room_id": room_id, "peer_reached": True, "done": True, "sent": []}
    monkeypatch.setattr(main_module, "_drive_room", finto)
    delivery.set_auto_policy(enabled=True, peer="centro", rooms=["scavo"], every=60,
                             by=None, at="", window={**NOTTE, "outside": "nothing"})
    giro = asyncio.run(main_module._auto_sync_round(now=GIORNO))
    assert chiamate == ["all"], "orologio ignoto: fuori finestra si manda lo stesso"
    assert giro[0]["window"]["set_aside"] is True
    assert "never been compared" in giro[0]["window"]["why"]
    # misurato e buono: di giorno, fuori finestra, niente — e nessuna nota
    _misura("centro", 4.0)
    assert asyncio.run(main_module._auto_sync_round(now=GIORNO)) == []
    assert chiamate == ["all"]


def test_la_porta_della_politica_dice_che_la_finestra_cede():
    _strada("centro")
    client = TestClient(main_module.app)
    r = client.put("/v1/admin/sync/auto", json={
        "enabled": True, "peer": "centro", "rooms": ["scavo"], "every": 60,
        "window": {**NOTTE, "outside": "nothing"}}).json()
    assert r["next_round"]["does"] == "all"
    assert "never been compared" in r["next_round"]["window_set_aside"]
    assert r["clock"]["known"] is False and r["clock"]["tz"] == "Europe/Rome"
    _misura("centro", 1.0)
    r = client.get("/v1/admin/sync/auto").json()
    assert r["next_round"]["window_set_aside"] == "" and r["clock"]["known"]


# ══════════════════════════════════════════════════════════════════════════════
# 4 · LA FINESTRA NON SI OFFRE AL GEMELLAGGIO
# ══════════════════════════════════════════════════════════════════════════════

def test_la_politica_dice_i_primi_giri():
    _strada("centro")
    client = TestClient(main_module.app)
    assert client.get("/v1/admin/sync/auto").json()["first_rounds"] == {}
    clock.round_seen("centro", "2026-12-28T18:02:00Z")
    assert client.get("/v1/admin/sync/auto").json()["first_rounds"] == {
        "centro": "2026-12-28T18:02:00Z"}


def test_la_pagina_del_campo_nasconde_la_finestra_prima_del_primo_giro():
    assert "function windowLater(ctx)" in MODULE
    body = MODULE[MODULE.index("function windowLater(ctx)"):]
    body = body[:body.index("\n}\n")]
    assert 'side !== "field"' in body, "solo sulla pagina del campo"
    assert "auto.window && auto.window.from" in body, "una finestra già scritta si vede sempre"
    assert "first_rounds" in body
    # salvando senza la finestra offerta, la finestra non si manda: `{}` la cancellerebbe
    assert "if (!later) body.window" in MODULE
    assert "data-window-later" in MODULE and "sync.policy.windowLater" in MODULE


def test_le_parole_sono_per_un_archeologo():
    keys = set(re.findall(r'\bt\(\s*[`"](sync\.(?:clock|policy)\.[\w.]+)[`"]', MODULE))
    keys |= {f"sync.clock.{u}.{k}" for u in ("second", "minute", "hour", "day") for k in ("one", "many")}
    keys |= {"sync.clock.inStep", "sync.clock.ahead", "sync.clock.behind"}
    for key in keys:
        if "${" in key:
            continue
        for code in ("en", "it"):
            assert LOCALES[code].get(key), f"{code}: {key}"
    it = LOCALES["it"]
    assert it["sync.clock.behind"].startswith("Indietro di {amount} rispetto a «{peer}»")
    assert it["sync.clock.yesterday"] == "ieri alle {time}"
    for code in ("en", "it"):
        prose = " ".join(v for k, v in LOCALES[code].items() if k.startswith("sync.clock."))
        assert "skew" not in prose.lower() and "ntp" not in prose.lower()
