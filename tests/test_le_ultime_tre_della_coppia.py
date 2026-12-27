"""Le ultime tre della coppia (E.D., 27 dicembre 2026).

* **A · «tutte le persone del nodo» nel biglietto.** La casella del pannello
  riempie `people` del biglietto con tutti gli iD che il nodo conosce, tranne
  un iD corretto in un altro (è un rimando: quello giusto c'è da sé). Nessun
  secondo modo di dirlo nel formato: la rotta prende la lista di sempre, e la
  risposta conta le persone.
* **B · la riconciliazione è un clic.** `GET /v1/admin/people` dice da quale
  campo e QUANDO una persona è stata presentata; il pannello mette accanto il
  bottone che la crea qui (la porta ORCID) solo sull'istituzionale, e la strada
  della correzione, che resta un rimando, dappertutto.
* **C · due campi sulla stessa stanza.** Misurato dal vivo con tre nodi
  (referto del MICRO); qui si custodisce la parte che NON perde niente: due
  mittenti che aggiungono roba loro, e due campi che toccano campi DIVERSI
  della stessa unità. Quello che succede sullo STESSO campo è scritto nel
  referto e non è deciso qui: è una regola di precedenza, e la decide E.D.
"""

from __future__ import annotations

import copy
import pathlib
import re

from s3dgraphy import crdt

from app import delivery
from app import people as people_module
from tests.test_il_biglietto_e_il_ritiro import (  # noqa: F401 — fixture
    ANNA, CARLA, STANZA, _accetta, _emetti, coppia)

DORA = "0000-0001-5109-3700"      # sul nodo, in nessuna stanza del biglietto
SBAGLIATO = "0000-0002-1694-233X"  # un iD corretto in quello di Dora
PANNELLO = (pathlib.Path(__file__).resolve().parent.parent
            / "app" / "node_admin" / "modules" / "sincronizzazione.js").read_text(encoding="utf-8")


# ── A ────────────────────────────────────────────────────────────────────────

def _tutti(coppia):
    """Quello che fa la casella: tutti tranne i corretti."""
    with coppia["centro"].attivo():
        people = coppia["c"].get("/v1/admin/people").json()["people"]
    return [p["orcid"] for p in people if p["verification"] != "corrected"]


def test_tutte_le_persone_del_nodo_viaggiano_e_la_risposta_le_conta(coppia):
    with coppia["centro"].attivo():
        reg = people_module.registry()
        reg.put(people_module.Person(DORA, "Dora", "user"))
        reg.put(people_module.Person(SBAGLIATO, "Dora (iD sbagliato)", "user", corrected_to=DORA))
    # il predefinito: le persone della stanza, e Dora no
    solo_stanza = _emetti(coppia).json()
    assert {p["orcid"] for p in solo_stanza["ticket"]["people"]["people"]} == {ANNA, CARLA}
    tutti = _tutti(coppia)
    assert DORA in tutti and SBAGLIATO not in tutti
    emesso = _emetti(coppia, people=tutti)
    assert emesso.status_code == 200, emesso.text
    e = emesso.json()
    portate = {p["orcid"] for p in e["ticket"]["people"]["people"]}
    assert portate == {ANNA, CARLA, DORA}
    assert e["people"] == 3, "la risposta conta quante persone il biglietto consegna"
    assert all(p["profile"] == "user" for p in e["ticket"]["people"]["people"])
    # dalla parte del campo niente cambia: arrivano come utenti
    preso = _accetta(coppia, e["ticket"], e["fingerprint_spoken"]).json()
    assert set(preso["people"]["added"]) == {ANNA, CARLA, DORA}
    with coppia["campo"].attivo():
        assert people_module.registry().get(DORA).profile == "user"


def test_la_casella_e_spenta_per_default_e_riempie_la_lista_di_sempre():
    casella = re.search(r'<input type="checkbox" id="k-s-all"[^>]*>', PANNELLO).group(0)
    assert "checked" not in casella.replace("${people ?", ""), "spenta per default"
    assert "body.people = everybody(people)" in PANNELLO
    assert 'p.verification !== "corrected"' in PANNELLO
    # il conto prima di emettere
    assert 't("sync.issue.allCount", { people: everybody(people).length })' in PANNELLO


# ── B ────────────────────────────────────────────────────────────────────────

def test_la_persona_presentata_dice_da_quale_campo_e_quando(coppia):
    quando = "2026-12-27T09:30:00+00:00"
    with coppia["centro"].attivo():
        people_module.registry().put(people_module.Person(
            DORA, "Dora", "user", presented_by="campo", presented_at=quando))
        riga = next(p for p in coppia["c"].get("/v1/admin/people").json()["people"]
                    if p["orcid"] == DORA)
    assert riga["presented_by"] == "campo" and riga["presented_at"] == quando
    assert riga["verification"] == "unverified"


def test_il_clic_apre_la_porta_solo_sull_istituzionale_e_la_correzione_e_un_rimando():
    riga = PANNELLO[PANNELLO.index("function reconcileRow"):PANNELLO.index("function peopleSection")]
    assert "if (institutional)" in riga and "sync.people.door" in riga
    assert "api.put(`/admin/people/${encodeURIComponent(p.orcid)}`" in riga
    assert "api.post(`/admin/people/${encodeURIComponent(p.orcid)}/correct`, { to })" in riga
    # la correzione è fuori dal ramo dell'istituzionale: vale anche sul campo
    ramo = riga.index("if (institutional) {\n    row.querySelector")
    fine_ramo = riga.index("\n  }\n", ramo)
    assert riga.index('querySelector("[data-correct]").appendChild') > fine_ramo
    assert "got.kept" in riga, "dice che cosa resta com'era: le firme"
    assert "reconcileRow(p, institutional)" in PANNELLO


# ── C ────────────────────────────────────────────────────────────────────────

OP, ANNA_C, BRUNO = "0000-0002-1694-233X", "0000-0002-1825-0097", "0000-0001-5109-3700"


def _applica(doc, *ops):
    section = doc["graphs"]["g"]
    for op in ops:
        assert crdt.apply_op_to_section(section, op).applied, op
    return doc


def _base():
    doc = {"graphs": {"g": {"graph_id": "g", "nodes": [], "edges": []}}}
    return _applica(doc, {"op": "add_node", "ts": "2026-12-27T10:00:00Z", "author": OP,
                          "node": {"id": "US100", "node_type": "US", "name": "US 100",
                                   "description": "deposito"}})


def _nodi(doc):
    return {n["id"]: n for n in doc["graphs"]["g"]["nodes"]}


def test_due_mittenti_sulla_stessa_stanza_le_firme_restano_di_chi_ha_fatto_che_cosa():
    centro, a, b = _base(), _base(), _base()
    _applica(a, {"op": "add_node", "ts": "2026-12-27T10:01:00Z", "author": ANNA_C,
                 "node": {"id": "US201", "node_type": "US", "name": "US 201"}},
             {"op": "update_field", "ts": "2026-12-27T10:02:00Z", "author": ANNA_C,
              "node_id": "US100", "field": "description", "value": "argilloso (Anna)"})
    _applica(b, {"op": "add_node", "ts": "2026-12-27T10:01:30Z", "author": BRUNO,
                 "node": {"id": "US301", "node_type": "US", "name": "US 301"}},
             {"op": "update_field", "ts": "2026-12-27T10:03:00Z", "author": BRUNO,
              "node_id": "US100", "field": "data.quota", "value": "12.40"})
    delivery.merge_document(centro, copy.deepcopy(a))
    delivery.merge_document(centro, copy.deepcopy(b))
    n = _nodi(centro)
    assert n["US201"]["data"]["created_by"] == ANNA_C
    assert n["US301"]["data"]["created_by"] == BRUNO
    assert n["US100"]["data"]["created_by"] == OP, "chi l'ha creata resta chi l'ha creata"
    # due campi DIVERSI della stessa unità: restano tutti e due, ciascuno col suo orologio
    assert n["US100"]["description"] == "argilloso (Anna)"
    assert n["US100"]["data"]["quota"] == "12.40"
    clocks = n["US100"]["data"]["field_clocks"]
    assert clocks["description"]["by"] == ANNA_C and clocks["data.quota"]["by"] == BRUNO
    # il terzo giro, a vuoto, non raddoppia niente — in qualunque ordine
    prima = copy.deepcopy(centro)
    for doc in (b, a, centro):
        assert not delivery.document_changed(delivery.merge_document(centro, copy.deepcopy(doc)))
    assert centro == prima
