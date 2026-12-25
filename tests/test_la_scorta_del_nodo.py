"""La scorta del nodo (E.D., 23–24 dic 2026): il server tira giù da sé le
risorse pubbliche di StratiGraph, le tiene, le serve.

Che cosa andrebbe storto senza che nessuno lo veda, una prova per ciascuna:

* le porte del training che rispondono forme diverse da quelle del ponte — la
  fixture comune di EMStudio PT110, i suoi 30 casi, rigiocata qui;
* un nodo vuoto che resta vuoto: il riempimento da zero;
* un download interrotto che ricomincia da capo, o che non riprende più;
* uno sha256 che non torna e che butta via la copia buona;
* una scorta che tace i suoi buchi;
* `open` che va a prendere un indirizzo dato dal chiamante, o un
  aggiornamento che scarica un indirizzo scritto nel corpo;
* un disco riempito dalla scorta a spese delle foto del campo;
* chiunque che aggiorna la scorta.

Ogni prova scrive in cartelle sue (`EM_SCORTA_DIR`, `EM_VOCABULARIES_DIR`): mai
nella cartella dei vocabolari della macchina, che è di tutti gli strumenti EM.
"""
from __future__ import annotations

import hashlib
import http.server
import importlib.util
import json
import shutil
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import auth as auth_module
from app import people as people_module
from app import scorta
from app.main import app

pytest.importorskip("s3dgraphy.authorities.packages")

VENDOR = Path(scorta.__file__).resolve().parent / "vendor"
SEED = VENDOR / "scorta" / "seed"
PKG = (SEED / "training" / "vr2dch-2027.emtraining").read_bytes()
PKG_SHA = hashlib.sha256(PKG).hexdigest()
#: la release del pacchetto nel seme, LETTA dal seme: scriverla a mano qui
#: significava rompere questa prova a ogni pubblicazione di em-training (è
#: successo il 25 dicembre, passando da training-2026-12-23 alla -25)
PKG_RELEASE = json.loads(
    (SEED / "training" / "catalogo.json").read_text(encoding="utf-8")
)["paths"][0]["release"]
VOC = SEED / "vocabularies" / "iccd-ra-materia-2018-09.emvocab.zip"
ANNA = "0000-0002-1825-0097"


# ── a network of its own: a little server on 127.0.0.1 ──────────────────────

class Net:
    """What the «network» serves, and what it was asked."""

    def __init__(self):
        self.files = {}                # path → bytes
        self.cut_once = set()          # paths that break halfway the first time
        self.asked = []                # (path, Range header)

    def start(self):
        net = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                rng = self.headers.get("Range")
                net.asked.append((self.path, rng))
                body = net.files.get(self.path)
                if body is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                start = 0
                if rng and rng.startswith("bytes="):
                    start = int(rng[6:].split("-")[0])
                    self.send_response(206)
                    self.send_header("Content-Range", f"bytes {start}-{len(body)-1}/{len(body)}")
                else:
                    self.send_response(200)
                part = body[start:]
                self.send_header("Content-Length", str(len(part)))
                self.end_headers()
                if self.path in net.cut_once and not rng:
                    net.cut_once.discard(self.path)
                    self.wfile.write(part[: len(part) // 2])
                    self.wfile.flush()
                    self.close_connection = True
                    return
                self.wfile.write(part)

        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        return self

    def stop(self):
        self.srv.shutdown()


def _list(net_base: str) -> dict:
    """The vendored list, with the two built items pointed at the little network."""
    lst = json.loads((VENDOR / "scorta" / "scorta.json").read_text(encoding="utf-8"))
    for it in lst["items"]:
        if it["id"] == "training":
            it["catalogue"] = f"{net_base}/catalogo.json"
        if it["id"] == "vocabularies":
            it["catalogue"] = f"{net_base}/vocab/catalog.json"
    return lst


@pytest.fixture
def net():
    n = Net().start()
    yield n
    n.stop()


@pytest.fixture
def node(tmp_path, monkeypatch, net):
    monkeypatch.setenv("EM_SCORTA_DIR", str(tmp_path / "scorta"))
    monkeypatch.setenv("EM_VOCABULARIES_DIR", str(tmp_path / "vocabularies"))
    monkeypatch.setenv("EM_SCORTA_LIST_URL", "")
    monkeypatch.setenv("EM_SCORTA_RESERVE_MB", "0")
    monkeypatch.delenv("EM_PUBLIC_BASE", raising=False)
    lst = tmp_path / "scorta.json"
    lst.write_text(json.dumps(_list(net.base)), encoding="utf-8")
    monkeypatch.setattr(scorta, "VENDOR_LIST", lst)
    return TestClient(app)


def _publish_training(net, data=PKG, sha=None, release="training-2026-12-23"):
    net.files["/pkg/vr2dch-2027.emtraining"] = data
    net.files["/catalogo.json"] = json.dumps({"paths": [{
        "id": "vr2dch-2027", "title": {"en": "Extended Matrix, the ABC"}, "em": "1.6",
        "lessons": 4, "url": f"{net.base}/pkg/vr2dch-2027.emtraining",
        "release": release, "sha256": sha or hashlib.sha256(data).hexdigest()}]}).encode()


def _publish_vocabularies(net):
    data = VOC.read_bytes()
    net.files["/vocab/" + VOC.name] = data
    net.files["/vocab/catalog.json"] = json.dumps({"format": "em-vocabulary-catalog/1", "packages": [
        {"id": "iccd-ra-materia", "version": "2018-09", "tier": "B", "url": VOC.name,
         "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)},
        {"id": "riservato", "version": "1", "tier": "C", "url": "riservato.emvocab.zip",
         "sha256": "0" * 64},
    ]}).encode()


def _lay_the_image_copy():
    d = scorta.store_dir() / "training"
    d.mkdir(parents=True, exist_ok=True)
    shutil.copy(SEED / "training" / "catalogo.json", d / "catalogo.json")
    shutil.copy(SEED / "training" / "vr2dch-2027.emtraining", d / "vr2dch-2027.emtraining")


def _missing(rep, iid):
    return next((m for m in rep["missing"] if m["id"] == iid), None)


# ── the doors against PT110's fixture ──────────────────────────────────────

def test_the_five_doors_answer_the_common_fixture_of_pt110(node):
    spec = importlib.util.spec_from_file_location("training_contract",
                                                  VENDOR / "training" / "training_contract.py")
    tc = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tc)
    fx = json.loads((VENDOR / "training" / "training-contract.json").read_text(encoding="utf-8"))
    assert fx["engine"] == scorta.ENGINE_VERSION
    assert fx["package"]["sha256"] == PKG_SHA
    _lay_the_image_copy()
    bad, n = [], 0
    for c in fx["cases"]:
        if not c.get("node", True):
            continue
        n += 1
        if "body" in c:
            r = node.post("/v1" + c["route"], json=c["body"])
        else:
            data = PKG if c.get("body_package") else __import__("base64").b64decode(c["body_b64"])
            r = node.post("/v1" + c["route"], content=data, headers={"Content-Type": "application/zip"})
        got = tc.compare(c, r.status_code, r.json())
        if got:
            bad.append((c["name"], got))
    assert n == 30 and bad == []

    cat = node.get("/v1/training/catalog").json()
    assert cat["source"] == "node" and cat["engine"] == scorta.ENGINE_VERSION
    (p,) = cat["paths"]
    assert p["url"] == "vr2dch-2027.emtraining"          # relative: to THIS node
    assert p["origin_url"].startswith("https://github.com/ExtendedMatrix/em-training/")
    assert node.get("/v1/training/vr2dch-2027.emtraining").content == PKG
    gone = node.get("/v1/training/nessuno.emtraining")
    assert gone.status_code == 404 and gone.json()["engine"] == scorta.ENGINE_VERSION
    assert node.get("/v1/scorta").json()["list"] == "scorta.json"


def test_the_catalogue_names_the_node_when_it_has_a_public_name(node, monkeypatch):
    monkeypatch.setenv("EM_PUBLIC_BASE", "https://fcn.local/em")
    _lay_the_image_copy()
    (p,) = node.get("/v1/training/catalog").json()["paths"]
    assert p["url"] == "https://fcn.local/em/v1/training/vr2dch-2027.emtraining"


# ── filling ─────────────────────────────────────────────────────────────────

def test_filled_from_zero_tier_c_never(node, net):
    _publish_training(net)
    _publish_vocabularies(net)
    assert node.get("/v1/training/catalog").json()["paths"] == []
    rep = node.post("/v1/admin/scorta/update", json={}).json()
    ids = {i["id"]: i for i in rep["items"]}
    assert ids["training:vr2dch-2027"]["sha256"] == PKG_SHA
    assert ids["vocabularies:iccd-ra-materia"]["version"] == "2018-09"
    assert node.get("/v1/training/vr2dch-2027.emtraining").content == PKG
    installed = node.get("/v1/vocab/installed").json()["installed"]
    assert [v["id"] for v in installed] == ["iccd-ra-materia"]
    # tier C: said as never taken, never asked of the network
    assert any(e["id"] == "vocabularies:riservato" for e in rep["excluded"])
    assert not any("riservato" in p for p, _ in net.asked)
    # the items the list names and the node does not take yet are holes, said
    for iid in ("extensions", "manuals", "installers"):
        assert _missing(rep, iid)["code"] == "not_built"
    assert {e["id"] for e in rep["elsewhere"]} >= {"ai-models", "map-tiles"}


def test_an_interrupted_download_resumes_where_it_stopped(node, net):
    _publish_training(net)
    net.cut_once.add("/pkg/vr2dch-2027.emtraining")
    rep = scorta.update("training")
    hole = _missing(rep, "training:vr2dch-2027")
    assert hole and hole["code"] == "interrupted"
    part = scorta.store_dir() / ".partial" / "vr2dch-2027.emtraining.part"
    assert 0 < part.stat().st_size < len(PKG)
    half = part.stat().st_size
    rep = scorta.update("training")
    assert _missing(rep, "training:vr2dch-2027") is None
    assert ("/pkg/vr2dch-2027.emtraining", f"bytes={half}-") in net.asked
    assert node.get("/v1/training/vr2dch-2027.emtraining").content == PKG
    assert not part.exists()


def test_a_sha256_that_does_not_match_leaves_the_old_copy_standing(node, net):
    _lay_the_image_copy()
    other = PKG[:-10] + b"0123456789"
    _publish_training(net, data=other, sha="f" * 64, release="training-2027-01-02")
    rep = node.post("/v1/admin/scorta/update", json={"id": "training:vr2dch-2027"}).json()
    hole = _missing(rep, "training:vr2dch-2027")
    assert hole["code"] == "sha256_mismatch" and "old copy stays" in hole["why"]
    assert hole["keeps"] == f"release {PKG_RELEASE}"
    # the old copy is served, and the newer one online is said
    assert node.get("/v1/training/vr2dch-2027.emtraining").content == PKG
    (p,) = node.get("/v1/training/catalog").json()["paths"]
    assert p["sha256"] == PKG_SHA and p["newer"]["release"] == "training-2027-01-02"
    st = node.post("/v1/training/open", json={"id": "vr2dch-2027"})
    assert st.status_code == 200 and st.json()["ok"] is True
    assert not (scorta.store_dir() / ".partial" / "vr2dch-2027.emtraining.part").exists()


def test_without_a_network_the_store_names_its_holes(node, monkeypatch):
    _lay_the_image_copy()
    dead = "http://127.0.0.1:9/catalogo.json"            # the discard port: nobody
    lst = _list("http://127.0.0.1:9")
    scorta.VENDOR_LIST.write_text(json.dumps(lst), encoding="utf-8")
    rep = scorta.update()
    hole = _missing(rep, "training")
    assert hole["code"] == "unreachable" and dead in hole["why"]
    assert hole["keeps"].startswith("the copy of 1 path")
    assert _missing(rep, "vocabularies")["code"] == "unreachable"
    # the copy it has is still served
    assert node.get("/v1/scorta").json()["items"][0]["id"] == "training:vr2dch-2027"
    assert node.get("/v1/training/catalog").json()["paths"][0]["id"] == "vr2dch-2027"


def test_the_disk_is_looked_at_before_it_is_filled(node, net, monkeypatch):
    _publish_training(net)
    monkeypatch.setenv("EM_SCORTA_RESERVE_MB", str(10 ** 9))   # a petabyte kept free
    rep = scorta.update("training")
    hole = _missing(rep, "training:vr2dch-2027")
    assert hole["code"] == "no_room" and "photographs and models" in hole["why"]
    assert not any(p.startswith("/pkg/") for p, _ in net.asked)
    assert node.get("/v1/training/catalog").json()["paths"] == []


# ── what the doors never do ────────────────────────────────────────────────

def test_open_never_downloads_an_address_and_update_never_takes_one(node, net):
    net.files["/x.emtraining"] = PKG
    r = node.post("/v1/training/open", json={"url": f"{net.base}/x.emtraining"})
    assert r.status_code == 403 and r.json()["code"] == "url_not_served"
    assert r.json()["engine"] == scorta.ENGINE_VERSION
    for bad in (f"{net.base}/x.emtraining", "file:///etc/passwd", "../../x"):
        u = node.post("/v1/admin/scorta/update", json={"id": bad})
        assert u.status_code == 400 and u.json()["code"] == "bad_item"
    assert node.post("/v1/admin/scorta/update", json={"id": "nonesiste"}).status_code == 400
    assert net.asked == []


def test_a_package_of_ones_own_is_read_and_a_huge_body_refused(node):
    r = node.post("/v1/training/open", content=PKG, headers={"Content-Type": "application/zip"})
    assert r.status_code == 200 and r.json()["engine"] == scorta.ENGINE_VERSION
    big = node.post("/v1/training/open", content=b"PK",
                    headers={"Content-Length": str(scorta.engine.MAX_PACKAGE + 1)})
    assert big.status_code in (413, 400)


@pytest.fixture
def enforcing(monkeypatch):
    class Enforcing:
        enforcing = True

        def describe(self):
            return "keycloak"
    monkeypatch.setattr(auth_module.authenticator, "settings", Enforcing())
    monkeypatch.setattr(auth_module.authenticator, "verify", lambda token: {"orcid": ANNA})
    monkeypatch.delenv("EM_OPERATORS", raising=False)
    monkeypatch.setattr(people_module, "PEOPLE_STORE", people_module.InMemoryPeopleStore())


def test_reading_is_public_updating_is_the_managers(node, net, enforcing, monkeypatch):
    _lay_the_image_copy()
    assert node.get("/v1/scorta").status_code == 200
    assert node.get("/v1/training/catalog").status_code == 200
    assert node.post("/v1/training/open", json={"id": "vr2dch-2027"}).status_code == 200
    assert node.post("/v1/admin/scorta/update", json={}).status_code == 401
    auth = {"Authorization": "Bearer t"}
    assert node.post("/v1/admin/scorta/update", json={}, headers=auth).status_code == 403
    assert net.asked == []
    monkeypatch.setenv("EM_OPERATORS", ANNA)
    _publish_training(net)
    assert node.post("/v1/admin/scorta/update", json={"id": "training"}, headers=auth).status_code == 200


# ── the image's copy and the background ─────────────────────────────────────

def test_the_image_copy_is_there_from_the_first_start_without_a_network(node, monkeypatch):
    monkeypatch.setattr(scorta, "SEED", _training_only_seed(scorta.store_dir().parent))
    did = scorta.seed_if_empty()
    assert did == {"training": ["vr2dch-2027"]}
    items = node.get("/v1/scorta").json()["items"]
    assert items[0]["id"] == "training:vr2dch-2027" and items[0]["from"] == "image"
    assert scorta.seed_if_empty() == {}                 # once: a store is never overwritten


def test_the_images_vocabularies_only_on_a_node_that_fills_by_itself(node, monkeypatch):
    """The vocabulary folder is the machine's, shared by every EM tool on a
    desktop: a server started on a developer's Mac does not fill it."""
    monkeypatch.setenv("EM_SCORTA_AUTO", "0")
    assert "vocabularies" not in scorta.seed_if_empty()
    assert node.get("/v1/vocab/installed").json()["installed"] == []
    shutil.rmtree(scorta.store_dir())
    monkeypatch.setenv("EM_SCORTA_AUTO", "1")
    did = scorta.seed_if_empty()
    assert did["vocabularies"] == ["getty-aat-materials", "iccd-ra-materia"]
    assert [v["id"] for v in node.get("/v1/vocab/installed").json()["installed"]] == did["vocabularies"]


def _training_only_seed(where: Path) -> Path:
    s = where / "seed"
    (s / "training").mkdir(parents=True)
    for f in ("catalogo.json", "vr2dch-2027.emtraining", ):
        shutil.copy(SEED / "training" / f, s / "training" / f)
    shutil.copy(SEED / "seed.json", s / "seed.json")
    return s


def test_which_nodes_fill_by_themselves(monkeypatch):
    monkeypatch.delenv("EM_SCORTA_AUTO", raising=False)
    for kind, auto in (("field", True), ("institutional", True), ("personal", False), ("", False)):
        monkeypatch.setenv("EM_NODE_KIND", kind)
        assert scorta.auto_enabled() is auto, kind
    monkeypatch.setenv("EM_SCORTA_AUTO", "0")
    monkeypatch.setenv("EM_NODE_KIND", "field")
    assert scorta.auto_enabled() is False


def test_the_engine_is_emstudios_file_as_it_is():
    """`sync-scorta.sh` copies it; nobody edits it here. The copy says it is
    PT110's engine: it imports nothing of the bridge, and says its version."""
    src = (VENDOR / "training" / "em_training.py").read_text(encoding="utf-8")
    assert "def answer(path: str, raw: bytes, fetch=None, resolve=None)" in src
    assert "em_net" not in src.split("def fetch_package")[0]
    assert scorta.ENGINE_VERSION == "1.1.0"
