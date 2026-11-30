"""La superficie MCP del nodo: chi entra, che cosa vede, e che cosa succede
quando prova a scrivere.

Le regole difese qui sono di E.D., 30 novembre 2026: si entra **col token
della persona**; si vedono **le stanze dove quella persona ha un ruolo**; le
scritture **nascono come proposte** da confermare, e la scrittura diretta si
accende per stanza da chi la gestisce; ogni operazione passa da
`room.apply` attraverso `apply_from_connector`, porta `via: mcp` e il modello
dichiarato, e **l'autore lo mette il server dal token**.

La prova che conta più di tutte è l'ultima della prima sezione: una proposta
non cambia il documento. Una superficie che «propone» scrivendo sarebbe un
inganno con una bella parola davanti.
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
FUORI = "0000-0001-5109-3700"    # the same iD, used where nobody has a role
HEAD = {"Authorization": "Bearer t"}


def document(room_id: str) -> dict:
    return {"header": {"format": "em.json", "version": "1.0",
                       "visibility": "restricted", "owner": ANNA},
            "graphs": {room_id: {"graph_id": room_id, "name": room_id,
                                 "nodes": [], "edges": []}},
            "active_graph_id": room_id}


@pytest.fixture()
def node(monkeypatch):
    store = InMemorySnapshotStore()
    store.put("scavo", document("scavo"))
    store.put("altrui", document("altrui"))
    acls = InMemoryAclStore()
    acls.put("scavo", Acl(owner=ANNA,
                          members={CARLA: "editor", BRUNO: "viewer"}).as_dict())
    acls.put("altrui", Acl(owner="0000-0002-5065-7970", members={}).as_dict())
    monkeypatch.setattr(ws_module, "SNAPSHOT_STORE", store)
    monkeypatch.setattr(ws_module, "ROOMS", RoomRegistry(store))
    monkeypatch.setattr(ws_module, "ACL_STORE", acls)
    fresh = proposals_module.Proposals(proposals_module.InMemoryProposalStore())
    monkeypatch.setattr(proposals_module, "PROPOSALS", fresh)
    return {"store": store, "proposals": fresh}


@pytest.fixture()
def whoever(monkeypatch):
    from app import main as main_module

    class Enforcing:
        enforcing = True

        def describe(self):
            return "keycloak"

    for holder in {id(ws_module.authenticator): ws_module.authenticator,
                   id(main_module.authenticator): main_module.authenticator}.values():
        monkeypatch.setattr(holder, "settings", Enforcing())

    def be(orcid):
        claims = {"orcid": orcid} if orcid else {}
        for holder in {id(ws_module.authenticator): ws_module.authenticator,
                       id(main_module.authenticator): main_module.authenticator}.values():
            monkeypatch.setattr(holder, "verify", lambda token: claims)
            monkeypatch.setattr(holder, "require_token", lambda request: claims)
    return be


@pytest.fixture()
def client():
    from app import main as main_module

    return TestClient(main_module.app)


def rpc(client, method, params=None, rid=1):
    body = {"jsonrpc": "2.0", "method": method}
    if rid is not None:
        body["id"] = rid
    if params is not None:
        body["params"] = params
    return client.post("/v1/mcp", json=body, headers=HEAD)


def call(client, name, **args):
    answer = rpc(client, "tools/call", {"name": name, "arguments": args})
    assert answer.status_code == 200, answer.text
    body = answer.json()
    if "error" in body:
        return body
    return json.loads(body["result"]["content"][0]["text"])


# ───────────────────────────── chi entra, che cosa vede ──────────────────────

def test_initialize_dice_nome_versione_e_capacita(client, node, whoever):
    whoever(ANNA)
    told = rpc(client, "initialize").json()["result"]
    assert told["serverInfo"]["name"] == "stratigraph-server"
    assert told["serverInfo"]["version"]
    assert set(told["capabilities"]) == {"resources", "tools"}
    assert "ORCID" in told["instructions"]


def test_un_metodo_che_non_esiste_e_un_errore_jsonrpc(client, node, whoever):
    whoever(ANNA)
    body = rpc(client, "stanze/cancella").json()
    assert body["error"]["code"] == -32601
    assert "stanze/cancella" in body["error"]["message"]


def test_una_notifica_non_riceve_risposta(client, node, whoever):
    whoever(ANNA)
    answer = rpc(client, "notifications/initialized", rid=None)
    assert answer.status_code == 202


def test_le_risorse_sono_solo_le_stanze_dove_si_ha_un_ruolo(client, node, whoever):
    whoever(CARLA)
    uris = [r["uri"] for r in rpc(client, "resources/list").json()["result"]["resources"]]
    assert "em://rooms/scavo/document" in uris
    assert not [u for u in uris if "altrui" in u]


def test_una_stanza_altrui_non_si_legge_e_non_si_apre(client, node, whoever):
    whoever(CARLA)
    body = rpc(client, "resources/read",
               {"uri": "em://rooms/altrui/document"}).json()
    assert "error" in body
    assert "altrui" in body["error"]["message"]


def test_il_nodo_si_descrive_come_risorsa(client, node, whoever):
    whoever(ANNA)
    body = rpc(client, "resources/read", {"uri": "em://node"}).json()
    told = json.loads(body["result"]["contents"][0]["text"])
    assert "kind" in told and "model_roles" in told


def test_gli_strumenti_dichiarano_quello_che_fanno(client, node, whoever):
    whoever(ANNA)
    tools = {x["name"]: x for x in rpc(client, "tools/list").json()["result"]["tools"]}
    assert "propose_operations" in tools and "apply_operations" in tools
    assert "does NOT change the study" in tools["propose_operations"]["description"]


# ───────────────────────── le scritture nascono proposte ─────────────────────

OP = {"op": "add_node", "id": "US1", "node_type": "US", "name": "US1"}


def test_una_proposta_non_cambia_il_documento(client, node, whoever):
    whoever(CARLA)
    told = call(client, "propose_operations", room="scavo", operations=[OP],
                model="mistral-small:24b")
    assert told["applied"] is False and told["proposed"]
    doc = node["store"].get("scavo")
    assert doc["graphs"]["scavo"]["nodes"] == []
    assert len(node["proposals"].waiting("scavo")) == 1


def test_la_proposta_confermata_si_scrive_con_via_mcp_e_il_modello(client, node, whoever):
    whoever(CARLA)
    pid = call(client, "propose_operations", room="scavo", operations=[OP],
               model="mistral-small:24b")["proposed"]
    told = call(client, "confirm_proposal", room="scavo", proposal=pid)
    assert told["applied"] == 1
    nodi = node["store"].get("scavo")["graphs"]["scavo"]["nodes"]
    assert [n["id"] for n in nodi] == ["US1"]
    assert node["proposals"].waiting("scavo") == []


def test_l_autore_lo_mette_il_server_e_non_il_cliente(client, node, whoever):
    """Un autore che nessuno ha verificato non è un autore: il cliente ne
    dichiara uno falso e l'operazione registrata porta quello del token."""
    whoever(CARLA)
    bugiardo = dict(OP, author="0000-0000-0000-0000")
    pid = call(client, "propose_operations", room="scavo",
               operations=[bugiardo], model="mistral-small:24b")["proposed"]
    call(client, "confirm_proposal", room="scavo", proposal=pid)
    nodo = node["store"].get("scavo")["graphs"]["scavo"]["nodes"][0]
    assert nodo["data"]["created_by"] == CARLA
    assert "0000-0000-0000-0000" not in json.dumps(node["store"].get("scavo"))


def test_l_operazione_porta_via_mcp_e_il_modello(client, node, whoever, monkeypatch):
    """Le due annotazioni (nota di design §2) viaggiano con l'operazione fino
    all'arbitro: misurate dove passano, non dove si spera che restino."""
    from app import mcp as mcp_module

    visto = {}
    vero = mcp_module.apply_now

    async def spiato(room, ops, **kw):
        visto["ops"] = [dict(o) for o in ops]
        visto["who"] = kw.get("who")
        return await vero(room, ops, **kw)

    monkeypatch.setattr(mcp_module, "apply_now", spiato)
    whoever(CARLA)
    pid = call(client, "propose_operations", room="scavo", operations=[OP],
               model="mistral-small:24b")["proposed"]
    call(client, "confirm_proposal", room="scavo", proposal=pid)
    assert visto["ops"][0]["via"] == "mcp"
    assert visto["ops"][0]["model"] == "mistral-small:24b"
    assert visto["who"] == CARLA


def test_un_operazione_che_la_stanza_non_conosce_si_rifiuta(client, node, whoever):
    whoever(CARLA)
    body = call(client, "propose_operations", room="scavo",
                operations=[{"op": "cancella_tutto"}])
    assert "error" in body and "cancella_tutto" in body["error"]["message"]


def test_un_lettore_non_propone(client, node, whoever):
    whoever(BRUNO)
    body = call(client, "propose_operations", room="scavo", operations=[OP])
    assert "error" in body and "editor" in body["error"]["message"]


def test_senza_scrittura_diretta_apply_dice_che_cosa_fare(client, node, whoever):
    whoever(CARLA)
    told = call(client, "apply_operations", room="scavo", operations=[OP])
    assert told["applied"] == 0
    assert "propose_operations" in told["said"]
    assert node["store"].get("scavo")["graphs"]["scavo"]["nodes"] == []


def test_con_la_scrittura_diretta_accesa_si_scrive_subito(client, node, whoever):
    whoever(ANNA)
    acceso = client.put("/v1/rooms/scavo/mcp", json={"direct": True}, headers=HEAD)
    assert acceso.status_code == 200 and acceso.json()["direct"] is True
    whoever(CARLA)
    told = call(client, "apply_operations", room="scavo", operations=[OP])
    assert told["applied"] == 1
    assert node["store"].get("scavo")["graphs"]["scavo"]["nodes"]


def test_la_scrittura_diretta_la_accende_chi_amministra_la_stanza(client, node, whoever):
    whoever(CARLA)
    refused = client.put("/v1/rooms/scavo/mcp", json={"direct": True}, headers=HEAD)
    assert refused.status_code == 403
    assert "admin or owner" in refused.json()["detail"]


# ─────────────────────── e le stesse proposte fuori dall'MCP ─────────────────

def test_le_proposte_si_vedono_e_si_confermano_anche_in_REST(client, node, whoever):
    whoever(CARLA)
    pid = call(client, "propose_operations", room="scavo", operations=[OP],
               model="mistral-small:24b")["proposed"]
    listed = client.get("/v1/rooms/scavo/proposals", headers=HEAD).json()
    assert [p["id"] for p in listed["proposals"]] == [pid]
    assert listed["proposals"][0]["model"] == "mistral-small:24b"
    assert listed["direct"] is False
    done = client.post(f"/v1/rooms/scavo/proposals/{pid}",
                       json={"action": "confirm"}, headers=HEAD)
    assert done.status_code == 200 and done.json()["applied"] == 1


def test_una_proposta_buttata_non_si_scrive(client, node, whoever):
    whoever(CARLA)
    pid = call(client, "propose_operations", room="scavo", operations=[OP])["proposed"]
    client.post(f"/v1/rooms/scavo/proposals/{pid}", json={"action": "discard"},
                headers=HEAD)
    assert node["store"].get("scavo")["graphs"]["scavo"]["nodes"] == []
    di_nuovo = client.post(f"/v1/rooms/scavo/proposals/{pid}",
                           json={"action": "confirm"}, headers=HEAD)
    assert di_nuovo.status_code == 404


def test_una_proposta_scaduta_non_si_conferma(node):
    import time
    fresh = node["proposals"]
    made = fresh.add("scavo", ops=[OP], person=CARLA)
    record = fresh.store.get("scavo")
    record["items"][made["id"]]["expires"] = time.time() - 1
    fresh.store.put("scavo", record)
    assert fresh.waiting("scavo") == []
    with pytest.raises(proposals_module.ProposalError):
        fresh.take("scavo", made["id"])


def test_un_lettore_vede_le_proposte_e_non_le_conferma(client, node, whoever):
    whoever(CARLA)
    pid = call(client, "propose_operations", room="scavo", operations=[OP])["proposed"]
    whoever(BRUNO)
    assert client.get("/v1/rooms/scavo/proposals", headers=HEAD).status_code == 200
    refused = client.post(f"/v1/rooms/scavo/proposals/{pid}",
                          json={"action": "confirm"}, headers=HEAD)
    assert refused.status_code == 403
