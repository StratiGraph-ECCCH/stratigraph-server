"""Il mio account qui: i propri dati e la propria password (1 gen 2027,
MICRO-angolo-4, dallo studio «chi sono e dove lavoro»; E.D., 12:44: dentro lo
scope del 21 gennaio).

Misurato prima, sul codice di 520952f: la password la cambiava solo il gestore
(`POST /v1/admin/people/{orcid}/password`) o la persona alla prima volta
(`/v1/enrol`, `must_choose` all'ingresso col nome); nome, lingua e immagine non
erano dati della persona, e nessuna rotta `/v1/me/profile` esisteva.

Adesso (`app/my_account.py`):

1. `GET`/`PATCH /v1/me/profile`: il nome si legge, con la frase che dice da dove
   viene e chi lo cambia (`name_from`); la lingua è della persona;
2. l'immagine (`PUT`/`DELETE`/`GET /v1/me/picture`): PNG, JPEG o WebP, 1 MB al
   massimo, ricodificata in un JPEG di 256 px senza metadati; la legge chi ha un
   gettone di quel nodo (`GET /v1/people/{orcid}/picture`), mai pubblica;
3. `POST /v1/me/password` dove il nodo dà password sue: chiede quella attuale,
   usa il minimo dichiarato e la stessa attesa dell'ingresso col nome; le altre
   sessioni si chiudono e chi l'ha cambiata riceve una sessione nuova;
4. la pagina «Le tue stanze» mostra «Il mio account qui»; `capabilities` lo dice.

Tutti i valori sono FINTI: nessuna password vera, nessun gettone vero.
"""

from __future__ import annotations

import io
import json
import pathlib
import re

import pytest
from fastapi.testclient import TestClient

from app import field_entry, keycloak_admin, my_account, node_card
from app import main as main_module
from app import people as people_module
from app import ws as ws_module
from app.main import app
from tests.test_entrare_col_telefono import FintoIngresso, KeycloakConAzioni, _orcid

REPO = pathlib.Path(__file__).resolve().parent.parent
APP = REPO / "app"
AUTH = {"Authorization": "Bearer finto"}

MARIO = _orcid(4001)        # nome scritto dal gestore, password sua sul campo
ORSOLA = _orcid(4002)       # nome da ORCID
NUOVA = _orcid(4003)        # in elenco, nessuna password qui
FUORI = _orcid(4004)        # fuori dal registro
GESTORE = _orcid(4005)      # l'operatore


@pytest.fixture
def nodo(monkeypatch):
    monkeypatch.setenv("EM_NODE_KIND", "field")
    monkeypatch.setenv("EM_OPERATORS", GESTORE)
    monkeypatch.setattr(people_module, "PEOPLE_STORE", people_module.InMemoryPeopleStore())
    monkeypatch.setattr(people_module, "_MEMORY_LOG", [])
    monkeypatch.setattr(my_account, "PICTURES", my_account.MemoryPictures())
    monkeypatch.setattr(node_card, "managed_by", lambda: "")
    ingresso = FintoIngresso()
    monkeypatch.setattr(field_entry, "signin", lambda environ=None: ingresso)
    kc = KeycloakConAzioni(ingresso)
    monkeypatch.setattr(keycloak_admin, "admin", lambda environ=None: kc)
    field_entry.WAITS.reset()
    reg = people_module.registry()
    reg.put(people_module.Person(MARIO, "Mario Rossi", "user", added_by=GESTORE,
                                 name_from="hand"))
    reg.put(people_module.Person(ORSOLA, "Orsola Verdi", "creator", name_from="orcid",
                                 added_by=GESTORE))
    reg.put(people_module.Person(NUOVA, "Nadia Nuova", "user", added_by=GESTORE))
    ingresso.giuste.update({MARIO: "finta-di-mario", ORSOLA: "finta-di-orsola"})

    class Enforcing:
        enforcing = True

        def describe(self):
            return "keycloak"

    auths = {id(ws_module.authenticator): ws_module.authenticator,
             id(main_module.authenticator): main_module.authenticator}.values()
    for auth in auths:
        monkeypatch.setattr(auth, "settings", Enforcing())

    def be(orcid, **claims):
        for auth in auths:
            monkeypatch.setattr(auth, "verify",
                                lambda token: ({"orcid": orcid, **claims} if orcid else {}))
    be(MARIO, name="Mario Rossi")
    return {"be": be, "kc": kc, "in": ingresso, "c": TestClient(app)}


def _png(size=(300, 200), color=(10, 120, 200, 255)) -> bytes:
    from PIL import Image
    out = io.BytesIO()
    Image.new("RGBA", size, color).save(out, format="PNG")
    return out.getvalue()


def _jpeg_con_posizione() -> bytes:
    """Una foto col GPS, la marca della fotocamera e l'orientamento «ruota di 90°»."""
    from PIL import Image
    exif = Image.Exif()
    exif[0x010F] = "FintaFotocamera"
    exif[0x0112] = 6
    exif[0x8825] = {1: "N", 2: (41.0, 53.0, 24.0), 3: "E", 4: (12.0, 29.0, 32.0)}
    out = io.BytesIO()
    Image.new("RGB", (600, 300), (200, 30, 30)).save(out, format="JPEG", exif=exif.tobytes())
    return out.getvalue()


def _put(nodo, blob, ctype="image/png"):
    return nodo["c"].put("/v1/me/picture", content=blob,
                         headers={**AUTH, "Content-Type": ctype})


def _cambia(nodo, current, new):
    return nodo["c"].post("/v1/me/password", json={"current": current, "new": new},
                          headers=AUTH)


def _eventi(kind):
    return [e for e in people_module.read_log(500) if e["kind"] == kind]


# ═══ 1 · il profilo, e il nome che segue la provenienza ══════════════════════

def test_IL_PROFILO_DICE_CHE_COSA_SI_PUO_CAMBIARE_QUI(nodo):
    r = nodo["c"].get("/v1/me/profile", headers=AUTH)
    assert r.status_code == 200, r.text
    me = r.json()
    assert me["orcid"] == MARIO and me["name"] == "Mario Rossi"
    assert me["name_from"] == "hand" and me["name_editable"] is False
    assert me["name_words"]["changed_by"] == "manager"
    assert "chi gestisce il nodo" in me["name_words"]["it"]
    assert "whoever manages the node" in me["name_words"]["en"]
    assert me["profile"] == "user" and me["enrolled"] is True
    assert me["lang"] is None
    assert me["picture"]["set"] is False and me["picture"]["max_bytes"] == 1024 * 1024
    assert me["picture"]["side"] == 256
    assert me["picture"]["formats"] == ["png", "jpeg", "webp"]
    assert me["password"]["here"] is True and me["password"]["ready"] is True
    assert me["password"]["min_length"] == 4, "il minimo del nodo da campo"


def test_le_lingue_sono_quelle_della_console():
    js = (APP / "node_admin" / "i18n.js").read_text(encoding="utf-8")
    locales = re.search(r"export const LOCALES = \[([^\]]*)\]", js).group(1)
    assert tuple(re.findall(r'"(\w+)"', locales)) == my_account.LANGUAGES


def test_il_NOME_DA_ORCID_SI_LEGGE_E_BASTA(nodo):
    nodo["be"](ORSOLA, name="Orsola Verdi")
    me = nodo["c"].get("/v1/me/profile", headers=AUTH).json()
    assert me["name_words"]["changed_by"] == "orcid"
    assert "orcid.org" in me["name_words"]["it"] and "orcid.org" in me["name_words"]["en"]
    r = nodo["c"].patch("/v1/me/profile", json={"name": "Orsola Rossi"}, headers=AUTH)
    assert r.status_code == 409 and r.json()["reason"] == "name_from_orcid"
    assert r.json()["it"] == me["name_words"]["it"]
    assert people_module.registry().get(ORSOLA).name == "Orsola Verdi"


def test_il_NOME_SCRITTO_DAL_GESTORE_LO_CAMBIA_IL_GESTORE(nodo, monkeypatch):
    monkeypatch.setattr(node_card, "managed_by", lambda: "Ufficio scavi, Simone")
    r = nodo["c"].patch("/v1/me/profile", json={"name": "Mario Bianchi"}, headers=AUTH)
    assert r.status_code == 409 and r.json()["reason"] == "name_by_manager"
    assert r.json()["it"].endswith("Lo gestisce: Ufficio scavi, Simone.")
    # lo stesso nome passa: un client che manda tutto il profilo non sbaglia
    r = nodo["c"].patch("/v1/me/profile", json={"name": "Mario Rossi", "lang": "it"},
                        headers=AUTH)
    assert r.status_code == 200 and r.json()["lang"] == "it"


# ═══ 2 · la lingua ═══════════════════════════════════════════════════════════

def test_la_LINGUA_E_DELLA_PERSONA_CON_LA_DATA(nodo):
    r = nodo["c"].patch("/v1/me/profile", json={"lang": "EN-gb"}, headers=AUTH)
    assert r.status_code == 200, r.text
    assert r.json()["lang"] == "en" and r.json()["lang_at"]
    person = people_module.registry().get(MARIO)
    assert person.lang == "en" and person.lang_at
    assert _eventi("person.lang_set")[-1]["lang"] == "en"
    assert nodo["c"].patch("/v1/me/profile", json={"lang": None},
                           headers=AUTH).json()["lang"] is None
    bad = nodo["c"].patch("/v1/me/profile", json={"lang": "xx"}, headers=AUTH)
    assert bad.status_code == 400 and bad.json()["reason"] == "unknown_language"
    assert bad.json()["languages"] == list(my_account.LANGUAGES)
    odd = nodo["c"].patch("/v1/me/profile", json={"profile": "super"}, headers=AUTH)
    assert odd.status_code == 400 and odd.json()["reason"] == "unknown_field"
    assert people_module.registry().get(MARIO).profile == "user"


def test_chi_NON_E_NEL_REGISTRO_E_IL_MODO_SVILUPPO(nodo, monkeypatch):
    nodo["be"](FUORI, name="Fuori")
    got = nodo["c"].get("/v1/me/profile", headers=AUTH).json()
    assert got["in_register"] is False and got["password"]["here"] is False
    r = nodo["c"].patch("/v1/me/profile", json={"lang": "it"}, headers=AUTH)
    assert r.status_code == 404 and r.json()["reason"] == "not_in_register"
    assert people_module.registry().get(FUORI) is None, "leggere non scrive il registro"
    nodo["be"]("dev", em_dev_mode=True)
    r = nodo["c"].get("/v1/me/profile", headers=AUTH)
    assert r.status_code == 409 and r.json()["reason"] == "no_identity"


# ═══ 3 · l'immagine ══════════════════════════════════════════════════════════

PIL = pytest.importorskip


def test_L_IMMAGINE_E_RICODIFICATA_A_256_PX_SENZA_METADATI(nodo):
    PIL("PIL")
    from PIL import Image
    raw = _jpeg_con_posizione()
    assert b"FintaFotocamera" in raw
    r = _put(nodo, raw, "image/jpeg")
    assert r.status_code == 200, r.text
    assert r.json()["picture"]["set"] is True and r.json()["picture"]["url"] == "/v1/me/picture"
    got = nodo["c"].get("/v1/me/picture", headers=AUTH)
    assert got.status_code == 200 and got.headers["content-type"] == "image/jpeg"
    assert got.headers["cache-control"] == "private, no-cache"
    blob = got.content
    img = Image.open(io.BytesIO(blob))
    assert img.format == "JPEG" and img.size == (256, 256)
    assert dict(img.getexif()) == {}, "nessun EXIF: via la posizione, via la fotocamera"
    assert b"FintaFotocamera" not in blob and b"Exif" not in blob
    assert len(blob) < 60_000
    ev = _eventi("person.picture_set")[-1]
    assert ev["orcid"] == MARIO and set(ev) == {"at", "kind", "by", "orcid", "bytes"}


def test_il_FORMATO_SI_LEGGE_DAI_BYTE_NON_DAL_NOME(nodo):
    PIL("PIL")
    from PIL import Image
    assert _put(nodo, _png(), "image/gif").status_code == 200, "PNG detto GIF: è un PNG"
    webp = io.BytesIO()
    Image.new("RGB", (100, 400), (0, 90, 0)).save(webp, format="WEBP")
    assert _put(nodo, webp.getvalue(), "application/octet-stream").status_code == 200
    gif = io.BytesIO()
    Image.new("RGB", (40, 40)).save(gif, format="GIF")
    r = _put(nodo, gif.getvalue(), "image/png")
    assert r.status_code == 400 and r.json()["reason"] == "not_a_picture"
    assert "PNG, JPEG o WebP" in r.json()["it"]
    r = _put(nodo, b"\x89PNG\r\n\x1a\n" + b"rotto" * 50)
    assert r.status_code == 400 and r.json()["reason"] == "not_a_picture"


def test_la_TRASPARENZA_DIVENTA_BIANCO(nodo):
    PIL("PIL")
    from PIL import Image
    _put(nodo, _png(color=(0, 0, 0, 0)))
    img = Image.open(io.BytesIO(nodo["c"].get("/v1/me/picture", headers=AUTH).content))
    assert all(v > 245 for v in img.getpixel((128, 128)))


def test_OLTRE_1_MB_E_TROPPI_PIXEL_SI_RIFIUTANO_PRIMA_DI_APRIRE(nodo):
    PIL("PIL")
    from PIL import Image
    grande = b"\x89PNG\r\n\x1a\n" + b"\0" * (1024 * 1024)
    r = _put(nodo, grande)
    assert r.status_code == 413 and r.json()["reason"] == "picture_too_big"
    assert r.json()["max_bytes"] == 1024 * 1024
    bomba = io.BytesIO()
    Image.new("1", (7000, 7000)).save(bomba, format="PNG")      # 49 milioni di pixel, pochi KB
    assert len(bomba.getvalue()) < 1024 * 1024
    r = _put(nodo, bomba.getvalue())
    assert r.status_code == 400 and r.json()["reason"] == "picture_too_large"
    assert people_module.registry().get(MARIO).picture_at is None


def test_la_LEGGE_CHI_HA_UN_GETTONE_DI_QUESTO_NODO_MAI_PUBBLICA(nodo, monkeypatch):
    PIL("PIL")
    _put(nodo, _png())
    nodo["be"](ORSOLA, name="Orsola Verdi")
    r = nodo["c"].get(f"/v1/people/{MARIO}/picture", headers=AUTH)
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
    tag = r.headers["etag"]
    assert nodo["c"].get(f"/v1/people/{MARIO}/picture",
                         headers={**AUTH, "If-None-Match": tag}).status_code == 304
    assert nodo["c"].get(f"/v1/people/{ORSOLA}/picture",
                         headers=AUTH).json()["reason"] == "no_picture"
    nodo["be"](None)                                          # nessun gettone valido
    assert nodo["c"].get(f"/v1/people/{MARIO}/picture").status_code in (401, 403)
    card = json.dumps(nodo["c"].get("/v1/node").json())
    assert "picture" not in card, "la carta pubblica del nodo non porta immagini"


def test_si_TOGLIE_CON_UN_GESTO(nodo):
    PIL("PIL")
    _put(nodo, _png())
    r = nodo["c"].delete("/v1/me/picture", headers=AUTH)
    assert r.status_code == 200 and r.json()["picture"]["set"] is False
    assert nodo["c"].get("/v1/me/picture", headers=AUTH).status_code == 404
    assert my_account.PICTURES.get(MARIO) is None
    assert people_module.registry().get(MARIO).picture_sha is None
    _put(nodo, _png())
    r = nodo["c"].patch("/v1/me/profile", json={"picture": None}, headers=AUTH)
    assert r.status_code == 200 and r.json()["picture"]["set"] is False
    assert len(_eventi("person.picture_removed")) == 2
    r = nodo["c"].patch("/v1/me/profile", json={"picture": "data:..."}, headers=AUTH)
    assert r.status_code == 400 and r.json()["reason"] == "picture_elsewhere"


def test_il_GESTORE_LA_TOGLIE_E_NON_LA_METTE_E_CHI_ESCE_LA_PERDE(nodo, monkeypatch):
    PIL("PIL")
    _put(nodo, _png())
    monkeypatch.setattr(main_module, "_require_operator", lambda request: GESTORE)
    r = nodo["c"].delete(f"/v1/admin/people/{MARIO}/picture", headers=AUTH)
    assert r.status_code == 200 and r.json() == {"orcid": MARIO, "removed": True}
    assert _eventi("person.picture_removed")[-1]["by"] == GESTORE
    _put(nodo, _png())
    nodo["kc"].set_enabled = lambda orcid, enabled: True
    r = nodo["c"].delete(f"/v1/admin/people/{MARIO}", headers=AUTH)
    assert r.status_code == 200, r.text
    assert my_account.PICTURES.get(MARIO) is None
    paths = {(m, r.path) for r in app.routes for m in getattr(r, "methods", ())}
    assert ("PUT", "/v1/admin/people/{orcid}/picture") not in paths


def test_SENZA_PILLOW_LA_PORTA_LO_DICE(nodo, monkeypatch):
    monkeypatch.setattr(my_account, "pillow_ok", lambda: False)
    r = _put(nodo, b"\x89PNG\r\n\x1a\n" + b"x" * 30)
    assert r.status_code == 501 and r.json()["reason"] == "no_pictures_here"
    assert nodo["c"].get("/health").json()["capabilities"]["my_account_picture"] is False


# ═══ 4 · la password ═════════════════════════════════════════════════════════

def test_CAMBIA_LA_PASSWORD_E_RIENTRA_CON_LA_NUOVA(nodo):
    r = _cambia(nodo, "finta-di-mario", "finta-nuova")
    assert r.status_code == 200, r.text
    got = r.json()
    assert got["password"] == "changed" and got["sessions_closed"] is True
    assert got["access_token"] == f"finto-accesso-{MARIO}", "la sessione nuova, per chi l'ha cambiata"
    assert got["refresh_at"] == "POST /v1/field-sign-in/refresh"
    assert "Le altre sessioni si sono chiuse" in got["it"] and "other sessions" in got["en"]
    assert nodo["kc"].impostate[-1] == (f"id-{MARIO}", False), "scelta, non provvisoria"
    vecchia = nodo["c"].post("/v1/field-sign-in", json={"who": "rossi", "password": "finta-di-mario"})
    assert vecchia.status_code == 401
    nuova = nodo["c"].post("/v1/field-sign-in", json={"who": "rossi", "password": "finta-nuova"})
    assert nuova.status_code == 200 and nuova.json()["orcid"] == MARIO
    ev = _eventi("person.password_changed")[-1]
    assert ev["orcid"] == MARIO and ev["by"] == MARIO and ev["via"] == "me"
    assert "finta" not in json.dumps(people_module.read_log(500)), "mai una password nel registro"


def test_la_PASSWORD_CHE_SI_CHIUDE_CHIUDE_LE_SESSIONI():
    """`set_password` chiude tutte le sessioni della persona (resta collegato, 1
    gen 2027): la porta nuova passa da lì, e il codice lo dice."""
    src = (APP / "keycloak_admin.py").read_text(encoding="utf-8")
    body = src.split("def set_password", 1)[1].split("def remove_password", 1)[0]
    assert "self.end_sessions(user_id)" in body
    main = (APP / "main.py").read_text(encoding="utf-8")
    route = main.split('@v1.post("/me/password"', 1)[1].split("\n@v1", 1)[0]
    assert "kc.set_password(user[\"id\"], body.new, temporary=False)" in route


def test_la_PASSWORD_ATTUALE_SBAGLIATA_HA_LA_STESSA_ATTESA_DELL_INGRESSO(nodo):
    for n in range(4):
        r = _cambia(nodo, "finta-sbagliata", "finta-nuova")
        assert r.status_code == 401 and r.json()["reason"] == "wrong_password"
    assert "un’altra prova" in r.json()["it"], "la quarta dice che ne resta una"
    quinta = _cambia(nodo, "finta-sbagliata", "finta-nuova")
    assert quinta.status_code == 401 and quinta.json()["retry_after"] == 30
    assert quinta.headers["retry-after"] == "30"
    attesa = _cambia(nodo, "finta-di-mario", "finta-nuova")
    assert attesa.status_code == 429 and attesa.json()["reason"] == "too_many"
    assert "30 secondi" in attesa.json()["it"]
    # la stessa attesa all'ingresso col nome: una porta nuova non è un modo di
    # provare password senza aspettare
    entra = nodo["c"].post("/v1/field-sign-in", json={"who": "rossi", "password": "finta-di-mario"})
    assert entra.status_code == 429
    field_entry.WAITS.clear(MARIO)
    assert _cambia(nodo, "finta-di-mario", "finta-nuova").status_code == 200


def test_un_ATTESA_NATA_ALL_INGRESSO_VALE_ANCHE_QUI(nodo):
    for _ in range(5):
        nodo["c"].post("/v1/field-sign-in", json={"who": "rossi", "password": "finta-no"})
    r = _cambia(nodo, "finta-di-mario", "finta-nuova")
    assert r.status_code == 429 and r.json()["reason"] == "too_many"


def test_il_MINIMO_DICHIARATO_E_LA_STESSA_PASSWORD_NON_CONTANO_COME_ERRORI(nodo):
    r = _cambia(nodo, "finta-di-mario", "abc")
    assert r.status_code == 400 and r.json()["reason"] == "too_short"
    assert r.json()["min_length"] == 4 and "almeno 4 caratteri" in r.json()["it"]
    r = _cambia(nodo, "finta-di-mario", "finta-di-mario")
    assert r.status_code == 400 and r.json()["reason"] == "same_as_before"
    assert field_entry.WAITS.waiting() == [] and field_entry.WAITS.left(MARIO) == 0


def test_la_PRIMA_VOLTA_SI_SCEGLIE_ALTROVE(nodo):
    nodo["be"](NUOVA, name="Nadia Nuova")
    r = _cambia(nodo, "finta-qualsiasi", "finta-nuova")
    assert r.status_code == 409 and r.json()["reason"] == "first_time"
    assert "cartolina" in r.json()["it"] and "card" in r.json()["en"]
    assert field_entry.WAITS.left(NUOVA) == 0


def test_la_PASSWORD_PROVVISORIA_DEL_GESTORE_VALE_COME_ATTUALE(nodo):
    nodo["in"].temporanee.add(MARIO)
    r = _cambia(nodo, "finta-di-mario", "finta-mia")
    assert r.status_code == 200, r.text
    assert nodo["kc"].azioni_tolte == [f"id-{MARIO}"]


def test_SULL_ISTITUZIONALE_LA_PASSWORD_E_DI_ORCID_TRANNE_AGLI_UTENTI_DI_COLLAUDO(nodo, monkeypatch):
    monkeypatch.setenv("EM_NODE_KIND", "institutional")
    me = nodo["c"].get("/v1/me/profile", headers=AUTH).json()
    assert me["password"]["here"] is False and me["password"]["reason"] == "orcid_only"
    assert "orcid.org" in me["password"]["it"]
    r = _cambia(nodo, "finta-di-mario", "finta-nuova")
    assert r.status_code == 409 and r.json()["reason"] == "orcid_only"
    person = people_module.registry().get(MARIO)
    person.trial_at, person.trial_by, person.trial_why = "2027-01-01T10:00:00+00:00", GESTORE, "prova"
    people_module.registry().put(person)
    me = nodo["c"].get("/v1/me/profile", headers=AUTH).json()
    assert me["password"]["here"] is True and me["password"]["min_length"] == 4
    r = _cambia(nodo, "finta-di-mario", "finta-nuova")
    assert r.status_code == 200, r.text
    # cambiata il 1 gen 2027 (E.D., 18:11; era «il rinnovo dal nodo è del solo
    # campo»): il rinnovo vale su ogni nodo che dà password sue, e per l'utente
    # di collaudo anche sull'istituzionale (tests/test_la_sessione_dopo_il_cambio_password.py)
    assert r.json()["refresh_at"] == "POST /v1/field-sign-in/refresh"


def test_SENZA_LA_CONCESSIONE_DEL_NODO_LA_PASSWORD_RESTA_COM_ERA(nodo, monkeypatch):
    nodo["in"].client_rifiutato = True
    r = _cambia(nodo, "finta-di-mario", "finta-nuova")
    assert r.status_code == 503 and r.json()["reason"] == "not_ready"
    assert "resta quella di prima" in r.json()["it"]
    assert nodo["kc"].impostate == []


# ═══ 5 · capabilities, la console, i documenti ═══════════════════════════════

def test_CAPABILITIES_LO_DICE(nodo, monkeypatch):
    caps = nodo["c"].get("/health").json()["capabilities"]
    assert caps["my_account"] is True
    assert caps["my_account_password"] is True
    assert caps["my_account_picture"] is my_account.pillow_ok()
    monkeypatch.setenv("EM_NODE_KIND", "institutional")
    assert nodo["c"].get("/health").json()["capabilities"]["my_account_password"] is False


def test_la_CONSOLE_MOSTRA_IL_MIO_ACCOUNT_QUI():
    home = (APP / "node_admin" / "modules" / "home.js").read_text(encoding="utf-8")
    assert "accountBox" in home and '"/me/profile"' in home and '"/me/password"' in home
    assert "api.adoptTokens(got)" in home, "la sessione nuova dopo la password"
    i18n = (APP / "node_admin" / "i18n.js").read_text(encoding="utf-8")
    assert '"account.title": "Il mio account qui"' in i18n
    assert '"account.title": "My account here"' in i18n
    assert '"account.signOut": "Esci dal nodo"' in i18n
    assert '"account.password": "Cambia password"' in i18n


def test_i_DOCUMENTI_LO_DICONO():
    rest = (REPO / "docs" / "REST-API.md").read_text(encoding="utf-8")
    admin = (REPO / "docs" / "NODE-ADMIN-API.md").read_text(encoding="utf-8")
    log = (REPO / "CHANGELOG.md").read_text(encoding="utf-8")
    for route in ("/v1/me/profile", "/v1/me/picture", "/v1/me/password",
                  "/v1/people/{orcid}/picture"):
        assert route in rest, route
    assert "/v1/admin/people/{orcid}/picture" in admin
    assert "MICRO-angolo-4" in log


# ═══ 6 · dalla pagina vera, in Chrome senza testa: il «Chiuso quando» ════════

_TOPPA = f'''
from fastapi import HTTPException as _H
from app import ws as _ws, field_entry as _fe, keycloak_admin as _kc

class _Chiuso:
    enforcing = True
    def describe(self):
        return "keycloak"

_TOK = {{"tok-mario": {{"orcid": "{MARIO}", "name": "Mario Rossi", "em_auth": "node_password"}},
        "finto-accesso-{MARIO}": {{"orcid": "{MARIO}", "name": "Mario Rossi",
                                   "em_auth": "node_password"}}}}

def _verify(token):
    if token in _TOK:
        return dict(_TOK[token])
    raise _H(status_code=401, detail="unknown token")

for _a in {{id(m.authenticator): m.authenticator, id(_ws.authenticator): _ws.authenticator}}.values():
    _a.settings = _Chiuso()
    _a.verify = _verify

class _Ingresso:
    giuste = {{"{MARIO}": "finta-di-mario"}}
    def configured(self):
        return True
    def why_not(self):
        return ""
    def grant(self, username, password):
        if self.giuste.get(username) == password:
            return 200, {{"access_token": "finto-accesso-" + username,
                          "refresh_token": "finto-rinnovo-" + username, "expires_in": 300}}
        return 401, {{"error": "invalid_grant", "error_description": "Invalid user credentials"}}
    def refresh(self, rt):
        return 200, {{"access_token": "finto-accesso-{MARIO}", "refresh_token": rt,
                      "expires_in": 300}}

_IN = _Ingresso()

class _Kc:
    def configured(self):
        return True
    def describe(self):
        return "finto"
    def user(self, orcid):
        return {{"id": "id-" + orcid}}
    def facts(self, orcid):
        return {{"exists": True, "enabled": True, "orcid_linked": False,
                 "password": orcid in _IN.giuste}}
    def set_password(self, user_id, password, *, temporary=True):
        _IN.giuste[user_id[3:]] = password
    def clear_update_password(self, user_id):
        pass

_fe.signin = lambda environ=None: _IN
_kc.admin = lambda environ=None: _Kc()

from app import people as _people
_people.registry().put(_people.Person("{MARIO}", "Mario Rossi", "user", name_from="hand"))
'''

_CAMMINO = """<!doctype html><html><body><pre id="out">in attesa</pre>
<iframe id="f" style="width:1100px;height:1400px"></iframe>
<script>
const lang = location.hash.slice(1) || "it";
sessionStorage.setItem("sg.console.silent-tried", "1");
localStorage.setItem("sg.locale.v1", lang);
const f = document.getElementById("f"), out = document.getElementById("out");
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const seen = {};
let giro = 0;
function load(src) {
  giro += 1;
  return new Promise((resolve) => {
    f.addEventListener("load", () => resolve(), { once: true });
    f.src = `${src}?giro=${giro}`;
  });
}
async function until(test, tries = 100) {
  for (let i = 0; i < tries; i++) {
    const got = test();
    if (got) return got;
    await wait(100);
  }
  return null;
}
async function signIn(tok, ready) {
  const d = f.contentDocument;
  const paste = await until(() => d.querySelector(".porta-dev button"));
  paste.click();
  await wait(100);
  d.getElementById("token-input").value = tok;
  d.getElementById("token-ok").click();
  await until(() => d.querySelector(ready));
  await wait(300);
  return d;
}
function pngFile() {
  const c = document.createElement("canvas");
  c.width = 320; c.height = 200;
  const g = c.getContext("2d"); g.fillStyle = "#2e6b32"; g.fillRect(0, 0, 320, 200);
  return new Promise((ok) => c.toBlob((b) => ok(new File([b], "io.png", { type: "image/png" })), "image/png"));
}
(async () => {
  try {
    await load("/home/");
    let d = await signIn("tok-mario", "#h-account");
    let box = d.getElementById("h-account");
    seen.title = box.querySelector("h2").textContent;
    seen.nameWords = box.querySelector("[data-name-words]").textContent;
    seen.hasPassword = !box.querySelector("[data-password]").hidden;
    // 1 · la lingua
    const sel = box.querySelector("[data-lang]");
    sel.value = lang === "it" ? "en" : "it";
    sel.dispatchEvent(new Event("change"));
    await until(() => !box.querySelector("[data-lang-offer]").hidden);
    seen.offer = box.querySelector("[data-lang-offer]").textContent;
    // 2 · l'immagine
    const input = box.querySelector("[data-picture]");
    const dt = new DataTransfer(); dt.items.add(await pngFile());
    input.files = dt.files;
    input.dispatchEvent(new Event("change"));
    box = await until(() => d.querySelector('#h-account [data-face][data-picture="set"]') && d.getElementById("h-account"));
    seen.picture = Boolean(box);
    // 3 · la password
    const form = box.querySelector("[data-password]");
    form.querySelector("[name=current]").value = "finta-di-mario";
    form.querySelector("[name=new]").value = "finta-nuova";
    form.querySelector("[data-pw-acts] button").click();
    await until(() => form.querySelector("[data-pw-said]").dataset.reason);
    seen.pwReason = form.querySelector("[data-pw-said]").dataset.reason;
    seen.pwSaid = form.querySelector("[data-pw-said]").textContent;
    const h = { "Content-Type": "application/json" };
    const old = await fetch("/v1/field-sign-in", { method: "POST", headers: h,
      body: JSON.stringify({ who: "rossi", password: "finta-di-mario" }) });
    const fresh = await fetch("/v1/field-sign-in", { method: "POST", headers: h,
      body: JSON.stringify({ who: "rossi", password: "finta-nuova" }) });
    seen.old = old.status; seen.fresh = fresh.status;
    const profile = await fetch("/v1/me/profile", { headers: { Authorization: "Bearer tok-mario" } });
    const p = await profile.json();
    seen.lang = p.lang; seen.pictureSet = p.picture.set;
  } catch (e) { seen.error = String(e && e.stack || e); seen.at = f.contentDocument?.body?.innerText?.slice(0, 600); }
  out.textContent = JSON.stringify(seen);
})();
</script></body></html>"""


@pytest.fixture
def console_vera(tmp_path_factory):
    PIL("PIL")
    from pagina_vera import server
    tmp = tmp_path_factory.mktemp("account")
    with server(tmp, patch=_TOPPA, pages={"cammino.html": _CAMMINO},
                env={"EM_NODE_KIND": "field", "EM_PEOPLE_DIR": str(tmp / "registro")}) as base:
        yield base


def _needs_chrome(fn):
    from pagina_vera import needs_chrome
    return needs_chrome(fn)


_PAROLE = {
    "it": {"title": "Il mio account qui", "words": "chi gestisce il nodo",
           "offer": "La tua lingua su questo nodo è English.", "other": "en",
           "said": "La password è cambiata."},
    "en": {"title": "My account here", "words": "whoever manages the node",
           "offer": "Your language on this node is Italiano.", "other": "it",
           "said": "Your password is changed."},
}


@_needs_chrome
@pytest.mark.parametrize("lang", ["it", "en"])
def test_DALLA_PAGINA_CAMBIA_LINGUA_IMMAGINE_E_PASSWORD_E_RIENTRA(console_vera, lang):
    from tests.test_chiedere_l_accesso import _cammina
    seen = _cammina(console_vera, lang)
    w = _PAROLE[lang]
    assert "error" not in seen, seen
    assert seen["title"] == w["title"]
    assert w["words"] in seen["nameWords"]
    assert seen["hasPassword"] is True
    assert seen["offer"].startswith(w["offer"])
    assert seen["picture"] is True and seen["pictureSet"] is True
    assert seen["lang"] == w["other"]
    assert seen["pwReason"] == "changed" and seen["pwSaid"].startswith(w["said"])
    assert seen["old"] == 401 and seen["fresh"] == 200
