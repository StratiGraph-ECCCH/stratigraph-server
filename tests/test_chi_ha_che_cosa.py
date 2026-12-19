"""La riconciliazione: chi ha che cosa, prima che un byte si muova.

E.D., 19 dicembre 2026, dopo l'audit: delle tre corsie di D4.2 §7.1 le porte
c'erano già tutte; mancava il guidatore, cioè qualcuno che confrontasse i due
inventari. Questa è la sua prima metà, e si costruisce senza nessuna risposta
da PSNC perché è **simmetrica** e **indirizzata per contenuto**: i due nodi
fanno l'uno all'altro le stesse due domande, e il nome di un file è il file.

Quello che queste prove tengono fermo:

* le quattro famiglie restano quattro, e `nowhere` — citato e in mano a nessuno
  dei due — non si confonde con «da mandare»: è una stanza che parla di byte
  che non ci sono, e la si scopre solo guardando;
* una risposta che TACE su un digest vale «non ce l'ho», mai «ce l'ho»: è il
  verso prudente, quello che al massimo manda un file di troppo invece di
  saltare proprio quello che la pagina mancante teneva fuori;
* uno store che non risponde non diventa un sì;
* chiedere è idempotente e non lascia stato: nessun registro dei trasferimenti
  da tenere onesto, che è tutta la ragione del disegno.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from app import main as main_module
from app import reconcile

client = TestClient(main_module.app)


def _store(have):
    """Uno store finto: tiene i digest che gli si dànno, con le loro teste."""
    return lambda ref: ({"size": have[ref], "media_type": "image/jpeg"}
                        if ref in have else None)


def test_l_inventario_dice_che_cosa_sta_qui():
    here = _store({"sha256:aa": 10, "sha256:cc": 30})
    rows = reconcile.inventory(["sha256:cc", "sha256:bb", "sha256:aa"], here)
    assert [r["ref"] for r in rows] == ["sha256:aa", "sha256:bb", "sha256:cc"]
    assert [r["here"] for r in rows] == [True, False, True]
    assert rows[0]["size"] == 10 and rows[1]["size"] is None


def test_uno_store_che_non_risponde_non_diventa_un_si():
    def angry(_ref):
        raise RuntimeError("il disco non c'è")
    rows = reconcile.inventory(["sha256:aa"], angry)
    assert rows[0]["here"] is False
    assert reconcile.held(["sha256:aa"], angry) == {"sha256:aa": False}


def test_le_quattro_famiglie():
    mine = reconcile.inventory(
        ["sha256:mia", "sha256:sua", "sha256:nostra", "sha256:persa"],
        _store({"sha256:mia": 1, "sha256:nostra": 2}))
    theirs = {"sha256:sua": True, "sha256:nostra": True,
              "sha256:mia": False, "sha256:persa": False}
    four = reconcile.compare(mine, theirs)
    assert four["to_send"] == ["sha256:mia"]
    assert four["to_ask"] == ["sha256:sua"]
    assert four["both"] == ["sha256:nostra"]
    assert four["nowhere"] == ["sha256:persa"]


def test_una_risposta_che_tace_vale_non_ce_l_ho():
    mine = reconcile.inventory(["sha256:aa"], _store({"sha256:aa": 1}))
    assert reconcile.compare(mine, {})["to_send"] == ["sha256:aa"]


def test_il_costo_del_lavoro_si_sa_prima():
    mine = reconcile.inventory(["sha256:aa", "sha256:bb"],
                               _store({"sha256:aa": 4096, "sha256:bb": 1024}))
    assert reconcile.bytes_to_move(mine, ["sha256:aa"]) == 4096
    assert reconcile.bytes_to_move(mine, []) == 0


def test_chiedere_non_lascia_stato():
    """Due volte la stessa domanda, due volte la stessa risposta: è ciò che
    permette di ripartire dopo un'interruzione senza sapere dove si era."""
    here = _store({"sha256:aa": 1})
    primo = reconcile.held(["sha256:aa", "sha256:bb"], here)
    secondo = reconcile.held(["sha256:bb", "sha256:aa"], here)
    assert primo == secondo == {"sha256:aa": True, "sha256:bb": False}


def test_la_porta_dei_pari_risponde_sul_possesso():
    answer = client.post("/v1/admin/sync/held",
                         json={"refs": ["sha256:" + "0" * 64]})
    assert answer.status_code == 200
    told = answer.json()
    assert told["asked"] == 1 and told["held"] == []
    assert told["missing"] == ["sha256:" + "0" * 64]


def test_una_domanda_troppo_grande_si_rifiuta_con_una_frase():
    answer = client.post("/v1/admin/sync/held",
                         json={"refs": [f"sha256:{n:064x}" for n in range(reconcile.MAX_REFS + 1)]})
    assert answer.status_code == 413
    assert "at most" in answer.json()["detail"] and "pages" in answer.json()["detail"]


def test_l_inventario_di_una_stanza_che_non_c_e():
    """Una stanza che non esiste risponde 404 e non 403: la porta è la stessa
    di `GET …/document`, e si eredita anche la sua risposta — due rotte sorelle
    che dicono due cose diverse sulla stessa stanza sarebbero due verità."""
    assert client.get("/v1/rooms/stanza-che-non-esiste/inventory").status_code == 404
