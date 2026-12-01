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


# ── i badge: cose vere, e il silenzio quando non lo sono ────────────────────
#
# E.D., 1 dicembre 2026: sul nodo da campo accanto a una persona si può dire
# qualcosa di utile — per cominciare, che ha una password locale e quindi
# continua a lavorare quando cade la rete. Campo sì, istituzionale no.

class _Keycloak:
    def __init__(self, password, configurato=True):
        self._password, self._configurato = password, configurato

    def configured(self):
        return self._configurato

    def facts(self, orcid):
        return {"exists": True, "enabled": True, "orcid_linked": True,
                "password": self._password}


@pytest.fixture()
def campo(monkeypatch):
    from app import node_kind
    monkeypatch.setattr(node_kind, "kind", lambda environ=None: "field")


def _con(monkeypatch, kc):
    from app import keycloak_admin
    monkeypatch.setattr(keycloak_admin, "admin", lambda environ=None: kc)


def test_sul_campo_chi_ha_la_password_locale_lo_dice(campo, monkeypatch):
    _con(monkeypatch, _Keycloak(True))
    assert ws_module._badges_for(ANNA) == [
        {"badge": "offline_password", "state": "yes", "from": "keycloak"}]


def test_e_chi_NON_ce_l_ha_lo_dice_altrettanto(campo, monkeypatch):
    """«No» è una risposta e serve: dice chi resta fuori quando cade la rete."""
    _con(monkeypatch, _Keycloak(False))
    assert ws_module._badges_for(ANNA)[0]["state"] == "no"


def test_quello_che_il_nodo_non_riesce_a_leggere_NON_diventa_un_no(campo, monkeypatch):
    """Il caso per cui i badge hanno questa forma: un pallino grigio che
    significa «credo di no» sul campo è peggio di nessun pallino."""
    _con(monkeypatch, _Keycloak(None))
    assert ws_module._badges_for(ANNA) == []


def test_un_keycloak_non_configurato_non_fa_badge(campo, monkeypatch):
    _con(monkeypatch, _Keycloak(True, configurato=False))
    assert ws_module._badges_for(ANNA) == []


def test_un_keycloak_che_esplode_non_impedisce_di_entrare(campo, monkeypatch):
    class Rotto:
        def configured(self):
            raise RuntimeError("niente rete")
    _con(monkeypatch, Rotto())
    assert ws_module._badges_for(ANNA) == []


@pytest.mark.parametrize("tipo", ["institutional", "personal", ""])
def test_FUORI_dal_campo_il_badge_non_si_dice(monkeypatch, tipo):
    """Su un nodo istituzionale sarebbe un indizio su quali account esistono."""
    from app import node_kind
    monkeypatch.setattr(node_kind, "kind", lambda environ=None: tipo)
    _con(monkeypatch, _Keycloak(True))
    assert ws_module._badges_for(ANNA) == []


def test_il_roster_porta_i_badge_e_una_stanza_senza_ne_porta_zero():
    membro = rooms_module.Member(
        connection_id="c1", author=ANNA, display="Anna Scavi",
        display_from="register",
        badges=[{"badge": "offline_password", "state": "yes", "from": "keycloak"}])
    assert membro.as_presence()["badges"][0]["badge"] == "offline_password"
    nudo = rooms_module.Member(connection_id="c2", author=ANNA)
    assert nudo.as_presence()["badges"] == []


def test_i_badge_di_uno_non_finiscono_addosso_a_un_altro():
    """La lista è per persona: una default mutabile condivisa li farebbe
    comparire a chi non li ha (il difetto classico, misurato una volta per
    tutte invece che ricordato)."""
    stanza = rooms_module.Room("r", {"graphs": {}, "active_graph_id": "r"})
    uno = stanza.join("c1", object(), ANNA,
                      badges=[{"badge": "offline_password", "state": "yes",
                               "from": "keycloak"}])
    due = stanza.join("c2", object(), "0000-0003-1415-9265")
    assert uno.badges and due.badges == []
