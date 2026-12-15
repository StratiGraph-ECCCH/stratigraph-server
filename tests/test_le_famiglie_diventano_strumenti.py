"""Le famiglie diventano strumenti: la superficie MCP completa (NIGHT MCP2).

Le regole difese qui sono di E.D., 13 dicembre 2026:

1. il meccanismo è uno; le famiglie (F01–F12) decidono quali strumenti
   tipizzati vede un cliente, letti dal frasario di stratigraph-templates;
2. tutto quello che nasce dalla voce o da un modello entra come PROPOSTA: uno
   strumento propone e non scrive, l'autore è chi conferma;
3. le operazioni delicate (cambiare un valore scritto, togliere un rapporto,
   cancellare un'unità) non sono mai dirette, nemmeno con la scrittura diretta
   accesa, e la conferma dichiara un gesto esplicito — non la voce;
4. la provenienza viaggia con l'operazione accanto a `via` e `model` (sotto
   `provenance` dal 15 dic 2026: `source`, su un'operazione, è di un arco) e
   ritrova le operazioni nate da una registrazione;
5. i controlli vengono prima della proposta;
6. F05 e F06 sono dichiarati e non disponibili, con la ragione nella risposta;
9. il nodo dichiara in `/v1/node` la versione del frasario e le famiglie;
11. un cliente registra nel conto un uso fatto direttamente.
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from app import proposals as proposals_module
from app import ws as ws_module
from app.access import Acl, InMemoryAclStore
from app.rooms import RoomRegistry
from app.store import InMemorySnapshotStore

ANNA = "0000-0002-1825-0097"     # owner
CARLA = "0000-0003-1415-9265"    # editor
BRUNO = "0000-0001-5109-3700"    # viewer
HEAD = {"Authorization": "Bearer t"}
REC = "sha256:" + "ab" * 32


def unit(uid, name, **extra):
    return {"id": uid, "node_type": "US", "name": name, "data": {"lang": "en"}, **extra}


def document(room_id: str) -> dict:
    nodes = [unit("u2301", "US 2301 — B"), unit("u2302", "US 2302 — B"),
             unit("u2303", "US 2303 — B", description="dark grey silty sand"),
             unit("u2401", "US 2401 — C"),
             {"id": "areaB", "node_type": "LocationNodeGroup", "name": "B",
              "data": {"level": "area", "lang": "en"}},
             {"id": "areaC", "node_type": "LocationNodeGroup", "name": "C",
              "data": {"level": "area", "lang": "en"}},
             unit("u2301c", "US 2301 — C"),
             {"id": "p1", "node_type": "property", "name": "interpretation",
              "description": "a levelling deposit",
              "data": {"property_type": "interpretation", "lang": "en"}}]
    edges = [{"id": f"{u}__is_in_location__{a}", "edge_type": "is_in_location",
              "source": u, "target": a}
             for u, a in (("u2301", "areaB"), ("u2302", "areaB"), ("u2303", "areaB"),
                          ("u2401", "areaC"), ("u2301c", "areaC"))]
    edges.append({"id": "u2301__overlies__u2302", "edge_type": "overlies",
                  "source": "u2301", "target": "u2302"})
    edges.append({"id": "u2303__has_property__p1", "edge_type": "has_property",
                  "source": "u2303", "target": "p1"})
    return {"header": {"format": "em.json", "version": "1.0",
                       "visibility": "restricted", "owner": ANNA},
            "graphs": {room_id: {"graph_id": room_id, "name": room_id,
                                 "nodes": nodes, "edges": edges}},
            "active_graph_id": room_id}


@pytest.fixture()
def node(monkeypatch):
    store = InMemorySnapshotStore()
    store.put("scavo", document("scavo"))
    acls = InMemoryAclStore()
    acls.put("scavo", Acl(owner=ANNA,
                          members={CARLA: "editor", BRUNO: "viewer"}).as_dict())
    monkeypatch.setattr(ws_module, "SNAPSHOT_STORE", store)
    monkeypatch.setattr(ws_module, "ROOMS", RoomRegistry(store))
    monkeypatch.setattr(ws_module, "ACL_STORE", acls)
    fresh = proposals_module.Proposals(proposals_module.InMemoryProposalStore())
    monkeypatch.setattr(proposals_module, "PROPOSALS", fresh)
    from app import numbers as numbers_module
    monkeypatch.setattr(numbers_module, "RESERVATIONS",
                        numbers_module.Numbers(numbers_module.InMemoryNumbersStore()))
    return {"store": store, "proposals": fresh}


@pytest.fixture()
def whoever(monkeypatch):
    from app import main as main_module

    class Enforcing:
        enforcing = True

        def describe(self):
            return "keycloak"

    holders = {id(ws_module.authenticator): ws_module.authenticator,
               id(main_module.authenticator): main_module.authenticator}.values()
    for holder in holders:
        monkeypatch.setattr(holder, "settings", Enforcing())

    def be(orcid):
        claims = {"orcid": orcid} if orcid else {}
        for holder in holders:
            monkeypatch.setattr(holder, "verify", lambda token: claims)
            monkeypatch.setattr(holder, "require_token", lambda request: claims)
    return be


@pytest.fixture()
def client():
    from app import main as main_module
    return TestClient(main_module.app)


def rpc(client, method, params=None, rid=1):
    body = {"jsonrpc": "2.0", "method": method, "id": rid}
    if params is not None:
        body["params"] = params
    return client.post("/v1/mcp", json=body, headers=HEAD)


def call(client, name, **args):
    """→ (payload, isError) — or the JSON-RPC error body."""
    answer = rpc(client, "tools/call", {"name": name, "arguments": args})
    assert answer.status_code == 200, answer.text
    body = answer.json()
    if "error" in body:
        return body, None
    result = body["result"]
    return json.loads(result["content"][0]["text"]), result["isError"]


def nodes_of(node):
    return {n["id"]: n for n in node["store"].get("scavo")["graphs"]["scavo"]["nodes"]}


def edges_of(node):
    return node["store"].get("scavo")["graphs"]["scavo"]["edges"]


def confirm(client, pid, gesture=""):
    args = {"room": "scavo", "proposal": pid}
    if gesture:
        args["gesture"] = gesture
    return call(client, "confirm_proposal", **args)


# ───────────────────────────── che cosa si vede ──────────────────────────────

def test_gli_strumenti_di_famiglia_si_vedono_accanto_ai_generici(client, node, whoever):
    whoever(CARLA)
    tools = {t["name"]: t for t in rpc(client, "tools/list").json()["result"]["tools"]}
    for name in ("create_unit", "describe_unit", "add_relation", "remove_relation",
                 "record_measurement", "attach_file", "interpret_unit", "date_unit",
                 "correct_value", "missing_fields", "query_units", "open_unit",
                 "operations_from_recording", "next_unit_number",
                 "cancel_last_proposal", "delete_unit"):
        assert name in tools, name
    assert "propose_operations" in tools and "apply_operations" in tools
    assert tools["remove_relation"]["annotations"]["destructiveHint"] is True
    assert tools["query_units"]["annotations"]["readOnlyHint"] is True
    assert "does NOT change the study" in tools["create_unit"]["description"]
    kinds = tools["create_unit"]["inputSchema"]["properties"]["kind"]["enum"]
    assert "US" in kinds and "USM" in kinds
    assert "source" in tools["describe_unit"]["inputSchema"]["properties"]


def test_reperti_e_campioni_sono_strumenti_che_propongono(client, node, whoever):
    """Erano dichiarati e non disponibili fino al 15 dicembre 2026: il NIGHT
    MCP4 li ha costruiti, e come ogni strumento del campo PROPONGONO."""
    whoever(CARLA)
    tools = {t["name"]: t for t in rpc(client, "tools/list").json()["result"]["tools"]}
    for name in ("record_find", "record_sample"):
        assert not tools[name]["description"].startswith("NOT AVAILABLE")
        assert "does NOT change the study" in tools[name]["description"]
    told, is_error = call(client, "record_find", room="scavo")
    assert is_error is True, "senza caselle non si propone niente"
    assert node["proposals"].waiting("scavo") == []


def test_il_nodo_dichiara_il_frasario(client, node, whoever):
    told = client.get("/v1/node").json()["phrasebook"]
    assert told["version"] == "0.1.0" and told["phrases"] == 276
    fam = {f["id"]: f for f in told["families"]}
    assert fam["F05"]["status"] == "available" and fam["F06"]["status"] == "available"
    assert fam["F12"]["status"] == "not_a_tool"
    assert "create_unit" in fam["F01"]["tools"]
    assert told["local_phrases"] == 0


def test_le_frasi_locali_del_nodo_si_contano(client, node, whoever, monkeypatch, tmp_path):
    (tmp_path / "phrases.csv").write_text(
        "phrase_id,language,text,tool\nL1,it,Crea la US 5,create_unit\n"
        "L2,it,La 5 copre la 6,add_relation\n", encoding="utf-8")
    monkeypatch.setenv("EM_PHRASEBOOK_DIR", str(tmp_path))
    assert client.get("/v1/node").json()["phrasebook"]["local_phrases"] == 2


def test_il_frasario_e_una_risorsa(client, node, whoever):
    whoever(CARLA)
    uris = [r["uri"] for r in rpc(client, "resources/list").json()["result"]["resources"]]
    assert "em://phrasebook" in uris
    body = rpc(client, "resources/read", {"uri": "em://phrasebook"}).json()
    told = json.loads(body["result"]["contents"][0]["text"])
    assert told["version"] == "0.1.0"
    assert "iccd-us-colore" in told["vocabularies"]


# ─────────────────────── uno strumento propone, non scrive ───────────────────

def test_create_unit_propone_e_la_conferma_scrive_con_autore_chi_conferma(
        client, node, whoever):
    whoever(CARLA)
    told, err = call(client, "create_unit", room="scavo", kind="US", number=2041,
                     area="B", model="ministral-3:8b")
    assert err is False and told["applied"] is False
    assert told["readback"]["en"] == "Create US 2041 in area B."
    assert told["readback"]["it"] == "Crea US 2041 nell'area B."
    assert "US 2041 — B" not in [n["name"] for n in nodes_of(node).values()]
    whoever(ANNA)
    done, _ = confirm(client, told["proposed"])
    assert done["applied"] >= 2
    born = [n for n in nodes_of(node).values() if n.get("name") == "US 2041 — B"]
    assert len(born) == 1 and born[0]["data"]["created_by"] == ANNA
    assert any(e["edge_type"] == "is_in_location" and e["source"] == born[0]["id"]
               and e["target"] == "areaB" for e in edges_of(node))


def test_un_numero_gia_usato_nell_area_si_rifiuta_prima_della_proposta(
        client, node, whoever):
    whoever(CARLA)
    told, err = call(client, "create_unit", room="scavo", kind="US", number=2301, area="B")
    assert err is True and "already a unit" in told["said"]
    assert node["proposals"].waiting("scavo") == []
    # lo stesso numero in un'altra area è libero (chiave tipo + numero + area)
    told, err = call(client, "create_unit", room="scavo", kind="US", number=2302, area="C")
    assert err is False


def test_un_numero_tenuto_da_un_altro_si_rifiuta(client, node, whoever):
    whoever(ANNA)
    kept, _ = call(client, "next_unit_number", room="scavo", kind="US", area="B")
    assert kept["reservation"]["number"] == 2304
    whoever(CARLA)
    told, err = call(client, "create_unit", room="scavo", kind="US", number=2304, area="B")
    assert err is True and "somebody else" in told["said"]


def test_describe_unit_porta_i_termini_del_vocabolario(client, node, whoever):
    whoever(CARLA)
    told, err = call(client, "describe_unit", room="scavo", unit="2301", area="B",
                     color="grigio", texture="clayey", description="loose and moist")
    assert err is False and told["risk"] == "normal"
    assert "colour grey" in told["readback"]["en"]
    assert "colore grigio" in told["readback"]["it"]
    confirm(client, told["proposed"])
    props = [n for n in nodes_of(node).values() if n.get("node_type") == "property"
             and n["data"].get("property_type") == "color"]
    assert props and props[0]["description"].startswith("https://w3id.org/extendedmatrix/")
    assert nodes_of(node)["u2301"]["description"] == "loose and moist"


def test_un_termine_fuori_vocabolario_si_rifiuta_coi_termini_che_ci_sono(
        client, node, whoever):
    whoever(CARLA)
    told, err = call(client, "describe_unit", room="scavo", unit="2301", area="B",
                     color="fucsia fluorescente")
    assert err is True and "not a term" in told["said"] and "grey" in told["said"]


def test_un_numero_in_due_aree_chiede_l_area(client, node, whoever):
    whoever(CARLA)
    told, err = call(client, "describe_unit", room="scavo", unit="US 2301",
                     description="x")
    assert err is True and "say the area" in told["said"]


def test_riscrivere_una_descrizione_diventa_delicato(client, node, whoever):
    whoever(CARLA)
    told, err = call(client, "describe_unit", room="scavo", unit="2303",
                     description="reddish brown sandy clay")
    assert err is False and told["risk"] == "delicate"
    assert told["before"]["description"] == "dark grey silty sand"


# ─────────────────────────── le operazioni delicate ──────────────────────────

def test_remove_relation_e_delicata_e_la_voce_non_la_conferma(client, node, whoever):
    whoever(CARLA)
    told, err = call(client, "remove_relation", room="scavo", unit="2301", area="B",
                     relation="overlies", other="2302", other_area="B")
    assert err is False and told["risk"] == "delicate"
    body, _ = confirm(client, told["proposed"], gesture="voice")
    assert "explicit gesture" in body["error"]["message"]
    body, _ = confirm(client, told["proposed"])
    assert "explicit gesture" in body["error"]["message"]
    # la proposta rifiutata resta lì, confermabile col gesto giusto
    assert len(node["proposals"].waiting("scavo")) == 1
    assert any(e["id"] == "u2301__overlies__u2302" and "removed" not in json.dumps(e)
               for e in edges_of(node))
    done, _ = confirm(client, told["proposed"], gesture="touch")
    assert done["applied"] == 1


def test_anche_in_rest_la_delicata_chiede_il_gesto(client, node, whoever):
    whoever(CARLA)
    told, _ = call(client, "correct_value", room="scavo", unit="2303",
                   field="interpretation", value="a dump of building debris")
    assert told["risk"] == "delicate"
    assert told["readback"]["en"].endswith("from «a levelling deposit» to "
                                           "«a dump of building debris».")
    refused = client.post(f"/v1/rooms/scavo/proposals/{told['proposed']}",
                          json={"action": "confirm", "gesture": "voice"}, headers=HEAD)
    assert refused.status_code == 409
    listed = client.get("/v1/rooms/scavo/proposals", headers=HEAD).json()
    assert listed["proposals"][0]["risk"] == "delicate"
    assert listed["proposals"][0]["tool"] == "correct_value"
    ok = client.post(f"/v1/rooms/scavo/proposals/{told['proposed']}",
                     json={"action": "confirm", "gesture": "click"}, headers=HEAD)
    assert ok.status_code == 200 and ok.json()["applied"] == 1
    assert nodes_of(node)["p1"]["description"] == "a dump of building debris"


def test_con_la_scrittura_diretta_accesa_le_delicate_restano_proposte(
        client, node, whoever):
    whoever(ANNA)
    client.put("/v1/rooms/scavo/mcp", json={"direct": True}, headers=HEAD)
    whoever(CARLA)
    told, _ = call(client, "apply_operations", room="scavo",
                   operations=[{"op": "remove_edge", "id": "u2301__overlies__u2302"}])
    assert told["applied"] == 0 and told["risk"] == "delicate"
    assert "never written directly" in told["said"]
    told, _ = call(client, "apply_operations", room="scavo",
                   operations=[{"op": "update_field", "node_id": "u2303",
                                "field": "description", "value": "altro"}])
    assert told["applied"] == 0
    assert nodes_of(node)["u2303"]["description"] == "dark grey silty sand"
    # e anche uno strumento di famiglia propone, con la diretta accesa
    told, _ = call(client, "add_relation", room="scavo", unit="2302", area="B",
                   relation="is_cut_by", other="2401")
    assert told["applied"] is False and told["proposed"]


def test_propose_operations_generica_dice_il_rischio(client, node, whoever):
    whoever(CARLA)
    told, _ = call(client, "propose_operations", room="scavo",
                   operations=[{"op": "remove_node", "id": "u2401"}])
    assert told["risk"] == "delicate"
    body, _ = confirm(client, told["proposed"])
    assert "explicit gesture" in body["error"]["message"]


def test_delete_unit_toglie_archi_e_proprieta(client, node, whoever):
    whoever(CARLA)
    told, _ = call(client, "delete_unit", room="scavo", unit="2303")
    assert told["risk"] == "delicate"
    ops = node["proposals"].waiting("scavo")[0]["ops"]
    verbs = [o["op"] for o in ops]
    assert verbs.count("remove_node") == 2 and "remove_edge" in verbs


# ─────────────────────────────── i controlli ─────────────────────────────────

def test_un_rapporto_che_c_e_gia_non_si_propone(client, node, whoever):
    whoever(CARLA)
    told, err = call(client, "add_relation", room="scavo", unit="2301", area="B",
                     relation="overlies", other="2302", other_area="B")
    assert err is True and "already recorded" in told["said"]
    told, err = call(client, "add_relation", room="scavo", unit="2302", area="B",
                     relation="is_overlain_by", other="2301", other_area="B")
    assert err is True     # lo stesso arco detto al contrario


def test_un_unita_che_non_c_e_si_dice(client, node, whoever):
    whoever(CARLA)
    told, err = call(client, "add_relation", room="scavo", unit="9999",
                     relation="overlies", other="2302", other_area="B")
    assert err is True and "no unit 9999" in told["said"]


def test_il_rapporto_al_contrario_scrive_l_arco_giusto(client, node, whoever):
    whoever(CARLA)
    told, _ = call(client, "add_relation", room="scavo", unit="2302", area="B",
                   relation="is_cut_by", other="2401")
    op = node["proposals"].waiting("scavo")[0]["ops"][0]
    assert (op["edge_type"], op["source"], op["target"]) == ("cuts", "u2401", "u2302")
    assert op["id"] == "u2401__cuts__u2302"
    assert told["readback"]["it"] == "US 2302 — B tagliato da US 2401 — C."


def test_allegare_un_file_che_non_e_nel_bucket_si_rifiuta(client, node, whoever):
    whoever(CARLA)
    told, err = call(client, "attach_file", room="scavo", unit="2401", object=REC)
    assert err is True and "deposit it first" in told["said"]


def test_allegare_un_file_depositato_qui(client, node, whoever, monkeypatch):
    from app import assets, asset_homes

    class Store:
        def head(self, ref):
            return {"ref": ref, "size": 3} if ref == REC else None

    class Homes:
        def home(self, ref):
            return "scavo"

        def homes(self, ref):
            return {"scavo": [CARLA]}

    monkeypatch.setattr(assets, "ASSET_STORE", Store())
    monkeypatch.setattr(asset_homes, "ASSET_HOMES", Homes())
    whoever(CARLA)
    told, err = call(client, "attach_file", room="scavo", unit="2401", object=REC,
                     label="northern section")
    assert err is False
    assert told["readback"]["en"] == f"Attach {REC[:19]}… to US 2401: northern section."
    confirm(client, told["proposed"])
    told, err = call(client, "attach_file", room="scavo", unit="2401", object=REC)
    assert err is True and "already attached" in told["said"]


def test_un_lettore_non_propone_con_gli_strumenti(client, node, whoever):
    whoever(BRUNO)
    body, _ = call(client, "create_unit", room="scavo", kind="US", number=5)
    assert "editor" in body["error"]["message"]
    told, err = call(client, "query_units", room="scavo", area="B")
    assert err is False and told["count"] == 3


# ──────────────────────────────── source ─────────────────────────────────────

def test_la_proposta_porta_source_e_la_conferma_lo_scrive_nel_registro(
        client, node, whoever, monkeypatch):
    from app import mcp as mcp_module
    seen = {}
    real = mcp_module.apply_now

    async def spy(room, ops, **kw):
        seen["ops"] = [dict(o) for o in ops]
        return await real(room, ops, **kw)

    monkeypatch.setattr(mcp_module, "apply_now", spy)
    whoever(CARLA)
    source = {"object": REC, "start": 12.5, "end": 15.0, "transcript_version": "v1",
              "engine": "arc-asr", "path": "llm", "phrase": "A21"}
    told, _ = call(client, "interpret_unit", room="scavo", unit="2401",
                   interpretation="a probable roof collapse", source=source,
                   model="ministral-3:8b")
    waiting = node["proposals"].waiting("scavo")[0]
    assert waiting["source"]["object"] == REC and waiting["source"]["phrase_known"] is True
    assert waiting["source"]["engine_listed"] is False
    confirm(client, told["proposed"], gesture="voice")
    op = seen["ops"][0]
    assert op["via"] == "mcp" and op["model"] == "ministral-3:8b"
    # la provenienza ha una parola sua: `source`, su un'operazione, è di un arco
    assert op["provenance"]["start"] == 12.5 and op["provenance"]["path"] == "llm"
    assert op["tool"] == "interpret_unit" and op["confirmed_with"] == "voice"
    # …e la registrazione ritrova quello che ha prodotto
    found, err = call(client, "operations_from_recording", room="scavo", object=REC)
    assert err is False and len(found["operations"]) == 2
    found, _ = call(client, "operations_from_recording", room="scavo", object=REC,
                    transcript_version="v2")
    assert found["operations"] == []


def test_un_source_storto_si_rifiuta(client, node, whoever):
    whoever(CARLA)
    body, _ = call(client, "propose_operations", room="scavo",
                   operations=[{"op": "add_node", "id": "x", "node": {"id": "x"}}],
                   source={"object": "non-un-digest"})
    assert "digest" in body["error"]["message"]
    body, _ = call(client, "propose_operations", room="scavo",
                   operations=[{"op": "add_node", "id": "x", "node": {"id": "x"}}],
                   source={"object": REC, "start": 9, "end": 3})
    assert "after" in body["error"]["message"]
    body, _ = call(client, "propose_operations", room="scavo",
                   operations=[{"op": "add_node", "id": "x", "node": {"id": "x"}}],
                   source={"path": "telepatia"})
    assert "rules or llm" in body["error"]["message"]


# ───────────────────────────── letture e annulla ─────────────────────────────

def test_open_unit_rilegge_la_scheda(client, node, whoever):
    whoever(BRUNO)
    told, err = call(client, "open_unit", room="scavo", unit="2301", area="B", lang="it")
    assert err is False
    assert told["unit"]["relations"][0]["other"] == "US 2302 — B"
    assert "copre US 2302" in told["readback"]


def test_missing_fields_dice_che_cosa_manca(client, node, whoever):
    whoever(BRUNO)
    told, _ = call(client, "missing_fields", room="scavo", unit="2303")
    fields = {m["field"] for m in told["missing"]}
    assert "color" in fields and "interpretation" not in fields
    assert "description" not in fields and "relations" in fields


def test_annulla_butta_la_tua_ultima_proposta(client, node, whoever):
    whoever(CARLA)
    call(client, "create_unit", room="scavo", kind="US", number=7000)
    told, _ = call(client, "create_unit", room="scavo", kind="US", number=7001)
    gone, err = call(client, "cancel_last_proposal", room="scavo")
    assert err is False and gone["discarded"] == told["proposed"]
    assert "7001" in gone["readback"]
    assert len(node["proposals"].waiting("scavo")) == 1


# ─────────────────────────── il conto dell'uso diretto ───────────────────────

def test_un_uso_diretto_si_conta_solo_per_un_modello_dell_elenco(
        client, node, whoever, monkeypatch, tmp_path):
    from app import switchboard
    listed = tmp_path / "models.yaml"
    listed.write_text("models:\n  - id: arc-asr\n    roles: [transcription]\n"
                      "    runs_at: partner\n", encoding="utf-8")
    monkeypatch.setenv("EM_MODELS_FILE", str(listed))
    monkeypatch.setattr(switchboard, "LEDGER",
                        switchboard.Ledger(switchboard.InMemoryUsageStore()))
    whoever(CARLA)
    ok = client.post("/v1/ask/usage", json={"model": "arc-asr", "role": "transcription",
                                            "seconds": 42.5, "room": "scavo"},
                     headers=HEAD)
    assert ok.status_code == 200, ok.text
    assert ok.json()["counted"]["seconds"] == 42.5 and ok.json()["sovereign"] is False
    rows = client.get("/v1/ask/usage", headers=HEAD).json()["rows"]
    assert rows[0]["person"] == CARLA and rows[0]["model"] == "arc-asr"
    bad = client.post("/v1/ask/usage", json={"model": "whisper-qualunque",
                                             "role": "transcription", "seconds": 3},
                      headers=HEAD)
    assert bad.status_code == 400 and "not on this node's list" in bad.json()["detail"]
