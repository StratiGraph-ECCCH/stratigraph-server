"""La frase che accompagna la risposta di un modello non sovrano.

Regola di E.D. del 30 novembre 2026, applicata al caso che mancava. Un modello
`partner` gira sull'infrastruttura di un partner del progetto (PSNC, dal 15
dicembre 2026): non è il servizio di un terzo, quindi non passa dal cancello
del consenso — ma **il testo esce dal nodo**, e la frase lo deve dire. Dire
«nothing left» di un modello che sta su un'altra macchina è il difetto più
costoso che il centralino possa avere: una frase di sovranità che afferma il
falso.

Tre frasi, secondo dove girano i pesi: `local` e `node` non validati tengono
quella di prima; `partner` non validato dice che il testo è uscito dal nodo ed
è rimasto dentro il progetto; un `partner` validato è sovrano e non porta
nessuna frase.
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
  - id: speranza-7b
    roles: [translation]
    runs_at: node
    provider: ollama
    endpoint: http://ollama:11434/v1
  - id: psnc-bielik
    roles: [sheet_and_commands]
    runs_at: partner
    provider: PSNC
    endpoint: https://models.psnc.pl/v1
  - id: psnc-validato
    roles: [long_reasoning]
    runs_at: partner
    provider: PSNC
    endpoint: https://models.psnc.pl/v1
    validated_by: 0000-0002-5065-7970
    validated_on: 2026-12-15
    runtime: vllm 0.6
"""


@pytest.fixture
def env(tmp_path):
    path = tmp_path / "models.yaml"
    path.write_text(textwrap.dedent(ELENCO), encoding="utf-8")
    mc._cache.clear()
    return {mc.ENV_FILE: str(path)}


def fornitore(content="va bene"):
    def opener(request, timeout=None):
        body = {"choices": [{"message": {"role": "assistant",
                                         "content": content}}]}
        return io.BytesIO(json.dumps(body).encode("utf-8"))
    return opener


def test_un_partner_non_validato_dice_che_il_testo_e_uscito_dal_nodo(env):
    frase = sw.caveat_for(sw.choose("sheet_and_commands", environ=env))["sentence"]
    assert "nothing left" not in frase
    assert "PSNC" in frase
    assert "left this node" in frase
    assert "within the project's infrastructure" in frase
    assert "not a sovereign model of StratiGraph" in frase


def test_un_modello_sul_nodo_non_validato_tiene_la_frase_di_prima(env):
    frase = sw.caveat_for(sw.choose("translation", environ=env))["sentence"]
    assert "runs on this side, so nothing left" in frase


def test_un_partner_validato_non_porta_nessuna_frase(env):
    assert sw.caveat_for(sw.choose("long_reasoning", environ=env)) is None


def test_la_frase_del_partner_nomina_chi_ha_depositato_l_embargo(env):
    avviso = sw.caveat_for(sw.choose("sheet_and_commands", environ=env),
                           holders=["Sapienza", "CSIC"])
    assert "still under embargo" in avviso["sentence"]
    assert "Sapienza, CSIC" in avviso["sentence"]
    assert avviso["embargo_holders"] == ["Sapienza", "CSIC"]


def test_l_embargo_non_cambia_la_frase_di_chi_resta_sul_nodo(env):
    avviso = sw.caveat_for(sw.choose("translation", environ=env),
                           holders=["Sapienza"])
    assert "embargo" not in avviso["sentence"]


def test_la_risposta_di_un_partner_porta_la_frase_e_il_depositante(env):
    told = sw.Switchboard(sw.Ledger(sw.InMemoryUsageStore())).ask(
        "sheet_and_commands", person="0000-0002-5065-7970", text="ciao",
        room="basilica-iulia", embargo_holders=["Sapienza"],
        environ=env, opener=fornitore())
    assert told["caveat"]["runs_at"] == "partner"
    assert "left this node" in told["caveat"]["sentence"]
    assert "Sapienza" in told["caveat"]["sentence"]
