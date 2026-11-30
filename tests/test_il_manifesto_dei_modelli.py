"""L'elenco dei modelli del nodo: che cosa accetta, che cosa rifiuta, e che
cosa dice fuori.

La regola che questi test difendono è di E.D., 30 novembre 2026: **un modello
sovrano si usa sempre; uno esterno o non validato non si impedisce, si
segnala.** Sovrano vuol dire due cose insieme — gira su infrastruttura
dell'ecosistema **e** sta nella lista validata, con il runtime con cui è stato
validato. Qui si misura che `sovereign` sia sempre DERIVATO e mai una parola
che qualcuno scrive nel file.

I nomi dei modelli restano dietro al token: la pubblica `/v1/node` porta i soli
ruoli. Anche questo si misura, perché è l'unica cosa che impedisce di leggere
la configurazione di un nodo da campo passando di lì.
"""

from __future__ import annotations

import textwrap

import pytest

from app import models_catalog as mc

BUONO = """\
models:
  - id: mistral-small:24b
    roles: [sheet_and_commands, translation]
    runs_at: node
    provider: ollama
    endpoint: http://ollama:11434/v1
    licence: Apache-2.0
    validated_by: 0000-0002-5065-7970
    validated_on: 2026-11-30
    runtime: ollama 0.12
  - id: ministral:8b
    roles: [sheet_and_commands]
    runs_at: local
    provider: ollama
"""


def scritto(tmp_path, text):
    path = tmp_path / "models.yaml"
    path.write_text(textwrap.dedent(text), encoding="utf-8")
    return str(path)


# ─────────────────────────────── il lettore ──────────────────────────────────

def test_un_file_ben_scritto_si_legge_in_ordine():
    voci = mc.parse(BUONO)
    assert [v["id"] for v in voci] == ["mistral-small:24b", "ministral:8b"]
    assert voci[0]["roles"] == ["sheet_and_commands", "translation"]
    # l'URL sopravvive ai due punti del `http://`
    assert voci[0]["endpoint"] == "http://ollama:11434/v1"


def test_un_ruolo_che_non_esiste_si_rifiuta_col_nome():
    with pytest.raises(mc.ModelsListError) as exc:
        mc.parse("models:\n  - id: x\n    roles: [divinazione]\n    runs_at: node\n")
    assert "divinazione" in str(exc.value)


def test_un_posto_che_non_esiste_si_rifiuta():
    with pytest.raises(mc.ModelsListError):
        mc.parse("models:\n  - id: x\n    roles: [translation]\n    runs_at: nuvola\n")


def test_senza_ruoli_non_si_offre_un_modello():
    with pytest.raises(mc.ModelsListError) as exc:
        mc.parse("models:\n  - id: x\n    runs_at: node\n")
    assert "roles" in str(exc.value)


def test_una_validazione_a_meta_si_rifiuta_dicendo_che_cosa_manca():
    with pytest.raises(mc.ModelsListError) as exc:
        mc.parse("models:\n  - id: x\n    roles: [translation]\n    runs_at: node\n"
                 "    validated_by: 0000-0002-5065-7970\n    validated_on: 2026-11-30\n")
    assert "runtime" in str(exc.value)


def test_una_data_storta_si_rifiuta():
    with pytest.raises(mc.ModelsListError):
        mc.parse("models:\n  - id: x\n    roles: [translation]\n    runs_at: node\n"
                 "    validated_by: a\n    validated_on: 30/11/2026\n    runtime: ollama\n")


def test_un_id_doppio_si_rifiuta_nominando_la_prima_voce():
    with pytest.raises(mc.ModelsListError) as exc:
        mc.parse("models:\n  - id: x\n    roles: [translation]\n    runs_at: node\n"
                 "  - id: x\n    roles: [translation]\n    runs_at: node\n")
    assert "already entry 1" in str(exc.value)


def test_una_chiave_non_prevista_si_rifiuta_col_numero_di_riga():
    with pytest.raises(mc.ModelsListError) as exc:
        mc.parse("models:\n  - id: x\n    roles: [translation]\n    runs_at: node\n"
                 "    chiave_segreta: abc\n")
    assert "line 5" in str(exc.value)


def test_il_file_comincia_con_models():
    with pytest.raises(mc.ModelsListError):
        mc.parse("modelli:\n  - id: x\n")


# ─────────────────────── sovrano: derivato, mai scritto ──────────────────────

def test_una_voce_esterna_non_e_mai_sovrana_nemmeno_validata():
    voci = mc.parse("models:\n  - id: claude-sonnet\n    roles: [long_reasoning]\n"
                    "    runs_at: external\n    validated_by: a\n"
                    "    validated_on: 2026-11-30\n    runtime: api\n")
    assert voci[0]["sovereign"] is False


def test_una_voce_sul_nodo_e_sovrana_solo_se_validata_col_runtime():
    sovrana, nuda = mc.parse(BUONO)
    assert sovrana["sovereign"] is True
    assert nuda["sovereign"] is False


def test_qwen_resta_non_sovrano_anche_con_la_validazione_accanto():
    """E.D., 30 novembre 2026: Qwen è escluso dalla lista validata. La riga si
    legge — un nodo che non parte per una riga di troppo è peggio del problema
    che evita — e non diventa sovrana."""
    voci = mc.parse("models:\n  - id: qwen3:32b\n    roles: [long_reasoning]\n"
                    "    runs_at: node\n    validated_by: a\n"
                    "    validated_on: 2026-11-30\n    runtime: ollama 0.12\n")
    assert voci[0]["sovereign"] is False
    assert "30 novembre 2026" in voci[0]["denied"]
    codici = [p["code"] for p in mc.problems(voci)]
    assert "denied-family" in codici


def test_chi_copre_un_ruolo_arriva_coi_sovrani_davanti(tmp_path):
    env = {mc.ENV_FILE: scritto(tmp_path, BUONO)}
    ordine = [v["id"] for v in mc.for_role("sheet_and_commands", env)]
    assert ordine == ["mistral-small:24b", "ministral:8b"]


# ───────────────────────────── che cosa dice fuori ───────────────────────────

def test_senza_elenco_il_nodo_dice_che_non_offre_modelli():
    told = mc.describe({})
    assert told["offered"] is False and told["models"] == 0
    assert [p["code"] for p in told["problems"]] == ["no-list"]


def test_un_elenco_nominato_e_illeggibile_si_dice_invece_di_tacere(tmp_path):
    told = mc.describe({mc.ENV_FILE: str(tmp_path / "non-c-e.yaml")})
    assert told["offered"] is False
    assert told["problems"][0]["level"] == "bad"


def test_il_file_del_dev_stack_si_legge_ed_e_coerente():
    import pathlib
    qui = pathlib.Path(__file__).resolve().parent.parent
    voci = mc.load(str(qui / "dev-stack" / "models.yaml"))
    assert voci, "il dev stack dichiara almeno un modello"
    assert all(v["runs_at"] in mc.PLACES for v in voci)
    assert all(r in mc.ROLES for v in voci for r in v["roles"])
    # nessuna chiave di servizio è finita nel file
    testo = (qui / "dev-stack" / "models.yaml").read_text(encoding="utf-8")
    assert "sk-" not in testo and "api_key" not in testo


# ─────────────────────────────── le due porte ────────────────────────────────

@pytest.fixture
def client(tmp_path, monkeypatch):
    pytest.importorskip("fastapi", reason="needs the [dev] extra")
    from fastapi.testclient import TestClient
    import importlib
    main = importlib.import_module("app.main")
    monkeypatch.setenv(mc.ENV_FILE, scritto(tmp_path, BUONO))
    mc._cache.clear()
    return TestClient(main.app), main


def test_la_porta_pubblica_dice_i_ruoli_e_nessun_nome(client):
    http, _main = client
    body = http.get("/v1/node").json()
    assert body["ai"]["offered"] is True
    assert body["ai"]["roles"] == ["translation", "sheet_and_commands"]
    assert body["ai"]["external_offered"] is False
    assert "mistral" not in http.get("/v1/node").text


def test_la_porta_col_token_dice_i_nomi_e_lo_statuto(client):
    http, _main = client
    body = http.get("/v1/models").json()
    assert body["offered"] is True
    ids = {m["id"]: m for m in body["models"]}
    assert ids["mistral-small:24b"]["sovereign"] is True
    assert ids["ministral:8b"]["sovereign"] is False


def test_l_indirizzo_e_il_file_li_vede_solo_un_operatore(client, monkeypatch):
    http, main = client
    monkeypatch.setattr(main.ops, "is_operator", lambda principal: False)
    body = http.get("/v1/models").json()
    assert all(m["endpoint"] == "" for m in body["models"])
    assert body["file"] == ""
    monkeypatch.setattr(main.ops, "is_operator", lambda principal: True)
    body = http.get("/v1/models").json()
    assert any(m["endpoint"] for m in body["models"])
    assert body["file"].endswith("models.yaml")


def test_la_capacita_segue_l_elenco(client, monkeypatch):
    http, _main = client
    assert http.get("/v1/health").json()["capabilities"]["node_models"] is True
    monkeypatch.delenv(mc.ENV_FILE, raising=False)
    assert http.get("/v1/health").json()["capabilities"]["node_models"] is False


# ───────── una voce che dice una cosa e un indirizzo che ne dice un'altra ────

def test_di_qua_e_di_la_si_riconoscono_dall_indirizzo():
    di_qua = ("http://ollama:11434/v1", "http://127.0.0.1:11434/v1",
              "http://host.docker.internal:11434/v1", "http://192.168.1.40:11434",
              "http://10.0.0.5:8000", "https://modelli.local/v1", "")
    di_la = ("https://api.anthropic.com/v1", "http://modelli.cnr.it/v1",
             "https://8.8.8.8/v1")
    for e in di_qua:
        assert mc.endpoint_is_on_this_side(e) is True, e
    for e in di_la:
        assert mc.endpoint_is_on_this_side(e) is False, e


def test_chi_dichiara_di_girare_di_qua_e_punta_fuori_si_segnala():
    """Il server si fida dell'elenco, che è di chi gestisce il nodo — ma una
    dichiarazione che il suo stesso indirizzo contraddice vale la pena dirla
    (E.D., 30 nov 2026). Non blocca: segnala."""
    voci = mc.parse("models:\n  - id: finto-sovrano\n    roles: [translation]\n"
                    "    runs_at: node\n    provider: openai-compatible\n"
                    "    endpoint: https://api.esempio.com/v1\n"
                    "    validated_by: a\n    validated_on: 2026-11-30\n"
                    "    runtime: vllm 0.6\n")
    problemi = {p["code"]: p for p in mc.problems(voci)}
    assert "endpoint-looks-outside" in problemi
    assert "external" in problemi["endpoint-looks-outside"]["en"]


def test_un_esterno_che_punta_fuori_non_si_segnala_due_volte():
    voci = mc.parse("models:\n  - id: claude-sonnet\n    roles: [long_reasoning]\n"
                    "    runs_at: external\n    endpoint: https://api.anthropic.com/v1\n")
    assert [p["code"] for p in mc.problems(voci)] == []


def test_una_voce_di_qua_senza_indirizzo_non_si_segnala_per_questo():
    voci = mc.parse("models:\n  - id: ministral-3:8b\n    roles: [translation]\n"
                    "    runs_at: local\n")
    codici = [p["code"] for p in mc.problems(voci)]
    assert "endpoint-looks-outside" not in codici
    assert "not-validated" in codici
