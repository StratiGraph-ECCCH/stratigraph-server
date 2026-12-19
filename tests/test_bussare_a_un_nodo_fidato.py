"""Bussare a un nodo fidato: la busta firmata, e l'indirizzo scritto a parte.

E.D., 19 dicembre 2026, scegliendo la coppia su cui lavorare — il nodo
istituzionale del CNR più un solo nodo da campo. Perché la sincronizzazione
parta serve che un nodo possa CHIEDERE qualcosa all'altro, e qui si decide come
lo fa.

Un pacchetto di persone lo porta una persona, che sa anche accedere. Un nodo
che chiede «di questi digest quali hai?» non ha nessuno che lo porti e nessuno
che digiti una password, e tenere il token di un altro nodo nella propria
configurazione vorrebbe dire custodire il segreto di qualcun altro. Allora
parla la chiave che il nodo ha già: la stessa firma Ed25519 e la stessa lista
di fiducia dei pacchetti di persone, con una parola diversa dentro la busta.

E l'indirizzo sta in un registro suo, perché **la fiducia e la strada sono due
fatti diversi**: la chiave la guarda un gestore una volta sola, l'indirizzo lo
scrive lui e nessun messaggio glielo cambia sotto le mani. Da cui la regola:
prima l'impronta, poi la strada; e togliere la fiducia spegne subito anche la
strada, senza dover ripulire un secondo file.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import main as main_module
from app import peers, reconcile, transfer

client = TestClient(main_module.app)

UN_DIGEST = "sha256:" + "0" * 64


@pytest.fixture(autouse=True)
def pulisci():
    for name in list(transfer.trusted()):
        transfer.distrust(name)
    for name in list(peers.all()):
        peers.forget(name)
    yield


def _fidati_di_me(nome="scavo"):
    """Questo nodo si fida della propria chiave sotto un altro nome: basta a
    provare la porta, perché la firma è la stessa che un pari produrrebbe."""
    transfer.trust(nome, transfer.public_b64(), by="prova")
    return nome


def test_la_strada_si_scrive_solo_per_chi_e_gia_fidato():
    with pytest.raises(ValueError) as caduta:
        peers.remember("sconosciuto", "https://em.example.org/em", by="prova")
    assert "trust list" in str(caduta.value)
    _fidati_di_me("scavo")
    got = peers.remember("scavo", "https://em.example.org/em/", by="prova")
    assert got["address"] == "https://em.example.org/em"      # la barra si toglie una volta


def test_un_indirizzo_non_porta_segreti():
    _fidati_di_me("scavo")
    for brutto in ("https://em.example.org/em?token=abc", "ftp://em.example.org",
                   "https://em.example.org/em#qui", "non-un-indirizzo", ""):
        with pytest.raises(ValueError):
            peers.remember("scavo", brutto, by="prova")


def test_togliere_la_fiducia_spegne_anche_la_strada():
    _fidati_di_me("scavo")
    peers.remember("scavo", "https://em.example.org/em", by="prova")
    assert peers.address_of("scavo") == "https://em.example.org/em"
    transfer.distrust("scavo")
    assert peers.address_of("scavo") is None, \
        "una strada verso un nodo non più fidato non è una strada"


def test_la_busta_firmata_apre_la_porta():
    nome = _fidati_di_me("scavo")
    busta = transfer.sealed(reconcile.ASK, nome, refs=[UN_DIGEST])
    answer = client.post("/v1/sync/ask", json=busta)
    assert answer.status_code == 200
    assert answer.json() == {"held": [], "missing": [UN_DIGEST], "asked": 1}


def test_una_busta_di_un_nodo_sconosciuto_resta_fuori():
    busta = transfer.sealed(reconcile.ASK, "mai-visto", refs=[UN_DIGEST])
    answer = client.post("/v1/sync/ask", json=busta)
    assert answer.status_code == 403
    assert "trust list" in answer.json()["detail"]


def test_una_busta_ritoccata_dopo_la_firma_resta_fuori():
    nome = _fidati_di_me("scavo")
    busta = transfer.sealed(reconcile.ASK, nome, refs=[UN_DIGEST])
    busta["refs"] = ["sha256:" + "1" * 64]
    answer = client.post("/v1/sync/ask", json=busta)
    assert answer.status_code == 403
    assert "changed after it was signed" in answer.json()["detail"]


def test_ogni_porta_conosce_una_parola_sola():
    """Un pacchetto di persone non entra dalla sincronizzazione, e viceversa:
    il formato si verifica contro quello che la porta si aspetta, mai contro
    quello che la busta dichiara di essere."""
    nome = _fidati_di_me("scavo")
    altra = transfer.sealed(transfer.FORMAT, nome, people=[])
    answer = client.post("/v1/sync/ask", json=altra)
    assert answer.status_code == 403
    assert reconcile.ASK in answer.json()["detail"]
    buona, _why, _p = transfer.check(transfer.sealed(reconcile.ASK, nome, refs=[]))
    assert buona is False


def test_il_pacchetto_di_persone_continua_a_funzionare():
    nome = _fidati_di_me("scavo")
    buona, why, payload = transfer.check(transfer.sealed(transfer.FORMAT, nome, people=[]))
    assert buona is True and why == "" and payload["from"] == nome


def test_gli_indirizzi_si_elencano_e_si_dimenticano():
    _fidati_di_me("scavo")
    client.put("/v1/admin/peers/scavo", json={"address": "https://em.example.org/em"})
    elenco = client.get("/v1/admin/peers").json()
    assert [p["name"] for p in elenco] == ["scavo"]
    assert elenco[0]["address"] == "https://em.example.org/em" and elenco[0]["trusted"] is True
    assert client.delete("/v1/admin/peers/scavo").json()["forgotten"] is True
    assert client.get("/v1/admin/peers").json() == []


def test_una_strada_per_uno_sconosciuto_si_rifiuta_con_una_frase():
    answer = client.put("/v1/admin/peers/sconosciuto", json={"address": "https://em.example.org/em"})
    assert answer.status_code == 409
    assert "public key first" in answer.json()["detail"]
