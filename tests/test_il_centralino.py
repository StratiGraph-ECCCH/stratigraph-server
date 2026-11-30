"""Il centralino: a chi si chiede, che cosa torna indietro, e che cosa resta
nel conto.

Le regole difese qui sono di E.D., 30 novembre 2026: **si chiede un ruolo, non
un nome**; la risposta dice sempre **chi ha risposto**; **si conta sempre**,
anche le chiamate fallite e anche quando tutto è locale; i **servizi esterni**
non si chiamano finché non esistono l'avviso prima, la provenienza nel DTC e
il conto della spesa (passo 4).

Nessuna rete: il fornitore si finge con un `opener` che restituisce quello che
un servizio compatibile OpenAI restituirebbe.
"""

from __future__ import annotations

import io
import json
import textwrap

import pytest

from app import models_catalog as mc
from app import switchboard as sw

ELENCO = """\
models:
  - id: mistral-small:24b
    roles: [sheet_and_commands, translation]
    runs_at: node
    provider: ollama
    endpoint: http://ollama:11434/v1
    validated_by: 0000-0002-5065-7970
    validated_on: 2026-11-30
    runtime: ollama 0.12
  - id: claude-sonnet
    roles: [long_reasoning]
    runs_at: external
    provider: anthropic
    endpoint: https://api.anthropic.com/v1
"""


@pytest.fixture
def env(tmp_path):
    path = tmp_path / "models.yaml"
    path.write_text(textwrap.dedent(ELENCO), encoding="utf-8")
    mc._cache.clear()
    return {mc.ENV_FILE: str(path)}


@pytest.fixture
def ledger():
    return sw.Ledger(sw.InMemoryUsageStore())


def fornitore(content="va bene", usage=None, visto=None):
    """Un servizio compatibile OpenAI, finto. `visto` raccoglie la richiesta."""
    def opener(request, timeout=None):
        if visto is not None:
            visto.append({"url": request.full_url,
                          "headers": dict(request.headers),
                          "body": json.loads(request.data.decode("utf-8"))})
        body = {"choices": [{"message": {"role": "assistant", "content": content}}]}
        if usage:
            body["usage"] = usage
        return io.BytesIO(json.dumps(body).encode("utf-8"))
    return opener


# ─────────────────────────────── la scelta ───────────────────────────────────

def test_un_ruolo_che_non_esiste_elenca_i_ruoli(env):
    with pytest.raises(sw.SwitchboardError) as exc:
        sw.choose("divinazione", environ=env)
    assert exc.value.status == 400
    assert "sheet_and_commands" in exc.value.message


def test_un_ruolo_senza_candidati_lo_dice(env):
    with pytest.raises(sw.SwitchboardError) as exc:
        sw.choose("transcription", environ=env)
    assert exc.value.status == 503
    assert "transcription" in exc.value.message


def test_un_servizio_esterno_si_sceglie_e_si_segnala(env):
    """Dal passo 4 un esterno NON si rifiuta: si sceglie e si avvisa prima
    (E.D., 30 nov 2026). Il rifiuto senza consenso lo prova `ask`."""
    scelto = sw.choose("long_reasoning", environ=env)
    assert scelto["id"] == "claude-sonnet" and scelto["runs_at"] == "external"


def test_un_modello_fuori_elenco_si_rifiuta(env):
    with pytest.raises(sw.SwitchboardError) as exc:
        sw.choose("translation", "gpt-9", environ=env)
    assert exc.value.status == 400


def test_si_sceglie_il_sovrano(env):
    assert sw.choose("translation", environ=env)["id"] == "mistral-small:24b"


# ─────────────────────────────── la chiamata ─────────────────────────────────

def test_la_risposta_dice_chi_ha_risposto(env, ledger):
    told = sw.Switchboard(ledger).ask(
        "translation", person="0000-0002-5065-7970", text="ciao",
        environ=env, opener=fornitore("bonjour"))
    assert told["answer"] == "bonjour"
    assert told["answered_by"] == {"id": "mistral-small:24b", "runs_at": "node",
                                   "sovereign": True, "provider": "ollama"}


def test_si_parla_la_lingua_compatibile_openai(env, ledger):
    visto = []
    sw.Switchboard(ledger).ask("translation", person="x", text="ciao",
                               environ=env, opener=fornitore(visto=visto))
    assert visto[0]["url"] == "http://ollama:11434/v1/chat/completions"
    assert visto[0]["body"]["model"] == "mistral-small:24b"
    assert visto[0]["body"]["messages"] == [{"role": "user", "content": "ciao"}]


def test_la_chiave_viene_dai_segreti_del_nodo_e_non_torna_indietro(env, ledger):
    visto = []
    told = sw.Switchboard(ledger).ask(
        "translation", person="x", text="ciao",
        environ={**env, "EM_MODEL_KEY_OLLAMA": "segretissima"},
        opener=fornitore(visto=visto))
    assert visto[0]["headers"]["Authorization"] == "Bearer segretissima"
    assert "segretissima" not in json.dumps(told)


def test_un_fornitore_che_non_risponde_e_un_502_senza_la_chiave_nella_frase(env, ledger):
    def rotto(request, timeout=None):
        raise TimeoutError("timed out")
    with pytest.raises(sw.SwitchboardError) as exc:
        sw.Switchboard(ledger).ask(
            "translation", person="x", text="ciao",
            environ={**env, "EM_MODEL_KEY_OLLAMA": "segretissima"}, opener=rotto)
    assert exc.value.status == 502
    assert "mistral-small:24b" in exc.value.message
    assert "segretissima" not in exc.value.message


def test_una_risposta_illeggibile_e_un_502_che_dice_che_cosa_manca(env, ledger):
    def strano(request, timeout=None):
        return io.BytesIO(b'{"qualcosa": 1}')
    with pytest.raises(sw.SwitchboardError) as exc:
        sw.Switchboard(ledger).ask("translation", person="x", text="ciao",
                                   environ=env, opener=strano)
    assert exc.value.status == 502
    assert "choices[0].message.content" in exc.value.message


def test_una_domanda_vuota_si_rifiuta(env, ledger):
    with pytest.raises(sw.SwitchboardError) as exc:
        sw.Switchboard(ledger).ask("translation", person="x", environ=env,
                                   opener=fornitore())
    assert exc.value.status == 400


def test_una_domanda_enorme_si_rifiuta_col_numero(env, ledger):
    with pytest.raises(sw.SwitchboardError) as exc:
        sw.Switchboard(ledger).ask("translation", person="x",
                                   text="a" * (sw.MESSAGE_MAX_CHARS + 1),
                                   environ=env, opener=fornitore())
    assert str(sw.MESSAGE_MAX_CHARS) in exc.value.message


# ──────────────────────────────── il conto ───────────────────────────────────

def test_si_conta_ogni_chiamata_con_le_cinque_chiavi(env, ledger):
    sw.Switchboard(ledger).ask("translation", person="A", room="saggio-iii",
                               text="ciao", environ=env,
                               opener=fornitore(usage={"prompt_tokens": 7,
                                                       "completion_tokens": 3}))
    riga = ledger.rows()[0]
    assert (riga["person"], riga["room"], riga["model"], riga["role"],
            riga["sovereign"]) == ("A", "saggio-iii", "mistral-small:24b",
                                   "translation", True)
    assert riga["calls"] == 1 and riga["tokens_in"] == 7 and riga["tokens_out"] == 3


def test_si_conta_anche_quello_che_fallisce(env, ledger):
    def rotto(request, timeout=None):
        raise OSError("niente")
    with pytest.raises(sw.SwitchboardError):
        sw.Switchboard(ledger).ask("translation", person="A", text="ciao",
                                   environ=env, opener=rotto)
    riga = ledger.rows()[0]
    assert riga["calls"] == 1 and riga["failed"] == 1


def test_ognuno_legge_il_proprio(env, ledger):
    centralino = sw.Switchboard(ledger)
    centralino.ask("translation", person="A", text="ciao", environ=env,
                   opener=fornitore())
    centralino.ask("translation", person="B", text="ciao", environ=env,
                   opener=fornitore())
    assert [r["person"] for r in ledger.rows(person="A")] == ["A"]
    assert len(ledger.rows()) == 2


def test_il_conto_si_somma_sulla_stessa_chiave(env, ledger):
    centralino = sw.Switchboard(ledger)
    for _ in range(3):
        centralino.ask("translation", person="A", text="ciao", environ=env,
                       opener=fornitore(usage={"prompt_tokens": 2,
                                               "completion_tokens": 1}))
    riga = ledger.rows()[0]
    assert riga["calls"] == 3 and riga["tokens_in"] == 6 and riga["tokens_out"] == 3


def test_il_conto_scritto_su_disco_sopravvive_al_processo(tmp_path, env):
    store = sw.DirectoryUsageStore(str(tmp_path / "conto"))
    sw.Switchboard(sw.Ledger(store)).ask("translation", person="A", text="ciao",
                                         environ=env, opener=fornitore())
    di_nuovo = sw.Ledger(sw.DirectoryUsageStore(str(tmp_path / "conto")))
    assert di_nuovo.rows()[0]["calls"] == 1


def test_il_magazzino_si_sceglie_dall_ambiente(tmp_path):
    assert isinstance(sw.usage_store_from_env({}), sw.InMemoryUsageStore)
    scelto = sw.usage_store_from_env({"EM_USAGE_DIR": str(tmp_path / "u")})
    assert isinstance(scelto, sw.DirectoryUsageStore)
    assert "directory" in sw.describe(scelto)


# ──────────────────────────────── le porte ───────────────────────────────────

@pytest.fixture
def client(env, monkeypatch):
    pytest.importorskip("fastapi", reason="needs the [dev] extra")
    from fastapi.testclient import TestClient
    import importlib
    main = importlib.import_module("app.main")
    monkeypatch.setenv(mc.ENV_FILE, env[mc.ENV_FILE])
    mc._cache.clear()
    store = sw.InMemoryUsageStore()
    monkeypatch.setattr(sw, "USAGE_STORE", store)
    monkeypatch.setattr(sw, "LEDGER", sw.Ledger(store))
    monkeypatch.setattr(sw, "SWITCHBOARD", sw.Switchboard(sw.LEDGER))
    return TestClient(main.app), main


def test_la_porta_chiede_un_ruolo_e_dice_chi_ha_risposto(client, monkeypatch):
    http, _main = client
    monkeypatch.setattr(sw, "_post_json",
                        lambda *a, **k: {"choices": [{"message": {"content": "ecco"}}]})
    body = http.post("/v1/ask", json={"role": "translation", "text": "ciao"}).json()
    assert body["answer"] == "ecco"
    assert body["answered_by"]["id"] == "mistral-small:24b"
    assert body["answered_by"]["sovereign"] is True


def test_la_porta_avvisa_prima_di_uscire_e_non_chiama_nessuno(client):
    http, _main = client
    risposta = http.post("/v1/ask", json={"role": "long_reasoning", "text": "x"})
    assert risposta.status_code == 409
    detail = risposta.json()["detail"]
    assert "claude-sonnet" in detail["message"]
    assert detail["warning"]["external"] is True
    assert detail["warning"]["provider"] == "anthropic"
    assert sw.LEDGER.rows() == [], "una domanda avvisata non è una domanda fatta"


def test_chiedere_nel_nome_di_una_stanza_che_non_esiste_non_la_apre(client):
    http, _main = client
    risposta = http.post("/v1/ask", json={"role": "translation", "text": "ciao",
                                          "room": "mai-vista"})
    assert risposta.status_code == 404
    assert http.get("/v1/rooms/mai-vista").status_code == 404


def test_il_conto_del_nodo_intero_e_degli_operatori(client, monkeypatch):
    http, main = client
    monkeypatch.setattr(main.ops, "is_operator", lambda principal: False)
    assert http.get("/v1/ask/usage", params={"everybody": True}).status_code == 403
    assert http.get("/v1/ask/usage").status_code == 200
