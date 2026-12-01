"""Nella stanza si legge un nome, e si sa da dove viene.

Il roster del socket porta `display` da sempre, e lo prendeva dal solo claim
`name` del token. Dove quel claim c'è — il realm di sviluppo, dove gli utenti
hanno nome e cognome — funzionava; dove non c'è, e su un nodo con accesso
mediato da ORCID è la regola, il roster finiva per mostrare `0000-0002-…` a chi
cercava una persona.

Dal 1 dicembre 2026 il nome ha tre fonti dichiarate, e la terza è la parte che
conta: quando un nome non c'è **si dice che quello è un identificatore**,
invece di travestirlo da nome.
"""

from __future__ import annotations

import pytest

from app import rooms as rooms_module
from app import ws as ws_module

ANNA = "0000-0002-1825-0097"


@pytest.fixture()
def registro(monkeypatch):
    """Il nodo conosce Anna e non conosce nessun altro."""
    from app import people as people_module

    store = people_module.InMemoryPeopleStore()
    store.save({"people": {ANNA: {"name": "Anna Scavi", "profile": "user"}}})
    monkeypatch.setattr(people_module, "PEOPLE_STORE", store)
    return store


def test_il_token_viene_prima_del_registro(registro):
    """Chi ha firmato l'accesso adesso batte quello che il nodo sapeva di lei:
    il registro può essere vecchio di mesi."""
    assert ws_module._name_for(ANNA, {"name": "Anna Rossi Scavi"}) == (
        "Anna Rossi Scavi", "token")


def test_senza_nome_nel_token_lo_dice_il_nodo(registro):
    assert ws_module._name_for(ANNA, {}) == ("Anna Scavi", "register")


def test_un_nome_di_soli_spazi_non_e_un_nome(registro):
    assert ws_module._name_for(ANNA, {"name": "   "}) == ("Anna Scavi", "register")


def test_chi_il_nodo_NON_conosce_resta_il_suo_iD_e_lo_dichiara(registro):
    ignoto = "0000-0003-1415-9265"
    shown, whence = ws_module._name_for(ignoto, {})
    assert shown == ignoto and whence == "id", (
        "un iD mostrato come se fosse un nome è un nome finto: la riga deve "
        "poter dire a chi la disegna che lì non c'è una persona nominata")


def test_un_registro_che_non_si_legge_non_fa_cadere_l_ingresso(monkeypatch):
    """Il registro è una comodità, non una condizione per entrare."""
    from app import people as people_module

    def rotto():
        raise RuntimeError("lo store non risponde")

    monkeypatch.setattr(people_module, "registry", rotto)
    assert ws_module._name_for(ANNA, {}) == (ANNA, "id")


def test_il_roster_porta_la_provenienza_del_nome():
    membro = rooms_module.Member(connection_id="c1", author=ANNA,
                                 display="Anna Scavi", display_from="register")
    riga = membro.as_presence()
    assert riga["display"] == "Anna Scavi"
    assert riga["display_from"] == "register"
    # …e le cose che il roster diceva già continuano a esserci
    assert riga["author"] == ANNA and "role" in riga and "can_write" in riga


def test_chi_entra_senza_nome_dichiarato_parte_da_id():
    stanza = rooms_module.Room("r", {"graphs": {}, "active_graph_id": "r"})
    membro = stanza.join("c1", object(), ANNA)
    assert membro.display == ANNA and membro.display_from == "id"
    stanza.join("c2", object(), ANNA, display="Anna Scavi")
    assert stanza.members["c2"].display_from == "token"
