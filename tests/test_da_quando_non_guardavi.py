"""«Da quando non guardavi» torna dove la stanza si apre adesso.

Il riquadro c'era nella pagina Lavorare, nata il 6 settembre 2026 insieme alla
rotta `GET /v1/rooms/{id}/changes`. Il 12 novembre `app/rooms_ui/` è venuta giù
con le tre vecchie facce e il riquadro con lei, **mentre la rotta è rimasta**:
il nodo sapeva dire che cosa era cambiato e non lo mostrava più a nessuno. Lo
ha fatto notare Enzo Cocca il 30 novembre 2026, che da pyArchInit i cambiamenti
li vedeva e dalla pagina del nodo no.

Queste prove tengono fermo quello che si è perso allora:

* la linguetta **esiste** nella scheda della stanza, e sta **per prima** —
  chi apre una stanza vuole sapere che cosa è successo, non chi può entrarci;
* la vede **chiunque abbia un ruolo nella stanza**, non il solo operatore, come
  la rotta che legge;
* il **confine** viaggia col riquadro: fin dove la stanza sa guardare indietro,
  e che un elenco tagliato è tagliato;
* le frasi ci sono **nelle due lingue complete**.
"""

from __future__ import annotations

import pathlib
import re

ADMIN = pathlib.Path(__file__).resolve().parents[1] / "app" / "node_admin"
ROOMS = (ADMIN / "modules" / "rooms.js").read_text(encoding="utf-8")
I18N = (ADMIN / "i18n.js").read_text(encoding="utf-8")


def test_la_linguetta_c_e_ed_e_la_prima():
    tabs = re.search(r"tabs: \[(.*?)\n    \]", ROOMS, re.S).group(1)
    righe = [r.strip() for r in tabs.splitlines()
             if r.strip().startswith("[") or r.strip().startswith("operator ?")
             or r.strip().startswith("(operator")]
    assert righe and righe[0].startswith('["changes"')


def test_la_vede_chi_ha_un_ruolo_nella_stanza_non_il_solo_operatore():
    tabs = re.search(r"tabs: \[(.*?)\n    \]", ROOMS, re.S).group(1)
    riga = [r for r in tabs.splitlines() if '"changes"' in r][0]
    assert "operator" not in riga and "manage" not in riga


def test_legge_la_rotta_che_c_era_gia_e_nessuna_nuova():
    assert "/changes" in ROOMS
    assert "api.get(`/rooms/${id}/changes`" in ROOMS


def test_il_confine_viaggia_col_riquadro():
    for key in ("board.horizon.none", "board.horizon.reads",
                "board.horizon.replays", "board.horizon.short",
                "board.changes.more"):
        assert key in ROOMS, key


def test_l_elenco_si_taglia_e_il_conto_resta_vero():
    assert "CHANGES_SHOWN" in ROOMS
    assert "beyond + (changes.truncated" in ROOMS


def test_le_frasi_ci_sono_nelle_due_lingue_complete():
    for key in ("rooms.tab.changes", "board.changes.head", "board.changes.none",
                "board.changes.never", "board.changes.more",
                "board.changes.whence", "board.since.hour", "board.since.day",
                "board.since.week", "board.since.note"):
        assert I18N.count(f'"{key}"') >= 2, key
    assert '"rooms.tab.changes": "Da quando non guardavi"' in I18N


def test_la_pagina_vecchia_resta_sepolta():
    """Il riquadro torna nella casa, non resuscitando `rooms_ui/`."""
    assert not (ADMIN.parent / "rooms_ui").exists()
