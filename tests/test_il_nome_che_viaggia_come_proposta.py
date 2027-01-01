"""Il nome di ORCID viaggia come proposta (1 gen 2027, E.D. 18:11: «ok a tutto,
facciamo prima del 21 gennaio»; risposta alla domanda 1 del referto di
MICRO-angolo-5, che lo metteva dopo).

Misurato prima, sul codice di 22206ea: il nome non viaggiava. Il pacchetto lo
riempiva solo dove mancava, e la riga della persona che viaggia portava lingua
e immagine e niente altro (`app/travelling.py`, §1). Se una persona correggeva
il suo nome su orcid.org, il campo continuava a chiamarla come prima finché il
gestore non lo riscriveva a mano. La ragione resta intera: sul campo il cognome
è la chiave dell'ingresso col nome.

Adesso (`app/travelling.py` §5): il nome che ORCID dà al centro scende nella
riga (`orcid_name`) come PROPOSTA; il nome in uso non cambia finché il gestore
del campo non accetta (`POST /v1/admin/people/{orcid}/name-proposal`). Le
cinque cose del MICRO, una prova ciascuna, più il caso semplice:

1. chi accetta legge prima, per esteso, il nome che diventa la chiave;
2. gli omonimi: `same_name`, il codice dell'ingresso (85a96a3), riusato;
3. una proposta lasciata sta zitta, e torna solo se il nome cambia ancora;
4. un nodo vecchio ignora il campo nuovo (la versione pubblicata, e il codice
   di subito prima);
5. EMStudio: `GET /v1/me/profile` dice se c'è una proposta (`name_proposal`).

Tutti i valori sono FINTI: nessuna password vera, nessun gettone vero.
"""

from __future__ import annotations

import json
import pathlib
import subprocess
import sys

import pytest

from app import field_entry, keycloak_admin, travelling
from app import main as main_module
from app import people as people_module
from tests.test_entrare_col_telefono import FintoIngresso, KeycloakConAzioni
from tests.test_la_persona_che_viaggia import (  # noqa: F401 — le fixture
    AUTH, BRUNO, CAMPO, CARLA, CENTRO, DARIO, _OLD_IMPORT, _centre, _profile, _set_lang,
    _twin, _walk_keys, client, nodes, wire)

REPO = pathlib.Path(__file__).resolve().parent.parent
VERSIONE_PUBBLICATA = "v1.6.0-dev.182"
#: il codice di subito prima di questo lavoro: conosce lingua e immagine
#: che viaggiano, non il nome
PRIMA = "22206ea"
MARIO = "0000-0001-5000-0015"      # un altro Bianchi, sul campo


def _orcid_sign_in_at_centre(central, be, name):
    """Un accesso con ORCID al centro, con il nome che ORCID dà: la strada vera.
    Il nome di Carla al centro era già di ORCID (un accesso di prima)."""
    be(central)
    reg = people_module.registry()
    carla = reg.get(CARLA)
    if carla.name_from is None:
        carla.name_from = "orcid"
        reg.put(carla)
    assert people_module.note_orcid_sign_in(CARLA, name)


@pytest.fixture
def porta(nodes, monkeypatch):
    """L'ingresso col nome sul campo, finto: Carla ha la sua password finta."""
    ingresso = FintoIngresso()
    ingresso.giuste[CARLA] = "finta-di-carla"
    monkeypatch.setattr(field_entry, "signin", lambda environ=None: ingresso)
    monkeypatch.setattr(keycloak_admin, "admin", lambda environ=None: KeycloakConAzioni(ingresso))
    field_entry.WAITS.reset()
    return ingresso


def _entra(client, monkeypatch, who, password="finta-di-carla"):
    monkeypatch.setenv("EM_NODE_KIND", "field")
    try:
        return client.post("/v1/field-sign-in", json={"who": who, "password": password})
    finally:
        monkeypatch.delenv("EM_NODE_KIND", raising=False)


def _rossi_al_centro_e_sul_campo(central, field, be, client):
    """Carla Rossi, col nome da ORCID al centro, arriva sul campo col pacchetto."""
    _centre(central, be)
    _orcid_sign_in_at_centre(central, be, "Carla Rossi")
    _twin(central, field, be, client)
    assert people_module.registry().get(CARLA).name == "Carla Rossi"


def _person(client, orcid):
    people = client.get("/v1/admin/people", headers=AUTH).json()["people"]
    return next(p for p in people if p["orcid"] == orcid)


def _giro(client):
    done = client.post("/v1/admin/people/travel", json={"peer": CENTRO}, headers=AUTH).json()
    assert done["reached"] is True, done
    return done


def _decide(client, decision, **extra):
    return client.post(f"/v1/admin/people/{CARLA}/name-proposal",
                       json={"decision": decision, **extra}, headers=AUTH)


# ── 0 · il caso semplice ─────────────────────────────────────────────────────

def test_il_CASO_SEMPLICE_il_centro_cambia_il_nome_il_campo_propone_il_gestore_accetta_e_si_entra_col_cognome_nuovo(
        nodes, client, wire, porta, monkeypatch):
    central, field, be, state = nodes
    _rossi_al_centro_e_sul_campo(central, field, be, client)
    assert _entra(client, monkeypatch, "rossi").status_code == 200

    # Carla corregge il nome su orcid.org ed entra con ORCID al centro
    _orcid_sign_in_at_centre(central, be, "Carla Bianchi")
    be(field)
    done = _giro(client)
    assert done["arrived"]["names"] == 1
    assert any("as proposals" in n for n in done["notes"])
    carla = people_module.registry().get(CARLA)
    assert carla.name == "Carla Rossi", "il nome in uso non cambia da solo"
    assert carla.name_proposal == "Carla Bianchi" and carla.name_proposal_from == CENTRO
    assert _entra(client, monkeypatch, "bianchi").json()["reason"] == "not_listed", \
        "prima del gesto la porta è quella di prima"
    assert _entra(client, monkeypatch, "rossi").status_code == 200

    # il gestore accetta, rimandando il nome come l'ha letto
    r = _decide(client, "accept", name="Carla Bianchi")
    assert r.status_code == 200, r.text
    told = r.json()
    assert told["name"] == "Carla Bianchi" and told["before"] == "Carla Rossi"
    assert told["name_from"] == "orcid", "nessuna terza provenienza"
    assert "«Bianchi»" in told["it"] and "Da adesso" in told["it"]
    assert "sessioni aperte non cambiano" in told["it"]

    # da quel momento si entra col cognome nuovo, e il vecchio non apre più
    entrata = _entra(client, monkeypatch, "bianchi")
    assert entrata.status_code == 200 and entrata.json()["access_token"]
    assert _entra(client, monkeypatch, "rossi").json()["reason"] == "not_listed"
    assert _entra(client, monkeypatch, "carla bianchi").status_code == 200
    kinds = [e["kind"] for e in people_module.read_log()]
    assert "person.name_proposed" in kinds and "person.name_proposal_accepted" in kinds
    assert _person(client, CARLA)["name_proposal"] is None


# ── 1 · chi accetta sa che cosa sta facendo ──────────────────────────────────

def test_1_CHI_ACCETTA_LEGGE_PRIMA_PER_ESTESO_IL_NOME_CHE_DIVENTA_LA_CHIAVE(nodes, client, wire):
    central, field, be, state = nodes
    _rossi_al_centro_e_sul_campo(central, field, be, client)
    _orcid_sign_in_at_centre(central, be, "Carla Maria De Luca")
    be(field)
    _giro(client)
    seen = _person(client, CARLA)["name_proposal"]
    assert seen["name"] == "Carla Maria De Luca" and seen["current"] == "Carla Rossi"
    assert seen["source"] == "orcid" and seen["from"] == CENTRO and seen["waiting"] is True
    door = seen["door"]
    assert door["name"] == "Carla Maria De Luca"
    assert door["new_words"] == ["Maria", "De", "Luca"], "scritte come nel nome, non dedotte"
    assert door["lost_words"] == ["Rossi"]
    assert "«Carla Maria De Luca»" in door["it"] and "«Rossi» non apre più" in door["it"]
    assert "«Rossi» no longer opens the door" in door["en"]
    # le parole sono quelle della regola dell'ingresso, non una stima
    for w in door["new_words"]:
        assert field_entry.matches(w, "Carla Maria De Luca")
        assert not field_entry.matches(w, "Carla Rossi")

    # chi non rimanda il nome letto non cambia niente
    for sent in ({}, {"name": "De Luca"}, {"name": "Carla Maria De Lucas"}):
        r = _decide(client, "accept", **sent)
        assert r.status_code == 409 and r.json()["reason"] == "name_not_as_proposed", sent
        assert r.json()["proposed"] == "Carla Maria De Luca"
    assert people_module.registry().get(CARLA).name == "Carla Rossi"
    # gli spazi in più non sono un altro nome
    assert _decide(client, "accept", name="  Carla  Maria De Luca ").status_code == 200
    assert people_module.registry().get(CARLA).name == "Carla Maria De Luca"


# ── 2 · gli omonimi ──────────────────────────────────────────────────────────

def test_2_GLI_OMONIMI_IL_GESTO_LO_DICE_COL_CODICE_same_name_DELL_INGRESSO(nodes, client, wire):
    central, field, be, state = nodes
    _rossi_al_centro_e_sul_campo(central, field, be, client)
    people_module.registry().put(people_module.Person(MARIO, "Mario Bianchi", "user"))
    _orcid_sign_in_at_centre(central, be, "Carla Bianchi")
    be(field)
    _giro(client)
    seen = _person(client, CARLA)["name_proposal"]
    same = seen["same_name"]
    assert same["reason"] == "same_name" and same["reason"] in field_entry.REASONS, \
        "il codice che esiste già, non un secondo"
    assert same["people"] == [{"orcid": MARIO, "name": "Mario Bianchi"}]
    assert "Mario Bianchi" in same["it"] and "password" in same["it"]

    r = _decide(client, "accept", name="Carla Bianchi")
    assert r.status_code == 409 and r.json()["reason"] == "same_name"
    assert r.json()["people"] == same["people"] and r.json()["door"]["new_words"] == ["Bianchi"]
    assert people_module.registry().get(CARLA).name == "Carla Rossi", "senza saperlo non passa"
    r = _decide(client, "accept", name="Carla Bianchi", same_name=True)
    assert r.status_code == 200 and r.json()["same_name"]["reason"] == "same_name"
    assert people_module.registry().get(CARLA).name == "Carla Bianchi"

    # senza omonimi, niente same_name
    assert travelling.namesakes(people_module.registry().get(MARIO), "Mario Verdi",
                                people_module.registry().all()) == []


# ── 3 · una proposta lasciata sta zitta ──────────────────────────────────────

def test_3_UNA_PROPOSTA_LASCIATA_STA_ZITTA_E_TORNA_SOLO_SE_IL_NOME_CAMBIA_ANCORA(
        nodes, client, wire):
    central, field, be, state = nodes
    _rossi_al_centro_e_sul_campo(central, field, be, client)
    _orcid_sign_in_at_centre(central, be, "Carla Bianchi")
    be(field)
    _giro(client)
    r = _decide(client, "leave")
    assert r.status_code == 200 and r.json()["left"] == "Carla Bianchi"
    assert "non torna" in r.json()["it"]
    seen = _person(client, CARLA)
    assert seen["name_proposal"] is None and seen["name_left"]["name"] == "Carla Bianchi"
    assert seen["name_left"]["by"] == BRUNO
    proposed = sum(1 for e in people_module.read_log() if e["kind"] == "person.name_proposed")

    # tre giri: la stessa proposta non torna, e niente si scrive
    for _ in range(3):
        assert _giro(client)["arrived"]["names"] == 0
    assert people_module.registry().get(CARLA).name_proposal is None
    assert sum(1 for e in people_module.read_log()
               if e["kind"] == "person.name_proposed") == proposed
    # nemmeno col pacchetto
    be(central)
    package = client.post("/v1/admin/people-transfer/export", json={"rooms": ["scavo"]},
                          headers=AUTH).json()
    be(field)
    client.post("/v1/admin/people-transfer/import", json={"package": package}, headers=AUTH)
    assert people_module.registry().get(CARLA).name_proposal is None

    # il nome cambia ancora: torna, e il ricordo di quella lasciata si toglie
    _orcid_sign_in_at_centre(central, be, "Carla Verdi")
    be(field)
    assert _giro(client)["arrived"]["names"] == 1
    carla = people_module.registry().get(CARLA)
    assert carla.name_proposal == "Carla Verdi" and carla.name_left is None
    assert carla.name == "Carla Rossi"
    # il ricordo sta sulla persona, nel registro di sempre: niente registro nuovo
    assert set(carla.as_dict()) <= set(people_module.Person._FIELDS) | {
        "orcid", "name", "profile", "added_by", "added_at", "updated_at", "test", "verified_by"}


def test_3b_IL_GESTORE_CHE_SCRIVE_A_MANO_IL_NOME_PROPOSTO_CHIUDE_LA_PROPOSTA(nodes, client, wire):
    central, field, be, state = nodes
    _rossi_al_centro_e_sul_campo(central, field, be, client)
    _orcid_sign_in_at_centre(central, be, "Carla Bianchi")
    be(field)
    _giro(client)
    client.put(f"/v1/admin/people/{CARLA}", json={"name": "Carla Bianchi"}, headers=AUTH)
    carla = people_module.registry().get(CARLA)
    assert carla.name_proposal is None and carla.name_from == "hand"
    assert _giro(client)["arrived"]["names"] == 0, "è già il nome in uso"


# ── 4 · un nodo vecchio ignora il campo nuovo ────────────────────────────────

def _archive(tmp_path, ref, where):
    found = subprocess.run(["git", "-C", str(REPO), "rev-parse", "--verify", "-q",
                            f"{ref}^{{commit}}"], capture_output=True, text=True)
    if found.returncode != 0:
        pytest.skip(f"{ref} non c'è in questo clone")
    old = tmp_path / where
    old.mkdir()
    archive = subprocess.run(["git", "-C", str(REPO), "archive", ref, "app"],
                             capture_output=True, check=True)
    subprocess.run(["tar", "-x", "-C", str(old)], input=archive.stdout, check=True)
    return old


def _run_old(tmp_path, old, script_text, *args):
    script = tmp_path / f"{old.name}.py"
    script.write_text(script_text, encoding="utf-8")
    registro = tmp_path / f"registro-{old.name}"
    registro.mkdir()
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "PYTHONPATH": str(old),
           "EM_OPERATORS": BRUNO, "EM_PEOPLE_DIR": str(registro), "EM_NODE_KIND": "field"}
    r = subprocess.run([sys.executable, str(script), *args], capture_output=True, text=True,
                       env=env, cwd=str(tmp_path), timeout=300)
    assert r.returncode == 0, r.stderr[-3000:]
    return json.loads(r.stdout.strip().splitlines()[-1])


_OLD_IMPORT_KNOWN = _OLD_IMPORT.replace(
    'transfer.trust("central.example", sys.argv[2], None)',
    'transfer.trust("central.example", sys.argv[2], None)\n'
    'people.registry().put(people.Person("0000-0002-9079-593X", "Carla Rossi", "user"))').replace(
    '"lang": getattr(carla, "lang", None),',
    '"lang": getattr(carla, "lang", None), "name": carla.name,')

_OLD_TAKE_ROWS = r'''
import json, pathlib, sys
import app.main as m
from app import people, travelling
people.registry().put(people.Person("0000-0002-9079-593X", "Carla Rossi", "user"))
rows = json.loads(pathlib.Path(sys.argv[1]).read_text())
done = travelling.take_rows(rows, sender="central.example")
carla = people.registry().get("0000-0002-9079-593X")
print(json.dumps({"where": travelling.__file__, "name": carla.name, "lang": carla.lang,
                  "lang_taken": done["lang"], "names": "names" in done}))
'''


def test_4_UN_NODO_VECCHIO_IGNORA_IL_NOME_PROPOSTO_versione_pubblicata_e_codice_di_prima(
        nodes, client, tmp_path):
    central, field, be, state = nodes
    _centre(central, be)
    _orcid_sign_in_at_centre(central, be, "Carla Bianchi")
    _set_lang(client, state, CARLA, "it")
    package = client.post("/v1/admin/people-transfer/export", json={"rooms": ["scavo"]},
                          headers=AUTH).json()
    carla_row = next(p for p in package["people"] if p["orcid"] == CARLA)
    assert carla_row["orcid_name"] == {"value": "Carla Bianchi",
                                       "at": carla_row["orcid_name"]["at"], "from": CENTRO}
    assert package["version"] == 1, "la busta resta alla versione 1"

    # la versione pubblicata importa il pacchetto e tiene il suo nome
    old = _archive(tmp_path, VERSIONE_PUBBLICATA, "pubblicata")
    (tmp_path / "pacchetto.json").write_text(json.dumps(package), encoding="utf-8")
    told = _run_old(tmp_path, old, _OLD_IMPORT_KNOWN, str(tmp_path / "pacchetto.json"),
                    package["public_key"])
    assert told["where"].startswith(str(old)), "il codice vecchio, non quello di qui"
    assert told["trusted"] is True and told["status"] == 200
    assert told["name"] == "Carla Rossi", "il campo nuovo è ignorato, il nome resta"

    # il codice di subito prima (lingua e immagine sì, nome no) prende le righe
    # della riconciliazione con orcid_name: la lingua passa, il nome resta
    before = _archive(tmp_path, PRIMA, "prima")
    be(central)
    rows = main_module._travel_fields()["travel"]
    assert any("orcid_name" in r for r in rows)
    (tmp_path / "righe.json").write_text(json.dumps(rows), encoding="utf-8")
    told = _run_old(tmp_path, before, _OLD_TAKE_ROWS, str(tmp_path / "righe.json"))
    assert told["where"].startswith(str(before))
    assert told["name"] == "Carla Rossi" and told["lang"] == "it"
    assert told["lang_taken"] == [CARLA] and told["names"] is False


# ── 5 · EMStudio: «Il mio account qui» ───────────────────────────────────────

def test_5_GET_me_profile_DICE_SE_C_E_UNA_PROPOSTA_IN_ATTESA(nodes, client, wire):
    central, field, be, state = nodes
    _rossi_al_centro_e_sul_campo(central, field, be, client)
    assert _profile(client, state, CARLA)["name_proposal"] is None
    _orcid_sign_in_at_centre(central, be, "Carla Bianchi")
    be(field)
    _giro(client)
    mine = _profile(client, state, CARLA)
    assert mine["name"] == "Carla Rossi"
    proposal = mine["name_proposal"]
    assert proposal["name"] == "Carla Bianchi" and proposal["current"] == "Carla Rossi"
    assert proposal["source"] == "orcid" and proposal["from"] == CENTRO
    assert proposal["waiting"] is True and proposal["arrived_at"]
    assert "same_name" not in proposal and "door" not in proposal, \
        "alla persona il suo nome; gli altri del nodo li vede il gestore"
    _decide(client, "accept", name="Carla Bianchi")
    mine = _profile(client, state, CARLA)
    assert mine["name"] == "Carla Bianchi" and mine["name_proposal"] is None
    assert mine["name_from"] == "orcid"


# ── e intorno ────────────────────────────────────────────────────────────────

def test_CHI_STA_LAVORANDO_QUANDO_IL_GESTORE_ACCETTA_RESTA_DENTRO(
        nodes, client, wire, porta, monkeypatch):
    """Il gettone è dell'iD, non del nome: una sessione aperta col cognome di
    prima si rinnova anche dopo il gesto, e le sue chiamate vanno avanti."""
    central, field, be, state = nodes
    _rossi_al_centro_e_sul_campo(central, field, be, client)
    dentro = _entra(client, monkeypatch, "rossi").json()
    _orcid_sign_in_at_centre(central, be, "Carla Bianchi")
    be(field)
    _giro(client)
    assert _decide(client, "accept", name="Carla Bianchi").status_code == 200
    monkeypatch.setenv("EM_NODE_KIND", "field")
    rinnovo = client.post("/v1/field-sign-in/refresh",
                          json={"refresh_token": dentro["refresh_token"]})
    monkeypatch.delenv("EM_NODE_KIND", raising=False)
    assert rinnovo.status_code == 200 and rinnovo.json()["access_token"]
    assert _profile(client, state, CARLA)["name"] == "Carla Bianchi"


def test_LA_PROPOSTA_SCENDE_NON_SALE_e_arriva_anche_col_pacchetto(nodes, client, wire):
    central, field, be, state = nodes
    _centre(central, be)
    _orcid_sign_in_at_centre(central, be, "Carla Rossi")
    _twin(central, field, be, client)
    # sul campo il nome è cambiato da ORCID (un accesso con la rete): al centro
    # non diventa una proposta
    carla = people_module.registry().get(CARLA)
    carla.name, carla.name_from = "Carla Neri", "orcid"
    people_module.registry().put(carla)
    _giro(client)
    be(central)
    carla = people_module.registry().get(CARLA)
    assert carla.name == "Carla Rossi" and carla.name_proposal is None

    # col pacchetto: l'anteprima dice il nome di qui accanto, l'import propone
    _orcid_sign_in_at_centre(central, be, "Carla Bianchi")
    package = client.post("/v1/admin/people-transfer/export", json={"rooms": ["scavo"]},
                          headers=AUTH).json()
    be(field)
    view = client.post("/v1/admin/people-transfer/preview", json=package, headers=AUTH).json()
    row = next(p for p in view["people"] if p["orcid"] == CARLA)
    assert row["name"] == "Carla Bianchi" and row["name_here"] == "Carla Neri"
    done = client.post("/v1/admin/people-transfer/import", json={"package": package},
                       headers=AUTH).json()
    assert done["travel"]["names"] == 1 and any("as proposals" in n for n in done["notes"])
    carla = people_module.registry().get(CARLA)
    assert carla.name == "Carla Neri" and carla.name_proposal == "Carla Bianchi"


def test_LE_CHIAVI_DEL_NOME_E_NIENTE_PASSWORD(nodes, client):
    central, field, be, state = nodes
    _centre(central, be)
    _orcid_sign_in_at_centre(central, be, "Carla Bianchi")
    rows = main_module._travel_fields()["travel"]
    carla = next(r for r in rows if r["orcid"] == CARLA)
    assert set(carla) <= travelling.ROW_KEYS and set(carla["orcid_name"]) <= travelling.NAME_KEYS
    assert carla["orcid_name"]["at"], "quando ORCID l'ha scritto"
    dario = next((r for r in rows if r["orcid"] == DARIO), None)
    assert dario is None, "un nome non scritto da ORCID non viaggia"
    secret = {"password", "token", "email", "e-mail", "mail", "secret", "refresh_token",
              "access_token", "credential"}
    assert not {k.lower() for k in _walk_keys(rows)} & secret


def test_NESSUNA_PROPOSTA_IN_ATTESA_404_E_DECISIONE_SCONOSCIUTA_422(nodes, client):
    central, field, be, state = nodes
    _centre(central, be)
    r = client.post(f"/v1/admin/people/{CARLA}/name-proposal",
                    json={"decision": "accept", "name": "Carla"}, headers=AUTH)
    assert r.status_code == 404 and r.json()["reason"] == "no_proposal"
    r = client.post(f"/v1/admin/people/{CARLA}/name-proposal", json={"decision": "forse"},
                    headers=AUTH)
    assert r.status_code == 422


def test_LA_CONSOLE_OFFRE_IL_GESTO_con_il_nome_per_esteso_e_gli_omonimi():
    js = (REPO / "app" / "node_admin" / "modules" / "people.js").read_text(encoding="utf-8")
    for said in ("proposalBox", "/name-proposal", "np.door", "np.same_name", "name: np.name",
                 "people.tag.nameProposal", "data-read"):
        assert said in js, said
    i18n = (REPO / "app" / "node_admin" / "i18n.js").read_text(encoding="utf-8")
    for key in ("people.proposal.title", "people.proposal.confirm", "people.proposal.accept",
                "people.proposal.leave", "people.proposal.sameNameOk"):
        assert i18n.count(f'"{key}"') == 2, f"{key}: in inglese e in italiano"
