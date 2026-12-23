"""`POST /v1/projections` — una traccia disegnata su una foto diventa una proposta.

Quello che si misura qui è la metà del SERVER: la porta, chi può aprirla, il
piano che nasce dalla stanza, l'indice che sopravvive a un riavvio. Il calcolo
vero ha la sua suite nella libreria, e le prove che hanno bisogno di lei si
saltano da sole dove non c'è — che è anche il caso di un nodo vero finché
`em-mask-projection` non sarà pubblicata.

Due regole della libreria contano più di tutte, e qui si guarda che il nodo non
le tradisca nel tradurre la richiesta in un piano:

* **una maschera vuota è un voto contrario**: una foto che nessuno ha guardato
  deve restare fuori da `masks`, perché tacere non è dire di no;
* una maschera **disegnata dal modello** vota solo dopo che una persona l'ha
  tenuta o corretta — e allora torna indietro come maschera di una persona.
"""

from __future__ import annotations

import json
import pathlib
import time

import pytest

pytest.importorskip("fastapi", reason="needs the [dev] extra")
pytest.importorskip("s3dgraphy", reason="s3dgraphy not importable")

from fastapi.testclient import TestClient  # noqa: E402

from app import projection as pj  # noqa: E402
from app.assets import ASSET_STORE  # noqa: E402
from app.main import app  # noqa: E402

client = TestClient(app)

LIBRERIA = pytest.mark.skipif(
    pj.missing_library() is not None,
    reason="em-mask-projection is not installed here (it is not published yet)")


@pytest.fixture(autouse=True)
def live_loop():
    with client:
        yield


# ── una stanza con due foto e una traccia ────────────────────────────────────

def _foto(nome: str, blob: bytes) -> dict:
    info = ASSET_STORE.put(blob, "image/jpeg")
    return {"id": f"res.{nome}", "node_type": "resource", "name": nome,
            "data": {"checksum": info["ref"], "media_type": "image/jpeg"}}


def _documento(punti=None, foto=("IMG_0001.JPG", "IMG_0002.JPG")) -> dict:
    nodes = [{"id": "US1337", "node_type": "US", "name": "US 1337"}]
    edges = []
    for nome in foto:
        nodes.append(_foto(nome, f"pixels-{nome}".encode()))
    nodes.append({"id": "traccia", "node_type": "annotation_region",
                  "name": "il contorno della 1337",
                  "data": {"geometry_kind": "region2d", "shape_kind": "polygon",
                           "points": punti or [[.2, .2], [.8, .2], [.8, .8], [.2, .8]]}})
    edges.append({"id": "e1", "source": "traccia", "target": f"res.{foto[0]}",
                  "edge_type": "is_on_resource"})
    return {"graphs": {"main": {"nodes": nodes, "edges": edges,
                                "name": "test", "id": "main"}},
            "active_graph_id": "main"}


@pytest.fixture
def room(monkeypatch):
    from app import main as m
    from app.rooms import Room

    la_stanza = Room("projection-room", _documento())

    class Registry:
        async def get(self, room_id):
            return la_stanza

        find = get

        def exists(self, room_id):
            return True

        def rooms(self):
            return {la_stanza.room_id: la_stanza}

    monkeypatch.setattr(m, "rooms", lambda: Registry())
    monkeypatch.setattr(m, "load_acl", lambda room_id:
                        __import__("app.access", fromlist=["Acl"]).Acl())
    yield la_stanza


# ── 1 · senza libreria la porta lo dice, invece di rompersi ──────────────────

def test_senza_la_libreria_la_porta_risponde_501_e_spiega(room, monkeypatch):
    monkeypatch.setattr(pj, "missing_library",
                        lambda: "the library «em-mask-projection» is not installed here")
    risposta = client.post("/v1/projections",
                           json={"room_id": room.room_id, "traces": ["traccia"],
                                 "mesh": "sha256:x", "cameras": "sha256:y"})
    assert risposta.status_code == 501, risposta.text
    assert "em-mask-projection" in risposta.json()["detail"]


# ── 2 · chi legge non lancia ─────────────────────────────────────────────────

def test_un_lettore_non_puo_lanciare_una_proiezione(room, monkeypatch):
    from app import access
    from app import main as m

    async def lettore(room_id, request):
        return (access.Acl(), room, access.Role.VIEWER, "0000-0002-1825-0097")

    monkeypatch.setattr(pj, "missing_library", lambda: None)
    monkeypatch.setattr(m, "_acting_role", lettore)
    risposta = client.post("/v1/projections",
                           json={"room_id": room.room_id, "traces": ["traccia"],
                                 "mesh": "sha256:x", "cameras": "sha256:y"})
    assert risposta.status_code == 403, risposta.text
    assert "editor" in risposta.json()["detail"]


# ── 3 · il piano, letto dalla stanza ─────────────────────────────────────────

def test_la_traccia_diventa_un_contorno_sulla_sua_foto(room, tmp_path):
    piano, nomi, risorse = pj.plan_masks(room.document, ["traccia"], None,
                                         fetch=ASSET_STORE.get, folder=str(tmp_path))
    assert nomi == ["IMG_0001.JPG"]
    assert risorse["IMG_0001.JPG"] == "res.IMG_0001.JPG"
    assert piano["IMG_0001.JPG"]["from"] == "person"
    assert len(piano["IMG_0001.JPG"]["polygon"]) == 4


def test_un_rettangolo_e_un_contorno_con_quattro_angoli(monkeypatch, tmp_path):
    documento = _documento()
    for nodo in documento["graphs"]["main"]["nodes"]:
        if nodo["id"] == "traccia":
            nodo["data"] = {"geometry_kind": "region2d", "shape_kind": "rect",
                            "rect": [0.1, 0.2, 0.3, 0.4]}
    piano, _nomi, _r = pj.plan_masks(documento, ["traccia"], None,
                                     fetch=ASSET_STORE.get, folder=str(tmp_path))
    contorno = piano["IMG_0001.JPG"]["polygon"]
    atteso = [0.1, 0.2, 0.4, 0.2, 0.4, 0.6, 0.1, 0.6]
    assert [v for punto in contorno for v in punto] == pytest.approx(atteso)


def test_una_traccia_che_non_sta_su_nessuna_foto_si_rifiuta(tmp_path):
    documento = _documento()
    documento["graphs"]["main"]["edges"] = []
    with pytest.raises(pj.PlanError) as caduta:
        pj.plan_masks(documento, ["traccia"], None, fetch=ASSET_STORE.get,
                      folder=str(tmp_path))
    assert "not on any photograph" in str(caduta.value)


def test_due_foto_con_lo_stesso_nome_si_rifiutano_invece_di_confondersi(tmp_path):
    """Le camere si riconoscono dal nome del file mandato al motore: due foto
    omonime nella stessa campagna non sono un dettaglio, sono due voti
    attribuiti alla stessa camera."""
    documento = _documento()
    nodi = documento["graphs"]["main"]["nodes"]
    gemella = dict(nodi[1])
    gemella["id"] = "res.gemella"
    nodi.append(gemella)
    nodi.append({"id": "traccia2", "node_type": "annotation_region",
                 "data": {"geometry_kind": "region2d", "shape_kind": "polygon",
                          "points": [[.1, .1], [.2, .1], [.2, .2]]}})
    documento["graphs"]["main"]["edges"].append(
        {"id": "e2", "source": "traccia2", "target": "res.gemella",
         "edge_type": "is_on_resource"})
    with pytest.raises(pj.PlanError) as caduta:
        pj.plan_masks(documento, ["traccia", "traccia2"], None,
                      fetch=ASSET_STORE.get, folder=str(tmp_path))
    assert "both named" in str(caduta.value)


def test_una_maschera_che_non_e_nel_deposito_si_nomina(room, tmp_path):
    with pytest.raises(pj.PlanError) as caduta:
        pj.plan_masks(room.document, [], {"IMG_0002.JPG": "sha256:niente"},
                      fetch=ASSET_STORE.get, folder=str(tmp_path))
    assert "not in this node's store" in str(caduta.value)


def test_una_correzione_vince_sulla_traccia_disegnata_al_buio(room, tmp_path):
    """Tieni, scarta, correggi: chi ha guardato la foto in campo ha visto più
    cose di chi ha disegnato in laboratorio."""
    png = ASSET_STORE.put(b"\x89PNG\r\n\x1a\n finto", "image/png")
    piano, _n, _r = pj.plan_masks(room.document, ["traccia"],
                                  {"res.IMG_0001.JPG": png["ref"]},
                                  fetch=ASSET_STORE.get, folder=str(tmp_path))
    assert "png" in piano["IMG_0001.JPG"]
    assert "polygon" not in piano["IMG_0001.JPG"]
    assert piano["IMG_0001.JPG"]["from"] == "person"


def test_una_proiezione_senza_niente_da_proiettare_si_rifiuta(room, tmp_path):
    with pytest.raises(pj.PlanError):
        pj.plan_masks(room.document, [], {}, fetch=ASSET_STORE.get,
                      folder=str(tmp_path))


# ── 4 · l'indice sopravvive al riavvio ───────────────────────────────────────

def test_le_proposte_di_una_stanza_si_ritrovano_dopo_un_riavvio(tmp_path):
    """Il registro dei lavori muore col processo; le proposte no. StratiField
    chiede «che c'è per la US 1337» anche il giorno dopo."""
    from app.jobs import Job

    indice = pj.DirectoryProjectionIndex(str(tmp_path))
    lavoro = Job(job_id="abc123", room_id="scavo", author="0000-0002-1825-0097")
    lavoro.finished_at = time.time()
    lavoro.result = {"unit": "US 1337", "region": "region-abc123", "faces": 18598,
                     "outputs": [{"role": "region", "sha256": "sha256:aa"}]}
    pj.remember(lavoro, indice)

    # …e un altro processo, che di quel lavoro non sa niente
    dopo = pj.DirectoryProjectionIndex(str(tmp_path))
    trovate = pj.proposals("scavo", "US 1337", dopo)
    assert len(trovate) == 1 and trovate[0]["region"] == "region-abc123"
    assert pj.proposals("scavo", "US 1200", dopo) == []
    assert pj.proposals("un'altra stanza", None, dopo) == []


def test_il_nome_dell_unita_si_confronta_com_e_scritto(tmp_path):
    from app.jobs import Job

    indice = pj.InMemoryProjectionIndex()
    for unita in ("US 1337", "us1337"):
        lavoro = Job(job_id=unita, room_id="scavo")
        lavoro.finished_at = time.time()
        lavoro.result = {"unit": unita}
        pj.remember(lavoro, indice)
    assert len(pj.proposals("scavo", "US 1337", indice)) == 1
    assert len(pj.proposals("scavo", None, indice)) == 2


def test_un_indice_in_memoria_lo_dice(monkeypatch, room):
    monkeypatch.setattr(pj, "INDEX", pj.InMemoryProjectionIndex())
    risposta = client.get(f"/v1/rooms/{room.room_id}/projections")
    assert risposta.status_code == 200, risposta.text
    assert "memory" in risposta.json()["durable"]


# ── 5 · con la libreria: la scena costruita, dove la risposta si conosce ─────

@pytest.fixture
def scena(tmp_path):
    """Il pavimento e il muro di `em-mask-projection/tests/scene.py`."""
    pytest.importorskip("em_mask_projection",
                        reason="the projection library is not published yet")
    import sys
    import em_mask_projection
    radice = pathlib.Path(em_mask_projection.__file__).resolve().parents[2] / "tests"
    sys.path.insert(0, str(radice))
    import scene                                               # type: ignore

    geometria, camere = scene.site()
    from em_mask_projection.geometry import write_ply
    percorso = tmp_path / "scene.ply"
    write_ply(str(percorso), geometria.vertices, geometria.faces)
    return percorso.read_bytes(), json.dumps(camere.to_dict()).encode("utf-8")


@LIBRERIA
def test_una_traccia_sola_diventa_una_regione_e_altre_maschere(room, scena):
    """Una traccia su una foto, e il nodo dice che cosa si vede nelle altre."""
    from app.jobs import Job

    mesh, camere = scena
    insieme = json.loads(camere)
    prima = insieme["cameras"][0]["image"].rsplit("/", 1)[-1]
    documento = _documento(foto=(prima,))
    lavoro = Job(job_id="prova-una", room_id=room.room_id, author="0000-0002-1825-0097")
    pj.start(lavoro, mesh=mesh, cameras=camere, document=documento,
             traces=["traccia"], masks=None, params={"min_views": 1},
             publish=ASSET_STORE.put, fetch=ASSET_STORE.get, unit="US 1337")
    scadenza = time.time() + 120
    while lavoro.status not in ("done", "failed") and time.time() < scadenza:
        time.sleep(0.2)
    assert lavoro.status == "done", lavoro.error
    assert lavoro.result["faces"] > 0
    ruoli = {u["role"] for u in lavoro.result["outputs"]}
    assert {"region", "region_record"} <= ruoli
    assert all(m["from"] == "model" for m in lavoro.result["masks"])
    # una maschera ridotta dice sempre di che cosa è la riduzione: senza quella
    # misura, un giorno qualcuno ci misura sopra
    for maschera in lavoro.result["masks"]:
        assert maschera["of_size"], maschera
        if maschera["reduced"]:
            assert max(maschera["size"]) <= pj.MASK_MAX_SIDE
            assert max(maschera["of_size"]) > max(maschera["size"])
    assert lavoro.result["unit"] == "US 1337"


@LIBRERIA
def test_una_foto_senza_camera_viene_nominata(room, scena):
    from app.jobs import Job

    mesh, camere = scena
    documento = _documento(foto=("UNA_FOTO_CHE_NESSUNO_HA_ORIENTATO.JPG",))
    lavoro = Job(job_id="prova-due", room_id=room.room_id, author="0000-0002-1825-0097")
    pj.start(lavoro, mesh=mesh, cameras=camere, document=documento,
             traces=["traccia"], masks=None, params=None,
             publish=ASSET_STORE.put, fetch=ASSET_STORE.get)
    scadenza = time.time() + 120
    while lavoro.status not in ("done", "failed") and time.time() < scadenza:
        time.sleep(0.2)
    assert lavoro.status == "failed"
    assert "UNA_FOTO_CHE_NESSUNO_HA_ORIENTATO.JPG" in (lavoro.error or "")


@LIBRERIA
def test_una_maschera_vuota_toglie_voti(room, scena):
    """«Vedo quel punto, e sta fuori». Misurato sulla scena costruita: con tre
    maschere vuote e un voto che chiede i tre quarti, la regione passa da
    23 857 facce a 1 454.

    Un dettaglio che conta sul campo: col voto predefinito (0,5) un pareggio
    SOPRAVVIVE — una foto che dice sì e una che dice no lasciano il punto
    dentro. Chi vuole che una sola obiezione tolga, alza il voto.
    """
    from app.jobs import Job

    mesh, camere = scena
    insieme = json.loads(camere)
    nomi = [c["image"].rsplit("/", 1)[-1] for c in insieme["cameras"]]
    documento = _documento(foto=tuple(nomi[:4]))

    def _corri(params):
        lavoro = Job(job_id=f"voto-{params['vote']}", room_id=room.room_id,
                     author="0000-0002-1825-0097")
        # le altre tre foto entrano come maschere di una persona, e sono VUOTE
        vuote = {f"res.{n}": None for n in nomi[1:4]}
        png = ASSET_STORE.put(_png_vuoto(insieme), "image/png")
        pj.start(lavoro, mesh=mesh, cameras=camere, document=documento,
                 traces=["traccia"], masks={k: png["ref"] for k in vuote},
                 params=params, publish=ASSET_STORE.put, fetch=ASSET_STORE.get)
        scadenza = time.time() + 120
        while lavoro.status not in ("done", "failed") and time.time() < scadenza:
            time.sleep(0.2)
        assert lavoro.status == "done", lavoro.error
        return lavoro.result["faces"]

    severo = _corri({"min_views": 1, "vote": 0.75})
    indulgente = _corri({"min_views": 1, "vote": 0.5})
    assert severo < indulgente, (severo, indulgente)


def _png_vuoto(insieme) -> bytes:
    """Un PNG tutto nero della misura della prima camera: una maschera vuota."""
    import io as _io

    from PIL import Image

    lente = next(iter(insieme["calibrations"].values()))
    buffer = _io.BytesIO()
    Image.new("L", (lente["width"], lente["height"]), 0).save(buffer, "PNG")
    return buffer.getvalue()


# ── 6 · le maschere si ridisegnano più piccole, e lo dicono ──────────────────

def test_il_ridisegno_rispetta_il_lato_lungo_e_le_proporzioni():
    """Misurato il 23 dicembre: una foto da 4320 × 2880 ridisegnata costa una
    cinquantina di secondi senza Embree, e diciotto costano un quarto d'ora.
    A 1600 il conto scende di sedici volte, e per un controllo sul telefono in
    cantiere la maschera è la stessa."""
    from app.projection_worker import redraw_size

    assert redraw_size(4320, 2880, 1600) == (1600, 1067)
    assert redraw_size(2880, 4320, 1600) == (1067, 1600)   # anche in verticale
    assert redraw_size(1200, 800, 1600) == (1200, 800)     # già piccola: invariata
    assert redraw_size(4320, 2880, 0) == (4320, 2880)      # zero: piena risoluzione
