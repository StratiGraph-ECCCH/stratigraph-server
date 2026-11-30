"""«Da quando non guardavi», detto in modo che una persona lo legga.

Il 30 novembre 2026 Enzo Cocca ha provato la linguetta sul nodo CNR contro la
stessa stanza che guardava da pyArchInit, e ha scritto cosa mancava: compariva
`019f8043-…fc24` invece di «US 1»; l'interpretazione della US 4 compariva come
unità a sé (`…fc27_Interpretation`) invece che sotto la sua unità; «corretta ×1»
non diceva QUALE campo; e un rapporto si leggeva `rap_…fc24_…fc26_overlies`
invece di «US 1 copre US 3».

`detail=1` risolve quegli identificatori contro il documento. Queste prove
tengono fermo che li risolva — e soprattutto che dichiari il prezzo di come li
risolve, perché il registro conserva le operazioni e non il documento com'era:

* i nomi sono quelli di ADESSO, e la risposta lo dice (`names_are_current`);
* un'unità cancellata nel frattempo non prende un nome inventato: resta l'id;
* `before` esiste solo quando la finestra contiene davvero il valore di prima.
"""

from __future__ import annotations

import pytest

from app import roomview
from app.oplog import Journal
from app.rooms import Room

STANZA = "scavo-prova"
ANNA = "0000-0002-1825-0097"
T0 = "2026-11-30T11:00:00Z"


def _documento():
    """Tre unità, e una proprietà appesa alla US 4 — la forma della ICCD 4.0.0,
    dove l'interpretazione è la descrizione della proprietà della definizione."""
    return {
        "header": {"format": "em.json", "version": "1.0", "owner": ANNA},
        "graphs": {STANZA: {
            "graph_id": STANZA, "name": STANZA,
            "nodes": [
                {"id": "n-1", "node_type": "US", "name": "US 1", "data": {}},
                {"id": "n-3", "node_type": "US", "name": "US 3", "data": {}},
                {"id": "n-4", "node_type": "US", "name": "US 4", "data": {}},
                {"id": "p-4", "node_type": "property", "name": "definition",
                 "data": {"property_type": "definition"}},
            ],
            "edges": [{"edge_id": "e-1", "edge_type": "has_property",
                       "source": "n-4", "target": "p-4"}],
        }},
        "active_graph_id": STANZA,
    }


@pytest.fixture
def stanza(tmp_path):
    return Room(STANZA, _documento(),
                journal=Journal(str(tmp_path / "registro.jsonl")))


def _scrive(stanza, op, quando):
    op = {**op, "ts": quando, "author": ANNA}
    stanza.apply(op, None)
    stanza.record(op)


def _unita(fuori, ident):
    return next(u for u in fuori["units"] if u["id"] == ident)


# ── 1 · il nome al posto dell'id ────────────────────────────────────────────

def test_senza_detail_la_risposta_e_quella_di_prima(stanza):
    """Chi non chiede niente continua ad avere esattamente ciò che aveva: una
    rotta che cambia forma sotto i piedi di chi la usa è un'altra rotta."""
    _scrive(stanza, {"op": "update_field", "node_id": "n-1",
                     "field": "data.colore", "value": "Grigio"}, T0)
    fuori = roomview.changes_since(stanza, "2026-11-30T10:00:00Z")
    assert fuori["detail"] is False and fuori["names_are_current"] is False
    assert "name" not in _unita(fuori, "n-1")


def test_col_detail_l_unita_ha_nome_e_tipo(stanza):
    _scrive(stanza, {"op": "update_field", "node_id": "n-1",
                     "field": "data.colore", "value": "Grigio"}, T0)
    fuori = roomview.changes_since(stanza, "2026-11-30T10:00:00Z", detail=True)
    riga = _unita(fuori, "n-1")
    assert riga["name"] == "US 1" and riga["node_type"] == "US"
    assert fuori["detail"] is True and fuori["names_are_current"] is True


def test_un_unita_rimossa_tiene_il_nome_e_DICE_che_non_c_e_piu(stanza):
    """Misurato invece che supposto: una rimozione lascia una lapide nel
    documento (`data.removed`), quindi il nome si sa ancora. Dirlo e basta
    mostrerebbe un'unità come se ci fosse: si dice anche che non c'è più."""
    _scrive(stanza, {"op": "update_field", "node_id": "n-3",
                     "field": "description", "value": "andata"}, T0)
    _scrive(stanza, {"op": "remove_node", "node_id": "n-3"},
            "2026-11-30T11:05:00Z")
    riga = _unita(roomview.changes_since(stanza, "2026-11-30T10:00:00Z",
                                         detail=True), "n-3")
    assert riga["name"] == "US 3" and riga["removed"] is True


def test_un_nodo_che_il_documento_non_conosce_PIU_resta_il_suo_id(stanza):
    """Il prezzo vero: oltre la compattazione la lapide sparisce e il nome con
    lei. Allora resta l'id, invece di un nome inventato."""
    _scrive(stanza, {"op": "update_field", "node_id": "n-sparito",
                     "field": "description", "value": "x"}, T0)
    riga = _unita(roomview.changes_since(stanza, "2026-11-30T10:00:00Z",
                                         detail=True), "n-sparito")
    assert riga["id"] == "n-sparito" and riga["name"] is None
    assert "removed" not in riga


# ── 2 · la proprietà sotto la sua unità ─────────────────────────────────────

def test_una_proprieta_dice_di_quale_unita_e(stanza):
    _scrive(stanza, {"op": "update_field", "node_id": "p-4",
                     "field": "description",
                     "value": "Riempimento della buca di palo"}, T0)
    riga = _unita(roomview.changes_since(stanza, "2026-11-30T10:00:00Z",
                                         detail=True), "p-4")
    assert riga["belongs_to"] == {"id": "n-4", "name": "US 4",
                                  "node_type": "US"}


def test_un_unita_non_appartiene_a_nessuno(stanza):
    _scrive(stanza, {"op": "update_field", "node_id": "n-1",
                     "field": "data.colore", "value": "Grigio"}, T0)
    assert "belongs_to" not in _unita(
        roomview.changes_since(stanza, "2026-11-30T10:00:00Z", detail=True),
        "n-1")


# ── 3 · quale campo, e con che valore ───────────────────────────────────────

def test_il_campo_si_chiama_per_nome_e_porta_il_valore_nuovo(stanza):
    _scrive(stanza, {"op": "update_field", "node_id": "n-1",
                     "field": "data.colore", "value": "Grigio"}, T0)
    campi = _unita(roomview.changes_since(stanza, "2026-11-30T10:00:00Z",
                                          detail=True), "n-1")["fields"]
    assert campi == [{"field": "data.colore", "said": "colore",
                      "after": "Grigio", "times": 1}]


def test_il_PRIMA_c_e_solo_quando_la_finestra_ce_l_ha_davvero(stanza):
    """Un'operazione porta il valore nuovo e non quello vecchio. Due modifiche
    dentro la finestra danno «Arancione → Grigio»; una sola dà solo il dopo, e
    il prima lo sa chi tiene una copia locale."""
    _scrive(stanza, {"op": "update_field", "node_id": "n-1",
                     "field": "data.colore", "value": "Arancione"}, T0)
    _scrive(stanza, {"op": "update_field", "node_id": "n-1",
                     "field": "data.colore", "value": "Grigio"},
            "2026-11-30T11:10:00Z")

    # finestra che contiene tutte e due: il prima c'è
    piena = _unita(roomview.changes_since(stanza, "2026-11-30T10:00:00Z",
                                          detail=True), "n-1")["fields"][0]
    assert piena["before"] == "Arancione" and piena["after"] == "Grigio"
    assert piena["times"] == 2

    # finestra che ne contiene una sola: il prima NON si inventa
    corta = _unita(roomview.changes_since(stanza, "2026-11-30T11:05:00Z",
                                          detail=True), "n-1")["fields"][0]
    assert corta["after"] == "Grigio" and "before" not in corta


# ── 4 · il rapporto per esteso ──────────────────────────────────────────────

def test_un_rapporto_si_legge_in_parole(stanza):
    _scrive(stanza, {"op": "add_edge", "edge_type": "overlies",
                     "source": "n-1", "target": "n-3"}, T0)
    legami = _unita(roomview.changes_since(stanza, "2026-11-30T10:00:00Z",
                                           detail=True), "n-1")["links"]
    assert len(legami) == 1
    uno = legami[0]
    assert uno["said"] == "copre" and uno["kind"] == "overlies"
    assert uno["source"]["name"] == "US 1" and uno["target"]["name"] == "US 3"


def test_un_tipo_di_rapporto_sconosciuto_passa_com_e():
    """Niente parole inventate: prima la tavola italiana, poi l'etichetta di
    s3Dgraphy, e se non c'è nessuna delle due il tipo esce com'è."""
    assert roomview.edge_said("overlies") == "copre"
    assert roomview.edge_said("inventato_di_sana_pianta") == "inventato_di_sana_pianta"


def test_l_inglese_lo_sa_s3dgraphy_e_non_lo_riscriviamo():
    """Una prova di confine: se un giorno la tavola italiana perdesse una voce,
    la risposta resta una parola vera e non un identificatore."""
    from s3dgraphy.edges import EDGE_TYPES
    kind = "is_bonded_to"
    assert kind in EDGE_TYPES
    assert roomview.edge_said(kind) == roomview.EDGE_WORDS[kind]
