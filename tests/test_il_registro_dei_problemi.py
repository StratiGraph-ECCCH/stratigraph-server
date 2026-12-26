"""Il registro dei problemi (MICRO-DTC8, punto 4).

Che cosa si difende:

* lo stesso problema è una voce sola (prima volta, ultima, quante volte,
  versione, rotta, traccia) e il suo numero di pratica arriva a chi ha avuto
  l'errore (`X-EM-Problem`, `problem` nel corpo del 500);
* entrano i 5xx, le righe WARNING/ERROR dei moduli, i guasti delle stanze (una
  voce per stanza), le sincronizzazioni fallite, accensione e spegnimento;
* niente segreti e il minimo di dati personali: token, password, chiavi, DSN,
  corpi delle richieste mai; ORCID ed e-mail tolti dai testi; le persone solo
  come identificativo interno, che scade;
* non rallenta e non fa cadere il nodo: coda con tetto, scrittura che fallisce
  senza conseguenze, conservazione e dimensione massima;
* «risolto», la riapertura da sola, l'export in un file, la rotta degli
  strumenti che una variabile spegne (accesa da MICRO-DTC9);
* le righe del container con orario e livello.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app import main as main_module
from app import problems
from app.main import app
from tests.test_asset_rights import ANNA
from tests.test_la_stanza_che_non_si_legge import (  # noqa: F401 — fixtures
    HEAD, quick_health, su_disco, whoever)

ORCID = "0000-0002-1825-0097"


@pytest.fixture()
def registro(monkeypatch):
    """Un registro suo, in memoria, senza il filo di scrittura: si scrive con
    `flush`, così la prova sa quando è scritto."""
    monkeypatch.setenv("EM_PROBLEMS", "1")
    reg = problems.Register(problems.MemoryStore(), version="9.9.9-prova", start=False)
    monkeypatch.setattr(problems, "REGISTER", reg)
    problems.install_handler()
    yield reg
    logging.getLogger().removeHandler(problems.HANDLER)


@pytest.fixture()
def client():
    return TestClient(app)


def _uno(reg, **filters):
    reg.flush()
    rows = reg.list(status="all", **filters)
    assert len(rows) == 1, rows
    return rows[0]


# ── raggruppati ──────────────────────────────────────────────────────────────

def test_lo_stesso_problema_e_una_voce_sola(registro):
    log = logging.getLogger("stratigraph.prova")
    for room in ("scavo", "pozzo", "cisterna"):
        log.warning("the room %r could not be counted: %d items", room, 7)
    entry = _uno(registro)
    assert entry["count"] == 3 and entry["kind"] == "log" and entry["level"] == "WARNING"
    assert entry["case"].startswith("P-") and len(entry["case"]) == 10
    assert entry["first_seen"] <= entry["last_seen"]
    assert entry["node_version"] == "9.9.9-prova" and entry["versions"] == ["9.9.9-prova"]
    assert entry["logger"] == "stratigraph.prova"
    logging.getLogger("stratigraph.prova").warning("another problem")
    registro.flush()
    assert len(registro.list(status="all")) == 2


def test_i_moduli_altrui_e_le_righe_info_non_entrano(registro):
    logging.getLogger("stratigraph.prova").info("just saying")
    logging.getLogger("httpx").error("not ours")
    registro.flush()
    assert registro.list(status="all") == []


def test_un_500_ha_la_sua_traccia_e_il_numero_arriva_a_chi_l_ha_avuto(
        client, registro, whoever, monkeypatch):
    whoever(ANNA)

    def rotto(**_kw):
        raise RuntimeError("the probe exploded")
    monkeypatch.setattr(main_module, "node_health", rotto)
    for _ in range(2):
        answer = client.get("/v1/admin/health", headers=HEAD)
        assert answer.status_code == 500
        case = answer.headers["X-EM-Problem"]
        assert answer.json()["problem"] == case and case in answer.json()["detail"]
    entry = _uno(registro, kind="http")
    assert entry["case"] == case and entry["count"] == 2
    assert entry["route"] == "GET /v1/admin/health" and entry["status_code"] == 500
    assert "RuntimeError: the probe exploded" in entry["trace"]
    assert "node_health" in entry["trace"] or "admin_health" in entry["trace"]


def test_un_503_voluto_ha_il_numero_nell_intestazione(client, registro, su_disco, whoever):
    su_disco["rompi"]("pozzo")
    whoever(ANNA)
    answer = client.get(f"/v1/rooms/scavo/asset/{su_disco['plain']}", headers=HEAD)
    assert answer.status_code == 503
    case = answer.headers["X-EM-Problem"]
    registro.flush()
    [http] = registro.list(status="all", kind="http")
    assert http["case"] == case and http["level"] == "WARNING"
    assert http["route"] == "GET /v1/rooms/{room_id}/asset/{ref:path}", "il modello"
    assert "rights cannot be checked" in http["message"]
    # …e il guasto della stanza è una voce sua, una per stanza
    [fault] = registro.list(status="all", kind="room_fault")
    assert fault["detail"] == {"room": "pozzo", "origin": "store"} or \
        fault["detail"]["room"] == "pozzo"


def test_una_sincronizzazione_che_non_finisce_e_una_voce(registro):
    main_module._sync_failed({"room_id": "scavo", "done": False, "why": "peer said 502",
                              "peer_reached": True, "failed": []}, "centro", how="by hand")
    main_module._sync_failed({"room_id": "scavo", "done": True, "failed": []}, "centro",
                             how="by hand")
    entry = _uno(registro, kind="sync")
    assert entry["detail"]["peer"] == "centro" and "502" in entry["message"]


def test_accensione_e_spegnimento(registro, monkeypatch):
    monkeypatch.setattr(main_module, "knock", lambda *_a, **_k: None)
    with TestClient(app):
        pass
    registro.flush()
    said = {e["message"].split(" (")[0] for e in registro.list(status="all", kind="lifecycle")}
    assert said == {"node started", "node stopped"}


# ── niente segreti, poche persone ────────────────────────────────────────────

SEGRETI = [
    "Authorization: Bearer abcdefghijklmnop.qrstuvwx.yz0123456789",
    "token eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ4In0.c2lnbmF0dXJh",
    "postgresql://em:segretissima@postgres:5432/em_documents",
    "password=hunter2 and api_key: AKIA1234567890",
    '{"client_secret": "s3cr3t-valore"}',
    f"the person {ORCID} wrote to anna.rossi@example.org",
]


@pytest.mark.parametrize("testo", SEGRETI)
def test_i_segreti_non_restano(testo):
    pulito = problems.scrub(testo)
    for parola in ("abcdefghijklmnop", "eyJhbGci", "segretissima", "hunter2",
                   "AKIA1234567890", "s3cr3t-valore", ORCID, "anna.rossi"):
        assert parola not in pulito, (testo, pulito)


def test_ne_il_corpo_della_richiesta_ne_i_segreti_della_riga_arrivano_al_registro(
        client, registro, whoever, monkeypatch):
    whoever(ANNA)

    def rotto(*_a, **_k):
        raise ValueError("cannot write with password=hunter2")
    monkeypatch.setattr(registro, "set_status", rotto)
    answer = client.post("/v1/admin/problems/P-00000000/resolve", headers=HEAD,
                         json={"note": "IL-CORPO-DELLA-RICHIESTA Bearer abcdefghijklmnopq"})
    assert answer.status_code == 500
    logging.getLogger("stratigraph.prova").error(
        "login of %s failed with token=%s", ORCID, "eyJabc.def.ghi")
    registro.flush()
    tutto = json.dumps(registro.store.all())
    for parola in ("IL-CORPO-DELLA-RICHIESTA", "abcdefghijklmnopq", "hunter2", ORCID,
                   "eyJabc"):
        assert parola not in tutto


def test_le_persone_solo_come_id_interno_e_scadono(registro, monkeypatch, client, whoever):
    monkeypatch.setenv("EM_PROBLEMS_CLIENTS", "1")
    whoever(ORCID)
    answer = client.post("/v1/problems/report", headers=HEAD, json={
        "tool": "EMStudio", "version": "1.6.0-dev.130", "error": "export failed",
        "trace": "Traceback ... token=abcdef1234567", "gesture": "export dialog",
        "consent": {"given": True, "at": "2026-12-26T08:41:00+01:00"}})
    assert answer.status_code == 202
    entry = _uno(registro, kind="client")
    [persona] = entry["people"]
    assert re.fullmatch(r"u-[0-9a-f]{12}", persona)
    assert ORCID not in json.dumps(entry) and "abcdef1234567" not in entry["trace"]
    assert entry["detail"]["tool_version"] == "1.6.0-dev.130"
    # dopo i giorni della conservazione delle persone, l'id se ne va
    store = registro.store
    old = (problems._now() - timedelta(days=31)).isoformat().replace("+00:00", "Z")
    for e in store._entries.values():
        e["people"] = {p: old for p in e["people"]}
    registro.prune()
    assert _uno(registro, kind="client")["people"] == {}


def test_la_rotta_degli_strumenti_si_spegne(client, registro, whoever, monkeypatch):
    # MICRO-DTC9: accesa per default; la variabile la spegne
    monkeypatch.setenv("EM_PROBLEMS_CLIENTS", "0")
    whoever(ANNA)
    answer = client.post("/v1/problems/report", headers=HEAD,
                         json={"tool": "EMStudio", "error": "x",
                               "consent": {"given": True, "at": "2026-12-26T08:41:00+01:00"}})
    assert answer.status_code == 404 and "switched off" in answer.json()["detail"]
    registro.flush()
    assert registro.list(status="all", kind="client") == []


# ── non rallenta e non fa cadere il nodo ─────────────────────────────────────

def test_un_registro_che_non_scrive_non_ferma_niente(monkeypatch):
    class Rotto(problems.MemoryStore):
        def merge(self, entries):
            raise OSError("disk full")
    reg = problems.Register(Rotto(), start=False)
    reg.record(problems.event("log", "ERROR", "x"))
    reg.flush()                                  # non solleva
    assert reg.write_failures == 1 and "OSError" in reg.state()["last_failure"]


def test_la_coda_ha_un_tetto(monkeypatch):
    monkeypatch.setenv("EM_PROBLEMS_QUEUE", "3")
    reg = problems.Register(problems.MemoryStore(), start=False)
    for i in range(10):
        reg.record(problems.event("log", "ERROR", f"x {i}"))
    assert reg.dropped == 7 and reg.state()["queued"] == 3


def test_conservazione_e_dimensione(monkeypatch):
    monkeypatch.setenv("EM_PROBLEMS_MAX", "2")
    reg = problems.Register(problems.MemoryStore(), start=False)
    for word in ("uno", "due", "tre"):
        reg.record(problems.event("log", "ERROR", word, key=word))
    reg.flush()                     # la prima scrittura pota anche: al più due
    assert len(reg.list(status="all")) == 2
    old = (problems._now() - timedelta(days=91)).isoformat().replace("+00:00", "Z")
    first = next(iter(reg.store._entries.values()))
    first["last_seen"] = old
    reg.prune()                     # e dopo 90 giorni dall'ultima volta, via
    rows = reg.list(status="all")
    assert len(rows) == 1 and rows[0]["last_seen"] != old


def test_la_prima_pulizia_c_e_anche_su_una_macchina_appena_accesa(monkeypatch):
    """`monotonic()` conta dall'accensione: sotto l'ora, la prima pulizia saltava."""
    monkeypatch.setenv("EM_PROBLEMS_MAX", "2")
    monkeypatch.setattr(problems.time, "monotonic", lambda: 42.0)
    reg = problems.Register(problems.MemoryStore(), start=False)
    for word in ("uno", "due", "tre"):
        reg.record(problems.event("log", "ERROR", word, key=word))
    reg.flush()
    assert len(reg.list(status="all")) == 2


# ── risolto, riaperto, esportato ─────────────────────────────────────────────

def test_risolto_e_poi_torna_si_riapre_da_solo(client, registro, whoever):
    whoever(ANNA)
    logging.getLogger("stratigraph.prova").error("the bucket did not answer")
    case = _uno(registro)["case"]
    done = client.post(f"/v1/admin/problems/{case}/resolve", headers=HEAD,
                       json={"note": "restarted the bucket"}).json()
    assert done["status"] == "resolved" and done["status_note"] == "restarted the bucket"
    listed = client.get("/v1/admin/problems", headers=HEAD).json()
    assert listed["problems"] == [] and listed["register"]["store"] == "memory (not durable)"
    logging.getLogger("stratigraph.prova").error("the bucket did not answer")
    entry = client.get(f"/v1/admin/problems/{case}", headers=HEAD)
    registro.flush()
    entry = client.get(f"/v1/admin/problems/{case}", headers=HEAD).json()
    assert entry["status"] == "open" and entry["reopened"] == 1 and entry["count"] == 2
    assert client.post(f"/v1/admin/problems/{case}/resolve", headers=HEAD).status_code == 200
    assert client.post(f"/v1/admin/problems/{case}/reopen", headers=HEAD).json()["status"] == "open"
    assert client.get("/v1/admin/problems/P-FFFFFFFF", headers=HEAD).status_code == 404


def test_solo_l_operatore(client, registro, whoever):
    whoever("0000-0001-2345-6789")
    for path in ("/v1/admin/problems", "/v1/admin/problems/export"):
        assert client.get(path, headers=HEAD).status_code == 403


def test_l_export_in_un_file_solo(client, registro, whoever, monkeypatch):
    whoever(ANNA)
    try:
        raise KeyError("missing")
    except KeyError:
        logging.getLogger("stratigraph.prova").exception("the index could not be built")
    registro.flush()
    md = client.get("/v1/admin/problems/export", headers=HEAD)
    assert md.status_code == 200 and md.headers["content-type"].startswith("text/markdown")
    assert "attachment" in md.headers["content-disposition"]
    text = md.text
    case = registro.list(status="all")[0]["case"]
    assert text.startswith("# Problems of the node") and f"## {case}" in text
    assert "```" in text and "KeyError" in text
    data = client.get("/v1/admin/problems/export?format=json", headers=HEAD).json()
    assert data["problems"][0]["case"] == case and data["version"]
    assert client.get("/v1/admin/problems?trace=true", headers=HEAD).json()[
        "problems"][0]["trace"]
    assert "trace" not in client.get("/v1/admin/problems", headers=HEAD).json()["problems"][0]


# ── dove sta ─────────────────────────────────────────────────────────────────

def test_in_un_file_resta(tmp_path):
    path = tmp_path / "problems" / "problems.json"
    reg = problems.Register(problems.FileStore(path), start=False)
    reg.record(problems.event("client", "ERROR", "x", person=ORCID))
    reg.flush()
    again = problems.FileStore(path)
    [entry] = again.all()
    assert entry["count"] == 1 and again.salt() == reg.store.salt()
    assert ORCID not in path.read_text()


def test_in_postgres_resta(documents_dsn):
    from app import documents as docs
    pool = docs.open_pool(documents_dsn, min_size=1, max_size=2)
    try:
        store = problems.PostgresStore(pool)
        reg = problems.Register(store, version="1.0", start=False)
        for _ in range(3):
            reg.record(problems.event("log", "ERROR", "pg problem", key="pg-prova"))
        reg.record(problems.event("client", "ERROR", "pg person", key="pg-persona",
                                  person=ORCID))
        reg.flush()
        [entry] = [e for e in store.all() if e["message"] == "pg problem"]
        assert entry["count"] == 3 and entry["versions"] == ["1.0"]
        assert reg.set_status(entry["case"], "resolved", by="x")["status"] == "resolved"
        reg.record(problems.event("log", "ERROR", "pg problem", key="pg-prova"))
        reg.flush()
        again = store.get(entry["case"])
        assert again["status"] == "open" and again["reopened"] == 1
        assert store.salt() == problems.PostgresStore(pool).salt()
        with pool.connection() as conn:
            conn.execute("UPDATE node_problems SET last_seen = now() - interval '100 days' "
                         "WHERE case_no = %s", (entry["case"],))
            conn.commit()
        reg.prune()
        assert store.get(entry["case"]) is None
    finally:
        pool.close()


# ── l'uscita del container ───────────────────────────────────────────────────

def test_le_righe_hanno_orario_e_livello():
    formatter = problems._UTCFormatter(problems.LINE_FORMAT)
    record = logging.LogRecord("stratigraph.rooms", logging.WARNING, __file__, 1,
                               "room %r reads again", ("scavo",), None)
    line = formatter.format(record)
    assert re.match(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z WARNING stratigraph\.rooms: "
                    r"room 'scavo' reads again$", line)
