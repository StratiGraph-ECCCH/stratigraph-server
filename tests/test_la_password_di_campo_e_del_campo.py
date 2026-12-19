"""La password di campo sta sul campo, e su un nodo istituzionale non c'è.

E.D., 19 dicembre 2026, guardando il nodo del CNR: «c'è scritto che posso usare
la password dell'utente, che è un fallback laddove non ho connessione internet.
E questo avviene solamente sul field computational node: non deve essere
presente nell'interfaccia né nelle funzionalità del server quando è un
institutional node.»

La ragione sta tutta nella parola *fallback*. Quella password esiste perché sul
campo la rete non c'è e nessuno può accedere con ORCID; un nodo istituzionale
vive per essere raggiungibile sotto un nome pubblico, e una seconda porta su un
nodo pubblico è una porta in più da sorvegliare, non una comodità.

Perciò è una **regola** e non un consiglio — la seconda che il tipo di nodo
impone, accanto al rifiuto delle persone di prova — e vale su tutt'e due le
facce, l'interfaccia e la funzione: un bottone nascosto sopra una rotta che
funziona ancora sarebbe una porta chiusa a chiave con la chiave nella toppa.

Quello che queste prove tengono fermo:

* `gives_field_passwords()` è l'unico posto dove la regola è scritta;
* `/v1/auth-config` la dice alla porta, che è la pagina che deve disegnarla,
  e `/v1/node` la dice ai pannelli;
* la rotta che dà la password rifiuta, **con una frase** che manda l'operatore
  dove quella password abita.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from app import main as main_module
from app import node_kind

client = TestClient(main_module.app)

ANY_ORCID = "0000-0002-1825-0097"


def test_chi_la_dà_e_chi_no():
    assert node_kind.gives_field_passwords({"EM_NODE_KIND": "field"})
    assert node_kind.gives_field_passwords({"EM_NODE_KIND": "personal"})
    assert not node_kind.gives_field_passwords({"EM_NODE_KIND": "institutional"})


def test_un_nodo_che_non_ha_dichiarato_niente_resta_come_prima():
    """Un nodo non dichiarato non cambia comportamento: la console gli chiede
    già di dichiararsi, e togliergli una porta senza averglielo detto sarebbe
    rispondere a una domanda che nessuno ha fatto."""
    assert node_kind.gives_field_passwords({})


def test_la_porta_del_nodo_sa_se_offrirla(monkeypatch):
    monkeypatch.setenv("EM_NODE_KIND", "field")
    assert client.get("/v1/auth-config").json()["field_password"] is True
    monkeypatch.setenv("EM_NODE_KIND", "institutional")
    assert client.get("/v1/auth-config").json()["field_password"] is False


def test_il_nodo_lo_dice_anche_ai_pannelli(monkeypatch):
    monkeypatch.setenv("EM_NODE_KIND", "institutional")
    told = client.get("/v1/node").json()
    assert told["kind"] == "institutional" and told["field_passwords"] is False
    monkeypatch.setenv("EM_NODE_KIND", "field")
    assert client.get("/v1/node").json()["field_passwords"] is True


def test_il_nodo_istituzionale_rifiuta_di_darla(monkeypatch):
    monkeypatch.setenv("EM_NODE_KIND", "institutional")
    answer = client.post(f"/v1/admin/people/{ANY_ORCID}/password",
                         json={"password": "una-password-lunga", "temporary": True})
    assert answer.status_code == 409
    said = answer.json()["detail"]
    #: la frase dice DOVE abita quella password, non solo che qui non si fa
    assert "institutional" in said and "field node" in said
    assert "EM_NODE_KIND=field" in said


def test_il_rifiuto_arriva_prima_di_toccare_keycloak(monkeypatch):
    """Il nodo dice di no per quello che È, non perché Keycloak non risponde:
    due no diversi con la stessa faccia insegnerebbero a ignorarli tutti e due."""
    monkeypatch.setenv("EM_NODE_KIND", "institutional")
    monkeypatch.delenv("EM_KC_ADMIN_URL", raising=False)
    answer = client.post(f"/v1/admin/people/{ANY_ORCID}/password",
                         json={"password": "una-password-lunga"})
    assert answer.status_code == 409  # e non 503 «Keycloak non raggiungibile»
