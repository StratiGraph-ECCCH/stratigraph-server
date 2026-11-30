"""Un nome solo — StratiField si chiama così anche nelle variabili e nel dev stack.

Il 30 novembre 2026 il componente di campo ha preso il suo nome dappertutto: le
variabili `EM_STRATIFIELD_*`, il servizio `stratifield`, il contenitore
`em-dev-stratifield`, l'immagine `stratifield:dev`, la cartella
`/srv/stratifield`.

Questo file misura le due metà della promessa. La prima: **il nome nuovo si
aggiunge, non sostituisce** — un `.env` scritto la settimana prima continua a
funzionare, e quando ci sono tutti e due vince il nuovo (mai il contrario, o un
nome vecchio dimenticato batterebbe quello che una persona ha appena scritto).
La seconda: **i nomi pubblicati non si toccano**, e qui c'è una guardia che si
accende se qualcuno li «sistema» credendo di aver trovato una dimenticanza.
"""

from __future__ import annotations

import pathlib

import pytest

from app import ambiente, handoff, node_health

yaml = pytest.importorskip("yaml")

QUI = pathlib.Path(__file__).resolve().parent.parent
COMPOSE = QUI / "dev-stack" / "docker-compose.dev.yml"
TESTO = COMPOSE.read_text(encoding="utf-8")
DOC = yaml.safe_load(TESTO)
CADDY = (QUI / "dev-stack" / "Caddyfile.dev").read_text(encoding="utf-8")


# ── 1 · i due nomi, e la precedenza ─────────────────────────────────────────

@pytest.mark.parametrize("nuovo,vecchio", sorted(ambiente.ALIASES.items()))
def test_il_nome_nuovo_vince_e_il_vecchio_funziona_da_solo(nuovo, vecchio):
    assert ambiente.value(nuovo, {nuovo: "fresco"}) == "fresco"
    assert ambiente.value(nuovo, {vecchio: "vecchio"}) == "vecchio"
    assert ambiente.value(nuovo, {nuovo: "fresco", vecchio: "vecchio"}) == "fresco"
    assert ambiente.value(nuovo, {}) == ""


@pytest.mark.parametrize("nuovo,vecchio", sorted(ambiente.ALIASES.items()))
def test_un_valore_di_soli_spazi_non_conta_come_scritto(nuovo, vecchio):
    """Altrimenti una riga `EM_...=` in un `.env` spegnerebbe l'alias."""
    assert ambiente.value(nuovo, {nuovo: "   ", vecchio: "vecchio"}) == "vecchio"


def test_il_nome_vecchio_si_segnala_solo_se_e_il_solo():
    vecchi = ambiente.ALIASES["EM_STRATIFIELD_INTERNAL"]
    assert ambiente.old_names_in_use({vecchi: "x"}) == (vecchi,)
    assert ambiente.old_names_in_use(
        {vecchi: "x", "EM_STRATIFIELD_INTERNAL": "y"}) == ()
    assert ambiente.old_names_in_use({}) == ()


def test_l_avviso_esce_UNA_VOLTA_SOLA(monkeypatch):
    monkeypatch.setattr(ambiente, "_warned", False)
    vecchio = ambiente.ALIASES["EM_STRATIFIELD_INTERNAL"]
    detto = ambiente.warn_once({vecchio: "http://ovunque:8000"})
    assert vecchio in detto and "EM_STRATIFIELD_INTERNAL" in detto
    # la seconda volta tace, anche se l'ambiente è ancora quello
    assert ambiente.warn_once({vecchio: "http://ovunque:8000"}) == ""


def test_niente_avviso_quando_non_c_e_niente_da_dire(monkeypatch):
    monkeypatch.setattr(ambiente, "_warned", False)
    assert ambiente.warn_once({"EM_STRATIFIELD_INTERNAL": "http://qui:8000"}) == ""


def test_la_sonda_di_stratifield_legge_tutti_e_due_i_nomi():
    vecchio = node_health.node_services(
        environ={"EM_CHATBOT_INTERNAL": "http://campo.invalid:8000"})
    nuovo = node_health.node_services(
        environ={"EM_STRATIFIELD_INTERNAL": "http://campo.invalid:8000"})
    assente = node_health.node_services(environ={})
    def stato(offerte):
        return next(o["state"] for o in offerte if o["name"] == "stratigraph-chatbot")
    assert stato(vecchio) == stato(nuovo) != stato(assente)
    assert "EM_STRATIFIELD_INTERNAL" in next(
        o["detail"] for o in assente if o["name"] == "stratigraph-chatbot")


# ── 2 · il dev stack ────────────────────────────────────────────────────────

def test_il_servizio_il_contenitore_e_l_immagine_hanno_il_nome_giusto():
    servizi = DOC["services"]
    assert "stratifield" in servizi and "stratigraph-chatbot" not in servizi
    sf = servizi["stratifield"]
    assert sf["container_name"] == "em-dev-stratifield"
    assert sf["image"] == "stratifield:dev"


def test_il_codice_si_monta_dove_l_immagine_lavora():
    montaggi = DOC["services"]["stratifield"]["volumes"]
    #: `${VAR:-default}` contiene due punti, quindi il bersaglio si legge da
    #: DESTRA: l'ultimo campo, o il penultimo quando l'ultimo è il modo.
    def bersaglio(riga: str) -> str:
        pezzi = riga.rsplit(":", 2)
        if pezzi[-1] in ("ro", "rw", "z", "Z"):
            return pezzi[-2]
        return pezzi[-1]
    bersagli = [bersaglio(m) for m in montaggi]
    assert "/srv/stratifield/app" in bersagli
    assert "/srv/stratifield/web" in bersagli
    assert not any(b.startswith("/srv/stratigraph-chatbot") for b in bersagli)


def test_caddy_e_il_server_chiamano_il_servizio_col_nome_nuovo():
    assert "reverse_proxy stratifield:8000" in CADDY
    detto = DOC["services"]["stratigraph-server"]["environment"]
    assert detto["EM_STRATIFIELD_INTERNAL"] == "http://stratifield:8000"
    assert "EM_CHATBOT_INTERNAL" not in detto


def test_nessuna_variabile_passata_porta_ancora_il_nome_vecchio():
    passate = DOC["services"]["stratifield"]["environment"]
    assert not [k for k in passate if k.startswith("EM_CHATBOT_")]
    assert [k for k in passate if k.startswith("EM_STRATIFIELD_")]


# ── 3 · i nomi PUBBLICATI, che restano ──────────────────────────────────────
#
# Una guardia al contrario: queste righe esistono per accendersi se qualcuno
# rinomina ciò che non si rinomina. Accanto a ciascuna, il perché.

def test_la_chiave_dell_handoff_resta_chatbot_ed_e_pubblicata():
    """`/v1/handoff` la manda e la riceve: cambiarla rompe i client."""
    assert "chatbot" in handoff.CONSUMERS
    assert "stratifield" not in handoff.CONSUMERS


def test_ma_il_nome_giusto_si_capisce_in_entrata():
    assert handoff.canonical("stratifield") == "chatbot"
    assert handoff.canonical("chatbot") == "chatbot"
    assert handoff.canonical("emstudio") == "emstudio"
    uno = handoff.open_targets("stanza-1", server="https://em.example.org/em",
                               tools=["chatbot"])
    due = handoff.open_targets("stanza-1", server="https://em.example.org/em",
                               tools=["stratifield"])
    assert uno == due
    # e chiesto due volte sotto i due nomi, il consumatore esce una volta sola
    insieme = handoff.open_targets("stanza-1", server="https://em.example.org/em",
                                   tools=["stratifield", "chatbot"])
    assert list(insieme["tools"]) == ["chatbot"]


def test_la_chiave_fra_i_servizi_offerti_resta_quella():
    """La portano `/v1/node/services` e la vetrina, e le pagine traducono per
    chiave (`offer.<name>`): è un payload, non un nome interno."""
    chiavi = [riga[0] for riga in node_health.OFFERED]
    assert "stratigraph-chatbot" in chiavi and "stratifield" not in chiavi
    etichetta = next(riga[1] for riga in node_health.OFFERED
                     if riga[0] == "stratigraph-chatbot")
    assert etichetta == "StratiField"


def test_il_volume_dei_dati_resta_chatbot_data():
    """Rinominare un volume non sposta ciò che contiene: Docker ne farebbe uno
    nuovo e vuoto, e le registrazioni resterebbero nel vecchio in silenzio."""
    assert "chatbot_data" in DOC["volumes"]
    montaggi = DOC["services"]["stratifield"]["volumes"]
    assert any(m.startswith("chatbot_data:") for m in montaggi)


def test_l_audience_oidc_resta_em_chatbot():
    """Vive nei realm già installati e nei token già emessi."""
    assert DOC["services"]["stratifield"]["environment"]["OIDC_AUDIENCE"] == "em-chatbot"
