"""«Da fare»: un promemoria della stanza che NON entra nel grafo.

Decisione di E.D. del 15 dicembre 2026 (punto 3 del razionale delle cinque):
«ispezionare la sezione est prima di continuare» è una cosa da fare, non la
documentazione di un'unità. Il grafo resta la documentazione del sito; il
promemoria si appoggia alla chat della stanza, che è volatile per costruzione.
"""

from __future__ import annotations

import pytest

from app import todos as todos_module

from tests.test_le_famiglie_diventano_strumenti import (  # noqa: F401 — fixtures
    ANNA, BRUNO, CARLA, HEAD, call, client, confirm, node, nodes_of, rpc, whoever)


def test_un_promemoria_nasce_intero_o_non_nasce():
    ops = todos_module.write_ops("ispezionare la sezione est", node_id="t1",
                                 about="u2301", due="2026-12-16")
    nodo = ops[0]["node"]
    assert nodo["data"]["said"] == "ispezionare la sezione est"
    assert nodo["data"]["todo"] is True and nodo["data"]["todo_done"] is False
    assert nodo["data"]["todo_about"] == "u2301"
    assert nodo["data"]["aux_volatile"] == "chat", "volatile: fuori dal grafo pubblicato"
    with pytest.raises(todos_module.TodoRefused, match="che cosa"):
        todos_module.write_ops("   ", node_id="t2")
    with pytest.raises(todos_module.TodoRefused, match="YYYY-MM-DD"):
        todos_module.write_ops("guardare la sezione", node_id="t2", due="domani")


def test_spuntarlo_cambia_un_campo_e_non_cancella():
    ops = todos_module.tick_ops("t1")
    assert ops == [{"op": "update_field", "node_id": "t1",
                    "field": "data.todo_done", "value": True}]


def test_si_propone_a_voce_e_si_conferma(client, node, whoever):
    whoever(CARLA)
    told, err = call(client, "add_todo", room="scavo",
                     said="ispezionare la sezione est prima di continuare",
                     about="u2301", due="2026-12-16")
    assert err is False, told.get("said")
    assert told["applied"] is False, "dalla voce si propone, sempre"
    whoever(ANNA)
    confirm(client, told["proposed"])
    letti = client.get("/v1/rooms/scavo/todos", headers=HEAD).json()
    assert letti["open"] == 1
    riga = letti["todos"][0]
    assert riga["said"].startswith("ispezionare") and riga["about"] == "u2301"
    assert riga["due"] == "2026-12-16" and riga["done"] is False


def test_un_promemoria_non_entra_nel_grafo(client, node, whoever):
    """La prova che vale: dopo la conferma, le unità della stanza sono quelle
    di prima, e il nodo del promemoria è volatile."""
    whoever(CARLA)
    prima = {n["id"] for n in nodes_of(node).values()
             if str(n.get("node_type")) in ("US", "USM", "USN")}
    told, _ = call(client, "add_todo", room="scavo", said="portare i sacchetti")
    whoever(ANNA)
    confirm(client, told["proposed"])
    dopo = {n["id"] for n in nodes_of(node).values()
            if str(n.get("node_type")) in ("US", "USM", "USN")}
    assert dopo == prima
    aggiunti = [n for n in nodes_of(node).values() if todos_module.is_todo(n)]
    assert len(aggiunti) == 1 and aggiunti[0]["node_type"] == "UnknownNode"


def test_un_promemoria_su_qualcosa_che_non_c_e_si_rifiuta(client, node, whoever):
    whoever(CARLA)
    told, err = call(client, "add_todo", room="scavo", said="guardare la 9999",
                     about="u9999")
    assert "no u9999" in str(told) or err is True
    assert node["proposals"].waiting("scavo") == []


def test_l_elenco_si_legge_anche_da_mcp(client, node, whoever):
    whoever(CARLA)
    told, _ = call(client, "add_todo", room="scavo", said="chiudere il saggio")
    whoever(ANNA)
    confirm(client, told["proposed"])
    whoever(BRUNO)                     # un lettore: i promemoria si leggono
    letti, err = call(client, "list_todos", room="scavo", open_only=True)
    assert err is False and len(letti["todos"]) == 1
    assert letti["todos"][0]["said"] == "chiudere il saggio"


def test_il_nodo_dichiara_che_li_tiene(client):
    assert client.get("/v1/node").json()["todos"] is True
