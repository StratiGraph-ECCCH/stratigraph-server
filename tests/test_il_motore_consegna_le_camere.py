"""Il motore consegna le camere, e dice con quante foto ha davvero lavorato.

Misurato il 22 dicembre 2026 su `opendronemap/nodeodm:3.5.6`, con le 20 foto
di Ilici (UE 1337), e raccontato dalla chat «Annotazione · dalle immagini al 3D».

Due cose, e la seconda è quella che inganna.

**Le camere mancavano.** Senza GPS nelle foto, `all.zip` non contiene posizione
e orientamento delle camere, e il dato vive in un file che il motore cancella
dopo la pulizia. Il nodo conservava l'archivio e perdeva proprio ciò che serve
a riportare una traccia disegnata su una foto sopra il modello. `POST
/task/new` accetta `outputs`, un elenco che **sostituisce** quello usuale.

**«Riuscito» con metà delle foto.** ODM ha diviso 19 foto in tre gruppi
staccati, ha ricostruito il primo soltanto e ha chiuso con «completed». Il
modello c'era davvero, quindi lo stato era giusto; quello che mancava era la
frase che dice quante foto sono entrate. Un lavoro che tace su questo non
mente: lascia credere.

E una terza, più silenziosa di tutte: **senza punti di controllo la scala è
arbitraria**. A Ilici un'unità valeva circa due metri. Chi apre quel modello
legge metri, e nessuno gli ha detto che metri non sono.
"""

from __future__ import annotations

import io
import json
import zipfile

from app import odm_archive as oa
from app.nodeodm_client import DEFAULT_OPTIONS


def _zip(pezzi: dict) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        for nome, dato in pezzi.items():
            zf.writestr(nome, dato)
    return buffer.getvalue()


def _ricostruzione(*gruppi):
    return json.dumps([{"shots": {n: {} for n in g}} for g in gruppi]).encode()


def test_l_elenco_degli_outputs_copre_tutto_quello_che_poi_si_cerca():
    """La trappola di `outputs`: SOSTITUISCE l'elenco usuale, quindi un
    percorso dimenticato qui è un file che smette di arrivare senza che nessuno
    lo chieda. L'elenco e i percorsi cercati stanno nello stesso file proprio
    per non poter divergere."""
    elenco = " ".join(oa.OUTPUTS)
    for candidati in (oa.MODEL_CANDIDATES, oa.POINTCLOUD_CANDIDATES,
                      oa.REPORT_CANDIDATES, oa.MESH_CANDIDATES,
                      oa.CAMERAS_CANDIDATES):
        for percorso in candidati:
            #: basta che l'elenco nomini il file o la cartella che lo contiene
            assert percorso in elenco or percorso.split("/")[0] in elenco, percorso


def test_le_camere_e_la_mesh_nuda_si_leggono():
    archivio = _zip({
        "odm_texturing/odm_textured_model_geo.glb": b"GLB",
        "odm_meshing/odm_mesh.ply": b"PLY",
        "opensfm/reconstruction.json": _ricostruzione(["a.jpg", "b.jpg"]),
    })
    letto = oa.read_archive(archivio, sent=["a.jpg", "b.jpg"])
    assert letto["mesh"][0] == "odm_mesh.ply" and letto["mesh"][1] == b"PLY"
    assert letto["cameras"][0] == "reconstruction.json"


def test_la_mesh_nuda_e_non_il_glb():
    """Il glb di ODM è compresso con Draco e ha meno facce: gli indici non
    corrisponderebbero, e una regione proiettata cadrebbe altrove."""
    assert all(c.endswith(".ply") for c in oa.MESH_CANDIDATES)


def test_ogni_assenza_si_dichiara():
    letto = oa.read_archive(_zip({"odm_texturing/odm_textured_model_geo.glb": b"GLB"}),
                            sent=["a.jpg"])
    detto = " ".join(letto["warnings"]).lower()
    assert "camera poses" in detto and "bare mesh" in detto and "point cloud" in detto
    assert letto["images_used"] is None, "senza il file non si sa, e non si inventa"


def test_quante_foto_sono_entrate_davvero_e_quali_no():
    """Il caso di Ilici: tre gruppi, il modello è del primo."""
    mandate = [f"IMG_{n}.jpg" for n in range(1, 20)]
    archivio = _zip({
        "odm_texturing/odm_textured_model_geo.glb": b"GLB",
        "opensfm/reconstruction.json": _ricostruzione(
            mandate[:9], mandate[9:17], mandate[17:]),
    })
    letto = oa.read_archive(archivio, sent=mandate)
    assert letto["images_sent"] == 19 and letto["images_used"] == 9
    assert letto["groups"] == [9, 8, 2]
    assert letto["left_out"] == mandate[9:]
    frase = next(w for w in letto["warnings"] if "9 of 19" in w)
    assert "did not join" in frase and "overlap more may help" in frase


def test_quando_entrano_tutte_non_si_avvisa_di_niente():
    """Un avviso che compare sempre non lo legge nessuno."""
    mandate = ["a.jpg", "b.jpg"]
    letto = oa.read_archive(_zip({
        "odm_texturing/odm_textured_model_geo.glb": b"GLB",
        "odm_meshing/odm_mesh.ply": b"PLY",
        "odm_georeferencing/odm_georeferenced_model.laz": b"LAZ",
        "odm_report/stats.json": b"{}",
        "opensfm/reconstruction.json": _ricostruzione(mandate),
    }), sent=mandate)
    assert letto["left_out"] == [] and letto["images_used"] == 2
    assert letto["warnings"] == [], letto["warnings"]


def test_un_file_illeggibile_non_fa_cadere_il_conto():
    letto = oa.read_archive(_zip({
        "odm_texturing/odm_textured_model_geo.glb": b"GLB",
        "opensfm/reconstruction.json": b"{non sono json",
    }), sent=["a.jpg"])
    assert letto["images_used"] is None and letto["left_out"] == []


def test_le_impostazioni_da_scavo_sono_quelle_misurate():
    assert DEFAULT_OPTIONS["feature-type"] == "sift"
    assert DEFAULT_OPTIONS["feature-quality"] == "high"
    assert DEFAULT_OPTIONS["min-num-features"] == 25000
    assert DEFAULT_OPTIONS["matcher-type"] == "flann"
    assert DEFAULT_OPTIONS["use-3dmesh"] is True
    assert DEFAULT_OPTIONS["skip-orthophoto"] is True
    #: e quelle di prima restano
    assert DEFAULT_OPTIONS["gltf"] is True and DEFAULT_OPTIONS["mesh-size"] == 200000


def test_la_texture_unica_resta_spenta_perche_il_glb_vince():
    """Misurato il 23 dicembre con due corse sulle stesse venti foto: accesa,
    «Packing to single material» riscrive la cartella dopo l'export glTF e il
    glb sparisce; spenta, il glb arriva. L'ecosistema legge glTF."""
    assert DEFAULT_OPTIONS["texturing-single-material"] is False


def test_il_numero_di_processi_viene_dalla_macchina_e_non_dal_progetto():
    """Due core vogliono due processi, un nodo da campo anche meno: è l'unica
    di queste impostazioni che cambia da computer a computer, e perciò l'unica
    che sta nell'ambiente."""
    import app.nodeodm_client as nc
    assert nc.DEFAULT_OPTIONS.get("max-concurrency") == nc.MAX_CONCURRENCY
    assert nc.MAX_CONCURRENCY >= 1


def test_la_versione_del_motore_si_chiede_e_non_fa_cadere_niente():
    from app.nodeodm_client import NodeODMClient

    def dice(method, url, body, headers, timeout):
        return 200, json.dumps({"engineVersion": "3.5.6"}).encode()

    def tace(method, url, body, headers, timeout):
        raise OSError("il motore non risponde")

    assert NodeODMClient("http://x", transport=dice).engine_version() == "3.5.6"
    assert NodeODMClient("http://x", transport=tace).engine_version() is None


def test_il_task_porta_sempre_l_elenco_degli_outputs():
    from app.nodeodm_client import NodeODMClient
    visto = {}

    def guarda(method, url, body, headers, timeout):
        if url.endswith("/task/new"):
            visto["body"] = body
            return 200, json.dumps({"uuid": "t1"}).encode()
        return 404, b"{}"

    NodeODMClient("http://x", transport=guarda).create_task([("a.jpg", b"1")])
    corpo = visto["body"].decode("utf-8", "replace")
    assert '"outputs"' in corpo or "outputs" in corpo
    assert "opensfm/reconstruction.json" in corpo


def test_un_modello_che_non_e_gltf_si_dichiara():
    """Misurato il 23 dicembre: il motore scrive il glb, poi una fase sua
    riscrive la cartella della texture e nell'archivio resta l'OBJ. Il nodo
    pubblica l'OBJ, che è un modello vero, ma non deve farlo in silenzio: chi
    apre la stanza con un visore glTF trova un file che non sa leggere."""
    letto = oa.read_archive(_zip({
        "odm_texturing/odm_textured_model_geo.obj": b"OBJ",
        "odm_meshing/odm_mesh.ply": b"PLY",
        "odm_georeferencing/odm_georeferenced_model.laz": b"LAZ",
        "odm_report/stats.json": b"{}",
        "opensfm/reconstruction.json": _ricostruzione(["a.jpg"]),
    }), sent=["a.jpg"])
    assert letto["model"][0].endswith(".obj")
    assert any("not glTF" in w for w in letto["warnings"]), letto["warnings"]


def test_un_modello_gltf_non_fa_rumore():
    letto = oa.read_archive(_zip({
        "odm_texturing/odm_textured_model_geo.glb": b"GLB",
        "odm_meshing/odm_mesh.ply": b"PLY",
        "odm_georeferencing/odm_georeferenced_model.laz": b"LAZ",
        "odm_report/stats.json": b"{}",
        "opensfm/reconstruction.json": _ricostruzione(["a.jpg"]),
    }), sent=["a.jpg"])
    assert letto["warnings"] == []
