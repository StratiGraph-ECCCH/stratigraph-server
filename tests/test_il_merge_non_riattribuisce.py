"""Il merge del corpus conserva l'attributore, o riattribuisce a chi chiama?

E.D., 23 dicembre 2026, prima di costruire il guidatore della sincronizzazione:
«se riattribuisce, tutta la provenienza che arriva dal campo porterebbe il nome
sbagliato». Non lo si ragiona, lo si misura: CARLA attribuisce un file sul nodo
da campo, la sezione di corpus viaggia, e sul nodo istituzionale la manda
BRUNO — che NON è chi ha attribuito. Poi si rilegge la sezione sul ricevente.
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from app import main as main_module
from app import ws as ws_module
from app.assets import InMemoryAssetStore
from app.corpus import InMemoryCorpusStore, ResidentCorpus

CARLA = "0000-0003-1415-9265"     # chi attribuisce, sul campo
BRUNO = "0000-0001-5109-3700"     # chi porta la sezione al centro
ANNA = "0000-0002-1825-0097"      # l'autrice del file
HEAD = {"Authorization": "Bearer t"}
PIXELS = b"\x89PNG\r\n\x1a\nla parete nord, in pixel"


@pytest.fixture()
def chi(monkeypatch):
    class Enforcing:
        enforcing = True

        def describe(self):
            return "keycloak"

    targets = {id(main_module.authenticator): main_module.authenticator,
               id(ws_module.authenticator): ws_module.authenticator}
    for auth in targets.values():
        monkeypatch.setattr(auth, "settings", Enforcing())

    def be(orcid):
        for auth in targets.values():
            monkeypatch.setattr(auth, "verify", lambda token: {"orcid": orcid})
            monkeypatch.setattr(auth, "require_token", lambda request: {"orcid": orcid})
    return be


def _nodo(monkeypatch):
    store = InMemoryCorpusStore()
    corpus = ResidentCorpus(store)
    monkeypatch.setattr(main_module, "RESIDENT", corpus)
    monkeypatch.setattr(main_module, "CORPUS_STORE", store)
    return corpus


def test_il_merge_conserva_l_attributore_originale(monkeypatch, chi):
    client = TestClient(main_module.app)
    assets = InMemoryAssetStore()
    ref = assets.put(PIXELS, "image/png")["ref"]
    monkeypatch.setattr(main_module, "ASSET_STORE", assets)

    # ── il nodo da campo: CARLA registra il file e lo attribuisce ──
    campo = _nodo(monkeypatch)
    chi(CARLA)
    assert client.post("/v1/corpus/append", headers=HEAD, json={
        "act": "resource", "checksum": ref}).status_code == 200
    detto = client.post("/v1/corpus/append", headers=HEAD, json={
        "act": "attribution", "checksum": ref,
        "license": "CC-BY-4.0", "author": ANNA}).json()
    assert detto["report"]["attributor"] == CARLA
    sezione = campo.read()
    testo_campo = json.dumps(sezione, sort_keys=True)
    assert CARLA in testo_campo and BRUNO not in testo_campo

    # ── il nodo istituzionale: BRUNO porta la sezione ──
    centro = _nodo(monkeypatch)
    chi(BRUNO)
    fuso = client.post("/v1/corpus/merge", headers=HEAD, json=sezione)
    assert fuso.status_code == 200
    assert fuso.json()["by"] == BRUNO         # chi ha CHIAMATO, dichiarato a parte

    letto = centro.read()
    testo_centro = json.dumps(letto, sort_keys=True)
    assert CARLA in testo_centro, "l'attributore originale è arrivato"
    assert BRUNO not in testo_centro, (
        "il merge ha scritto il nome di chi chiama dentro la provenienza: "
        "riattribuisce")
    # e la sezione che arriva è, nodo per nodo, quella che è partita
    ids_campo = {n["id"]: n for n in sezione["nodes"]}
    for n in letto["nodes"]:
        assert n == ids_campo.get(n["id"]), f"il nodo {n['id']} è cambiato viaggiando"
