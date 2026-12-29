"""`POST /v1/rooms/{id}/documents/{doc}/placement` — la collocazione dichiarata
promuove il documento a RM (MICRO del 29 dic 2026).

Decisioni di E.D. (26 dic, 23:05; 27 dic, 00:12): se metrica e posizione sono
sbagliate il modello non si mostra, resta documento; in un sistema non
georiferito si lavora in locale, con scala e orizzontamento misurati; una
collocazione a mano vale come misura (`prior`) quando chi colloca dichiara su
che cosa si è appoggiato, e quelle parole si conservano; un RM ricollocato senza
le componenti che servono resta nel grafo con i suoi legami e smette di
mostrarsi.

Il giudice è `s3dgraphy.api.space_admission`: qui si misura la PORTA — che chiede
a lui, che scrive quello che la libreria risponde, che non scrive niente quando
deve tacere. I casi del giudice sono quelli del file condiviso di MICRO-COL1
(`tests/fixtures/space-admission-parity.json`, copiato tale e quale da
s3Dgraphy `990702b7`): la porta deve rispondere come lui.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

pytest.importorskip("fastapi", reason="needs the [dev] extra")
s3d = pytest.importorskip("s3dgraphy", reason="s3dgraphy not importable")

import s3dgraphy.api as em                                 # noqa: E402
from fastapi.testclient import TestClient                  # noqa: E402

if not hasattr(em, "space_admission"):                     # pragma: no cover
    pytest.skip("s3dgraphy without the judge (MICRO-COL1, dev247)",
                allow_module_level=True)

from s3dgraphy.photogrammetry.delta import rm_id_for       # noqa: E402

from app import main as main_module                        # noqa: E402
from app import placement as pl                            # noqa: E402
from app import ws as ws_module                            # noqa: E402
from app.access import Acl, InMemoryAclStore               # noqa: E402
from app.main import app                                   # noqa: E402
from app.rooms import RoomRegistry                         # noqa: E402
from app.store import InMemorySnapshotStore                # noqa: E402

ANNA = "0000-0002-1825-0097"     # owner
CARLA = "0000-0003-1415-9265"    # editor
BRUNO = "0000-0001-5109-3700"    # viewer
ROOM = "podere"
DOC = "doc.serie42"
GLB = "model.4902d64e27f8"
HEAD = {"Authorization": "Bearer t"}
PARITY = Path(__file__).parent / "fixtures" / "space-admission-parity.json"

MEASURED_LOCAL = {
    "scale": {"origin": "prior", "sensor": "measured_distance"},
    "levelling": {"origin": "prior", "sensor": "imu_gravity"},
    "orientation": {"origin": "arbitrary"},
    "position": {"origin": "arbitrary"},
}
FOUR_PRIORS = {
    "scale": {"origin": "prior", "sensor": "measured_distance"},
    "levelling": {"origin": "prior", "sensor": "imu_gravity"},
    "orientation": {"origin": "prior", "sensor": "compass"},
    "position": {"origin": "prior", "sensor": "gnss"},
}


def podere(georeferenced: bool = False) -> dict:
    """La forma della stanza `podere-sette-2026` dopo il 25 dic: il documento
    della campagna «Serie US 42» col suo glb, US42 che lo documenta, nessun RM,
    nessuna epoca, nessuna trasformazione."""
    geo = {"shift_x": 0.0, "shift_y": 0.0, "shift_z": 0.0}
    if georeferenced:
        geo = {"epsg": 32633, "shift_x": 2355500.0, "shift_y": 4617500.0,
               "shift_z": 0.0}
    nodes = [
        {"id": "geo_g", "node_type": "geo_position", "name": "geo_position",
         "data": geo},
        {"id": "US42", "node_type": "US", "name": "US 42", "data": {}},
        # LA DATA DEL DOCUMENTO È UNA PROPRIETÀ (s3Dgraphy dev253, MICRO-PYA8),
        # non più `data.absolute_time_start`: con la forma vecchia la stanza la
        # converte quando si apre (allineamento alla dev253), e la prova «non
        # scrive» vedrebbe la conversione
        {"id": DOC, "node_type": "document", "name": "Serie US 42",
         "data": {"acquired": "2026-12-23T13:53:11Z"}},
        {"id": "DOC.date", "node_type": "property", "name": "absolute_time_start",
         "description": "2026-12-23",
         "data": {"property_type": "absolute_time_start", "value": "2026-12-23"}},
        {"id": GLB, "node_type": "resource", "name": "model.glb",
         "data": {"resource_type": "3d_model", "url": "asset/sha256:4902d64e"}},
        {"id": "survey", "node_type": "resource", "name": "Rilievo 2025",
         "data": {"resource_type": "3d_model"}},
    ]
    edges = [
        {"id": "e1", "source": DOC, "target": GLB,
         "edge_type": "has_linked_resource"},
        {"id": "e2", "source": "US42", "target": DOC,
         "edge_type": "has_documentation"},
        {"id": "e.date", "source": DOC, "target": "DOC.date",
         "edge_type": "has_property"},
    ]
    return room_document({"graph_id": ROOM, "name": ROOM, "nodes": nodes,
                          "edges": edges}, ROOM)


def room_document(section: dict, gid: str) -> dict:
    return {"header": {"format": "em.json", "version": "1.0",
                       "visibility": "restricted", "owner": ANNA},
            "graphs": {gid: section}, "active_graph_id": gid}


@pytest.fixture()
def room(monkeypatch):
    """Una stanza vera su uno store in memoria: «scritto» vuol dire tenuto."""
    kept = InMemorySnapshotStore()
    acls = InMemoryAclStore()
    acls.put(ROOM, Acl(owner=ANNA,
                       members={CARLA: "editor", BRUNO: "viewer"}).as_dict())
    monkeypatch.setattr(ws_module, "SNAPSHOT_STORE", kept)
    monkeypatch.setattr(ws_module, "ROOMS", RoomRegistry(kept))
    monkeypatch.setattr(ws_module, "ACL_STORE", acls)

    class Enforcing:
        enforcing = True

        def describe(self):
            return "keycloak"

    monkeypatch.setattr(ws_module.authenticator, "settings", Enforcing())
    monkeypatch.setattr(main_module.authenticator, "settings", Enforcing())

    def be(orcid):
        claims = {"orcid": orcid} if orcid else {}
        monkeypatch.setattr(ws_module.authenticator, "verify", lambda t: claims)
        monkeypatch.setattr(ws_module.authenticator, "require_token",
                            lambda request: claims)
        monkeypatch.setattr(main_module.authenticator, "require_token",
                            lambda request: claims)

    def seat(document: dict) -> None:
        kept.put(ROOM, document)
        monkeypatch.setattr(ws_module, "ROOMS", RoomRegistry(kept))

    be(CARLA)
    seat(podere())
    return type("R", (), {"store": kept, "be": staticmethod(be),
                          "seat": staticmethod(seat)})


@pytest.fixture()
def client():
    return TestClient(app)


def place(client, components, *, doc=DOC, **more):
    body = {"components": components, **more}
    return client.post(f"/v1/rooms/{ROOM}/documents/{doc}/placement",
                       json=body, headers=HEAD)


def section(store) -> dict:
    return store.get(ROOM)["graphs"][ROOM]


def graph_of(store):
    return pl.live_graph(store.get(ROOM), ROOM)


def ids(store) -> set:
    from s3dgraphy.crdt import live_nodes
    return {n["id"] for n in live_nodes(section(store))}


def live_edge_triples(store) -> set:
    from s3dgraphy.crdt import live_edges
    return {(e["source"], e["edge_type"], e["target"])
            for e in live_edges(section(store))}


# ── la promozione ────────────────────────────────────────────────────────────

def test_georiferito_quattro_misurate_nasce_l_rm_con_epoca_chi_e_quando(room, client):
    room.seat(podere(georeferenced=True))
    r = place(client, FOUR_PRIORS,
              transform={"translation": [2.0, 3.0, 0.5], "scale": 1.25})
    assert r.status_code == 201, r.text
    out = r.json()
    rm = rm_id_for(GLB)
    assert out["verdict"] == "admitted" and out["system"] == "georeferenced"
    assert out["placement"] == "placed" and out["placed"] is True
    assert out["shown"] and out["written"] and out["created"]
    assert out["rm_id"] == rm and out["epoch_id"]
    assert out["placed_by"] == CARLA and out["placed_at"]
    there = ids(room.store)
    assert {rm, out["transform_id"], out["epoch_id"]} <= there
    edges = live_edge_triples(room.store)
    assert (DOC, "has_representation_model", rm) in edges
    # gli archi delle unità sono quelli che scrive la libreria: con la dev247
    # `US → has_representation_model → RM`, che E.D. ha superato il 27 dic
    # alle 13:40 (la US si lega al modello, mai all'RM; arriva con COL3) —
    # questa porta non li aggiunge e non li toglie, e qui non si fissano
    assert (rm, "has_linked_resource", GLB) in edges
    assert (GLB, "has_registration_transform", out["transform_id"]) in edges
    assert (out["epoch_id"], "has_representation_model", rm) in edges
    g = graph_of(room.store)
    assert em.space_admission(g, rm)["verdict"] == "admitted"
    t = g.find_node_by_id(out["transform_id"])
    assert t.data["created_by"] == CARLA
    assert t.data["created_at"] == out["placed_at"]


def test_georiferito_scala_non_nota_rifiuta_coi_nomi_e_il_sistema_e_non_scrive(room, client):
    room.seat(podere(georeferenced=True))
    before = copy.deepcopy(section(room.store))
    said = {k: v for k, v in FOUR_PRIORS.items() if k != "scale"}
    r = place(client, said)
    assert r.status_code == 422, r.text
    detail = r.json()["detail"]
    assert detail["verdict"] == "refused"
    assert detail["system"] == "georeferenced" and detail["epsg"] == 32633
    assert [(m["component"], m["origin"]) for m in detail["missing"]] == [("scale", None)]
    assert "georeferenced" in detail["message"] and "scale" in detail["message"]
    assert detail["written"] is False and detail["rm_id"] is None
    # il documento resta un documento, dov'era
    assert section(room.store) == before


def test_locale_scala_e_orizzontamento_misurati_e_il_resto_arbitrario_dichiarato_passa(room, client):
    r = place(client, MEASURED_LOCAL)
    assert r.status_code == 201, r.text
    out = r.json()
    assert out["verdict"] == "admitted" and out["system"] == "local"
    assert out["placement"] == "local" and out["placed"] is False
    assert out["shown"] is True
    g = graph_of(room.store)
    assert em.space_admission(g, out["rm_id"])["placement"] == "local"
    assert g.find_node_by_id(out["rm_id"]).description == \
        "photogrammetric model in a local system"


def test_locale_rifiutato_quando_posizione_e_orientamento_non_sono_dichiarati(room, client):
    said = {k: MEASURED_LOCAL[k] for k in ("scale", "levelling")}
    r = place(client, said)
    assert r.status_code == 422, r.text
    detail = r.json()["detail"]
    assert detail["system"] == "local"
    assert sorted((m["component"], m["origin"]) for m in detail["missing"]) == \
        [("orientation", None), ("position", None)]
    assert "local" in detail["message"]
    assert rm_id_for(GLB) not in ids(room.store)


def test_locale_l_orizzontamento_arbitrario_non_basta(room, client):
    said = dict(MEASURED_LOCAL, levelling={"origin": "arbitrary"})
    r = place(client, said)
    assert r.status_code == 422
    assert [(m["component"], m["origin"]) for m in r.json()["detail"]["missing"]] == \
        [("levelling", "arbitrary")]


# ── le parole di chi colloca ─────────────────────────────────────────────────

def test_a_mano_prior_con_le_parole_conservate_e_rilette(room, client):
    room.seat(podere(georeferenced=True))
    said = {
        "scale": {"origin": "prior", "sensor": "measured_distance",
                  "how": "rotella fra le due paline, 2,00 m"},
        "levelling": {"origin": "prior", "rests": "known",
                      "how": "livella a bolla sul piano della US"},
        "orientation": {"origin": "prior", "rests": "model", "on": "survey",
                        "how": "i tre spigoli del muro"},
        "position": {"origin": "prior", "rests": "model", "on": "survey"},
    }
    r = place(client, said)
    assert r.status_code == 201, r.text
    out = r.json()
    words = out["words"]
    assert words == (
        "placed by hand · scale: prior (measured_distance): «rotella fra le "
        "due paline, 2,00 m»; levelling: prior — I know where it is: «livella "
        "a bolla sul piano della US»; orientation: prior — matches Rilievo "
        "2025 [survey], already placed: «i tre spigoli del muro»; position: "
        "prior — matches Rilievo 2025 [survey], already placed")
    t = graph_of(room.store).find_node_by_id(out["transform_id"])
    assert t.description == words                 # rilette dal grafo
    assert t.name == pl.TRANSFORM_NAME


def test_un_prior_senza_sensore_e_senza_parole_non_e_una_misura(room, client):
    said = dict(MEASURED_LOCAL, scale={"origin": "prior"})
    r = place(client, said)
    assert r.status_code == 422
    assert "rests on" in r.json()["detail"]
    said = dict(MEASURED_LOCAL, scale={"origin": "prior", "rests": "model"})
    assert place(client, said).status_code == 422
    said = dict(MEASURED_LOCAL, scale={"origin": "prior", "rests": "model",
                                       "on": "nessuno"})
    assert "not a node" in place(client, said).json()["detail"]
    assert rm_id_for(GLB) not in ids(room.store)


@pytest.mark.parametrize("component, bad", [
    ("scale", {"origin": "control"}),
    ("scale", {"origin": "measured"}),
    ("scale", {"origin": "arbitrary", "sensor": "lidar"}),
    ("scale", {"origin": "arbitrary", "rests": "known"}),
    ("scale", {"origin": "prior", "rests": "somewhere", "how": "x"}),
    ("scale", {"origin": "prior", "on": "survey", "how": "x"}),
])
def test_le_dichiarazioni_che_la_porta_non_accetta(room, client, component, bad):
    r = place(client, dict(MEASURED_LOCAL, **{component: bad}))
    assert r.status_code == 422


# ── ricollocare ──────────────────────────────────────────────────────────────

def test_ricollocare_non_eredita(room, client):
    first = place(client, MEASURED_LOCAL).json()
    said = {k: MEASURED_LOCAL[k] for k in ("levelling", "orientation", "position")}
    r = place(client, said)                       # la scala non è detta
    assert r.status_code == 409, r.text
    assert [(m["component"], m["origin"]) for m in r.json()["detail"]["missing"]] == \
        [("scale", None)]
    r = place(client, said, leaves_view=True)
    assert r.status_code == 200, r.text
    t = graph_of(room.store).find_node_by_id(r.json()["transform_id"])
    assert "scale_origin" not in t.data           # «non lo so», non la prior di prima
    assert r.json()["transform_id"] != first["transform_id"]


def test_rm_ricollocato_male_resta_nel_grafo_coi_legami_e_non_si_mostra(room, client):
    first = place(client, MEASURED_LOCAL).json()
    rm = first["rm_id"]
    before_nodes = ids(room.store)
    before_edges = live_edge_triples(room.store)
    said = dict(MEASURED_LOCAL, scale={"origin": "arbitrary"})
    # senza conferma: 409, e niente si scrive
    r = place(client, said)
    assert r.status_code == 409
    assert r.json()["detail"]["shown"] is True
    assert ids(room.store) == before_nodes
    r = place(client, said, leaves_view=True)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["verdict"] == "refused" and out["shown"] is False
    assert out["written"] is True and out["rm_id"] == rm
    # niente si cancella, niente si stacca: si aggiunge la trasformazione
    assert before_nodes <= ids(room.store)
    assert before_edges <= live_edge_triples(room.store)
    assert ids(room.store) - before_nodes == {out["transform_id"]}
    g = graph_of(room.store)
    seen = em.space_admission(g, rm)
    assert seen["verdict"] == "refused"
    assert seen["transform_id"] == out["transform_id"]
    # già fuori dallo Spazio: un altro rifiuto non ha niente da confermare
    worse = dict(said, levelling={"origin": "arbitrary"})
    r = place(client, worse)
    assert r.status_code == 200 and r.json()["shown"] is False, r.text
    # e si ricolloca bene: torna a mostrarsi, stesso RM, stessa epoca
    r = place(client, MEASURED_LOCAL)
    assert r.status_code == 200, r.text
    assert r.json()["rm_id"] == rm and r.json()["epoch_id"] == first["epoch_id"]
    # la stessa di prima, scelta di nuovo: una copia nata adesso, in vigore
    assert r.json()["chosen_again"] is True
    assert r.json()["transform_id"] == f"{rm}-registration-1"
    assert first["transform_id"] in ids(room.store)
    seen = em.space_admission(graph_of(room.store), rm)
    assert seen["verdict"] == "admitted"
    assert seen["transform_id"] == f"{rm}-registration-1"


def test_l_id_della_trasformazione_e_quello_della_libreria(room, client):
    """La copia della formula (`transform_id_for`) contro la libreria: se la
    libreria la cambia, questo diventa rosso prima che nodo e studio scrivano
    due trasformazioni per la stessa collocazione."""
    out = place(client, MEASURED_LOCAL,
                transform={"rotation": [[0, -1, 0], [1, 0, 0], [0, 0, 1]],
                           "translation": [1.5, -2.0, 0.25], "scale": 0.5}).json()
    t = graph_of(room.store).find_node_by_id(out["transform_id"])
    assert pl.transform_id_for(GLB, t) == out["transform_id"]


def test_la_stessa_collocazione_due_volte_e_un_rm_e_una_trasformazione(room, client):
    a = place(client, MEASURED_LOCAL).json()
    n = len(section(room.store)["nodes"])
    b = place(client, MEASURED_LOCAL)
    assert b.status_code == 200
    assert b.json()["rm_id"] == a["rm_id"]
    assert b.json()["transform_id"] == a["transform_id"]
    assert b.json()["chosen_again"] is False      # è già quella in vigore
    assert len(section(room.store)["nodes"]) == n


def test_un_rm_senza_registrazione_non_si_giudica_e_la_porta_non_lo_tocca(room, client):
    """TempluMare e la Basilica: RM collocati in Blender, nessuna trasformazione
    di registrazione. Il giudice risponde `unsaid`, e questa porta non scrive
    niente sopra di loro (non è una porta per quei modelli)."""
    doc = podere()
    s = doc["graphs"][ROOM]
    s["nodes"].append({"id": "rm.blender", "node_type": "representation_model",
                       "name": "US 7", "data": {"transform": {"position": [1, 2, 3]}}})
    s["edges"].append({"id": "e9", "source": "rm.blender", "target": "survey",
                       "edge_type": "has_linked_resource"})
    room.seat(doc)
    place(client, MEASURED_LOCAL)
    g = graph_of(room.store)
    assert em.space_admission(g, "rm.blender")["verdict"] == "unsaid"
    node = next(n for n in section(room.store)["nodes"] if n["id"] == "rm.blender")
    assert node["data"]["transform"] == {"position": [1, 2, 3]}


# ── la porta ─────────────────────────────────────────────────────────────────

def test_chi_puo(room, client):
    room.be(BRUNO)
    assert place(client, MEASURED_LOCAL).status_code == 403
    room.be(None)
    assert place(client, MEASURED_LOCAL).status_code in (401, 403)


def test_un_documento_che_non_c_e_o_che_non_e_un_documento(room, client):
    assert place(client, MEASURED_LOCAL, doc="nessuno").status_code == 404
    assert place(client, MEASURED_LOCAL, doc="US42").status_code == 404


def test_due_modelli_nel_documento_chiede_quale(room, client):
    doc = podere()
    doc["graphs"][ROOM]["edges"].append(
        {"id": "e3", "source": DOC, "target": "survey",
         "edge_type": "has_linked_resource"})
    room.seat(doc)
    r = place(client, MEASURED_LOCAL)
    assert r.status_code == 422 and "model_id" in r.json()["detail"]
    r = place(client, MEASURED_LOCAL, model_id=GLB)
    assert r.status_code == 201 and r.json()["rm_id"] == rm_id_for(GLB)


# ── il file di casi condiviso (MICRO-COL1) ───────────────────────────────────

def _new_placement_cases():
    cases = json.loads(PARITY.read_text())["cases"]
    return [c for c in cases if "transform" in c["ask"]]


@pytest.mark.parametrize("case", _new_placement_cases(), ids=lambda c: c["name"])
def test_la_porta_risponde_come_il_giudice_sui_casi_condivisi(room, client, case):
    """Ogni collocazione nuova del file condiviso, passata dalla porta: la
    stessa risposta del giudice. `control` resta del motore: quei casi la porta
    li rifiuta prima (422 di forma), come la porta della fotogrammetria."""
    ask = case["ask"]["transform"]
    sensors = ask.get("sensors") or {}
    said = {}
    for c in ("scale", "levelling", "orientation", "position"):
        origin = ask.get(f"{c}_origin")
        if origin is None:
            continue
        x = {"origin": origin}
        if c in sensors:
            x["sensor"] = sensors[c]
        elif origin == "prior":
            x["how"] = "misurato a mano"          # la regola delle parole
        said[c] = x
    gid = next(iter(case["graph"]["graphs"]))
    doc = copy.deepcopy(case["graph"])
    doc["header"].update({"visibility": "restricted", "owner": ANNA})
    doc["graphs"] = {ROOM: {**doc["graphs"][gid], "graph_id": ROOM, "name": ROOM}}
    doc["active_graph_id"] = ROOM
    room.seat(doc)
    r = place(client, said, doc="doc", model_id="glb")
    if any(x["origin"] == "control" for x in said.values()):
        assert r.status_code == 422
        return
    exp = case["expect"]
    body = r.json() if r.status_code < 300 else r.json()["detail"]
    assert body["verdict"] == exp["verdict"], r.text
    assert body["system"] == exp["system"]
    assert body["state"] == exp["state"]
    assert body["placement"] == exp["placement"]
    assert [[m["component"], m["origin"]] for m in body["missing"]] == exp["missing"]
    assert [s["code"] for s in body["signals"]] == \
        [s if isinstance(s, str) else s.get("code") for s in exp["signals"]]
    assert r.status_code == (201 if exp["verdict"] == "admitted" else 422)
