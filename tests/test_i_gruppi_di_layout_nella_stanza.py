"""I gruppi di layout arrivano a tutti quelli che stanno nella stanza (29 dic 2026).

Un gruppo di layout (BLOCCHI, FUSTI) tiene insieme dei nodi sullo schermo e non
afferma niente: vive in `graphs.<id>.layout.groups`, non nel grafo (s3Dgraphy,
SPEC-1.2-ED §2.6). Fino a oggi il frame `layout` non lo portava: se in una
stanza qualcuno convertiva un gruppo generico, agli altri spariva il nodo Group
e il gruppo nuovo restava solo a lui.

Ora il frame porta `groups`, applicata GRUPPO PER GRUPPO (E.D., 29 dic 2026):
«questo gruppo è fatto così», e sciogliere va detto (`{id, dissolve: true}`).
Le regole le fa s3Dgraphy (`s3dgraphy.layout_groups`). Queste prove guardano le
risposte vere del socket e della porta REST e il documento che la stanza tiene.
"""

from __future__ import annotations

import pytest

pytest.importorskip("fastapi", reason="needs the [dev] extra")
pytest.importorskip("s3dgraphy", reason="s3dgraphy not importable")

from app.rooms import LayoutGroupsRefused, apply_layout_groups  # noqa: E402
from tests.test_le_posizioni_della_stanza import (  # noqa: E402,F401
    ANNA, BRUNO, CARLO, ELISA, ROOM, US1, _entra, _esci, _fino_a, _layout, _sezione,
    chi, client, relay, store)

BOX = {"x": 10.0, "y": 20.0, "w": 300.0, "h": 200.0}
BLOCCHI = {"id": "lg-blocchi", "name": "BLOCCHI", "members": ["US1", "US2"]}
FUSTI = {"id": "lg-fusti", "name": "FUSTI", "members": ["COMB1"]}


def _gruppi(groups, **extra):
    """Un frame che porta solo dei gruppi di layout (né `space` né `positions`)."""
    frame = _layout("", {}, groups=groups, **extra)
    del frame["payload"]["positions"]
    del frame["payload"]["space"]
    return frame


def _lg(relay):
    return (_sezione(relay).get("layout") or {}).get("groups")


# ═══ 1 · la porta lo dice ═══════════════════════════════════════════════════

def test_la_porta_e_health_dicono_che_i_gruppi_di_layout_viaggiano(relay, chi, client):
    socket, ws, host, _ = _entra(client, chi, ELISA)
    try:
        assert host["layout_groups"] is True
    finally:
        _esci(socket)
    assert client.get("/v1/health").json()["capabilities"]["room_layout_groups"] is True


# ═══ 2 · arriva a tutti, e a chi entra dopo ═════════════════════════════════

def test_un_gruppo_arriva_a_tutti_e_chi_entra_dopo_lo_trova(relay, chi, client):
    sa, a, _, _ = _entra(client, chi, ELISA)
    sb, b, _, _ = _entra(client, chi, CARLO)
    try:
        a.send_json(_gruppi([BLOCCHI]))
        arrivato = _fino_a(b, "layout")
        assert arrivato is not None
        assert arrivato["payload"]["groups"] == [BLOCCHI]
        assert arrivato["payload"]["author"] == ELISA
        assert arrivato["graph_id"] == ROOM
        # chi l'ha mandato riceve come la stanza l'ha scritto
        risposta = _fino_a(a, "layout_result")
        assert risposta["payload"]["applied"] is True
        assert risposta["payload"]["groups"] == [BLOCCHI]
        assert _lg(relay) == [BLOCCHI]
        # e nel grafo non è entrato niente
        assert "lg-blocchi" not in {n["id"] for n in _sezione(relay)["nodes"]}
    finally:
        _esci(sa)
        _esci(sb)
    sc, c, _, snap = _entra(client, chi, ANNA)
    try:
        assert snap["doc"]["graphs"][ROOM]["layout"]["groups"] == [BLOCCHI]
    finally:
        _esci(sc)
    chi(BRUNO)
    answer = client.get(f"/v1/rooms/{ROOM}/document", headers={"Authorization": "Bearer t"})
    assert answer.status_code == 200
    assert answer.json()["doc"]["graphs"][ROOM]["layout"]["groups"] == [BLOCCHI]


def test_il_gruppo_resta_nello_store_dopo_il_salvataggio(relay, chi, client, store):
    sa, a, _, _ = _entra(client, chi, ELISA)
    try:
        a.send_json(_gruppi([BLOCCHI]))
        _fino_a(a, "layout_result")
        relay.peek(ROOM).snapshot(store)
    finally:
        _esci(sa)
    assert store.get(ROOM)["graphs"][ROOM]["layout"]["groups"] == [BLOCCHI]


# ═══ 3 · un client vecchio non cancella quello che non conosce ══════════════

def test_un_frame_senza_groups_non_li_cancella(relay, chi, client):
    sa, a, _, _ = _entra(client, chi, ELISA)
    sb, b, _, _ = _entra(client, chi, CARLO)
    try:
        a.send_json(_gruppi([BLOCCHI]))
        _fino_a(b, "layout")
        # un client che non sa dei gruppi muove un nodo e chiude un gruppo
        b.send_json(_layout("", {"US1": US1}, folded={"PD1": True}))
        _fino_a(a, "layout")
        assert _lg(relay) == [BLOCCHI]
    finally:
        _esci(sa)
        _esci(sb)


def test_whole_ricalcola_layout_non_li_cancella(relay, chi, client):
    sa, a, _, _ = _entra(client, chi, ELISA)
    sb, b, _, _ = _entra(client, chi, CARLO)
    try:
        a.send_json(_gruppi([BLOCCHI]))
        _fino_a(b, "layout")
        b.send_json(_layout("", {"US2": US1}, whole=True, swimlanes=[], canvas={}))
        arrivato = _fino_a(a, "layout")
        assert arrivato["payload"]["whole"] is True
        assert "groups" not in arrivato["payload"]
        lay = _sezione(relay)["layout"]
        assert lay["groups"] == [BLOCCHI]
        assert lay["positions"] == {"US2": US1}
    finally:
        _esci(sa)
        _esci(sb)


# ═══ 4 · gli id dei gruppi valgono come quelli dei nodi ═════════════════════

def test_un_id_di_gruppo_e_accettato_in_positions_folded_e_come_space(relay, chi, client):
    sa, a, _, _ = _entra(client, chi, ELISA)
    sb, b, _, _ = _entra(client, chi, CARLO)
    try:
        # nello STESSO frame che crea il gruppo
        a.send_json(_layout("", {"lg-blocchi": BOX}, groups=[BLOCCHI],
                            folded={"lg-blocchi": True}))
        arrivato = _fino_a(b, "layout")["payload"]
        assert arrivato["positions"] == {"lg-blocchi": BOX}
        assert arrivato["folded"] == {"lg-blocchi": True}
        assert arrivato["groups"] == [BLOCCHI]
        r = _fino_a(a, "layout_result")["payload"]
        assert r["dropped"] == []
        # …e in un frame dopo, l'interno del gruppo come spazio
        b.send_json(_layout("lg-blocchi", {"US1": US1}))
        dentro = _fino_a(a, "layout")["payload"]
        assert dentro["space"] == "lg-blocchi" and dentro["positions"] == {"US1": US1}
        lay = _sezione(relay)["layout"]
        assert lay["positions"]["lg-blocchi"] == BOX
        assert lay["folded_groups"] == ["lg-blocchi"]
        assert lay["group_spaces"]["lg-blocchi"] == {"US1": US1}
    finally:
        _esci(sa)
        _esci(sb)


def test_senza_il_gruppo_lo_stesso_id_e_scartato_come_prima(relay, chi, client):
    sa, a, _, _ = _entra(client, chi, ELISA)
    try:
        a.send_json(_layout("", {"lg-blocchi": BOX}))
        r = _fino_a(a, "layout_result")["payload"]
        assert r["dropped"] == ["lg-blocchi"]
        a.send_json(_layout("lg-blocchi", {"US1": US1}))
        assert _fino_a(a, "layout_result")["payload"]["code"] == "unknown_space"
    finally:
        _esci(sa)


# ═══ 5 · gruppo per gruppo, e sciogliere va detto ═══════════════════════════

def test_due_persone_che_raggruppano_insieme_non_si_cancellano(relay, chi, client):
    sa, a, _, _ = _entra(client, chi, ELISA)
    sb, b, _, _ = _entra(client, chi, CARLO)
    try:
        # Bruno non ha ancora visto BLOCCHI quando manda FUSTI
        a.send_json(_gruppi([BLOCCHI]))
        b.send_json(_gruppi([FUSTI]))
        _fino_a(a, "layout")
        _fino_a(b, "layout")
        assert sorted(g["id"] for g in _lg(relay)) == ["lg-blocchi", "lg-fusti"]
    finally:
        _esci(sa)
        _esci(sb)


def test_cambiare_un_gruppo_lo_riscrive_intero(relay, chi, client):
    sa, a, _, _ = _entra(client, chi, ELISA)
    sb, b, _, _ = _entra(client, chi, CARLO)
    try:
        a.send_json(_gruppi([{**BLOCCHI, "description": "pezzi squadrati"}, FUSTI]))
        _fino_a(b, "layout")
        nuovo = {"id": "lg-blocchi", "name": "BLOCCHI rotti", "members": ["US2"],
                 "parent": "lg-fusti"}
        b.send_json(_gruppi([nuovo]))
        arrivato = _fino_a(a, "layout")["payload"]
        assert arrivato["groups"] == [nuovo]          # la descrizione non c'è più
        assert arrivato["author"] == CARLO
        assert {g["id"]: g for g in _lg(relay)}["lg-fusti"] == FUSTI
    finally:
        _esci(sa)
        _esci(sb)


def test_un_nodo_preso_da_un_altro_gruppo_lo_dice_anche_di_quello(relay, chi, client):
    sa, a, _, _ = _entra(client, chi, ELISA)
    sb, b, _, _ = _entra(client, chi, CARLO)
    try:
        a.send_json(_gruppi([BLOCCHI]))
        _fino_a(b, "layout")
        b.send_json(_gruppi([{"id": "lg-fusti", "name": "FUSTI", "members": ["US1"]}]))
        arrivato = {g["id"]: g for g in _fino_a(a, "layout")["payload"]["groups"]}
        assert arrivato["lg-fusti"]["members"] == ["US1"]
        assert arrivato["lg-blocchi"]["members"] == ["US2"]
        risposta = {g["id"] for g in _fino_a(b, "layout_result")["payload"]["groups"]}
        assert risposta == {"lg-fusti", "lg-blocchi"}
    finally:
        _esci(sa)
        _esci(sb)


def test_sciogliere_va_detto_e_arriva_con_chi_l_ha_fatto(relay, chi, client):
    sa, a, _, _ = _entra(client, chi, ELISA)
    sb, b, _, _ = _entra(client, chi, CARLO)
    try:
        a.send_json(_gruppi([FUSTI, {**BLOCCHI, "members": ["US1"], "parent": "lg-fusti"}]))
        _fino_a(b, "layout")
        b.send_json(_gruppi([{"id": "lg-fusti", "dissolve": True}]))
        arrivato = _fino_a(a, "layout")["payload"]
        assert arrivato["author"] == CARLO
        detto = {g["id"]: g for g in arrivato["groups"]}
        assert detto["lg-fusti"] == {"id": "lg-fusti", "dissolve": True}
        # il gruppo dentro sale di un piano: anche lui è detto
        assert "parent" not in detto["lg-blocchi"]
        assert _lg(relay) == [{"id": "lg-blocchi", "name": "BLOCCHI", "members": ["US1"]}]
        # sciolto di nuovo, da chi non l'aveva visto: niente di nuovo, niente errore
        a.send_json(_gruppi([{"id": "lg-fusti", "dissolve": True}]))
        r = _fino_a(a, "layout_result")["payload"]
        assert r["applied"] is False and r["groups"] == [] and "code" not in r
        # sciogliere l'ultimo toglie la voce
        a.send_json(_gruppi([{"id": "lg-blocchi", "dissolve": True}]))
        _fino_a(b, "layout")
        assert "groups" not in _sezione(relay)["layout"]
    finally:
        _esci(sa)
        _esci(sb)


# ═══ 6 · chi può ════════════════════════════════════════════════════════════

def test_un_lettore_non_raggruppa(relay, chi, client):
    sa, a, _, _ = _entra(client, chi, BRUNO)
    sb, b, _, _ = _entra(client, chi, CARLO)
    try:
        a.send_json(_gruppi([BLOCCHI]))
        negato = _fino_a(a, "denied")
        assert negato is not None and negato["payload"]["verb"] == "layout"
        assert _fino_a(b, "layout") is None
        assert not _lg(relay)
    finally:
        _esci(sa)
        _esci(sb)


# ═══ 7 · una voce che non regge: la rifiuta s3Dgraphy, con una frase ════════

@pytest.mark.parametrize("voce, frase", [
    ([{"id": "lg-x", "name": "", "members": ["US1"]}], "a layout group needs a name"),
    ([{"id": "lg-x", "name": "X", "members": ["NESSUNO"]}], "no node 'NESSUNO' in this graph"),
    ([{"id": "US1", "name": "X", "members": []}],
     "'US1' is already the id of something in this graph"),
    ([{"id": "lg-x", "name": "X", "members": [], "parent": "lg-x"}], "cannot be inside itself"),
    ([{"id": "lg-x", "name": "X", "members": [], "parent": "lg-nessuno"}],
     "no layout group 'lg-nessuno' in this graph"),
])
def test_una_voce_che_la_libreria_rifiuta_torna_con_la_sua_frase(relay, chi, client, voce, frase):
    sa, a, _, _ = _entra(client, chi, ELISA)
    sb, b, _, _ = _entra(client, chi, CARLO)
    try:
        a.send_json(_layout("", {"US1": US1}, groups=voce))
        r = _fino_a(a, "layout_result")["payload"]
        assert r["applied"] is False
        assert r["code"] == "layout_group_refused"
        assert frase in r["reason"]
        assert r["group"] == voce[0]["id"]
        # niente del frame è scritto, nemmeno le posizioni, e nessuno lo riceve
        assert _fino_a(b, "layout") is None
        assert not _lg(relay)
        assert "US1" not in (_sezione(relay).get("layout") or {}).get("positions", {})
    finally:
        _esci(sa)
        _esci(sb)


def test_un_nodo_in_due_gruppi_dello_stesso_frame_resta_nell_ultimo(relay, chi, client):
    """La regola «un nodo in un gruppo solo» è della libreria, e nel frame vale
    come fra due frame: l'ultimo record che lo nomina lo tiene."""
    sa, a, _, _ = _entra(client, chi, ELISA)
    try:
        a.send_json(_gruppi([BLOCCHI, {"id": "lg-fusti", "name": "FUSTI", "members": ["US1"]}]))
        r = {g["id"]: g for g in _fino_a(a, "layout_result")["payload"]["groups"]}
        assert r["lg-blocchi"]["members"] == ["US2"]
        assert r["lg-fusti"]["members"] == ["US1"]
    finally:
        _esci(sa)


@pytest.mark.parametrize("voce", [
    {"id": "lg-x"},                                   # non è una lista
    [{"name": "X", "members": []}],                   # senza id
    [{"id": "lg-x", "name": "X", "members": "US1"}],  # members non è una lista
    [{"id": "lg-x", "name": "X"}, {"id": "lg-x", "name": "Y"}],   # due volte
])
def test_una_voce_di_forma_sbagliata_e_rifiutata(relay, chi, client, voce):
    sa, a, _, _ = _entra(client, chi, ELISA)
    try:
        a.send_json(_gruppi(voce))
        r = _fino_a(a, "layout_result")["payload"]
        assert r["code"] == "layout_malformed"
        assert r["reason"]
        assert not _lg(relay)
    finally:
        _esci(sa)


def test_una_sezione_che_la_libreria_non_conosce_non_si_tocca():
    section = {"nodes": [{"id": "US1"}], "layout": {"groups": {"strano": True}}}
    with pytest.raises(LayoutGroupsRefused) as caught:
        apply_layout_groups(section, [BLOCCHI])
    assert caught.value.code == "layout_group_refused"
    assert "shape" in caught.value.reason
    assert section["layout"]["groups"] == {"strano": True}


def test_un_nodo_tolto_non_e_membro():
    """La tomba la riconosce la libreria (`is_removed_node`), non questa stanza."""
    section = {"nodes": [{"id": "US1"}, {"id": "US2", "data": {
        "removed": {"ts": "2026-12-29T10:00:00Z", "by": ANNA}}}]}
    with pytest.raises(LayoutGroupsRefused) as caught:
        apply_layout_groups(section, [BLOCCHI])
    assert "no node 'US2'" in caught.value.reason
