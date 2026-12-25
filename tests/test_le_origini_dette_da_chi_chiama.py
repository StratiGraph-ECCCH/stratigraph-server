"""Le origini della collocazione dette da chi chiama (MICRO del 27 dic 2026).

Il modo dice quello che il MOTORE sa: senza punti di controllo ODM non misura
niente, e le quattro componenti sono `arbitrary`. Chi chiama però a volte sa di
più, e lo sa per averlo misurato sul campo: una distanza presa con la rotella
(la scala), il GPS delle foto (la posizione), la gravità dell'IMU
(l'orizzontamento), la bussola (l'orientamento). Senza un modo per dirlo, una
scansione LiDAR in scala vera entrava nel nodo dichiarandosi arbitraria.

Le regole difese qui: ciò che il motore risolve dai punti di controllo resta
`control` e il chiamante non lo scavalca; `control` è parola del motore e non
si dichiara dal di fuori; un sensore sta solo accanto a un `prior`; i nomi
delle origini e dei sensori sono quelli che s3Dgraphy dichiara, e un valore che
non è fra quelli è un 422 che dice quali valgono.

Motore finto e stanza come in `test_photogrammetry_endpoint.py`.
"""

from __future__ import annotations

import pytest

pytest.importorskip("fastapi", reason="needs the [dev] extra")
pytest.importorskip("s3dgraphy", reason="s3dgraphy not importable")

from app import photogrammetry as pg  # noqa: E402
from tests.test_photogrammetry_endpoint import (  # noqa: E402,F401
    _await, client, engine, live_loop, room,
)
from tests.test_la_ricostruzione_dichiara_gli_stati import _gcps  # noqa: E402


def _run(room, **body):
    answer = client.post("/v1/photogrammetry",
                         json={"room_id": room.room_id, "cluster": "acq.march",
                               **body})
    assert answer.status_code == 202, answer.text
    done = _await(answer.json()["job_id"])
    assert done["status"] == "done", done
    return done


def _refused(room, placement, **body):
    answer = client.post("/v1/photogrammetry",
                         json={"room_id": room.room_id, "cluster": "acq.march",
                               "placement": placement, **body})
    assert answer.status_code == 422, answer.text
    return answer.text


def _transform_of(room, done):
    by_id = {n["id"]: n for n in room.document["graphs"]["main"]["nodes"]}
    return (by_id.get(done["result"]["transform_id"]) or {}).get("data") or {}


# ── 1 · una componente per volta, con il suo sensore ─────────────────────────

def test_una_distanza_misurata_dice_la_scala(engine, room):
    """La scala è l'unica componente con una conseguenza a valle: un modello in
    scala vera è metrico, e chi lo apre può misurarci sopra."""
    done = _run(room, subject="US12", mode="local",
                placement={"scale": {"origin": "prior",
                                     "sensor": "measured_distance"}})
    assert done["result"]["placement"]["scale"] == "prior"
    assert done["result"]["sensors"] == {"scale": "measured_distance"}
    assert done["result"]["metric"] is True
    data = _transform_of(room, done)
    assert data.get("scale_origin") == "prior"
    assert data.get("scale_sensor") == "measured_distance"


def test_il_gps_delle_foto_dice_la_posizione(engine, room):
    done = _run(room, subject="US12", mode="local",
                placement={"position": {"origin": "prior", "sensor": "gnss"}})
    assert done["result"]["placement"]["position"] == "prior"
    assert done["result"]["sensors"] == {"position": "gnss"}
    # la posizione non rende metrico un modello: la scala resta quella di ODM
    assert done["result"]["placement"]["scale"] == "arbitrary"
    assert done["result"]["metric"] is False


def test_la_gravita_dell_imu_dice_l_orizzontamento(engine, room):
    done = _run(room, subject="US12", mode="local",
                placement={"levelling": {"origin": "prior",
                                         "sensor": "imu_gravity"}})
    assert done["result"]["placement"]["levelling"] == "prior"
    assert done["result"]["sensors"] == {"levelling": "imu_gravity"}


def test_la_bussola_dice_l_orientamento(engine, room):
    done = _run(room, subject="US12", mode="local",
                placement={"orientation": {"origin": "prior",
                                           "sensor": "compass"}})
    assert done["result"]["placement"]["orientation"] == "prior"
    assert done["result"]["sensors"] == {"orientation": "compass"}


def test_le_componenti_non_dette_restano_quelle_del_modo(engine, room):
    done = _run(room, subject="US12", mode="local",
                placement={"scale": {"origin": "prior", "sensor": "lidar"}})
    placement = done["result"]["placement"]
    assert placement == {"scale": "prior", "levelling": "arbitrary",
                         "orientation": "arbitrary", "position": "arbitrary"}


def test_un_sensore_si_puo_tacere(engine, room):
    done = _run(room, subject="US12", mode="local",
                placement={"scale": {"origin": "prior"}})
    assert done["result"]["placement"]["scale"] == "prior"
    assert done["result"]["sensors"] == {}


def test_quattro_prior_collocano_il_modello(engine, room):
    """«Collocato» non vuol dire georeferenziato: quattro sensori collocano un
    modello in un sistema che non ha nome (s3Dgraphy, em-placement)."""
    done = _run(room, subject="US12", mode="local",
                placement={"scale": {"origin": "prior", "sensor": "lidar"},
                           "levelling": {"origin": "prior",
                                         "sensor": "imu_gravity"},
                           "orientation": {"origin": "prior",
                                           "sensor": "compass"},
                           "position": {"origin": "prior", "sensor": "gnss"}})
    assert set(done["result"]["placement"].values()) == {"prior"}
    if pg.NEW_LANDING:
        assert done["result"]["placed"] is True


# ── 2 · il conflitto con i punti di controllo ────────────────────────────────

def test_in_modo_assoluto_i_punti_vincono_e_il_lavoro_lo_dice(engine, room):
    """Ciò che il motore risolve dai GCP resta `control`: una dichiarazione del
    chiamante non lo scavalca, e il lavoro non tace di averla messa da parte."""
    done = _run(room, mode="absolute", gcps=_gcps(),
                placement={"scale": {"origin": "prior", "sensor": "lidar"}})
    assert done["result"]["placement"]["scale"] == "control"
    assert done["result"]["sensors"] == {}
    assert any("scale" in w and "control" in w
               for w in done["result"]["warnings"]), done["result"]["warnings"]


# ── 3 · i rifiuti, con le parole che dicono quali valgono ────────────────────

def test_un_origine_sconosciuta_e_422_e_dice_quali_valgono(room):
    detto = _refused(room, {"scale": {"origin": "a occhio"}})
    for valore in ("control", "prior", "arbitrary"):
        assert valore in detto


def test_un_sensore_sconosciuto_e_422_e_dice_quali_valgono(room):
    detto = _refused(room, {"scale": {"origin": "prior", "sensor": "bolla"}})
    for valore in ("lidar", "imu_gravity", "compass", "gnss",
                   "measured_distance"):
        assert valore in detto


def test_un_sensore_senza_un_prior_e_422(room):
    detto = _refused(room, {"scale": {"origin": "arbitrary",
                                      "sensor": "lidar"}})
    assert "prior" in detto


def test_control_resta_parola_del_motore(room):
    """Un chiamante che si dichiara `control` sta dicendo che esistono punti di
    controllo: quelli si mandano in `gcps`, e li risolve il motore."""
    detto = _refused(room, {"scale": {"origin": "control"}})
    assert "gcps" in detto or "control points" in detto


def test_una_componente_che_non_esiste_e_422(room):
    detto = _refused(room, {"colore": {"origin": "prior"}})
    assert "colore" in detto or "scale" in detto
