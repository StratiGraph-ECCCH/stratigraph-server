"""La carta del nodo dice di chi è figlio e chi lo gestisce (1 gen 2027,
MICRO-angolo-1, dallo studio «chi sono e dove lavoro»).

La porta di EMStudio scrive «nodo da campo · figlio di CNR-ISPC» e, a chi
manca dall'elenco, «chiedi a chi gestisce il nodo». Misurato prima, sul codice
di 56e39a6: `GET /v1/node` portava `kind`, `name`, `sign_in`, `trial`,
`field_passwords` e niente del genitore né del gestore, anche su un campo
gemellato.

Ora la carta porta `parent` (il nome che l'istituzionale si dà, dal gemellaggio
accettato; vuoto senza gemellaggio o a campagna finita) e `managed_by` (una
riga scritta dal gestore, vuota di fabbrica, mai presa dal registro). E sulla
porta della console il pulsante del modulo col nome dice «Accedi»: «Accedi» è
del nodo, «Entra» della stanza (E.D., 25 dicembre).
"""

from __future__ import annotations

import datetime as dt
import json
import pathlib

import pytest

from app import node_card, people as people_module, transfer, twinning
from tests.test_il_biglietto_e_il_ritiro import FINE, _avanti, _gemella, coppia  # noqa: F401

REPO = pathlib.Path(__file__).resolve().parent.parent
I18N = REPO / "app" / "node_admin" / "i18n.js"


def _carta(coppia, chi="campo"):
    with coppia[chi].attivo():
        r = coppia["c"].get("/v1/node")
        assert r.status_code == 200, r.text
        return r.json()


# ═══ il genitore ════════════════════════════════════════════════════════════

def test_UN_CAMPO_GEMELLATO_DICE_IL_NOME_CHE_IL_GENITORE_SI_DA(coppia):
    assert _carta(coppia)["parent"] == ""
    _gemella(coppia)
    carta = _carta(coppia)
    assert carta["parent"] == "centro", carta
    #: il centro non è figlio di nessuno
    assert _carta(coppia, "centro")["parent"] == ""


def test_IL_GENITORE_E_SOLO_UN_NOME(coppia):
    """Nessuna chiave, nessuna impronta, nessun indirizzo sulla carta."""
    emesso, _ = _gemella(coppia)
    testo = json.dumps(_carta(coppia))
    with coppia["centro"].attivo():
        chiave = transfer.public_b64()
    assert chiave not in testo
    assert emesso["fingerprint"] not in testo
    assert "centro.invalid" not in testo


def test_IL_NOME_E_QUELLO_DEL_BIGLIETTO_NON_QUELLO_DELLA_LISTA_DI_FIDUCIA(coppia):
    _gemella(coppia)
    with coppia["campo"].attivo():
        stato = twinning._load()
        ((_, voce),) = stato["accepted"].items()
        stato["accepted"] = {"il-centro-per-me": {**voce, "issuer": "CNR-ISPC"}}
        twinning._save(stato)
    assert _carta(coppia)["parent"] == "CNR-ISPC"


def test_A_CAMPAGNA_FINITA_IL_GENITORE_TACE(coppia, monkeypatch):
    _gemella(coppia)
    assert _carta(coppia)["parent"] == "centro"
    giorni = (dt.date.fromisoformat(FINE) - dt.datetime.now(dt.timezone.utc).date()).days + 1
    _avanti(monkeypatch, giorni)
    assert _carta(coppia)["parent"] == ""


def test_DUE_ISTITUZIONALI_LA_CARTA_DICE_IL_PIU_RECENTE():
    vecchio = {"issuer": "Ateneo", "used_at": "2026-12-28T10:00:00Z", "campaign_ends": "2099-01-01"}
    nuovo = {"issuer": "CNR-ISPC", "used_at": "2026-12-30T10:00:00Z", "campaign_ends": "2099-01-01"}
    finito = {"issuer": "Vecchio", "used_at": "2026-12-31T10:00:00Z", "campaign_ends": "2026-01-01"}
    twinning._save({"issued": {}, "accepted": {"a": vecchio, "b": nuovo, "c": finito}})
    assert node_card.parents() == ["CNR-ISPC", "Ateneo"]
    assert node_card.parent() == "CNR-ISPC"


def test_UN_GEMELLAGGIO_CHE_NON_SI_LEGGE_LASCIA_LA_CARTA_IN_PIEDI(coppia, monkeypatch):
    def rotto():
        raise ValueError("twinning.json non si legge")
    monkeypatch.setattr(twinning, "accepted", rotto)
    carta = _carta(coppia)
    assert carta["parent"] == "" and carta["kind"]


# ═══ chi gestisce ═══════════════════════════════════════════════════════════

def test_CHI_GESTISCE_E_VUOTO_DI_FABBRICA_ANCHE_CON_GLI_OPERATORI_NEL_REGISTRO(coppia):
    with coppia["campo"].attivo():
        people_module.registry().put(people_module.Person(
            "0000-0002-1825-0097", "Emanuel Demetrescu", "operator"))
    assert _carta(coppia)["managed_by"] == ""


def test_IL_GESTORE_SCRIVE_LA_RIGA_E_LA_CARTA_LA_DICE(coppia):
    _gemella(coppia)
    with coppia["campo"].attivo():
        c = coppia["c"]
        r = c.put("/v1/admin/node-card", json={"managed_by": "  Ufficio scavi\n CNR-ISPC  "})
        assert r.status_code == 200, r.text
        detto = r.json()
        assert detto["managed_by"]["text"] == "Ufficio scavi CNR-ISPC"
        assert detto["public"] is True and detto["parent"] == "centro"
        assert c.get("/v1/admin/node-card").json()["managed_by"]["text"] == "Ufficio scavi CNR-ISPC"
        eventi = [e for e in people_module.read_log() if e["kind"] == "node.managed_by_set"]
        assert eventi and eventi[-1]["after"] == "Ufficio scavi CNR-ISPC" and eventi[-1]["before"] == ""
    carta = _carta(coppia)
    assert carta["managed_by"] == "Ufficio scavi CNR-ISPC" and carta["parent"] == "centro"


def test_UNA_RIGA_VUOTA_LA_TOGLIE(coppia):
    with coppia["campo"].attivo():
        coppia["c"].put("/v1/admin/node-card", json={"managed_by": "Simone"})
        coppia["c"].put("/v1/admin/node-card", json={"managed_by": ""})
    assert _carta(coppia)["managed_by"] == ""


def test_UNA_LETTERA_AL_POSTO_DELLA_RIGA_SI_RIFIUTA_E_NON_SCRIVE(coppia):
    with coppia["campo"].attivo():
        r = coppia["c"].put("/v1/admin/node-card",
                            json={"managed_by": "x" * (node_card.MANAGED_BY_MAX + 1)})
        assert r.status_code == 422 and "a person or an office" in r.json()["detail"]
    assert _carta(coppia)["managed_by"] == ""


def test_LA_RIGA_STA_NEL_REGISTRO_DEL_NODO_SU_DISCO(tmp_path, monkeypatch):
    class Registro:
        root = tmp_path
    monkeypatch.setattr(people_module, "PEOPLE_STORE", Registro())
    node_card.set_managed_by("Simone", by="0000-0002-1825-0097")
    scritto = json.loads((tmp_path / "node-card.json").read_text(encoding="utf-8"))
    assert scritto["managed_by"]["text"] == "Simone"
    assert node_card.managed_by() == "Simone"


def test_SOLO_GLI_OPERATORI_SCRIVONO(monkeypatch):
    """Con i gettoni controllati, chi non è operatore riceve il rifiuto."""
    from fastapi.testclient import TestClient
    from fastapi import HTTPException
    from app import main as main_module

    def nega(request):
        raise HTTPException(status_code=403, detail="operators only")
    monkeypatch.setattr(main_module, "_require_operator", nega)
    c = TestClient(main_module.app)
    assert c.put("/v1/admin/node-card", json={"managed_by": "io"}).status_code == 403
    assert c.get("/v1/admin/node-card").status_code == 403
    assert node_card.managed_by() == ""


# ═══ la console ═════════════════════════════════════════════════════════════

def _block(code: str) -> str:
    text = I18N.read_text(encoding="utf-8")
    start = text.index(f"\n  {code}: {{")
    end = text.index("\n  },", start)
    return text[start:end]


def test_LA_CONSOLE_HA_LA_RIGA_E_LA_FRASE_CHE_LA_CARTA_E_PUBBLICA():
    js = (REPO / "app/node_admin/modules/health.js").read_text(encoding="utf-8")
    assert '"/admin/node-card"' in js and "health.card.public" in js
    it, en = _block("it"), _block("en")
    assert '"health.card.managedBy": "Chi gestisce questo nodo"' in it
    assert '"health.card.managedBy": "Who manages this node"' in en
    assert "La carta del nodo è pubblica: la legge chiunque" in it
    assert "The node's card is public: anybody reads it" in en


# ═══ i verbi sulla porta ════════════════════════════════════════════════════

def test_SULLA_PORTA_IL_MODULO_DICE_ACCEDI():
    it, en = _block("it"), _block("en")
    assert '"porta.name.go": "Accedi"' in it
    assert '"porta.name.go": "Log in"' in en
    #: la seconda via tiene il suo nome, diverso
    assert '"porta.account": "Accedi con l\'account del nodo"' in it
    assert '"porta.account": "Log in with the node\'s account"' in en
    #: «Entra» resta della stanza: sulla porta del nodo non c'è
    porta = [line for line in it.splitlines() if '"porta.' in line]
    assert not any('": "Entra' in line for line in porta), porta


def _needs_chrome(fn):
    from pagina_vera import needs_chrome
    return needs_chrome(fn)


@_needs_chrome
def test_NELLA_CONSOLE_VERA_LA_CARTA_HA_LA_RIGA_VUOTA_E_LA_FRASE(tmp_path):
    """Salute del nodo, in Chrome senza testa: il riquadro c'è, la riga è
    vuota di fabbrica, la frase dice che la carta è pubblica."""
    import re
    from pagina_vera import dom, server
    (tmp_path / "registro").mkdir()
    with server(tmp_path, env={"EM_PEOPLE_DIR": str(tmp_path / "registro"),
                               "EM_NODE_KIND": "field"}) as base:
        page = dom(f"{base}/home/#health", budget_ms=12000)
    box = re.search(r'<section class="k-card node-card".*?</section>', page, re.S)
    assert box, page[:1500]
    box = box.group(0)
    assert "Chi gestisce questo nodo" in box and 'value=""' in box
    assert "La carta del nodo è pubblica: la legge chiunque" in box
    assert "Questo nodo sta da sé" in box
