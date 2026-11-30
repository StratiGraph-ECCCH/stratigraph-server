"""Il nome del nodo si vede, quando qualcuno gliene ha dato uno.

Chiesto da Nicolò Paraciani il 30 novembre 2026, mentre automatizzava il
deploy sul nodo CNR: aveva messo `EM_NODE_KIND=institutional` e un
`EM_NODE_NAME` per far capire che quello è un ambiente di **staging**, «ma non
lo vedevo appunto da interfaccia».

Misurato quel giorno: il nome c'era e serviva già a parecchio — firma gli
accessi offline (`attested_by`), viaggia coi pacchetti di persone, compare
nella console dei Trasferimenti, e `/v1/auth-config` lo pubblica — ma **nessuna
pagina lo disegnava**. L'unica cosa che il nodo diceva di sé atterrando era il
TIPO: «StratiGraph Server · nodo istituzionale», uguale su tutti i nodi
istituzionali del mondo.

Quello che queste prove tengono fermo:

* `/v1/node` porta il nome **dichiarato**, e solo quello;
* un nodo che non ha un nome non ne mostra uno finto — niente autorità
  dell'indirizzo pubblico stampata accanto a ogni titolo, che sarebbe rumore
  e non un nome che qualcuno ha scelto;
* le due pagine che una persona apre (la vetrina e la casa) lo leggono da lì.
"""

from __future__ import annotations

import pathlib

import pytest
from fastapi.testclient import TestClient

from app import main as main_module

ADMIN = pathlib.Path(__file__).resolve().parents[1] / "app"
client = TestClient(main_module.app)


def test_la_porta_pubblica_porta_il_nome_dichiarato(monkeypatch):
    monkeypatch.setenv("EM_NODE_NAME", "staging-cnr")
    assert client.get("/v1/node").json()["name"] == "staging-cnr"


def test_un_nodo_senza_nome_non_ne_inventa_uno(monkeypatch):
    """La differenza che conta: `identity.node_name()` ripiega sull'autorità
    dell'indirizzo pubblico, perché una firma un nome ce l'ha sempre. Una
    PAGINA no: senza nome dichiarato non stampa niente."""
    monkeypatch.delenv("EM_NODE_NAME", raising=False)
    monkeypatch.setenv("EM_PUBLIC_BASE", "https://em.localhost:8443/em")
    assert client.get("/v1/node").json()["name"] == ""
    from app.identity import node_name
    assert node_name() == "em.localhost:8443"


def test_uno_spazio_non_e_un_nome(monkeypatch):
    monkeypatch.setenv("EM_NODE_NAME", "   ")
    assert client.get("/v1/node").json()["name"] == ""


def test_la_vetrina_lo_mette_nel_titolo_solo_se_c_e():
    js = (ADMIN / "vetrina" / "vetrina.js").read_text(encoding="utf-8")
    assert 'node.name' in js
    assert 'vetrina.title.named' in js and 'vetrina.title"' in js.replace("'", '"')


def test_la_casa_lo_mette_accanto_a_questo_nodo():
    js = (ADMIN / "node_admin" / "console.js").read_text(encoding="utf-8")
    assert 'NODE_NAME' in js
    assert 'console.sub.named' in js
    assert '"/node"' in js, "il nome si legge dalla pubblica /v1/node"


def test_le_frasi_ci_sono_nelle_due_lingue_complete():
    i18n = (ADMIN / "node_admin" / "i18n.js").read_text(encoding="utf-8")
    for key in ("vetrina.title.named", "console.sub.named"):
        assert i18n.count(f'"{key}"') >= 2, key
