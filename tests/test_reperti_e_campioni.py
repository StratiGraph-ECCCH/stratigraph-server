"""Reperti, campioni e sacchetti diventano strumenti (NIGHT MCP4).

Le decisioni difese qui sono di E.D., 15 dicembre 2026:

1. il campione è un `SampleNode` legato con `sampled_from` all'unità, al taglio
   o a un reperto — **mai a un'unità virtuale**;
2. il reperto singolo è un SF (o RSF) col suo numero nudo; il **sacchetto non è
   un nodo**: sono conteggi per contenitore, classe e parte sull'unità che
   documenta;
3. un pezzo che esce dal sacchetto diventa un reperto e dichiara da quale
   contenitore viene;
4. correggere un conteggio già scritto è **delicato**: cambia ciò che è scritto.

E la regola di sempre: uno strumento propone, non scrive.
"""

from __future__ import annotations

import pytest

from tests.test_le_famiglie_diventano_strumenti import (  # noqa: F401 — fixtures
    ANNA, CARLA, call, client, confirm, edges_of, node, nodes_of, rpc, whoever)


def ops_waiting(node, quale=0):
    return node["proposals"].waiting("scavo")[quale]["ops"]


# ───────────────────────────────── il campione ──────────────────────────────

def test_un_campione_nasce_dall_unita_e_porta_quello_che_e_stato_misurato(
        client, node, whoever):
    whoever(CARLA)
    told, err = call(client, "record_sample", room="scavo", number="S041",
                     unit="2301", area="B", weight=2.5, weight_units="kg",
                     planned_analysis="flotation", sampling_group="G1",
                     control_sample="yes")
    assert err is False, told.get("said")
    assert told["applied"] is False, "propone, non scrive"
    ops = ops_waiting(node)
    nati = {o["node"]["id"]: o["node"] for o in ops if o["op"] == "add_node"}
    assert "sample_S041" in nati
    campione = nati["sample_S041"]
    assert campione["node_type"] == "sample" or "ample" in campione["node_type"]
    assert campione["name"] == "S041", "il numero nudo, come sul cartellino"
    archi = [(o["source"], o["edge_type"], o["target"]) for o in ops if o["op"] == "add_edge"]
    assert ("sample_S041", "sampled_from", "u2301") in archi
    detti = {n["name"]: str(n.get("description") or "") for n in nati.values()}
    assert detti.get("weight") == "2.5" and detti.get("sampling_group") == "G1"
    assert "flotation" in detti.get("planned_analysis", "")
    assert told["readback"]["it"].startswith("Campione S041 da US 2301")
    assert "campione di controllo" in told["readback"]["it"]


def test_un_campione_da_un_unita_virtuale_si_rifiuta(client, node, whoever):
    """La regola sta nel datamodel, e il rifiuto arriva con le sue parole."""
    whoever(CARLA)
    from app import ws as ws_module
    documento = node["store"].get("scavo")
    documento["graphs"]["scavo"]["nodes"].append(
        {"id": "usv1", "node_type": "USVs", "name": "USVs 9", "data": {"lang": "en"}})
    node["store"].put("scavo", documento)
    ws_module.ROOMS.forget("scavo")
    told, err = call(client, "record_sample", room="scavo", number="S042", unit="USVs 9")
    assert err is True
    assert "not a stratigraphic unit" in told["said"] or "virtual" in told["said"].lower()
    assert node["proposals"].waiting("scavo") == []


def test_un_campione_vuole_l_unita_di_misura(client, node, whoever):
    whoever(CARLA)
    told, err = call(client, "record_sample", room="scavo", number="S043",
                     unit="2301", area="B", weight=2.5)
    assert err is True and "unit of the weight" in told["said"]


def test_un_numero_di_campione_gia_usato_si_rifiuta(client, node, whoever):
    whoever(CARLA)
    call(client, "record_sample", room="scavo", number="S044", unit="2301", area="B")
    told = node["proposals"].waiting("scavo")[0]
    whoever(ANNA)
    confirm(client, told["id"])
    whoever(CARLA)
    di_nuovo, err = call(client, "record_sample", room="scavo", number="S044",
                         unit="2302", area="B")
    assert err is True and "already" in di_nuovo["said"]


# ───────────────────────────── il reperto e il sacchetto ────────────────────

def test_un_reperto_singolo_e_un_SF_dell_unita(client, node, whoever):
    whoever(CARLA)
    told, err = call(client, "record_find", room="scavo", kind="SF", number="F032",
                     unit="2301", area="B", object="chiodo di ferro",
                     material="ferro", measurements="lungh. 8,4 cm",
                     recovery_state="lifted")
    assert err is False, told.get("said")
    ops = ops_waiting(node)
    nati = {o["node"]["id"]: o["node"] for o in ops if o["op"] == "add_node"}
    assert nati["F032"]["node_type"] == "SF" and nati["F032"]["name"] == "F032"
    archi = [(o["source"], o["edge_type"], o["target"]) for o in ops if o["op"] == "add_edge"]
    assert ("F032", "is_part_of", "u2301") in archi
    detti = {n["name"]: str(n.get("description") or "") for n in nati.values()}
    assert detti.get("recovery_state") == "lifted"
    assert detti.get("measurements") == "lungh. 8,4 cm"
    assert "from_container" not in detti, "non è uscito da nessun sacchetto"
    assert told["readback"]["it"].startswith("Reperto F032 di US 2301")


def test_un_sacchetto_non_e_un_nodo_sono_conteggi_sull_unita(client, node, whoever):
    whoever(CARLA)
    told, err = call(client, "record_find", room="scavo", kind="bag", unit="2301",
                     area="B", container="P031", count=12, find_class="pottery")
    assert err is False, told.get("said")
    ops = ops_waiting(node)
    nati = [o["node"] for o in ops if o["op"] == "add_node"]
    assert all(n["node_type"] == "property" for n in nati), "nessun nodo sacchetto"
    conteggio = nati[0]
    assert conteggio["name"] == "finds_count" and conteggio["description"] == "12"
    assert conteggio["data"]["container"] == "P031"
    archi = [(o["source"], o["edge_type"], o["target"]) for o in ops if o["op"] == "add_edge"]
    assert archi and archi[0][0] == "u2301" and archi[0][1] == "has_property"
    assert "P031" in told["readback"]["it"]


def test_il_contenitore_arriva_su_ogni_riga_dei_conteggi(client, node, whoever):
    """`row_element: {container: {from_field: contenitore}}` della scheda: due
    sacchetti della stessa unità sono righe che il lettore distingue."""
    whoever(CARLA)
    for contenitore, quanti in (("P031", 12), ("P032", 3)):
        call(client, "record_find", room="scavo", kind="bag", unit="2301", area="B",
             container=contenitore, count=quanti, find_class="pottery")
    righe = [o["node"] for p in node["proposals"].waiting("scavo") for o in p["ops"]
             if o["op"] == "add_node"]
    assert {r["data"]["container"] for r in righe} == {"P031", "P032"}
    assert len({r["id"] for r in righe}) == 2, "righe distinte, non una sovrascritta"


def test_correggere_un_conteggio_gia_scritto_e_delicato(client, node, whoever):
    whoever(CARLA)
    call(client, "record_find", room="scavo", kind="bag", unit="2301", area="B",
         container="P031", count=12, find_class="pottery")
    prima = node["proposals"].waiting("scavo")[0]
    whoever(ANNA)
    confirm(client, prima["id"])
    whoever(CARLA)
    told, err = call(client, "record_find", room="scavo", kind="bag", unit="2301",
                     area="B", container="P031", count=14, find_class="pottery")
    assert err is False, told.get("said")
    assert told["risk"] == "delicate", "cambia ciò che è scritto"


def test_un_pezzo_che_esce_dal_sacchetto_dichiara_da_dove_viene(client, node, whoever):
    whoever(CARLA)
    told, err = call(client, "record_find", room="scavo", kind="SF", number="F036",
                     unit="2301", area="B", object="moneta", from_container="P031")
    assert err is False, told.get("said")
    nati = {o["node"]["id"]: o["node"] for o in ops_waiting(node) if o["op"] == "add_node"}
    assert nati["F036.from_container"]["description"] == "P031"
    assert "dal sacchetto P031" in told["readback"]["it"]


def test_un_sacchetto_senza_contenitore_si_rifiuta(client, node, whoever):
    whoever(CARLA)
    told, err = call(client, "record_find", room="scavo", kind="bag", unit="2301",
                     area="B", count=12)
    assert err is True and "container" in told["said"]
    assert node["proposals"].waiting("scavo") == []


def test_un_RSF_non_dice_se_e_stato_prelevato(client, node, whoever):
    """Un RSF è immobile per definizione: «rimesso intenzionalmente in un'unità
    stabile». Prelevarlo vorrebbe dire smontare il muro, e lo stato di recupero
    è di un oggetto mobile. Notare un blocco murato resta un'osservazione da
    trincea come le altre (E.D., 15 dic 2026): l'RSF si registra, la
    contraddizione no."""
    whoever(CARLA)
    told, err = call(client, "record_find", room="scavo", kind="RSF", number="F040",
                     unit="2301", area="B", object="rocchio di colonna murato",
                     recovery_state="lifted")
    assert err is True and "oggetto mobile" in told["said"]
    assert node["proposals"].waiting("scavo") == []

    ok, err = call(client, "record_find", room="scavo", kind="RSF", number="F040",
                   unit="2301", area="B", object="rocchio di colonna murato")
    assert err is False, ok.get("said")
    nati = {o["node"]["id"]: o["node"] for o in ops_waiting(node) if o["op"] == "add_node"}
    assert nati["F040"]["node_type"] == "RSF"


def test_chi_ha_prelevato_si_dice_o_si_rifiuta(client, node, whoever):
    """Un nome che sparisce fra la frase detta e la scheda scritta è peggio di
    un rifiuto, perché nessuno lo cerca. E l'autore è un NODO EM (`author`),
    non un E21 generico: il CIDOC è quello che ne fa la proiezione."""
    whoever(CARLA)
    told, err = call(client, "record_sample", room="scavo", number="S050",
                     unit="2301", area="B", taken_by="Giulia")
    assert err is True and "non è un autore di questa stanza" in told["said"]
    assert node["proposals"].waiting("scavo") == []

    # con un autore che la stanza conosce, il campione porta la sua mano
    from app import ws as ws_module
    documento = node["store"].get("scavo")
    documento["graphs"]["scavo"]["nodes"].append(
        {"id": "aut-giulia", "node_type": "author", "name": "Giulia Chellini",
         "data": {"orcid": "0000-0002-1825-0097"}})
    node["store"].put("scavo", documento)
    ws_module.ROOMS.forget("scavo")
    for detto in ("Giulia Chellini", "0000-0002-1825-0097"):
        ok, err = call(client, "record_sample", room="scavo",
                       number=f"S05{detto[-1]}", unit="2301", area="B",
                       taken_by=detto)
        assert err is False, ok.get("said")
        archi = [(o["source"], o["edge_type"], o["target"])
                 for p in node["proposals"].waiting("scavo") for o in p["ops"]
                 if o["op"] == "add_edge"]
        assert any(e[1] == "has_author" and e[2] == "aut-giulia" for e in archi)
