"""I servizi esterni: l'avviso prima, la ricevuta, e il tetto dove la spesa è
vera.

La regola (E.D., 30 novembre 2026): **un modello esterno non si impedisce, si
segnala** — avviso prima a chi chiede, provenienza nel DTC dopo, conteggio
dell'uscita. Qui si misura che l'avviso non sia una formalità: senza consenso
**nessuno chiama**, e con materiale sotto embargo la frase dice **chi** ha
depositato.

Nessuna rete: il fornitore si finge con un `opener`.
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
    roles: [translation]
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
def centralino():
    store = sw.InMemoryUsageStore()
    ledger = sw.Ledger(store)
    return sw.Switchboard(ledger, sw.Receipts(store)), ledger


def fornitore(content="va bene"):
    def opener(request, timeout=None):
        return io.BytesIO(json.dumps(
            {"choices": [{"message": {"content": content}}],
             "usage": {"prompt_tokens": 5, "completion_tokens": 2}}).encode())
    return opener


# ──────────────────────────── l'avviso prima ─────────────────────────────────

def test_senza_consenso_non_esce_niente(env, centralino):
    chiama, ledger = centralino
    def mai(request, timeout=None):
        raise AssertionError("il nodo ha chiamato senza avvisare")
    with pytest.raises(sw.SwitchboardError) as exc:
        chiama.ask("long_reasoning", person="A", text="x", environ=env, opener=mai)
    assert exc.value.status == 409
    assert "claude-sonnet" in exc.value.message
    assert exc.value.warning["external"] is True
    assert ledger.rows() == []


def test_col_consenso_esce_e_si_conta(env, centralino):
    chiama, ledger = centralino
    told = chiama.ask("long_reasoning", person="A", text="x", environ=env,
                      accept_external=True, opener=fornitore("ecco"))
    assert told["answer"] == "ecco"
    assert told["answered_by"]["sovereign"] is False
    riga = ledger.rows()[0]
    assert riga["model"] == "claude-sonnet" and riga["sovereign"] is False


def test_un_sovrano_non_chiede_nessun_consenso(env, centralino):
    chiama, _ledger = centralino
    told = chiama.ask("translation", person="A", text="ciao", environ=env,
                      opener=fornitore())
    assert told["answered_by"]["sovereign"] is True


def test_sotto_embargo_la_frase_nomina_chi_ha_depositato(env, centralino):
    chiama, _ledger = centralino
    with pytest.raises(sw.SwitchboardError) as exc:
        chiama.ask("long_reasoning", person="A", text="x", room="saggio-iii",
                   environ=env, embargo_holders=["Daniel Tejerina"],
                   opener=fornitore())
    assert "embargo" in exc.value.message
    assert "Daniel Tejerina" in exc.value.message
    assert exc.value.warning["embargo_holders"] == ["Daniel Tejerina"]


def test_chi_tiene_l_embargo_si_legge_dal_registro():
    doc = {"graphs": {"g": {"nodes": [
        {"id": "a1", "data": {"embargo": "2099-01-01", "author_name": "Mimma"}},
        {"id": "a2", "data": {"embargo": "2020-01-01", "author_name": "Vecchio"}},
        {"id": "a3", "data": {"author_name": "Senza embargo"}},
    ]}}}
    assert sw.embargoed_by(doc) == ["Mimma"]


def test_un_embargo_scaduto_non_cambia_la_frase(env, centralino):
    chiama, _ledger = centralino
    with pytest.raises(sw.SwitchboardError) as exc:
        chiama.ask("long_reasoning", person="A", text="x", room="r",
                   environ=env, embargo_holders=[], opener=fornitore())
    assert "embargo" not in exc.value.message


# ───────────────────────────── la ricevuta ───────────────────────────────────

def test_ogni_chiamata_lascia_una_ricevuta_del_nodo(env, centralino):
    chiama, _ledger = centralino
    told = chiama.ask("translation", person="A", room="saggio-iii", text="ciao",
                      environ=env, opener=fornitore())
    ricevuta = chiama.receipts.get(told["call_ref"])
    assert ricevuta["model"] == "mistral-small:24b"
    assert ricevuta["person"] == "A" and ricevuta["room"] == "saggio-iii"
    assert ricevuta["sovereign"] is True and ricevuta["role"] == "translation"


def test_una_ricevuta_inventata_non_si_trova(centralino):
    chiama, _ledger = centralino
    assert chiama.receipts.get("2026-11-30:nonesiste") is None
    assert chiama.receipts.get("storta") is None


def test_le_ricevute_non_diventano_giorni_nel_conto(tmp_path, env):
    store = sw.DirectoryUsageStore(str(tmp_path / "conto"))
    sw.Switchboard(sw.Ledger(store), sw.Receipts(store)).ask(
        "translation", person="A", text="ciao", environ=env, opener=fornitore())
    assert all(not d.endswith(".calls") for d in store.days())


# ─────────────────────────────── il tetto ────────────────────────────────────

def test_senza_tetto_non_si_rifiuta_niente(env, centralino):
    chiama, _ledger = centralino
    for _ in range(3):
        chiama.ask("long_reasoning", person="A", text="x", environ=env,
                   accept_external=True, opener=fornitore())


def test_il_tetto_rifiuta_dicendo_quante_e_quando_riparte(env, centralino):
    chiama, ledger = centralino
    stretto = {**env, "EM_EXTERNAL_DAILY_MAX": "2"}
    for _ in range(2):
        chiama.ask("long_reasoning", person="A", text="x", environ=stretto,
                   accept_external=True, opener=fornitore())
    with pytest.raises(sw.SwitchboardError) as exc:
        chiama.ask("long_reasoning", person="A", text="x", environ=stretto,
                   accept_external=True, opener=fornitore())
    assert exc.value.status == 429
    assert "2" in exc.value.message and "tomorrow" in exc.value.message
    # anche il rifiuto si conta: è una cosa che è successa
    assert ledger.rows()[0]["calls"] == 3


def test_il_tetto_non_tocca_i_modelli_locali(env, centralino):
    chiama, _ledger = centralino
    stretto = {**env, "EM_EXTERNAL_DAILY_MAX": "1"}
    for _ in range(3):
        chiama.ask("translation", person="A", text="ciao", environ=stretto,
                   opener=fornitore())


def test_un_tetto_scritto_storto_vale_come_spento():
    assert sw.external_cap({"EM_EXTERNAL_DAILY_MAX": "molte"}) == 0
    assert sw.external_cap({}) == 0
    assert sw.external_cap({"EM_EXTERNAL_DAILY_MAX": "5"}) == 5
