"""Il tetto per lavoro: un recinto per un giro, non un budget mensile.

E.D., 30 novembre 2026: «Per StratiMiner il tetto è **per lavoro**: prima di
partire il centralino stima il costo del giro e chiede *procedo?*. Un budget
mensile è una sorpresa che arriva il giorno sbagliato.»

La stima e la domanda sono di chi conosce il giro e ha davanti la persona. Qui
si misura il **recinto**: un lavoro dichiarato col suo tetto, un conto che
scala a ogni chiamata, e un rifiuto che dice quanto era il tetto e quanto si è
speso — perché «quota superata» non dice a nessuno che cosa fare adesso.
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
    roles: [long_reasoning, translation]
    runs_at: node
    provider: ollama
    endpoint: http://ollama:11434/v1
    validated_by: 0000-0002-5065-7970
    validated_on: 2026-11-30
    runtime: ollama 0.12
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
    return sw.Switchboard(ledger, sw.Receipts(store), sw.Jobs(store)), ledger


def fornitore(tokens=(5, 2)):
    def opener(request, timeout=None):
        return io.BytesIO(json.dumps(
            {"choices": [{"message": {"content": "ecco"}}],
             "usage": {"prompt_tokens": tokens[0],
                       "completion_tokens": tokens[1]}}).encode())
    return opener


def test_un_lavoro_senza_tetto_si_rifiuta_alla_nascita(centralino):
    chiama, _ = centralino
    with pytest.raises(sw.SwitchboardError) as exc:
        chiama.jobs.open(name="giro", person="A")
    assert exc.value.status == 400
    assert "max_calls" in exc.value.message


def test_un_lavoro_si_apre_e_si_legge(centralino):
    chiama, _ = centralino
    job = chiama.jobs.open(name="Spadzista", person="A", max_calls=3)
    letto = chiama.jobs.get(job["id"])
    assert letto["name"] == "Spadzista" and letto["max_calls"] == 3
    assert letto["calls"] == 0


def test_ogni_chiamata_scala_il_conto_del_lavoro(env, centralino):
    chiama, _ = centralino
    job = chiama.jobs.open(name="giro", person="A", max_calls=5)
    told = chiama.ask("long_reasoning", person="A", text="x", job=job["id"],
                      environ=env, opener=fornitore())
    assert told["job"]["calls"] == 1 and told["job"]["tokens"] == 7


def test_al_tetto_delle_chiamate_si_rifiuta_dicendo_quanto_era(env, centralino):
    chiama, ledger = centralino
    job = chiama.jobs.open(name="Spadzista", person="A", max_calls=2)
    for _ in range(2):
        chiama.ask("long_reasoning", person="A", text="x", job=job["id"],
                   environ=env, opener=fornitore())
    with pytest.raises(sw.SwitchboardError) as exc:
        chiama.ask("long_reasoning", person="A", text="x", job=job["id"],
                   environ=env, opener=fornitore())
    assert exc.value.status == 429
    assert "Spadzista" in exc.value.message and "2" in exc.value.message


def test_al_tetto_dei_token_si_rifiuta(env, centralino):
    chiama, _ = centralino
    job = chiama.jobs.open(name="giro", person="A", max_tokens=10)
    chiama.ask("long_reasoning", person="A", text="x", job=job["id"],
               environ=env, opener=fornitore((8, 4)))
    with pytest.raises(sw.SwitchboardError) as exc:
        chiama.ask("long_reasoning", person="A", text="x", job=job["id"],
                   environ=env, opener=fornitore())
    assert exc.value.status == 429 and "tokens" in exc.value.message


def test_il_lavoro_di_un_altro_non_si_spende(env, centralino):
    chiama, _ = centralino
    job = chiama.jobs.open(name="giro", person="A", max_calls=5)
    with pytest.raises(sw.SwitchboardError) as exc:
        chiama.ask("long_reasoning", person="B", text="x", job=job["id"],
                   environ=env, opener=fornitore())
    assert exc.value.status == 403


def test_un_lavoro_chiuso_non_accetta_piu_niente(env, centralino):
    chiama, _ = centralino
    job = chiama.jobs.open(name="giro", person="A", max_calls=5)
    assert chiama.jobs.close(job["id"]) is True
    with pytest.raises(sw.SwitchboardError) as exc:
        chiama.ask("long_reasoning", person="A", text="x", job=job["id"],
                   environ=env, opener=fornitore())
    assert exc.value.status == 400
    assert chiama.jobs.get(job["id"]) is None


def test_un_lavoro_inventato_si_dice(env, centralino):
    chiama, _ = centralino
    with pytest.raises(sw.SwitchboardError) as exc:
        chiama.ask("long_reasoning", person="A", text="x", job="mai-aperto",
                   environ=env, opener=fornitore())
    assert "POST /v1/ask/jobs" in exc.value.message


def test_senza_lavoro_non_cambia_niente(env, centralino):
    chiama, _ = centralino
    told = chiama.ask("long_reasoning", person="A", text="x", environ=env,
                      opener=fornitore())
    assert told["job"] is None


def test_ognuno_vede_i_propri_lavori(centralino):
    chiama, _ = centralino
    chiama.jobs.open(name="mio", person="A", max_calls=1)
    chiama.jobs.open(name="suo", person="B", max_calls=1)
    assert [j["name"] for j in chiama.jobs.mine("A")] == ["mio"]
    assert len(chiama.jobs.mine("A", everybody=True)) == 2


def test_i_lavori_non_diventano_un_giorno_del_conto(tmp_path):
    store = sw.DirectoryUsageStore(str(tmp_path / "conto"))
    sw.Jobs(store).open(name="giro", person="A", max_calls=1)
    assert "jobs" not in store.days()


def test_il_lavoro_sopravvive_al_processo(tmp_path):
    store = sw.DirectoryUsageStore(str(tmp_path / "conto"))
    job = sw.Jobs(store).open(name="giro", person="A", max_calls=4)
    di_nuovo = sw.Jobs(sw.DirectoryUsageStore(str(tmp_path / "conto")))
    assert di_nuovo.get(job["id"])["max_calls"] == 4


def test_il_tetto_del_lavoro_e_quello_del_nodo_valgono_tutti_e_due(env, centralino):
    """Rispondono a due domande diverse — «quanto spende questo giro» e «quanto
    esce da questo nodo» — e passa chi passa da tutte e due."""
    chiama, _ = centralino
    job = chiama.jobs.open(name="giro", person="A", max_calls=10)
    stretto = {**env, "EM_EXTERNAL_DAILY_MAX": "1"}
    # il modello è sovrano: il tetto delle esterne non lo tocca
    for _ in range(3):
        chiama.ask("long_reasoning", person="A", text="x", job=job["id"],
                   environ=stretto, opener=fornitore())
    assert chiama.jobs.get(job["id"])["calls"] == 3
