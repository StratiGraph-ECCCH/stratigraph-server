"""Le persone del nodo da campo: verificate, non verificate, riconciliate.

Decisioni di E.D. del 26 dicembre 2026: la verifica ORCID si fa solo
all'istituzionale; il campo eredita la fiducia col pacchetto firmato; chi arriva
in cantiere senza essere nel pacchetto si aggiunge lo stesso — scoraggiato, mai
impedito — segnato «non verificato» dovunque compaia il nome; al primo contatto
con l'istituzionale si riconcilia: attestato, oppure iD corretto con traccia.
Nessuna firma si perde e nessuna riattribuzione è silenziosa.

Le prove, nell'ordine del MICRO:

* A · la password offline data a chi è attestato da un nodo fidato e rifiutata a
  chi non lo è, con frasi distinte — nell'API e nello script;
* B · la persona creata senza rete nasce non verificata e si vede tale nelle
  rotte (console, `whoami`, i nomi che leggono gli strumenti);
* C · il giro di riconciliazione riempie `verified_by` e, rilanciato, non
  raddoppia niente; la correzione dell'iD sposta gli accessi e non le firme.
"""

from __future__ import annotations

import copy
import json
import os
import pathlib
import shutil
import subprocess

import pytest
from fastapi.testclient import TestClient

from app import keycloak_admin
from app import main as main_module
from app import peers as peers_module
from app import people as people_module
from app import transfer as transfer_module
from app import ws as ws_module
from app.access import Acl, Group, InMemoryAclStore, InMemoryGroupStore
from app.main import app

BRUNO = "0000-0001-5109-3700"      # operatore su tutti e due i nodi
CARLA = "0000-0002-9079-593X"      # verificata all'istituzionale, nel pacchetto
DARIO = "0000-0001-5000-0007"      # nel pacchetto, «da verificare»
ELENA = "0000-0002-1694-233X"      # arriva in cantiere: aggiunta senza rete
GIUSTO = "0000-0002-1825-0097"     # l'iD giusto di chi era stato scritto male
SBAGLIATO = "0000-0003-1415-9269"  # l'iD scritto male in cantiere
AUTH = {"Authorization": "Bearer t"}

REPO = pathlib.Path(__file__).resolve().parent.parent


class Node:
    def __init__(self, name):
        self.name = name
        self.people = people_module.InMemoryPeopleStore()
        self.acl = InMemoryAclStore()
        self.groups = InMemoryGroupStore()
        self.key = {}
        self.trust = {}
        self.peers = {}
        self.log = []


@pytest.fixture
def nodes(monkeypatch):
    central, field = Node("central.example"), Node("field.example")
    state = {"who": BRUNO, "mode": None}

    def be(node):
        monkeypatch.setattr(people_module, "PEOPLE_STORE", node.people)
        monkeypatch.setattr(people_module, "_MEMORY_LOG", node.log)
        monkeypatch.setattr(ws_module, "ACL_STORE", node.acl)
        monkeypatch.setattr(main_module, "ACL_STORE", node.acl)
        monkeypatch.setattr(ws_module, "GROUP_STORE", node.groups)
        monkeypatch.setattr(transfer_module, "_MEMORY_KEY", node.key)
        monkeypatch.setattr(transfer_module, "_MEMORY_TRUST", node.trust)
        monkeypatch.setattr(peers_module, "_MEMORY", node.peers)
        monkeypatch.setattr(main_module, "node_name", lambda: node.name)
        return node

    monkeypatch.setenv("EM_OPERATORS", BRUNO)
    for name in ("EM_ALLOW_TEST_PEOPLE", "EM_ACCREDITED_FILE", "EM_NODE_KEY_FILE", "EM_NODE_KIND",
                 "EM_KC_ADMIN_URL", "EM_KC_REALM", "EM_KC_ADMIN_USER", "EM_KC_ADMIN_PASSWORD"):
        monkeypatch.delenv(name, raising=False)

    class Enforcing:
        enforcing = True

        def describe(self):
            return "keycloak"

    def verify(token):
        claims = {"orcid": state["who"]}
        if state["mode"]:
            claims["em_auth"] = state["mode"]
        return claims

    for module in (ws_module, main_module):
        monkeypatch.setattr(module.authenticator, "settings", Enforcing())
        monkeypatch.setattr(module.authenticator, "verify", verify)
    return central, field, be, state


@pytest.fixture
def client():
    return TestClient(app)


class FakeKc:
    """Quanto basta di Keycloak per dare una password: nessuno è collegato a
    ORCID qui (un nodo da campo non parla con ORCID)."""

    def __init__(self):
        self.set = []

    def configured(self):
        return True

    def describe(self):
        return "fake"

    def user(self, orcid):
        return {"id": "id-" + orcid}

    def linked_to_orcid(self, user_id):
        return False

    def ensure_user(self, orcid, name, *, test=False):
        return {"created": True}

    def facts(self, orcid):
        return {"exists": True, "enabled": True, "orcid_linked": False, "password": False}

    def set_password(self, user_id, password, *, temporary=True):
        self.set.append((user_id, temporary))


def _twin(central, field, be, client):
    """Il gemellaggio com'è oggi: le due chiavi, l'indirizzo dell'istituzionale,
    il pacchetto delle persone dal centro al campo."""
    be(central)
    people_module.registry().put(people_module.Person(CARLA, "Carla", "user",
                                                      orcid_verified_at="2026-12-01T10:00:00+00:00"))
    people_module.registry().put(people_module.Person(DARIO, "Dario", "user"))
    central.acl.put("scavo", Acl(owner=CARLA, members={DARIO: "editor"}).as_dict())
    central_key = client.get("/v1/admin/node-key", headers=AUTH).json()
    package = client.post("/v1/admin/people-transfer/export", json={"rooms": ["scavo"]},
                          headers=AUTH).json()
    be(field)
    field_key = client.get("/v1/admin/node-key", headers=AUTH).json()
    client.put("/v1/admin/trusted-nodes/central.example",
               json={"public_key": central_key["public_key"]}, headers=AUTH)
    client.put("/v1/admin/peers/central.example", json={"address": "http://central.invalid/em"},
               headers=AUTH)
    done = client.post("/v1/admin/people-transfer/import", json={"package": package},
                       headers=AUTH).json()
    assert set(done["added"]) == {CARLA, DARIO}
    be(central)
    client.put("/v1/admin/trusted-nodes/field.example",
               json={"public_key": field_key["public_key"]}, headers=AUTH)
    be(field)


@pytest.fixture
def wire(nodes, client, monkeypatch):
    """Il filo: il `_post` di `peers` va sul client di prova dentro il nodo
    istituzionale, e torna al campo."""
    central, field, be, state = nodes
    calls = []

    def _post(where, path, context, data, headers, timeout):
        calls.append(path)
        be(central)
        try:
            r = client.post(path, json=json.loads(data))
        finally:
            be(field)
        if r.status_code != 200:
            return {}, f"{where} answered {r.status_code}: {r.json().get('detail')}"
        return r.json(), ""

    monkeypatch.setattr(peers_module, "_post", _post)
    return calls


# ── A · la regola della password, nell'API ───────────────────────────────────

def test_A_la_password_a_chi_e_attestato_e_rifiutata_con_frasi_distinte(nodes, client, monkeypatch):
    central, field, be, _ = nodes
    _twin(central, field, be, client)
    monkeypatch.setenv("EM_NODE_KIND", "field")
    fake = FakeKc()
    monkeypatch.setattr(keycloak_admin, "admin", lambda environ=None: fake)

    ok = client.post(f"/v1/admin/people/{CARLA}/password", json={"password": "campo-campo-1"},
                     headers=AUTH)
    assert ok.status_code == 200, ok.text
    assert ok.json()["way"] == "attested" and "campo-campo-1" not in ok.text

    # nel pacchetto ma «da verificare»: manca l'attestazione, e si dice come averla
    dario = client.post(f"/v1/admin/people/{DARIO}/password", json={"password": "campo-campo-1"},
                        headers=AUTH)
    assert dario.status_code == 409
    d = dario.json()["detail"]
    assert "neither way holds" in d and "a field node never talks to ORCID" in d
    assert "no node on this node's trust list attests" in d and "/v1/admin/people/reconcile" in d

    # mai entrata nel registro: la frase manda al pacchetto, non alla riconciliazione
    nobody = client.post(f"/v1/admin/people/{ELENA}/password", json={"password": "campo-campo-1"},
                         headers=AUTH)
    assert nobody.status_code == 409
    n = nobody.json()["detail"]
    assert "not in this node's register" in n and "people-transfer/import" in n
    assert n != d

    # l'attestatore esce dalla lista di fiducia: un'altra frase ancora
    client.delete("/v1/admin/trusted-nodes/central.example", headers=AUTH)
    gone = client.post(f"/v1/admin/people/{CARLA}/password", json={"password": "campo-campo-1"},
                       headers=AUTH)
    assert gone.status_code == 409
    assert "«central.example», which is not on this node's trust list" in gone.json()["detail"]
    assert fake.set == [("id-" + CARLA, True)]


def test_A_la_regola_si_legge_dal_registro_non_da_keycloak(nodes, client, monkeypatch, tmp_path):
    """`python -m app.people password-way` è la regola che lo script usa: legge
    il registro dove lo leggerebbe il server, senza la libreria delle firme."""
    reg_dir = tmp_path / "reg"
    store = people_module.DirectoryPeopleStore(reg_dir)
    people_module.People(store).put(people_module.Person(CARLA, "Carla", verified_by="central.example"))
    people_module.People(store).put(people_module.Person(DARIO, "Dario"))
    (reg_dir / "trusted-nodes.json").write_text(json.dumps({"nodes": {"central.example": {}}}))
    env = {k: v for k, v in os.environ.items() if not k.startswith("EM_")}
    env["EM_PEOPLE_DIR"] = str(reg_dir)
    env["EM_NODE_KIND"] = "field"

    def ask(orcid):
        done = subprocess.run(["python3", "-m", "app.people", "password-way", orcid], cwd=REPO,
                              env=env, capture_output=True, text=True, timeout=60)
        return done.returncode, json.loads(done.stdout)

    code, out = ask(CARLA)
    assert code == 0 and out["way"] == "attested" and out["verified_by"] == "central.example"
    code, out = ask(DARIO)
    assert code == 4 and out["way"] is None and "no node on this node's trust list" in out["why"]
    code, out = ask("0000-0002-1825-0098")
    assert code == 2


# ── A · lo script, contro un Keycloak finto e un registro vero ───────────────

needs_tools = pytest.mark.skipif(not (shutil.which("bash") and shutil.which("curl")),
                                 reason="bash and curl run the dev-stack scripts")


@pytest.fixture
def kc():
    from tests.test_l_accesso_sul_campo import FakeKeycloak
    fake = FakeKeycloak()
    yield fake
    fake.server.shutdown()


def _script(orcid, *, kc, reg_dir, stdin="Campo-1234\nCampo-1234\n"):
    env = {k: v for k, v in os.environ.items() if not k.startswith("EM_")}
    env.update({"KC_URL": kc.url, "KEYCLOAK_ADMIN": "admin",
                "KEYCLOAK_ADMIN_PASSWORD": "admin-pw-not-to-print", "DEV_REALM": "em-dev",
                "EM_SERVER_CONTAINER": "nessun-contenitore-di-prova",
                "EM_NODE_KIND": "field"})
    if reg_dir is not None:
        env["EM_PEOPLE_DIR"] = str(reg_dir)
    return subprocess.run(["bash", str(REPO / "dev-stack" / "offline-password.sh"), orcid],
                          input=stdin, capture_output=True, text=True, env=env, timeout=60)


@needs_tools
def test_A_lo_script_da_la_password_a_chi_e_attestato_senza_collegamento_ORCID(kc, tmp_path):
    reg_dir = tmp_path / "reg"
    store = people_module.DirectoryPeopleStore(reg_dir)
    people_module.People(store).put(people_module.Person(CARLA, "Carla", verified_by="central.example"))
    people_module.People(store).put(people_module.Person(DARIO, "Dario"))
    people_module.People(store).put(people_module.Person(
        ELENA, "Elena", unverified_at="2026-12-28T09:00:00+00:00", unverified_by=BRUNO))
    (reg_dir / "trusted-nodes.json").write_text(json.dumps({"nodes": {"central.example": {}}}))
    for who in (CARLA, DARIO, ELENA):
        kc.add(who, who, linked=False)

    done = _script(CARLA, kc=kc, reg_dir=reg_dir)
    assert done.returncode == 0, done.stderr
    assert "attested by «central.example»" in done.stdout
    assert kc.password_body == {"type": "password", "temporary": True, "value": "Campo-1234"}
    for secret in ("Campo-1234", "admin-pw-not-to-print", "fake-admin-token"):
        assert secret not in done.stdout + done.stderr

    kc.password_body = None
    refused = _script(DARIO, kc=kc, reg_dir=reg_dir)
    assert refused.returncode == 4
    assert "neither way holds" in refused.stderr and "a field node never talks to ORCID" in refused.stderr
    assert "no node on this node's trust list attests" in refused.stderr
    assert kc.password_body is None

    # aggiunta senza rete, sapendolo: scoraggiato, mai impedito — e detto
    declared = _script(ELENA, kc=kc, reg_dir=reg_dir)
    assert declared.returncode == 0, declared.stderr
    assert "NOT VERIFIED" in declared.stdout and "Not verified" in declared.stderr
    assert "Campo-1234" not in declared.stdout + declared.stderr


@needs_tools
def test_A_lo_script_senza_registro_dice_quale_strada_non_ha_potuto_guardare(kc):
    kc.add(DARIO, DARIO, linked=False)
    done = _script(DARIO, kc=kc, reg_dir=None)
    assert done.returncode == 4
    assert "never signed in with ORCID" in done.stderr
    assert "attested by a trusted institutional" in done.stderr and "EM_PEOPLE_DIR" in done.stderr
    assert not [c for c in kc.calls if c[1].endswith("/reset-password")]


# ── B · «non verificata» si vede ─────────────────────────────────────────────

def test_B_la_persona_creata_senza_rete_nasce_non_verificata_e_si_vede(nodes, client, monkeypatch):
    central, field, be, state = nodes
    _twin(central, field, be, client)
    monkeypatch.setenv("EM_NODE_KIND", "field")
    made = client.put(f"/v1/admin/people/{ELENA}", json={"name": "Elena", "unverified": True},
                      headers=AUTH)
    assert made.status_code == 200, made.text
    view = made.json()
    assert view["verification"] == "unverified" and view["unverified_declared"] is True
    assert any("Not verified" in n and "counts like any other signature" in n
               for n in view["notes"])
    assert people_module.registry().get(ELENA).unverified_by == BRUNO
    assert [e for e in people_module.read_log() if e["kind"] == "person.put"
            and e.get("orcid") == ELENA and e.get("unverified")]

    # la console
    people = client.get("/v1/admin/people", headers=AUTH).json()
    by = {p["orcid"]: p for p in people["people"]}
    assert by[ELENA]["verification"] == "unverified"
    assert by[CARLA]["verification"] == "attested" and by[CARLA]["verified_by"] == "central.example"
    assert by[DARIO]["verification"] == "unverified" and not by[DARIO]["unverified_declared"]
    assert people["verification"]["unverified"] == 2 and "reconcile" in people["unverified_note"]

    # whoami di Elena, entrata con la password del nodo
    state.update(who=ELENA, mode="node_password")
    me = client.get("/v1/whoami", headers=AUTH).json()
    assert me["verification"] == "unverified" and "Not verified" in me["unverified_note"]
    state.update(who=CARLA)
    me = client.get("/v1/whoami", headers=AUTH).json()
    assert me["verification"] == "attested" and me["verified_by"] == "central.example"
    assert me["unverified_note"] is None

    # i nomi che gli strumenti leggono accanto a una firma
    names = client.get(f"/v1/people?ids={ELENA},{CARLA}", headers=AUTH).json()["people"]
    assert [(n["orcid"], n["verification"]) for n in names] == [(ELENA, "unverified"),
                                                                (CARLA, "attested")]


def test_B_il_segno_non_si_mette_su_chi_e_gia_attestato(nodes, client):
    central, field, be, _ = nodes
    _twin(central, field, be, client)
    again = client.put(f"/v1/admin/people/{CARLA}", json={"unverified": True}, headers=AUTH).json()
    assert again["verification"] == "attested" and not again["unverified_declared"]
    assert any("mark is not set" in n for n in again["notes"])


def test_B_un_accesso_ORCID_qui_verifica_e_toglie_il_segno(nodes, client):
    central, field, be, state = nodes
    be(central)
    client.put(f"/v1/admin/people/{ELENA}", json={"name": "Elena"}, headers=AUTH)
    state.update(who=ELENA, mode="orcid")
    me = client.get("/v1/whoami", headers=AUTH).json()
    assert me["verification"] == "orcid" and me["unverified_note"] is None
    first = people_module.registry().get(ELENA).orcid_verified_at
    assert first
    client.get("/v1/whoami", headers=AUTH)
    assert people_module.registry().get(ELENA).orcid_verified_at == first


# ── C · la riconciliazione al rientro ────────────────────────────────────────

def test_C_la_riconciliazione_riempie_verified_by_e_rilanciata_non_raddoppia(nodes, client, wire, monkeypatch):
    central, field, be, state = nodes
    _twin(central, field, be, client)
    client.put(f"/v1/admin/people/{ELENA}", json={"name": "Elena", "unverified": True}, headers=AUTH)
    # Elena firma: il suo lavoro è suo, in una stanza del campo
    field.acl.put("cantiere", Acl(owner=BRUNO, members={ELENA: "editor"}).as_dict())
    signed = {"nodes": [{"id": "US7", "data": {"created_by": ELENA}}]}

    first = client.post("/v1/admin/people/reconcile", json={"peer": "central.example"},
                        headers=AUTH).json()
    assert first["reached"] is True, first
    assert first["presented"] == sorted([DARIO, ELENA]) and first["attested"] == []
    assert {w["orcid"] for w in first["waiting"]} == {DARIO, ELENA}
    assert all("signs in with ORCID" in w["why"] for w in first["waiting"])
    assert wire == ["/v1/sync/people"]

    # all'istituzionale Elena è «presentata dal campo», una volta sola
    be(central)
    assert people_module.registry().get(ELENA).presented_by == "field.example"
    be(field)
    again = client.post("/v1/admin/people/reconcile", json={"peer": "central.example"},
                        headers=AUTH).json()
    assert again["attested"] == [] and len(again["waiting"]) == 2
    be(central)
    presented = [e for e in people_module.read_log() if e["kind"] == "person.presented"]
    assert sorted(e["orcid"] for e in presented) == sorted([DARIO, ELENA])

    # Elena fa l'accesso ORCID all'istituzionale
    client.put(f"/v1/admin/people/{ELENA}", json={"name": "Elena"}, headers=AUTH)
    state.update(who=ELENA, mode="orcid")
    assert client.get("/v1/whoami", headers=AUTH).json()["verification"] == "orcid"
    state.update(who=BRUNO, mode=None)
    be(field)

    third = client.post("/v1/admin/people/reconcile", json={"peer": "central.example"},
                        headers=AUTH).json()
    assert third["attested"] == [ELENA]
    elena = people_module.registry().get(ELENA)
    assert elena.verified_by == "central.example" and elena.verified_at
    assert elena.unverified_at            # la storia resta
    assert client.get(f"/v1/people?ids={ELENA}", headers=AUTH).json()["people"][0][
        "verification"] == "attested"
    state.update(who=ELENA, mode="node_password")
    assert client.get("/v1/whoami", headers=AUTH).json()["unverified_note"] is None
    state.update(who=BRUNO, mode=None)

    # rilanciata: Elena non è più presentata, niente si raddoppia
    fourth = client.post("/v1/admin/people/reconcile", json={"peer": "central.example"},
                         headers=AUTH).json()
    assert fourth["presented"] == [DARIO] and fourth["attested"] == []
    attested = [e for e in people_module.read_log() if e["kind"] == "person.attested"]
    assert [e["orcid"] for e in attested] == [ELENA]
    # e la firma resta di chi l'ha fatta
    assert signed == {"nodes": [{"id": "US7", "data": {"created_by": ELENA}}]}
    assert field.acl.get("cantiere")["members"] == {ELENA: "editor"}


def test_C_un_attestato_da_un_nodo_non_fidato_non_si_prende(nodes, client, wire):
    central, field, be, _ = nodes
    _twin(central, field, be, client)
    client.put(f"/v1/admin/people/{ELENA}", json={"name": "Elena", "unverified": True}, headers=AUTH)
    be(central)
    client.delete("/v1/admin/trusted-nodes/field.example", headers=AUTH)
    be(field)
    out = client.post("/v1/admin/people/reconcile", json={"peer": "central.example"},
                      headers=AUTH).json()
    assert out["reached"] is False and "403" in out["why"] and "trust list" in out["why"]
    assert people_module.registry().get(ELENA).verified_by is None


def test_C_la_porta_rifiuta_una_busta_senza_firma_fidata(nodes, client):
    central, field, be, _ = nodes
    be(central)
    envelope = transfer_module.sealed(transfer_module.RECONCILE, "sconosciuto",
                                      people=[{"orcid": ELENA}])
    assert client.post("/v1/sync/people", json=envelope).status_code == 403
    forged = copy.deepcopy(envelope)
    forged["format"] = transfer_module.FORMAT
    assert client.post("/v1/sync/people", json=forged).status_code == 403


def test_C_l_iD_corretto_all_istituzionale_scende_e_le_firme_restano(nodes, client, wire):
    central, field, be, state = nodes
    _twin(central, field, be, client)
    client.put(f"/v1/admin/people/{SBAGLIATO}", json={"name": "Franca", "unverified": True},
               headers=AUTH)
    field.acl.put("cantiere", Acl(owner=SBAGLIATO, members={ELENA: "viewer"}).as_dict())
    field.acl.put("magazzino", Acl(owner=BRUNO, members={SBAGLIATO: "editor"}).as_dict())
    ws_module.groups().put(Group("rilievo", "Rilievo", [SBAGLIATO], owner=BRUNO))
    document = {"nodes": [{"id": "US9", "data": {"created_by": SBAGLIATO,
                                                 "modified_by": SBAGLIATO}}]}
    before = copy.deepcopy(document)

    client.post("/v1/admin/people/reconcile", json={"peer": "central.example"}, headers=AUTH)
    # all'istituzionale il gestore vede l'iD presentato e lo corregge; la persona
    # giusta fa l'accesso ORCID lì
    be(central)
    fixed = client.post(f"/v1/admin/people/{SBAGLIATO}/correct", json={"to": GIUSTO},
                        headers=AUTH)
    assert fixed.status_code == 200, fixed.text
    state.update(who=GIUSTO, mode="orcid")
    client.get("/v1/whoami", headers=AUTH)
    state.update(who=BRUNO, mode=None)
    be(field)

    out = client.post("/v1/admin/people/reconcile", json={"peer": "central.example"},
                      headers=AUTH).json()
    assert [(c["orcid"], c["to"], c["changed"]) for c in out["corrected"]] == [(SBAGLIATO, GIUSTO, True)]
    assert sorted(out["corrected"][0]["rooms"]) == ["cantiere", "magazzino"]
    assert out["corrected"][0]["groups"] == ["rilievo"]
    reg = people_module.registry()
    assert reg.get(SBAGLIATO).corrected_to == GIUSTO
    assert reg.get(GIUSTO).name == "Franca" and reg.get(GIUSTO).verified_by == "central.example"
    assert field.acl.get("cantiere")["owner"] == GIUSTO
    assert field.acl.get("magazzino")["members"] == {GIUSTO: "editor"}
    assert ws_module.groups().get("rilievo").has(GIUSTO)
    # la traccia nel registro del nodo, con chi ha deciso
    (trace,) = [e for e in people_module.read_log() if e["kind"] == "person.corrected"]
    assert trace["orcid"] == SBAGLIATO and trace["to"] == GIUSTO
    assert trace["by"] == "node:central.example" and "central.example" in trace["decided_at"]
    # le firme restano com'erano, e chi le mostra sa a chi vanno
    assert document == before
    name = client.get(f"/v1/people?ids={SBAGLIATO}", headers=AUTH).json()["people"][0]
    assert name["verification"] == "corrected" and name["corrected_to"] == GIUSTO
    # rilanciata: niente due volte
    again = client.post("/v1/admin/people/reconcile", json={"peer": "central.example"},
                        headers=AUTH).json()
    assert again["corrected"] == [] and SBAGLIATO not in again["presented"]
    assert len([e for e in people_module.read_log() if e["kind"] == "person.corrected"]) == 1


def test_C_la_correzione_sul_campo_rifiuta_un_secondo_iD_diverso(nodes, client):
    central, field, be, _ = nodes
    be(field)
    client.put(f"/v1/admin/people/{SBAGLIATO}", json={"unverified": True}, headers=AUTH)
    assert client.post(f"/v1/admin/people/{SBAGLIATO}/correct", json={"to": GIUSTO},
                       headers=AUTH).json()["changed"] is True
    assert client.post(f"/v1/admin/people/{SBAGLIATO}/correct", json={"to": GIUSTO},
                       headers=AUTH).json()["changed"] is False
    other = client.post(f"/v1/admin/people/{SBAGLIATO}/correct", json={"to": ELENA}, headers=AUTH)
    assert other.status_code == 409 and "already corrected" in other.json()["detail"]
    assert client.post(f"/v1/admin/people/{SBAGLIATO}/correct", json={"to": "1234"},
                       headers=AUTH).status_code == 400


def test_C_l_attestato_vale_anche_se_l_istituzionale_si_chiama_altrimenti(nodes, client, wire, monkeypatch):
    """Sulla coppia il campo tiene il Pi come `pi-isn`, mentre il Pi firma col
    proprio nome (`host:porta`). Conta la chiave fidata sotto il nome chiamato,
    e l'attestazione si registra con quel nome."""
    central, field, be, state = nodes
    _twin(central, field, be, client)
    client.put(f"/v1/admin/people/{ELENA}", json={"name": "Elena", "unverified": True}, headers=AUTH)
    be(central)
    client.put(f"/v1/admin/people/{ELENA}", json={"name": "Elena"}, headers=AUTH)
    state.update(who=ELENA, mode="orcid")
    client.get("/v1/whoami", headers=AUTH)
    state.update(who=BRUNO, mode=None)
    original_be = be

    def be_named(node):
        original_be(node)
        if node is central:
            monkeypatch.setattr(main_module, "node_name", lambda: "pi-isn.local:8443")
        return node

    # il filo: l'istituzionale risponde firmando col proprio nome
    def _post(where, path, context, data, headers, timeout):
        be_named(central)
        try:
            r = client.post(path, json=json.loads(data))
        finally:
            original_be(field)
        return (r.json(), "") if r.status_code == 200 else ({}, f"{r.status_code}: {r.text}")

    monkeypatch.setattr(peers_module, "_post", _post)
    original_be(field)
    out = client.post("/v1/admin/people/reconcile", json={"peer": "central.example"},
                      headers=AUTH).json()
    assert out["reached"] is True and out["attested"] == [ELENA], out
    assert people_module.registry().get(ELENA).verified_by == "central.example"
    assert people_module.verification(people_module.registry().get(ELENA)) == "attested"
