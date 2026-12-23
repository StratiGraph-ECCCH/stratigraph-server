"""`DELETE /v1/rooms/{id}/asset/{ref}` — ritirare una foto mandata per errore.

StratiField sa fare quasi tutto da solo: svuota i campi, toglie il nodo dalla
stanza, scrive il `retract_photo` nella DTC. Il punto in cui non può decidere è
l'ultimo. Una fotografia è indirizzata dal suo **contenuto**, quindi la stessa
foto mandata in due stanze dello stesso nodo è un solo oggetto, e StratiField
vede una stanza sola: togliere i byte perché questa stanza non li vuole più li
toglierebbe anche all'altra, in silenzio.

Contare le stanze lo può fare solo il nodo. Perciò conta lui, e perciò toglie
lui — una lettura che il client poi usa per decidere lascerebbe aperta la
finestra fra la domanda e il gesto.

E un gesto fatto in campo, su un telefono con il sole negli occhi, mette nel
cestino: togliere per sempre resta il secondo gesto di un operatore.
"""

from __future__ import annotations

import pytest

from tests.test_cancellare_una_stanza import (  # noqa: F401 — fixture
    ANNA, AUTH, BRUNO, DORA, GLB, OSCAR, _cite, _make_room, _upload, be,
    client, container, node, scavo)

FOTO = b"\xff\xd8\xff\xe0 una foto di campo" * 30


def _ritira(client, be, room_id, ref, *, who=ANNA):
    be(who)
    return client.request("DELETE", f"/v1/rooms/{room_id}/asset/{ref}",
                          headers=AUTH)


@pytest.fixture()
def foto(client, be, node, scavo):
    """Una foto mandata da BRUNO (editor) in `scavo`, e NON citata dal grafo:
    è lo stato in cui StratiField arriva al ritiro, perché il nodo lo stacca
    prima e chiede dopo."""
    return _upload(client, be, "scavo", FOTO, who=BRUNO, media="image/jpeg")["ref"]


# ── 1 · il caso ordinario ────────────────────────────────────────────────────

def test_CHI_L_HA_MANDATA_la_ritira_e_finisce_NEL_CESTINO(client, be, node, foto):
    risposta = _ritira(client, be, "scavo", foto, who=BRUNO)
    assert risposta.status_code == 200, risposta.text
    detto = risposta.json()
    assert detto["withdrawn"] is True
    assert detto["still_cited_by"] == []
    assert detto["purge_after"], "un ritiro in campo si riprende"
    assert BRUNO in detto["uploaded_by"]
    #: nel cestino, NON tolti: i byte sono ancora lì finché il nodo non lo vuota
    assert node["homes"].in_trash(foto) is not None
    assert node["assets"].head(foto) is not None


def test_RITIRARE_DUE_VOLTE_non_e_un_errore_e_lo_dice(client, be, node, foto):
    assert _ritira(client, be, "scavo", foto, who=BRUNO).status_code == 200
    seconda = _ritira(client, be, "scavo", foto, who=BRUNO)
    assert seconda.status_code == 200, seconda.text
    assert seconda.json()["withdrawn"] is False
    assert seconda.json()["purge_after"]


def test_BYTE_CHE_NON_CI_SONO_sono_un_altra_notizia(client, be, node, scavo):
    mai = "sha256:" + "ab" * 32
    risposta = _ritira(client, be, "scavo", mai)
    assert risposta.status_code == 200, risposta.text
    assert risposta.json()["withdrawn"] is False


def test_UN_RIFERIMENTO_CHE_NON_E_UN_RIFERIMENTO_si_rifiuta(client, be, scavo):
    risposta = _ritira(client, be, "scavo", "non-un-digest")
    assert risposta.status_code == 400
    assert "asset reference" in risposta.json()["detail"]


# ── 2 · chi può ──────────────────────────────────────────────────────────────

def test_UN_EDITOR_NON_RITIRA_LA_FOTO_DI_UN_ALTRO(client, be, node, scavo):
    """La foto di `scavo` l'ha mandata ANNA: BRUNO è editor e non la tocca."""
    risposta = _ritira(client, be, "scavo", scavo["glb"], who=BRUNO)
    assert risposta.status_code == 403, risposta.text
    detto = risposta.json()["detail"]
    assert "sent by somebody else" in detto and "owner" in detto


def test_LA_PROPRIETARIA_RITIRA_LE_FOTO_DI_CHIUNQUE(client, be, node, foto):
    risposta = _ritira(client, be, "scavo", foto, who=ANNA)
    assert risposta.status_code == 200, risposta.text
    assert risposta.json()["withdrawn"] is True


def test_ANCHE_UN_ADMIN_DELLA_STANZA(client, be, node, foto):
    risposta = _ritira(client, be, "scavo", foto, who=DORA)
    assert risposta.status_code == 200, risposta.text


def test_CHI_NON_E_DELLA_STANZA_non_entra(client, be, node, foto):
    risposta = _ritira(client, be, "scavo", foto, who=OSCAR)
    assert risposta.status_code in (403, 404), risposta.text


# ── 3 · il conto dei riferimenti, che è la ragione di tutta la porta ─────────

def test_UNA_FOTO_CHE_LA_STANZA_ANCORA_NOMINA_resta(client, be, node, scavo):
    """Il grafo di `scavo` cita il suo glb: staccare viene prima di ritirare."""
    risposta = _ritira(client, be, "scavo", scavo["glb"], who=ANNA)
    assert risposta.status_code == 409, risposta.text
    detto = risposta.json()["detail"]
    assert "scavo" in detto and "detach it there first" in detto
    assert node["homes"].in_trash(scavo["glb"]) is None


def test_UN_ALTRA_STANZA_CHE_LA_NOMINA_LA_SALVA(client, be, node, foto):
    """Il caso che StratiField non può vedere: due stanze, lo stesso digest.

    Chi ritira sta in `scavo` e di `magazzino` non sa niente — il suo client
    nemmeno la elenca. Il nodo sì, e per questo la risposta è un rifiuto con
    il nome della stanza dentro, che è anche il rimedio.
    """
    _make_room(client, be, "magazzino", who=ANNA)
    _cite(node, "magazzino", foto)
    risposta = _ritira(client, be, "scavo", foto, who=BRUNO)
    assert risposta.status_code == 409, risposta.text
    assert "magazzino" in risposta.json()["detail"]
    assert node["homes"].in_trash(foto) is None
    assert node["assets"].head(foto) is not None


def test_STACCATA_DI_LA_SI_RITIRA(client, be, node, foto):
    """E il rimedio funziona: tolto il riferimento, il ritiro passa."""
    _make_room(client, be, "magazzino", who=ANNA)
    _cite(node, "magazzino", foto)
    assert _ritira(client, be, "scavo", foto, who=BRUNO).status_code == 409
    _cite(node, "magazzino")          # la stanza non la nomina più
    risposta = _ritira(client, be, "scavo", foto, who=BRUNO)
    assert risposta.status_code == 200, risposta.text
    assert risposta.json()["withdrawn"] is True


# ── 4 · il confine con l'operatore ───────────────────────────────────────────

def test_IL_RITIRO_NON_TOGLIE_PER_SEMPRE(client, be, node, foto):
    """Togliere davvero resta il secondo gesto, e resta dell'operatore: questa
    porta non ha un `for_good` nemmeno se qualcuno lo scrive nella query."""
    risposta = _ritira(client, be, "scavo", foto + "?for_good=true", who=BRUNO)
    #: il parametro finisce nel `ref:path` e lo rende non valido, oppure la
    #: porta lo ignora: in nessuno dei due casi i byte se ne vanno
    assert risposta.status_code in (200, 400)
    assert node["assets"].head(foto) is not None


# ── 5 · e il registro, che diceva ancora quello che la stanza ha tolto ──────

def _dimentica(client, be, room_id, node_id, *, who=ANNA):
    be(who)
    return client.post(f"/v1/rooms/{room_id}/forget/{node_id}", headers=AUTH)


def _registro(node, room_id):
    from app import oplog as oplog_module
    return oplog_module.journal_for(node["snapshots"], room_id)


@pytest.fixture()
def scritta(client, be, node, scavo):
    """Un nodo scritto nella stanza da BRUNO, e poi tolto: lo stato in cui
    StratiField arriva, perché stacca prima e chiede dopo."""
    giornale = _registro(node, "scavo")
    giornale.append({"op": "add_node", "id": "foto.1337", "author": BRUNO,
                     "node": {"id": "foto.1337",
                              "data": {"created_by": BRUNO,
                                       "note": "la didascalia sbagliata"}},
                     "ts": "2026-12-23T08:00:00Z"}, at="2026-12-23T08:00:00Z")
    giornale.append({"op": "add_edge", "id": "e.1337", "source": "US1337",
                     "target": "foto.1337", "ts": "2026-12-23T08:01:00Z"},
                    at="2026-12-23T08:01:00Z")
    giornale.append({"op": "add_node", "id": "altro.nodo",
                     "ts": "2026-12-23T08:02:00Z"}, at="2026-12-23T08:02:00Z")
    giornale.append({"op": "remove_node", "id": "foto.1337",
                     "ts": "2026-12-23T08:03:00Z"}, at="2026-12-23T08:03:00Z")
    return giornale


def test_IL_REGISTRO_DIMENTICA_e_il_resto_resta(client, be, node, scritta):
    import pathlib

    risposta = _dimentica(client, be, "scavo", "foto.1337", who=BRUNO)
    assert risposta.status_code == 200, risposta.text
    detto = risposta.json()
    assert detto["dropped"] == 3 and detto["author"] == BRUNO
    assert detto["compacted_upto"], "il buco si dichiara"
    #: misurato sul file, non sulla risposta
    testo = pathlib.Path(scritta.path).read_text(encoding="utf-8")
    assert "didascalia sbagliata" not in testo
    #: «x» e' la riga che la fixture `scavo` scrive da sempre
    assert [o.get("id") for o in scritta.read()] == ["x", "altro.nodo"]


def test_UN_NODO_ANCORA_NELLA_STANZA_non_si_dimentica(client, be, node, scavo):
    """Prima si toglie dal documento, poi si dimentica: l'ordine contrario
    lascia un nodo la cui nascita nessuno puo' piu' rigiocare."""
    risposta = _dimentica(client, be, "scavo", "r0", who=ANNA)
    assert risposta.status_code == 409, risposta.text
    assert "still in this room" in risposta.json()["detail"]


def test_UN_EDITOR_DIMENTICA_LE_SUE(client, be, node, scritta):
    """La firma si legge nel registro, che e' l'unico posto dove quel nome e'
    ancora scritto quando il documento non ce l'ha piu'."""
    assert _dimentica(client, be, "scavo", "foto.1337", who=BRUNO).status_code == 200


def test_UN_EDITOR_NON_DIMENTICA_QUELLE_DI_UN_ALTRO(client, be, node, scavo):
    giornale = _registro(node, "scavo")
    giornale.append({"op": "add_node", "id": "sua", "author": ANNA,
                     "ts": "2026-12-23T09:00:00Z"}, at="2026-12-23T09:00:00Z")
    risposta = _dimentica(client, be, "scavo", "sua", who=BRUNO)
    assert risposta.status_code == 403, risposta.text
    assert "signed by somebody else" in risposta.json()["detail"]


def test_LA_PROPRIETARIA_DIMENTICA_QUELLE_DI_CHIUNQUE(client, be, node, scritta):
    risposta = _dimentica(client, be, "scavo", "foto.1337", who=ANNA)
    assert risposta.status_code == 200, risposta.text
    assert risposta.json()["dropped"] == 3


def test_DIMENTICARE_NON_E_AUTOMATICO(client, be, node, scritta):
    """Un `remove_node` da solo non tocca il registro: un nodo tolto lavorando
    e' storia che serve all'annulla e alla fusione."""
    assert len(scritta.read()) == 5
    assert [o.get("id") for o in scritta.read()].count("foto.1337") == 2


def test_UN_NODO_CHE_IL_REGISTRO_NON_CONOSCE(client, be, node, scritta):
    risposta = _dimentica(client, be, "scavo", "mai-esistito", who=ANNA)
    assert risposta.status_code == 200, risposta.text
    assert risposta.json()["dropped"] == 0
