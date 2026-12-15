"""La provenienza di una registrazione non tocca l'origine di un arco.

Il difetto, misurato sul banco di StratiField il 15 dicembre 2026: la
provenienza veniva timbrata sulla chiave `source` di OGNI operazione, e
`source` su un arco è da dove parte. Una US creata con la sua area usciva
dall'area, e il rapporto detto subito dopo rispondeva «there is no unit 105 in
area B».

È la stessa collisione che `app/wire.py` racconta fra il `source` della busta e
quello di un arco. Qui si difende la cura: una parola sua (`provenance`), per i
nodi e per gli archi, e le righe vecchie lette per quello che dicono.
"""

from __future__ import annotations

from app.mcp import PROVENANCE
from app.rooms import Room, _provenance_is_not_an_origin

from tests.test_le_famiglie_diventano_strumenti import (  # noqa: F401 — fixtures
    ANNA, CARLA, REC, call, client, confirm, edges_of, node, nodes_of, rpc,
    whoever)

DETTO = {"object": REC, "start": 2.0, "end": 4.5, "path": "rules",
         "phrase": "A11:it"}


def test_una_US_detta_con_la_sua_area_resta_nella_sua_area(client, node, whoever):
    """Il caso che si rompeva: `create_unit` con area, confermato."""
    whoever(CARLA)
    told, err = call(client, "create_unit", room="scavo", kind="US", number=2041,
                     area="B", source=DETTO)
    assert err is False
    whoever(ANNA)
    confirm(client, told["proposed"])

    nata = [n for n in nodes_of(node).values() if n.get("name") == "US 2041 — B"]
    assert len(nata) == 1
    archi = [e for e in edges_of(node)
             if e["edge_type"] == "is_in_location" and e["target"] == "areaB"
             and e["source"] == nata[0]["id"]]
    assert archi, "l'arco parte dall'id della US, non dalla provenienza"


def test_e_il_rapporto_detto_subito_dopo_la_trova(client, node, whoever):
    """La frase successiva delle tavole: «la 2041 copre la 2302»."""
    whoever(CARLA)
    told, _ = call(client, "create_unit", room="scavo", kind="US", number=2041,
                   area="B", source=DETTO)
    whoever(ANNA)
    confirm(client, told["proposed"])
    whoever(CARLA)
    detto, err = call(client, "add_relation", room="scavo", unit="2041", area="B",
                      relation="overlies", other="2302", other_area="B",
                      source=DETTO)
    assert err is False, detto.get("said")


def test_anche_un_arco_porta_la_sua_provenienza(client, node, whoever):
    """Un rapporto detto a voce è detto da qualcuno: la fonte vale per gli
    archi quanto per i nodi, e sta accanto all'origine invece che al suo
    posto."""
    whoever(CARLA)
    call(client, "add_relation", room="scavo", unit="2302", area="B",
         relation="is_cut_by", other="2401", source=DETTO)
    op = node["proposals"].waiting("scavo")[0]["ops"][0]
    assert op["source"] == "u2401" and op["target"] == "u2302"
    assert op[PROVENANCE]["object"] == REC and op[PROVENANCE]["phrase"] == "A11:it"
    assert op["via"] == "mcp"


def test_la_registrazione_ritrova_quello_che_ha_prodotto(client, node, whoever):
    whoever(CARLA)
    call(client, "add_relation", room="scavo", unit="2302", area="B",
         relation="is_cut_by", other="2401", source=DETTO)
    told = node["proposals"].waiting("scavo")[0]
    whoever(ANNA)
    confirm(client, told["id"])
    whoever(CARLA)
    found, err = call(client, "operations_from_recording", room="scavo", object=REC)
    assert err is False and found["operations"], "l'elenco legge la parola nuova"


def test_una_riga_vecchia_si_legge_per_quello_che_dice():
    """Nessuna riscrittura: la riga sul disco resta com'era, e la lettura dice
    che quell'arco un'origine valida non ce l'ha."""
    vecchia = {"op": "add_edge", "id": "x__is_in_location__areaB",
               "edge_type": "is_in_location", "target": "areaB",
               "source": {"object": REC, "path": "rules"}, "via": "mcp"}
    letta = _provenance_is_not_an_origin(vecchia, "scavo")
    assert "source" not in letta
    assert letta["provenance"]["object"] == REC
    assert letta["target"] == "areaB"
    assert vecchia["source"]["object"] == REC, "l'originale non si tocca"


def test_un_arco_normale_passa_intatto():
    arco = {"op": "add_edge", "id": "a__overlies__b", "edge_type": "overlies",
            "source": "a", "target": "b"}
    assert _provenance_is_not_an_origin(dict(arco)) == arco


def test_il_registro_di_una_stanza_corregge_alla_lettura():
    stanza = Room("scavo", {"header": {}, "graphs": {}, "active_graph_id": ""})
    riga = {"op": "add_edge", "id": "x__overlies__y", "edge_type": "overlies",
            "target": "y", "source": {"object": REC}, "graph_id": "scavo"}
    corpo, grafo = stanza.replay_entry(riga)
    assert grafo == "scavo"
    assert corpo.get("provenance", {}).get("object") == REC
    assert "source" not in corpo
