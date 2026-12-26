"""Gli errori degli strumenti arrivano al registro, col consenso (MICRO-DTC9).

Che cosa si difende:

* la rotta è accesa (una variabile la spegne), riceve solo da chi ha fatto
  l'accesso e solo messaggi che dichiarano il consenso con la sua data; senza,
  `403` e niente resta scritto;
* un elenco chiuso di campi — errore, traccia, versione, sistema, gesto,
  strumento — e il resto scartato senza leggerlo; percorsi del disco,
  indirizzi, token ed e-mail oscurati anche dal nodo; tetto per dimensione e
  per frequenza;
* ritirare il consenso cancella ciò che quella persona ha mandato, anche quello
  ancora in coda, e solo quello;
* l'operatore distingue gli errori degli strumenti da quelli del nodo, con la
  versione dello strumento;
* `/v1/health` dice se il registro riceve e per quanti giorni tiene.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app import main as main_module
from app import problems
from app.main import app
from tests.test_asset_rights import ANNA
from tests.test_la_stanza_che_non_si_legge import HEAD, whoever  # noqa: F401 — fixture

BRUNO = "0000-0001-5109-3700"
CARLA = "0000-0003-1415-9265"
CONSENSO = {"given": True, "at": "2026-12-26T08:41:00+01:00"}


@pytest.fixture()
def registro(monkeypatch):
    monkeypatch.setenv("EM_PROBLEMS", "1")
    monkeypatch.delenv("EM_PROBLEMS_CLIENTS", raising=False)
    reg = problems.Register(problems.MemoryStore(), version="9.9.9-prova", start=False)
    monkeypatch.setattr(problems, "REGISTER", reg)
    problems.LIMITER.forget()
    yield reg
    problems.LIMITER.forget()


@pytest.fixture()
def client():
    return TestClient(app)


def manda(client, **campi):
    corpo = {"tool": "EMStudio", "version": "1.6.0-dev.140", "system": "macOS 15.2 arm64",
             "gesture": "export.paradata", "error": "TypeError: x is undefined",
             "trace": "at f (graph.ts:1:2)", "consent": CONSENSO}
    corpo.update(campi)
    return client.post("/v1/problems/report", headers=HEAD,
                       json={k: v for k, v in corpo.items() if v is not None})


def scritto(reg, **filtri):
    reg.flush()
    return reg.list(status="all", **filtri)


# ── la rotta è accesa, e chiede chi e il consenso ───────────────────────────

def test_accesa_riceve_e_tiene(client, registro, whoever):
    whoever(BRUNO)
    answer = manda(client)
    assert answer.status_code == 202, answer.text
    said = answer.json()
    assert said["kept"] is True and said["keep_days"] == 30
    assert said["problem"].startswith("P-")
    [entry] = scritto(registro, kind="client")
    assert entry["case"] == said["problem"] and entry["kind"] == "client"
    assert entry["detail"]["tool_version"] == "1.6.0-dev.140"
    assert entry["detail"]["system"] == "macOS 15.2 arm64"
    assert entry["detail"]["gesture"] == "export.paradata"
    assert entry["detail"]["consent_at"] == "2026-12-26T07:41:00Z"
    assert entry["logger"] == "EMStudio" and entry["route"] == "export.paradata"
    assert BRUNO not in json.dumps(entry)


@pytest.mark.parametrize("consenso", [
    None, {}, {"given": False, "at": "2026-12-26T07:41:00Z"}, {"given": True},
    {"given": True, "at": ""}, {"given": True, "at": "ieri"}, {"given": "yes", "at": "2026-12-26"},
    True, "2026-12-26T07:41:00Z",
    {"given": True, "at": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()},
])
def test_senza_consenso_403_e_niente_resta(client, registro, whoever, consenso):
    whoever(BRUNO)
    answer = manda(client, consent=consenso, error="nessuno ha detto sì")
    assert answer.status_code == 403
    assert "Nothing was kept" in answer.json()["detail"]
    assert scritto(registro) == []
    assert registro.state()["queued"] == 0
    # e il 403 non consuma il tetto della persona
    assert problems.LIMITER._seen.get(BRUNO) is None


def test_senza_accesso_401(client, registro, whoever):
    whoever(None)                                    # un token che non dice chi
    answer = manda(client)
    assert answer.status_code == 401
    assert scritto(registro) == []


def test_un_nodo_senza_accesso_non_riceve(client, registro):
    # dev-no-auth: nessuno potrebbe riprendersi i suoi rapporti, quindi niente
    assert not main_module.authenticator.settings.enforcing
    answer = manda(client)
    assert answer.status_code == 404
    assert scritto(registro) == []
    said = client.get("/v1/health").json()["tool_errors"]
    assert said["receives"] is False and "sign-in" in said["why_not"]


def test_la_variabile_la_spegne(client, registro, whoever, monkeypatch):
    monkeypatch.setenv("EM_PROBLEMS_CLIENTS", "0")
    whoever(BRUNO)
    assert manda(client).status_code == 404
    said = client.get("/v1/health").json()
    assert said["tool_errors"]["receives"] is False
    assert said["tool_errors"]["why_not"] == "switched off"
    assert said["capabilities"]["tool_errors"] is False
    assert scritto(registro) == []


# ── campi ammessi, elenco chiuso ─────────────────────────────────────────────

def test_il_resto_si_scarta(client, registro, whoever):
    whoever(BRUNO)
    answer = manda(client, file_name="scavo-pozzo.graphml", unit="US-1234-SEGRETA",
                   graph={"nodes": ["CONTENUTO-DEL-GRAFO"]}, email="b@example.org",
                   level="INFO", message="CAMPO-VECCHIO", where="DOVE-VECCHIO")
    assert answer.status_code == 202
    registro.flush()
    tutto = json.dumps(registro.store.all())
    for parola in ("scavo-pozzo", "US-1234-SEGRETA", "CONTENUTO-DEL-GRAFO",
                   "b@example.org", "CAMPO-VECCHIO", "DOVE-VECCHIO"):
        assert parola not in tutto
    [entry] = scritto(registro)
    assert entry["level"] == "ERROR"                # il livello non è un campo
    assert set(entry["detail"]) == {"tool", "tool_version", "system", "gesture",
                                    "sender", "consent_at", "same_as"}


def test_errore_obbligatorio(client, registro, whoever):
    whoever(BRUNO)
    assert manda(client, error=None).status_code == 400
    assert manda(client, error={"non": "un testo"}).status_code == 400
    answer = client.post("/v1/problems/report", headers=HEAD, content=b"[1, 2]")
    assert answer.status_code == 400
    assert scritto(registro) == []


def test_percorsi_indirizzi_token_email_si_oscurano(client, registro, whoever):
    whoever(BRUNO)
    traccia = (
        "Traceback (most recent call last):\n"
        '  File "/Users/emanuele/Documents/GitHub/EMStudio/server/export.py", line 12, in go\n'
        '    open("/Users/emanuele/OneDrive - CNR/Scavo Pozzo/US12.graphml")\n'
        "FileNotFoundError: C:\\Users\\emanuele\\Desktop\\pozzo.em.json\n"
        "  at load (file:///C:/Program%20Files/EMStudio/resources/app/bundle.js:812:33)\n"
        "  at fetch (https://nodo.example.org/v1/rooms/pozzo-segreto?token=abcdef123)\n"
        "  from 192.168.10.44:8080 and ~/scavi/pozzo/notes.txt\n"
        "  Authorization: Bearer eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJ4In0.c2lnbmF0dXJl\n"
        "  by emanuele@example.org, key sk_" "live_0123456789abcdefghijklmnopqrstuvwxyzABCD\n")
    answer = manda(client, trace=traccia,
                   error="cannot read /Users/emanuele/scavo/US12.graphml from 10.0.0.7")
    assert answer.status_code == 202
    [entry] = scritto(registro)
    testo = entry["trace"] + entry["message"]
    for parola in ("emanuele", "OneDrive", "Scavo Pozzo", "US12", "pozzo.em.json",
                   "Program", "nodo.example.org", "pozzo-segreto", "abcdef123",
                   "192.168", "10.0.0.7", "scavi", "notes.txt", "eyJhbGci", "sk_live",
                   "example.org"):
        assert parola not in testo, (parola, testo)
    # dove sta l'errore nel codice resta: un file di codice non è il lavoro di nessuno
    assert "<path>/export.py" in testo and "<address>/bundle.js:812:33" in testo


def test_tetto_per_dimensione(client, registro, whoever, monkeypatch):
    monkeypatch.setenv("EM_PROBLEMS_CLIENT_MAX_BYTES", "2048")
    whoever(BRUNO)
    answer = manda(client, trace="x" * 4000)
    assert answer.status_code == 413
    assert scritto(registro) == []
    # dentro il tetto, i campi lunghi si tagliano (dopo la pulizia)
    monkeypatch.setenv("EM_PROBLEMS_CLIENT_MAX_BYTES", "65536")
    assert manda(client, trace="riga di traccia\n" * 3000).status_code == 202
    [entry] = scritto(registro)
    assert len(entry["trace"]) <= problems.TRACE_MAX


def test_tetto_per_frequenza(client, registro, whoever, monkeypatch):
    monkeypatch.setenv("EM_PROBLEMS_CLIENT_RATE", "3")
    monkeypatch.setenv("EM_PROBLEMS_CLIENT_NODE_RATE", "5")
    whoever(BRUNO)
    for parola in ("uno", "due", "tre"):    # parole: i numeri raggrupperebbero
        assert manda(client, error=f"errore {parola}").status_code == 202
    troppo = manda(client, error="il quarto")
    assert troppo.status_code == 429 and int(troppo.headers["Retry-After"]) >= 1
    assert "Nothing was kept" in troppo.json()["detail"]
    whoever(CARLA)                       # un'altra persona ha il suo tetto…
    assert manda(client, error="di carla").status_code == 202
    assert manda(client, error="di carla bis").status_code == 202
    assert manda(client, error="di carla ter").status_code == 429   # …e il nodo il suo
    messaggi = {e["message"] for e in scritto(registro)}
    assert "il quarto" not in messaggi and "di carla ter" not in messaggi
    assert len(messaggi) == 5


def test_il_limitatore_dimentica_dopo_la_finestra(monkeypatch):
    monkeypatch.setenv("EM_PROBLEMS_CLIENT_RATE", "2")
    monkeypatch.setenv("EM_PROBLEMS_CLIENT_WINDOW", "60")
    lim = problems.ClientLimiter()
    assert lim.admit("x", now=0) is None and lim.admit("x", now=1) is None
    assert lim.admit("x", now=2) == 59
    assert lim.admit("x", now=61) is None


# ── ritirare il consenso ─────────────────────────────────────────────────────

def test_ritirare_il_consenso_cancella_quello_della_persona(client, registro, whoever):
    whoever(BRUNO)
    for err in ("export failed", "import failed"):
        assert manda(client, error=err).status_code == 202
    whoever(CARLA)
    assert manda(client, error="export failed").status_code == 202
    logging.getLogger("stratigraph.prova").error("un problema del nodo")
    registro.record(problems.event("log", "ERROR", "un problema del nodo"))
    registro.flush()
    whoever(BRUNO)
    assert manda(client, error="ancora in coda").status_code == 202   # non ancora scritto
    assert registro.state()["queued"] == 1
    answer = client.delete("/v1/problems/consent", headers=HEAD)
    assert answer.status_code == 200
    assert answer.json() == {"withdrawn": True, "deleted": 2}
    rimasti = scritto(registro)
    di_strumenti = [e for e in rimasti if e["kind"] == "client"]
    assert len(di_strumenti) == 1 and di_strumenti[0]["message"] == "export failed"
    assert "ancora in coda" not in json.dumps(rimasti)
    assert any(e["kind"] == "log" for e in rimasti)          # il nodo resta
    # chi torna a dire sì, ricomincia
    assert manda(client, error="di nuovo").status_code == 202
    assert any(e["message"] == "di nuovo" for e in scritto(registro, kind="client"))


def test_ritirare_si_puo_anche_a_rotta_spenta(client, registro, whoever, monkeypatch):
    whoever(BRUNO)
    assert manda(client).status_code == 202
    registro.flush()
    monkeypatch.setenv("EM_PROBLEMS_CLIENTS", "0")
    answer = client.delete("/v1/problems/consent", headers=HEAD)
    assert answer.status_code == 200 and answer.json()["deleted"] == 1
    assert scritto(registro) == []


def test_ritirare_vuole_una_persona(client, registro, whoever):
    whoever(None)
    assert client.delete("/v1/problems/consent", headers=HEAD).status_code == 401


def test_ritirare_in_un_file(tmp_path):
    reg = problems.Register(problems.FileStore(tmp_path / "p.json"), start=False)
    sender = reg.sender_id(BRUNO)
    reg.record(problems.event("client", "ERROR", "x", key="a", detail={"sender": sender}))
    reg.record(problems.event("log", "ERROR", "y", key="b"))
    reg.flush()
    assert reg.withdraw(BRUNO)["deleted"] == 1
    rows = problems.FileStore(tmp_path / "p.json").all()
    assert [r["message"] for r in rows] == ["y"]


def test_ritirare_in_postgres(documents_dsn):
    from app import documents as docs
    pool = docs.open_pool(documents_dsn, min_size=1, max_size=2)
    try:
        reg = problems.Register(problems.PostgresStore(pool), start=False)
        mio, altro = reg.sender_id(BRUNO), reg.sender_id(CARLA)
        reg.record(problems.event("client", "ERROR", "pg mio", key=f"m|{mio}",
                                  detail={"sender": mio}, person_id=mio))
        reg.record(problems.event("client", "ERROR", "pg altro", key=f"a|{altro}",
                                  detail={"sender": altro}, person_id=altro))
        reg.flush()
        assert reg.withdraw(BRUNO)["deleted"] == 1
        messages = {e["message"] for e in reg.store.all()}
        assert "pg mio" not in messages and "pg altro" in messages
    finally:
        pool.close()


# ── la conservazione: i rapporti degli strumenti hanno i loro giorni ─────────

def test_i_rapporti_restano_trenta_giorni(registro):
    registro.record(problems.event("client", "ERROR", "di uno strumento", key="c"))
    registro.record(problems.event("log", "ERROR", "del nodo", key="n"))
    registro.flush()
    old = (problems._now() - timedelta(days=31)).isoformat().replace("+00:00", "Z")
    for e in registro.store._entries.values():
        e["last_seen"] = old
    registro.prune()
    assert [e["message"] for e in registro.list(status="all")] == ["del nodo"]


# ── l'operatore li distingue ────────────────────────────────────────────────

def test_l_operatore_distingue_strumenti_e_nodo(client, registro, whoever):
    whoever(BRUNO)
    assert manda(client, error="export failed").status_code == 202
    whoever(CARLA)
    assert manda(client, error="export failed", version="1.6.0-dev.141").status_code == 202
    registro.record(problems.event("log", "ERROR", "del nodo", key="n"))
    registro.flush()
    whoever(ANNA)
    tools = client.get("/v1/admin/problems?status=all&origin=tools", headers=HEAD).json()
    node = client.get("/v1/admin/problems?status=all&origin=node", headers=HEAD).json()
    assert {e["kind"] for e in tools["problems"]} == {"client"}
    assert [e["message"] for e in node["problems"]] == ["del nodo"]
    # una voce per persona (così il ritiro è esatto), con lo stesso «same_as»
    assert len(tools["problems"]) == 2
    assert len({e["detail"]["same_as"] for e in tools["problems"]}) == 1
    assert {e["detail"]["tool_version"] for e in tools["problems"]} == {
        "1.6.0-dev.140", "1.6.0-dev.141"}
    assert tools["register"]["clients"] is True and tools["register"]["client_keep_days"] == 30
    assert client.get("/v1/admin/problems?origin=altro", headers=HEAD).status_code == 400


# ── la salute lo dice ────────────────────────────────────────────────────────

def test_la_salute_dice_se_riceve_e_per_quanti_giorni(client, registro, whoever, monkeypatch):
    whoever(BRUNO)
    monkeypatch.setenv("EM_PROBLEMS_CLIENT_DAYS", "14")
    said = client.get("/v1/health").json()
    assert said["capabilities"]["tool_errors"] is True
    assert said["tool_errors"] == {
        "receives": True, "keep_days": 14, "report": "/v1/problems/report",
        "withdraw": "/v1/problems/consent",
        "fields": ["error", "trace", "version", "system", "gesture", "tool"],
        "consent": "required", "max_bytes": 65536, "per_person": 30, "per_node": 600,
        "window_seconds": 600, "why_not": ""}
    assert client.get("/health").json()["tool_errors"]["receives"] is True
