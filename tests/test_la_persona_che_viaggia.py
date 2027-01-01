"""La persona che viaggia: nome, immagine e lingua fra centro e campo (1 gen
2027, MICRO-angolo-5, dallo studio «chi sono e dove lavoro»; E.D., 12:44:
dentro lo scope del 21 gennaio).

Misurato prima, sul codice di 1ed1837: il pacchetto firmato delle persone
(`app/transfer.py`) portava iD, nome, profilo proposto, attestazione e gruppi;
lingua e immagine (angolo-4) restavano sul nodo dove la persona le aveva
scelte. Adesso (`app/travelling.py`):

1. vince il dato cambiato per ultimo dalla persona, con data e nodo d'origine;
   il gestore non scavalca la persona (togliere un'immagine vale sul suo nodo);
   il nome tiene le regole di `name_from`;
2. le date si riportano all'orologio di chi riceve; quando l'ora non si sa, lo
   si dice;
3. l'immagine passa per ultima, una per richiesta, e il resto non la aspetta;
4. password, gettoni ed e-mail restano a casa;
5. un nodo di prima accetta il pacchetto nuovo ignorando i campi nuovi;
6. togliere viaggia quanto mettere.

Chiuso quando: un'immagine messa al centro si vede sul campo dopo la
sincronizzazione, e una lingua cambiata sul campo torna al centro.
"""

from __future__ import annotations

import asyncio
import base64
import datetime as dt
import io
import json
import pathlib
import subprocess
import sys

import pytest
from fastapi.testclient import TestClient

from app import delivery, my_account, travelling
from app import main as main_module
from app import peers as peers_module
from app import people as people_module
from app import transfer as transfer_module
from app import ws as ws_module
from app.access import Acl, InMemoryAclStore, InMemoryGroupStore
from app.main import app

pytest.importorskip("PIL")
from PIL import Image  # noqa: E402

REPO = pathlib.Path(__file__).resolve().parent.parent
BRUNO = "0000-0001-5109-3700"      # operatore su tutti e due i nodi
CARLA = "0000-0002-9079-593X"      # viaggia dal centro al campo
DARIO = "0000-0001-5000-0007"      # viaggia anche lui
AUTH = {"Authorization": "Bearer finto"}
CENTRO, CAMPO = "central.example", "field.example"


class Node:
    def __init__(self, name):
        self.name = name
        self.people = people_module.InMemoryPeopleStore()
        self.acl = InMemoryAclStore()
        self.groups = InMemoryGroupStore()
        self.key, self.trust, self.peers, self.log = {}, {}, {}, []
        self.pictures = my_account.MemoryPictures()


@pytest.fixture
def nodes(monkeypatch):
    central, field = Node(CENTRO), Node(CAMPO)
    state = {"who": BRUNO}

    def be(node):
        monkeypatch.setattr(people_module, "PEOPLE_STORE", node.people)
        monkeypatch.setattr(people_module, "_MEMORY_LOG", node.log)
        monkeypatch.setattr(ws_module, "ACL_STORE", node.acl)
        monkeypatch.setattr(main_module, "ACL_STORE", node.acl)
        monkeypatch.setattr(ws_module, "GROUP_STORE", node.groups)
        monkeypatch.setattr(transfer_module, "_MEMORY_KEY", node.key)
        monkeypatch.setattr(transfer_module, "_MEMORY_TRUST", node.trust)
        monkeypatch.setattr(peers_module, "_MEMORY", node.peers)
        monkeypatch.setattr(my_account, "PICTURES", node.pictures)
        monkeypatch.setattr(main_module, "node_name", lambda: node.name)
        return node

    monkeypatch.setenv("EM_OPERATORS", BRUNO)
    for name in ("EM_ALLOW_TEST_PEOPLE", "EM_ACCREDITED_FILE", "EM_NODE_KEY_FILE", "EM_NODE_KIND",
                 "EM_KC_ADMIN_URL", "EM_KC_REALM", "EM_KC_ADMIN_USER", "EM_KC_ADMIN_PASSWORD"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(main_module, "_TRAVEL_LAST", {})

    class Enforcing:
        enforcing = True

        def describe(self):
            return "keycloak"

    for module in (ws_module, main_module):
        monkeypatch.setattr(module.authenticator, "settings", Enforcing())
        monkeypatch.setattr(module.authenticator, "verify", lambda token: {"orcid": state["who"]})
    return central, field, be, state


@pytest.fixture
def client():
    return TestClient(app)


def _photo(color=(200, 60, 30)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (500, 400), color).save(out, format="JPEG")
    return out.getvalue()


def _as(state, who):
    state["who"] = who


def _put_picture(client, state, who, color=(200, 60, 30)):
    _as(state, who)
    r = client.put("/v1/me/picture", content=_photo(color), headers=AUTH)
    _as(state, BRUNO)
    assert r.status_code == 200, r.text
    return r.json()["picture"]["sha"]


def _set_lang(client, state, who, lang):
    _as(state, who)
    r = client.patch("/v1/me/profile", json={"lang": lang}, headers=AUTH)
    _as(state, BRUNO)
    assert r.status_code == 200, r.text
    return r.json()


def _profile(client, state, who):
    _as(state, who)
    r = client.get("/v1/me/profile", headers=AUTH).json()
    _as(state, BRUNO)
    return r


def _centre(central, be):
    be(central)
    reg = people_module.registry()
    reg.put(people_module.Person(CARLA, "Carla", "user", added_by=BRUNO,
                                 orcid_verified_at="2026-12-01T10:00:00+00:00"))
    reg.put(people_module.Person(DARIO, "Dario", "user", added_by=BRUNO))
    central.acl.put("scavo", Acl(owner=CARLA, members={DARIO: "editor"}).as_dict())


def _twin(central, field, be, client, *, package=None):
    """Le due chiavi, l'indirizzo, il pacchetto dal centro al campo."""
    be(central)
    central_key = client.get("/v1/admin/node-key", headers=AUTH).json()
    if package is None:
        package = client.post("/v1/admin/people-transfer/export", json={"rooms": ["scavo"]},
                              headers=AUTH).json()
    be(field)
    field_key = client.get("/v1/admin/node-key", headers=AUTH).json()
    client.put(f"/v1/admin/trusted-nodes/{CENTRO}", json={"public_key": central_key["public_key"]},
               headers=AUTH)
    client.put(f"/v1/admin/peers/{CENTRO}", json={"address": "http://central.invalid/em"},
               headers=AUTH)
    done = client.post("/v1/admin/people-transfer/import", json={"package": package},
                       headers=AUTH).json()
    be(central)
    client.put(f"/v1/admin/trusted-nodes/{CAMPO}", json={"public_key": field_key["public_key"]},
               headers=AUTH)
    be(field)
    return done


@pytest.fixture
def wire(nodes, client, monkeypatch):
    """Il filo: il `_post` di `peers` va dentro il nodo istituzionale e torna.
    `cut` fa cadere la linea sulle porte nominate."""
    central, field, be, _ = nodes
    calls, cut = [], set()

    def _post(where, path, context, data, headers, timeout):
        calls.append(path)
        if path in cut:
            return {}, f"{where} did not answer: timed out"
        be(central)
        try:
            r = client.post(path, json=json.loads(data))
        finally:
            be(field)
        if r.status_code != 200:
            return {}, f"{where} answered {r.status_code}: {r.json().get('detail')}"
        return r.json(), ""

    monkeypatch.setattr(peers_module, "_post", _post)
    return calls, cut


def _walk_keys(value):
    if isinstance(value, dict):
        for k, v in value.items():
            yield k
            yield from _walk_keys(v)
    elif isinstance(value, list):
        for v in value:
            yield from _walk_keys(v)


# ── 1 · il pacchetto porta lingua e immagine ─────────────────────────────────

def test_il_pacchetto_porta_lingua_e_immagine_con_data_e_nodo_d_origine(nodes, client):
    central, field, be, state = nodes
    _centre(central, be)
    _set_lang(client, state, CARLA, "it")
    sha = _put_picture(client, state, CARLA)
    package = client.post("/v1/admin/people-transfer/export", json={"rooms": ["scavo"]},
                          headers=AUTH).json()
    carla = next(p for p in package["people"] if p["orcid"] == CARLA)
    assert carla["lang"]["value"] == "it" and carla["lang"]["from"] == CENTRO
    assert carla["picture"]["sha"] == sha and carla["picture"]["from"] == CENTRO
    dario = next(p for p in package["people"] if p["orcid"] == DARIO)
    assert "lang" not in dario and "picture" not in dario, "solo quello che la persona ha scelto"
    assert list(package["pictures"]) == [CARLA]

    done = _twin(central, field, be, client, package=package)
    assert done["travel"]["lang"] == 1 and done["travel"]["picture"] == 1
    here = _profile(client, state, CARLA)
    assert here["lang"] == "it" and here["lang_from"] == CENTRO
    assert here["picture"]["set"] and here["picture"]["sha"] == sha
    assert here["picture"]["from"] == CENTRO
    seen = client.get(f"/v1/people/{CARLA}/picture", headers=AUTH)
    assert seen.status_code == 200 and my_account.fingerprint(seen.content) == sha
    kinds = [e["kind"] for e in people_module.read_log()]
    assert "person.lang_arrived" in kinds and "person.picture_arrived" in kinds


def test_password_gettoni_ed_email_restano_a_casa_anche_coi_campi_nuovi(nodes, client):
    """La prova di sempre (`test_people_transfer`), allargata: ogni chiave del
    pacchetto e delle righe è fra quelle dette, e i byte sono un JPEG."""
    central, field, be, state = nodes
    _centre(central, be)
    _set_lang(client, state, CARLA, "en")
    _put_picture(client, state, CARLA)
    package = client.post("/v1/admin/people-transfer/export", json={"rooms": ["scavo"]},
                          headers=AUTH).json()
    assert set(package) <= {"format", "version", "from", "made_at", "made_by", "rooms", "people",
                            "groups", "pictures", "public_key", "signature"}
    for row in package["people"]:
        assert set(row) <= {"orcid", "name", "profile", "verified", "test", "groups"} | \
            travelling.ROW_KEYS
        assert set(row.get("lang") or {}) <= travelling.LANG_KEYS
        assert set(row.get("picture") or {}) <= travelling.PICTURE_KEYS
    secret = {"password", "token", "email", "e-mail", "mail", "secret", "refresh_token",
              "access_token", "credential"}
    assert not {k.lower() for k in _walk_keys(package)} & secret
    for b64 in package["pictures"].values():
        assert base64.b64decode(b64)[:3] == b"\xff\xd8\xff"
    # e nella busta della riconciliazione
    fields = main_module._travel_fields()
    assert not {k.lower() for k in _walk_keys(fields)} & secret
    for row in fields["travel"]:
        assert set(row) <= travelling.ROW_KEYS


# ── 2 · chiuso quando ────────────────────────────────────────────────────────

def test_chiuso_quando_l_immagine_del_centro_si_vede_sul_campo_e_la_lingua_del_campo_torna(
        nodes, client, wire):
    central, field, be, state = nodes
    calls, _ = wire
    _centre(central, be)
    _twin(central, field, be, client)
    assert _profile(client, state, CARLA)["picture"]["set"] is False

    be(central)
    sha = _put_picture(client, state, CARLA, color=(10, 150, 90))
    be(field)
    _set_lang(client, state, CARLA, "ro")

    done = client.post("/v1/admin/people/travel", json={"peer": CENTRO}, headers=AUTH).json()
    assert done["reached"] is True, done
    assert done["sent_there"]["lang"] == 1
    assert done["pictures"]["taken"] == [CARLA] and done["pictures"]["why"] == ""
    assert calls == ["/v1/sync/people", "/v1/sync/people/picture"], \
        "prima le righe corte, poi l'immagine, una per richiesta"
    here = _profile(client, state, CARLA)
    assert here["picture"]["set"] and here["picture"]["sha"] == sha
    assert here["picture"]["from"] == CENTRO and here["picture"]["arriving"] is False
    assert my_account.fingerprint(
        client.get(f"/v1/people/{CARLA}/picture", headers=AUTH).content) == sha

    be(central)
    there = _profile(client, state, CARLA)
    assert there["lang"] == "ro" and there["lang_from"] == CAMPO
    be(field)
    # rilanciato: niente si muove, niente si raddoppia
    calls.clear()
    again = client.post("/v1/admin/people/travel", json={"peer": CENTRO}, headers=AUTH).json()
    assert again["arrived"]["lang"] == 0 and again["arrived"]["waiting"] == 0
    assert calls == ["/v1/sync/people"]
    assert client.get("/v1/admin/people/travel", headers=AUTH).json()["peers"][CENTRO]["reached"]


def test_l_immagine_messa_sul_campo_va_al_centro_e_la_riconciliazione_la_porta(nodes, client, wire):
    central, field, be, state = nodes
    _centre(central, be)
    _twin(central, field, be, client)
    sha = _put_picture(client, state, DARIO, color=(0, 0, 200))
    out = client.post("/v1/admin/people/reconcile", json={"peer": CENTRO}, headers=AUTH).json()
    assert out["reached"] is True and out["travel"]["pictures"]["given"] == [DARIO]
    be(central)
    assert _profile(client, state, DARIO)["picture"]["sha"] == sha


# ── 3 · chi vince ────────────────────────────────────────────────────────────

def test_vince_l_ultimo_cambio_della_persona_e_un_dato_vecchio_non_scavalca(nodes, client, wire):
    central, field, be, state = nodes
    _centre(central, be)
    _twin(central, field, be, client)
    _set_lang(client, state, CARLA, "es")            # sul campo, prima
    be(central)
    _set_lang(client, state, CARLA, "pl")            # al centro, dopo
    carla = people_module.registry().get(CARLA)
    carla.lang_at = "2030-01-01T00:00:00+00:00"      # chiaramente dopo
    people_module.registry().put(carla)
    be(field)
    client.post("/v1/admin/people/travel", json={"peer": CENTRO}, headers=AUTH)
    assert _profile(client, state, CARLA)["lang"] == "pl"
    be(central)
    assert _profile(client, state, CARLA)["lang"] == "pl", "il dato più vecchio del campo non passa"


def test_a_pari_data_decide_il_nome_del_nodo_uguale_sui_due_lati():
    a = travelling._key("2027-01-01T10:00:00+00:00", CAMPO)
    b = travelling._key("2027-01-01T10:00:00+00:00", CENTRO)
    assert a > b and max(a, b) == max(b, a)


def test_il_gestore_toglie_sul_suo_nodo_e_il_gesto_non_viaggia(nodes, client, wire):
    central, field, be, state = nodes
    _centre(central, be)
    sha = _put_picture(client, state, CARLA)
    _twin(central, field, be, client)
    assert _profile(client, state, CARLA)["picture"]["sha"] == sha
    # il gestore del campo la toglie
    assert client.delete(f"/v1/admin/people/{CARLA}/picture", headers=AUTH).json()["removed"]
    client.post("/v1/admin/people/travel", json={"peer": CENTRO}, headers=AUTH)
    assert _profile(client, state, CARLA)["picture"]["set"] is False, \
        "l'immagine più vecchia del centro non torna sopra il gesto del gestore"
    be(central)
    assert _profile(client, state, CARLA)["picture"]["sha"] == sha, \
        "al centro nessun gestore l'ha tolta: resta"
    # la persona ne mette una nuova, dopo: vale di nuovo anche sul campo
    newer = _put_picture(client, state, CARLA, color=(1, 2, 3))
    carla = people_module.registry().get(CARLA)
    carla.picture_at = "2030-01-01T00:00:00+00:00"
    people_module.registry().put(carla)
    be(field)
    client.post("/v1/admin/people/travel", json={"peer": CENTRO}, headers=AUTH)
    assert _profile(client, state, CARLA)["picture"]["sha"] == newer


def test_il_nome_tiene_le_regole_di_name_from_e_non_viaggia_sopra_quello_di_qui(nodes, client, wire):
    central, field, be, state = nodes
    _centre(central, be)
    _twin(central, field, be, client)
    carla = people_module.registry().get(CARLA)
    carla.name, carla.name_from = "Carla (campo)", "hand"
    people_module.registry().put(carla)
    be(central)
    carla = people_module.registry().get(CARLA)
    carla.name, carla.name_from = "Carla Bianchi", "orcid"
    people_module.registry().put(carla)
    _set_lang(client, state, CARLA, "el")
    be(field)
    client.post("/v1/admin/people/travel", json={"peer": CENTRO}, headers=AUTH)
    assert people_module.registry().get(CARLA).name == "Carla (campo)"
    assert _profile(client, state, CARLA)["lang"] == "el"


# ── 4 · l'orologio ───────────────────────────────────────────────────────────

def test_le_date_si_riportano_all_orologio_di_chi_riceve(nodes, client):
    central, field, be, state = nodes
    _centre(central, be)
    carla = people_module.registry().get(CARLA)
    carla.lang, carla.lang_at, carla.lang_from = "it", "2027-01-01T10:10:00+00:00", CENTRO
    people_module.registry().put(carla)
    # un campo un'ora avanti: la sua «10:05 + un'ora» sono le 10:05 di qui
    row = {"orcid": CARLA, "lang": {"value": "en", "at": "2027-01-01T11:05:00+00:00",
                                    "from": CAMPO}}
    done = travelling.take_rows([row], sender=CAMPO, skew=3600)
    assert done["lang"] == [] and people_module.registry().get(CARLA).lang == "it"
    # senza lo scarto avrebbe vinto
    assert travelling._key("2027-01-01T11:05:00+00:00", CAMPO) > \
        travelling._key("2027-01-01T10:10:00+00:00", CENTRO)
    made = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=1)).isoformat()
    assert travelling.skew_of(made) == pytest.approx(3600, abs=2)
    assert travelling.skew_of(dt.datetime.now(dt.timezone.utc).isoformat()) == 0.0, \
        "il viaggio non è uno scarto"


def test_quando_l_ora_non_si_sa_lo_si_dice_e_il_dato_vale_dall_arrivo(nodes, client, monkeypatch):
    central, field, be, state = nodes
    _centre(central, be)
    # sul campo: la lingua scelta prima che la macchina ripartisse
    monkeypatch.setattr(travelling, "boot", lambda: "avvio-1")
    carla = people_module.registry().get(CARLA)
    travelling.mark_lang(carla, "it", CAMPO)
    carla.lang_at = "2026-06-01T00:00:00+00:00"       # un'ora senza senso dopo il riavvio
    monkeypatch.setattr(travelling, "boot", lambda: "avvio-2")
    row = travelling.row_of(carla)
    assert row["lang"]["clock"] == "unknown"
    # al centro la persona aveva scelto altro, a gennaio
    other = people_module.Person(CARLA, "Carla", lang="en", lang_at="2027-01-01T09:00:00+00:00",
                                 lang_from=CENTRO)
    people_module.registry().put(other)
    done = travelling.take_rows([row], sender=CAMPO)
    assert done["lang"] == [CARLA] and done["unknown_clock"] == [CARLA]
    assert people_module.registry().get(CARLA).lang == "it"
    event = [e for e in people_module.read_log() if e["kind"] == "person.lang_arrived"][-1]
    assert event["clock"] == "not_known"


# ── 5 · l'immagine passa per ultima ──────────────────────────────────────────

def test_su_una_linea_povera_l_immagine_aspetta_e_il_resto_arriva(nodes, client, wire):
    central, field, be, state = nodes
    calls, cut = wire
    _centre(central, be)
    _twin(central, field, be, client)
    be(central)
    sha = _put_picture(client, state, CARLA)
    _set_lang(client, state, CARLA, "it")
    be(field)
    cut.add("/v1/sync/people/picture")
    done = client.post("/v1/admin/people/travel", json={"peer": CENTRO}, headers=AUTH).json()
    assert done["arrived"]["lang"] == 1 and done["arrived"]["waiting"] == 1
    assert "did not answer" in done["pictures"]["why"]
    here = _profile(client, state, CARLA)
    assert here["lang"] == "it", "la lingua non aspetta l'immagine"
    assert here["picture"]["set"] is False and here["picture"]["arriving"] is True
    cut.clear()
    again = client.post("/v1/admin/people/travel", json={"peer": CENTRO}, headers=AUTH).json()
    assert again["pictures"]["taken"] == [CARLA]
    assert _profile(client, state, CARLA)["picture"]["sha"] == sha


def test_byte_che_non_corrispondono_all_impronta_non_si_prendono(nodes, client):
    central, field, be, state = nodes
    _centre(central, be)
    sha = _put_picture(client, state, CARLA)
    package = client.post("/v1/admin/people-transfer/export", json={"rooms": ["scavo"]},
                          headers=AUTH).json()
    carla = people_module.registry().get(CARLA)
    assert travelling.good_jpeg(my_account.PICTURES.get(CARLA), sha)
    assert not travelling.good_jpeg(_photo(), my_account.fingerprint(_photo())), \
        "un JPEG che non è il quadrato di 256 px del nodo"
    assert not travelling.good_jpeg(my_account.PICTURES.get(CARLA), "0" * 16)
    assert carla.picture_sha == sha and package["pictures"][CARLA]


def test_il_pacchetto_porta_le_immagini_fino_al_tetto_le_altre_arrivano_al_giro(nodes, client, monkeypatch):
    central, field, be, state = nodes
    _centre(central, be)
    _put_picture(client, state, CARLA)
    _put_picture(client, state, DARIO, color=(9, 9, 9))
    monkeypatch.setattr(travelling, "PACKAGE_PICTURES_MAX", len(my_account.PICTURES.get(CARLA)))
    package = client.post("/v1/admin/people-transfer/export", json={"rooms": ["scavo"]},
                          headers=AUTH).json()
    assert len(package["pictures"]) == 1
    done = _twin(central, field, be, client, package=package)
    assert done["travel"]["picture"] == 1 and done["travel"]["waiting"] == 1
    assert any("first synchronisation" in n for n in done["notes"])


# ── 6 · togliere viaggia quanto mettere ──────────────────────────────────────

def test_togliere_l_immagine_sul_campo_la_toglie_al_centro(nodes, client, wire):
    central, field, be, state = nodes
    _centre(central, be)
    _put_picture(client, state, CARLA)
    _twin(central, field, be, client)
    assert _profile(client, state, CARLA)["picture"]["set"] is True
    _as(state, CARLA)
    assert client.delete("/v1/me/picture", headers=AUTH).status_code == 200
    _as(state, BRUNO)
    carla = people_module.registry().get(CARLA)
    assert carla.picture_at and carla.picture_sha is None, "resta una data senza impronta"
    done = client.post("/v1/admin/people/travel", json={"peer": CENTRO}, headers=AUTH).json()
    assert done["sent_there"]["removed"] == 1
    be(central)
    assert _profile(client, state, CARLA)["picture"]["set"] is False
    assert my_account.PICTURES.get(CARLA) is None
    assert client.get(f"/v1/people/{CARLA}/picture", headers=AUTH).status_code == 404


# ── 7 · i giri e i nodi di prima ─────────────────────────────────────────────

def test_il_giro_automatico_porta_le_persone_in_coda_e_le_immagini_solo_nel_giro_pieno(
        nodes, client, monkeypatch):
    central, field, be, state = nodes
    be(field)
    monkeypatch.setattr(delivery, "_MEMORY", {})
    monkeypatch.setattr(delivery, "_path", lambda: None)
    transfer_module.trust(CENTRO, transfer_module.public_b64(), None)
    peers_module.remember(CENTRO, "http://central.invalid/em", by="prova")
    delivery.set_auto_policy(enabled=True, peer=CENTRO, rooms=["scavo"], every=60, by=None, at="")
    rounds, travels = [], []

    async def drive(room_id, peer, mode):
        rounds.append(mode)
        return {"room_id": room_id, "done": True}

    monkeypatch.setattr(main_module, "_drive_room", drive)
    monkeypatch.setattr(main_module, "_travel_round",
                        lambda peer, pictures=True: travels.append((peer, pictures)) or
                        {"peer": peer, "reached": True})
    monkeypatch.setattr(delivery, "mode_at", lambda policy, now=None, frame=None: "all")
    asyncio.run(main_module._auto_sync_round())
    monkeypatch.setattr(delivery, "mode_at", lambda policy, now=None, frame=None: "graph")
    asyncio.run(main_module._auto_sync_round())
    monkeypatch.setattr(delivery, "mode_at", lambda policy, now=None, frame=None: "nothing")
    monkeypatch.setattr(main_module, "_access_round", lambda rooms, peer: _nothing())
    asyncio.run(main_module._auto_sync_round())
    assert rounds == ["all", "graph"]
    assert travels == [(CENTRO, True), (CENTRO, False), (CENTRO, False)]


async def _nothing():
    return []


def test_un_istituzionale_di_prima_risponde_senza_righe_e_il_giro_lo_dice(nodes, client, monkeypatch):
    central, field, be, state = nodes
    _centre(central, be)
    _twin(central, field, be, client)
    calls = []

    def _post(where, path, context, data, headers, timeout):
        calls.append(path)
        if path != "/v1/sync/people":
            return {}, f"{where} answered 404: Not Found"
        asked = json.loads(data)
        be(central)
        try:      # la risposta di un nodo di prima: l'attestato senza righe
            answer = transfer_module.sealed(transfer_module.ATTEST, CENTRO, to=asked["from"],
                                            people=[])
        finally:
            be(field)
        return answer, ""

    monkeypatch.setattr(peers_module, "_post", _post)
    done = client.post("/v1/admin/people/travel", json={"peer": CENTRO}, headers=AUTH).json()
    assert done["reached"] is True and done["old_peer"] is True
    assert "older than 1 Jan 2027" in done["why"] and "the rest of the round is done" in done["why"]
    assert calls == ["/v1/sync/people"]
    out = client.post("/v1/admin/people/reconcile", json={"peer": CENTRO}, headers=AUTH).json()
    assert out["reached"] is True and out["travel"]["old_peer"] is True


def test_la_porta_delle_immagini_vuole_una_busta_fidata(nodes, client):
    central, field, be, state = nodes
    _centre(central, be)
    _put_picture(client, state, CARLA)
    stranger = transfer_module.sealed(transfer_module.PICTURE, "sconosciuto", orcid=CARLA, sha="x")
    assert client.post("/v1/sync/people/picture", json=stranger).status_code == 403


VERSIONE_PUBBLICATA = "v1.6.0-dev.182"


def test_un_nodo_della_versione_pubblicata_accetta_il_pacchetto_nuovo(nodes, client, tmp_path):
    """Il pacchetto nuovo, firmato qui, importato dal codice di
    v1.6.0-dev.182 (28 dic 2026) in un processo suo: lo accetta, prende le
    persone e ignora lingua e immagini."""
    central, field, be, state = nodes
    tag = subprocess.run(["git", "-C", str(REPO), "rev-parse", "--verify", "-q",
                          f"{VERSIONE_PUBBLICATA}^{{commit}}"], capture_output=True, text=True)
    if tag.returncode != 0:
        pytest.skip(f"{VERSIONE_PUBBLICATA} non c'è in questo clone")
    _centre(central, be)
    _set_lang(client, state, CARLA, "it")
    _put_picture(client, state, CARLA)
    package = client.post("/v1/admin/people-transfer/export", json={"rooms": ["scavo"]},
                          headers=AUTH).json()
    assert package["pictures"] and any("lang" in p for p in package["people"])
    old = tmp_path / "vecchio"
    old.mkdir()
    archive = subprocess.run(["git", "-C", str(REPO), "archive", VERSIONE_PUBBLICATA, "app"],
                             capture_output=True, check=True)
    subprocess.run(["tar", "-x", "-C", str(old)], input=archive.stdout, check=True)
    (tmp_path / "pacchetto.json").write_text(json.dumps(package), encoding="utf-8")
    script = tmp_path / "importa.py"
    script.write_text(_OLD_IMPORT, encoding="utf-8")
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "PYTHONPATH": str(old),
           "EM_OPERATORS": BRUNO, "EM_PEOPLE_DIR": str(tmp_path / "registro"),
           "EM_NODE_KIND": "field"}
    (tmp_path / "registro").mkdir()
    r = subprocess.run([sys.executable, str(script), str(tmp_path / "pacchetto.json"),
                        package["public_key"]], capture_output=True, text=True, env=env,
                       cwd=str(tmp_path), timeout=300)
    assert r.returncode == 0, r.stderr[-3000:]
    told = json.loads(r.stdout.strip().splitlines()[-1])
    assert told["where"].startswith(str(old)), "il codice vecchio, non quello di qui"
    assert told["trusted"] is True and told["status"] == 200
    assert sorted(told["added"]) == sorted([CARLA, DARIO])
    assert told["lang"] is None and told["pictures_dir"] is False


_OLD_IMPORT = r'''
import json, os, pathlib, sys
from fastapi.testclient import TestClient
import app.main as m
from app import people, transfer
package = json.loads(pathlib.Path(sys.argv[1]).read_text())
transfer.trust("central.example", sys.argv[2], None)

class Enforcing:
    enforcing = True
    def describe(self):
        return "keycloak"

for module in (m,):
    module.authenticator.settings = Enforcing()
    module.authenticator.verify = lambda token: {"orcid": os.environ["EM_OPERATORS"]}
c = TestClient(m.app)
view = c.post("/v1/admin/people-transfer/preview", json=package,
              headers={"Authorization": "Bearer x"}).json()
r = c.post("/v1/admin/people-transfer/import", json={"package": package},
           headers={"Authorization": "Bearer x"})
carla = people.registry().get("0000-0002-9079-593X")
print(json.dumps({"where": m.__file__, "trusted": view.get("trusted"), "status": r.status_code,
                  "added": r.json().get("added"),
                  "lang": getattr(carla, "lang", None),
                  "pictures_dir": (pathlib.Path(os.environ["EM_PEOPLE_DIR"]) / "pictures").exists()}))
'''
