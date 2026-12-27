"""Chi è, dietro un iD — `GET /v1/people`.

Due cose, fino al 30 novembre 2026, costringevano a leggere o a scrivere un
numero: il responsabile di un deposito si digitava a mano invece di sceglierlo
da un elenco, e chi riceveva gli iD da `/changes` non aveva modo di scrivere i
nomi («per i colleghi oggi ho solo l'ORCID», Enzo Cocca). Questa rotta dice solo
i nomi — niente profili, niente ruoli, niente appartenenze, che sono di
`/v1/admin/people` e di un operatore.

Le due proprietà che contano e che un occhio non vedrebbe: **un iD chiesto e
sconosciuto torna comunque**, con il nome vuoto, perché chi ne ha chiesti dieci
deve riaverne dieci; e **il nome non si indovina mai** dall'iD.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

ANNA = "0000-0002-1825-0097"
IGNOTO = "0000-0003-1415-9265"


@pytest.fixture()
def client(monkeypatch, tmp_path):
    from app import main, people as people_module

    store = people_module.InMemoryPeopleStore()
    store.save({"people": {ANNA: {"name": "Anna Scavi", "profile": "user"}}})
    monkeypatch.setattr(people_module, "PEOPLE_STORE", store)
    return TestClient(main.app)


def test_un_id_conosciuto_porta_il_suo_nome(client):
    risposta = client.get(f"/v1/people?ids={ANNA}")
    assert risposta.status_code == 200
    corpo = risposta.json()
    assert corpo["asked"] is True
    assert corpo["people"] == [{"orcid": ANNA, "name": "Anna Scavi",
                                "known": True, "verification": "unverified",
                                "corrected_to": None}]


def test_un_id_SCONOSCIUTO_torna_lo_stesso_col_nome_vuoto(client):
    corpo = client.get(f"/v1/people?ids={ANNA},{IGNOTO}").json()
    assert [p["orcid"] for p in corpo["people"]] == [ANNA, IGNOTO]
    sconosciuto = corpo["people"][1]
    assert sconosciuto["name"] == "" and sconosciuto["known"] is False


def test_senza_ids_si_offre_chi_il_nodo_conosce(client):
    corpo = client.get("/v1/people").json()
    assert corpo["asked"] is False
    assert ANNA in [p["orcid"] for p in corpo["people"]]


def test_la_rotta_dice_SOLO_i_nomi(client):
    """La guardia che conta: il giorno in cui qualcuno aggiungesse il profilo o
    le stanze a questa risposta, l'avrebbe trasformata in `/admin/people`
    senza il suo controllo sugli operatori.

    Dal 28 dic 2026 ci sono anche `verification` e `corrected_to` (decisione di
    E.D. del 26 dic: «non verificata» si vede nelle attribuzioni che gli
    strumenti leggono). Non sono capacità: dicono chi c'è dietro una firma, che
    è il mestiere di questa rotta."""
    persona = client.get(f"/v1/people?ids={ANNA}").json()["people"][0]
    assert set(persona) == {"orcid", "name", "known", "verification", "corrected_to"}
