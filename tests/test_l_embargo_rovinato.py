"""Un embargo rovinato non sparisce in silenzio (MICRO-DTC8, punto 1).

Il cancello è tollerante: legge quello che può. Un nodo d'embargo senza `id`, un
`data` che è una stringa, un arco `has_embargo` che punta a niente si leggono
«senza errori» — e l'embargo sparisce. Che cosa si difende qui:

* il cercatore (`rights_damage.find`) trova ogni pezzo che porta o potrebbe
  portare diritti e che il cammino dei diritti salterebbe, e non trova niente
  in un documento sano;
* al cancello: la prima lettura apre il guasto di DTC6 con origine `rights`,
  una riga ERROR, e i file coinvolti rispondono 503 — anche al proprietario; se
  non si sa quali sono, quelli della stanza; gli altri file della stanza, quando
  si sa, restano serviti;
* una persona decide: `release` li riapre, e la stessa rovina riletta non li
  richiude; la rovina sistemata chiude il guasto da sola;
* nel giro all'accensione lo stesso, compreso l'embargo dello studio che la
  libreria non riesce a leggere.
"""

from __future__ import annotations

import asyncio
import copy
import json
import logging

import pytest

from app import main as main_module
from app import rights_damage
from app import room_repair
from app import room_sweep
from tests.test_asset_rights import ANNA, document
from tests.test_la_stanza_che_non_si_legge import (  # noqa: F401 — fixtures
    HEAD, _errori, client, quick_health, su_disco, whoever)


def _digest(ref: str) -> str:
    return ref.rsplit(":", 1)[-1].lower()


@pytest.fixture(autouse=True)
def fresh_book(tmp_path, monkeypatch):
    book = room_repair.RepairBook(tmp_path / "repairs" / "book.json")
    monkeypatch.setattr(main_module, "REPAIR_BOOK", book)
    # le case dei file sono del processo: altre prove ne lasciano a «scavo»
    from app import asset_homes
    monkeypatch.setattr(asset_homes, "ASSET_HOMES", asset_homes.InMemoryAssetHomes())
    main_module.DIGEST_INDEX._by_room.clear()
    return book


def test_i_file_della_stanza_sono_anche_quelli_di_casa(su_disco, fresh_book):
    from app import asset_homes
    asset_homes.ASSET_HOMES.record("sha256:" + "c" * 64, "pozzo", ANNA)
    files = main_module._files_of_the_room("pozzo", {"graphs": {}})
    assert files == {"c" * 64}


def _scavo(su_disco, change) -> dict:
    doc = document("scavo", embargoed=su_disco["embargoed"], plain=su_disco["plain"])
    change(doc["graphs"]["scavo"])
    su_disco["store"].put("scavo", doc)
    su_disco["registry"].forget("scavo")
    main_module.DIGEST_INDEX.forget("scavo")
    return doc


def _senza_id_all_embargo(graph):
    for node in graph["nodes"]:
        if node["id"] == "emb":
            del node["id"]


def _arco_verso_niente(graph):
    for edge in graph["edges"]:
        if edge["edge_type"] == "has_embargo":
            edge["target"] = "emb-che-non-c-e"


# ── il cercatore ─────────────────────────────────────────────────────────────

SANO = document("s", embargoed="sha256:" + "a" * 64, plain="sha256:" + "b" * 64)


def _con(change) -> dict:
    doc = copy.deepcopy(SANO)
    change(doc)
    return doc


def _g(doc):
    return doc["graphs"]["s"]


CATALOGO = [
    ("graphs_not_object", lambda d: d.update(graphs=["x"]), True),
    ("graph_not_object", lambda d: d["graphs"].update(altro="x"), True),
    ("nodes_not_list", lambda d: _g(d).update(nodes={"a": 1}), True),
    ("edges_not_list", lambda d: _g(d).update(edges="x"), True),
    ("header_not_object", lambda d: d.update(header="pubblico"), True),
    ("node_not_object", lambda d: _g(d)["nodes"].append("un nodo"), True),
    ("resource_without_id", lambda d: _g(d)["nodes"][1].pop("id"), False),
    ("statement_without_id", lambda d: _g(d)["nodes"][2].pop("id"), True),
    ("data_not_object", lambda d: _g(d)["nodes"][0].update(
        data="checksum sha256:" + "a" * 64), False),
    ("data_not_object", lambda d: _g(d)["nodes"][2].update(data="2099-01-01"), False),
    ("checksum_not_text", lambda d: _g(d)["nodes"][0]["data"].update(checksum=7), True),
    ("rights_edge_dangling", lambda d: _g(d)["edges"][0].update(target="via"), False),
    ("rights_edge_dangling", lambda d: _g(d)["edges"][0].pop("source"), True),
    ("edge_not_object", lambda d: _g(d)["edges"].append(["img", "emb"]), True),
    ("edge_kind_unreadable", lambda d: _g(d)["edges"][0].update(edge_type=3), True),
]


def test_un_documento_sano_non_ha_niente():
    assert not rights_damage.find(SANO)
    assert rights_damage.find(SANO).total == 0


@pytest.mark.parametrize("code,change,whole", CATALOGO,
                         ids=[f"{c}-{i}" for i, (c, _ch, _w) in enumerate(CATALOGO)])
def test_il_cercatore_trova_ogni_rovina(code, change, whole):
    damage = rights_damage.find(_con(change))
    assert damage, code
    assert code in {f["code"] for f in damage.findings}
    assert damage.whole_room is whole
    if not whole:
        assert damage.digests == {"a" * 64} or damage.digests == {"b" * 64}


def test_un_arco_della_catena_senza_risorsa_conta_solo_se_il_passo_ha_diritti():
    def catena(doc, with_rights):
        g = _g(doc)
        g["nodes"].append({"id": "dtc", "node_type": "ExtractorNode", "name": "x"})
        g["edges"].append({"id": "c1", "source": "dtc", "target": "persa",
                           "edge_type": "dtc_had_output"})
        if with_rights:
            g["edges"].append({"id": "c2", "source": "dtc", "target": "emb",
                               "edge_type": "has_embargo"})
    assert not rights_damage.find(_con(lambda d: catena(d, False)))
    trovato = rights_damage.find(_con(lambda d: catena(d, True)))
    assert [f["code"] for f in trovato.findings] == ["chain_edge_dangling"]
    assert trovato.whole_room
    # la sorgente che manca non perde niente che il cammino veda
    def sorgente(doc):
        _g(doc)["edges"].append({"id": "c3", "source": "us-persa", "target": "img",
                                 "edge_type": "has_linked_resource"})
    assert not rights_damage.find(_con(sorgente))


def test_le_lapidi_non_parlano_e_l_impronta_e_stabile():
    def lapide(doc):
        _g(doc)["nodes"].append({"node_type": "embargo", "name": "x",
                                 "_deleted": True, "removed": True,
                                 "data": {"removed": True}})
    a = rights_damage.find(_con(lambda d: _g(d)["nodes"][2].pop("id")))
    b = rights_damage.find(_con(lambda d: _g(d)["nodes"][2].pop("id")))
    assert a.fingerprint == b.fingerprint
    c = rights_damage.find(_con(lambda d: _g(d)["edges"][0].update(target="via")))
    assert c.fingerprint != a.fingerprint


# ── al cancello ──────────────────────────────────────────────────────────────

def test_l_embargo_senza_id_chiude_i_file_della_stanza_e_si_dice(
        client, su_disco, whoever, caplog, quick_health, fresh_book):
    whoever(ANNA)                                  # la proprietaria, e operatrice
    caplog.set_level(logging.WARNING, logger="stratigraph.rooms")
    assert client.get(f"/v1/rooms/scavo/asset/{su_disco['plain']}",
                      headers=HEAD).status_code == 200, "prima: si serve"
    _scavo(su_disco, _senza_id_all_embargo)
    for ref in (su_disco["embargoed"], su_disco["plain"], su_disco["embargoed"]):
        answer = client.get(f"/v1/rooms/scavo/asset/{ref}", headers=HEAD)
        assert answer.status_code == 503, "l'embargo rovinato non apre il file"
        assert answer.headers.get("X-EM-Repairing") == "true"
        assert "scavo" not in answer.text
    # il file di un'altra stanza non c'entra
    assert client.get(f"/v1/rooms/pozzo/asset/{su_disco['altro']}",
                      headers=HEAD).status_code == 200
    errori = _errori(caplog)
    assert len(errori) == 1, "una riga per guasto"
    assert "carry rights" in errori[0].getMessage()
    report = client.get("/v1/admin/health", headers=HEAD).json()
    [guasto] = report["room_faults"]["open"]
    assert guasto["room"] == "scavo" and guasto["origin"] == "rights"
    assert guasto["whole_room"] is True and guasto["held"] == 2
    assert {f["code"] for f in guasto["findings"]} >= {"statement_without_id"}
    assert "release" in guasto["what_to_do"]
    held = {h["digest"] for h in report["held_files"]}
    assert held == {_digest(su_disco["embargoed"]), _digest(su_disco["plain"])}
    salute = client.get("/v1/health").json()["room_reads"]
    assert salute["state"] == "degraded" and salute["held_files"] == 2
    assert "scavo" not in json.dumps(salute)


def test_un_arco_che_punta_a_niente_chiude_solo_il_file_coinvolto(
        client, su_disco, whoever, quick_health, fresh_book):
    whoever(ANNA)
    _scavo(su_disco, _arco_verso_niente)
    assert client.get(f"/v1/rooms/scavo/asset/{su_disco['embargoed']}",
                      headers=HEAD).status_code == 503
    assert client.get(f"/v1/rooms/scavo/asset/{su_disco['plain']}",
                      headers=HEAD).status_code == 200, "si sa quale: gli altri restano"
    assert [h["digest"] for h in fresh_book.held("scavo")] == [
        _digest(su_disco["embargoed"])]


def test_una_persona_decide_e_la_stessa_rovina_non_richiude(
        client, su_disco, whoever, quick_health, fresh_book):
    whoever(ANNA)
    doc = _scavo(su_disco, _arco_verso_niente)
    emb = su_disco["embargoed"]
    assert client.get(f"/v1/rooms/scavo/asset/{emb}", headers=HEAD).status_code == 503
    released = client.post("/v1/rooms/scavo/repair/release", headers=HEAD, json={
        "confirm_room_id": "scavo", "note": "controllato a mano"}).json()
    assert released["released"] == [_digest(emb)]
    # il nodo riparte: la stessa rovina riletta non richiude quello che una
    # persona ha riaperto (l'embargo stesso non si legge: il file si serve)
    su_disco["registry"].forget("scavo")
    main_module.DIGEST_INDEX.forget("scavo")
    assert client.get(f"/v1/rooms/scavo/asset/{emb}", headers=HEAD).status_code == 200
    assert su_disco["registry"].faults.is_open("scavo"), "il guasto resta finché c'è"
    # una rovina diversa sì
    _scavo(su_disco, _senza_id_all_embargo)
    assert client.get(f"/v1/rooms/scavo/asset/{emb}", headers=HEAD).status_code == 503
    # la stanza sistemata chiude il guasto da sola; i file restano chiusi
    # finché una persona non decide
    su_disco["store"].put("scavo", document("scavo", embargoed=emb,
                                            plain=su_disco["plain"]))
    su_disco["registry"].forget("scavo")
    main_module.DIGEST_INDEX.forget("scavo")
    answer = client.get(f"/v1/rooms/scavo/asset/{emb}", headers=HEAD)
    assert answer.status_code == 503, "chiuso prima di leggere: una persona decide"
    # la prossima lettura della stanza chiude il guasto: qui il giro di un
    # nodo che riparte (la copia viva il giro non la legge)
    su_disco["registry"].forget("scavo")
    said = _giro(su_disco["registry"])
    assert said["rights"] == 0 and said["unreadable"] == 0
    assert not su_disco["registry"].faults.is_open("scavo")
    [chiuso] = su_disco["registry"].faults.history()[:1]
    assert chiuso["origin"] == "rights"
    assert doc  # (il documento rovinato è servito a costruire la prova)


def test_un_guasto_documento_e_poi_i_diritti_si_sostituiscono(su_disco):
    faults = su_disco["registry"].faults
    faults.failed("scavo", ValueError("non si legge"), origin="document")
    damage = rights_damage.find(_con(lambda d: _g(d)["nodes"][2].pop("id")))
    faults.failed("scavo", rights_damage.RightsUnreadable(damage), origin="rights")
    [aperto] = faults.open_faults()
    assert aperto["origin"] == "rights"
    assert faults.history()[0]["replaced_by"] == "rights"
    faults.read("scavo")                     # una lettura qualunque non lo chiude
    assert faults.is_open("scavo")
    faults.read("scavo", origin="rights")
    assert not faults.is_open("scavo")


# ── nel giro all'accensione ──────────────────────────────────────────────────

def _giro(registry):
    sweep = room_sweep.RoomSweep()
    return asyncio.run(room_sweep.run(registry, sweep, pause=0, delay=0))


def test_il_giro_trova_l_embargo_rovinato_prima_della_prima_domanda(
        client, su_disco, whoever, fresh_book):
    _scavo(su_disco, _senza_id_all_embargo)
    said = _giro(su_disco["registry"])
    assert said["rights"] == 1 and said["read"] == 1 and said["unreadable"] == 0
    assert su_disco["registry"].rooms() == [], "nessuna copia di lavoro"
    [guasto] = su_disco["registry"].faults.open_faults()
    assert guasto["origin"] == "rights" and guasto["room"] == "scavo"
    assert len(fresh_book.held("scavo")) == 2
    whoever(ANNA)
    assert client.get(f"/v1/rooms/scavo/asset/{su_disco['plain']}",
                      headers=HEAD).status_code == 503


def test_il_giro_chiede_alla_libreria_l_embargo_dello_studio(
        su_disco, monkeypatch, fresh_book):
    import s3dgraphy.study as study

    def rotto(document, **_kw):
        if "pozzo" in (document.get("graphs") or {}):
            raise KeyError("graph_scope")
        return {}
    monkeypatch.setattr(study, "study_metadata", rotto)
    said = _giro(su_disco["registry"])
    assert said["rights"] == 1
    [guasto] = su_disco["registry"].faults.open_faults()
    assert guasto["room"] == "pozzo"
    assert guasto["findings"][0]["code"] == "study_embargo_unreadable"
    assert [h["digest"] for h in fresh_book.held("pozzo")] == [
        _digest(su_disco["altro"])]
