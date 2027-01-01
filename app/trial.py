"""IL MODO COLLAUDO — dichiarato e visibile (E.D., 29 dic 2026).

Per la fase di prova le password personali sono prevedibili (il proprio nome):
è una scelta di E.D. per il collaudo, e va sostituita prima di dati veri o di
persone esterne. Perché questa scelta non sopravviva alla fase di prova per
distrazione, il nodo la DICHIARA (`EM_NODE_TRIAL`) e la mostra in tre posti:

* la console, con un avviso fisso sotto la barra, su ogni pannello;
* il preflight (`python -m app.preflight`), fra i suoi controlli, sia quando
  il nodo parte sia quando non parte;
* la carta del nodo (`GET /v1/node`, blocco `trial`), così anche StratiField e
  chi guarda da fuori sanno che quel nodo è in collaudo.

Il modo collaudo non allenta la lunghezza minima delle password. Dice, in un
posto che non si può non vedere, che le password di quel nodo sono deboli per
scelta. UNA regola la cambia, e soltanto su un nodo istituzionale (E.D., 1 gen
2027): un istituzionale che si dichiara di prova dà la password da campo,
perché fa le veci del nodo vero senza esserlo e lì ORCID non c'è (il Pi del
collaudo). La porta è legata alla dichiarazione: non si apre senza che il nodo
dica «di prova» nei tre posti, e si chiude togliendola. Un istituzionale che
non si dichiara di prova continua a non dare password (regola del 19 dic).
Spento di fabbrica: lo si accende scrivendolo, e lo si spegne togliendolo.

Il valore: vuoto, `0`, `false`, `no`, `off` → spento; qualunque altra cosa →
acceso. Un valore che non si capisce accende: un avviso di troppo si vede e si
corregge, un avviso che manca non lo vede nessuno.
"""

from __future__ import annotations

import os
from typing import Any, Dict, Optional

VAR = "EM_NODE_TRIAL"
_OFF = ("", "0", "false", "no", "off")

#: Le parole, per una persona e non per un sistemista.
IT = ("Questo nodo è in modo collaudo: le password sono deboli per scelta, non metterci "
      "dati veri.")
EN = ("This node is in trial mode: the passwords are weak on purpose, do not put real data "
      "on it.")


def on(environ: Optional[Dict[str, str]] = None) -> bool:
    env = environ if environ is not None else os.environ
    return str(env.get(VAR) or "").strip().lower() not in _OFF


def card(environ: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """Il blocco `trial` della carta del nodo: sempre presente, `on` vero o
    falso, e le due frasi solo quando è acceso."""
    if not on(environ):
        return {"on": False}
    out: Dict[str, Any] = {"on": True, "it": IT, "en": EN, "set_by": VAR}
    from . import node_kind
    if node_kind.trial_password_door(environ):
        # 1 gen 2027: su un istituzionale la dichiarazione apre la porta del
        # campo, e la carta lo dice con le stesse parole per tutti
        out["password_door"] = True
        out["it"] = IT + (" È un nodo istituzionale di prova: qui il proprietario entra con "
                          "la password del nodo, perché ORCID non c'è.")
        out["en"] = EN + (" It is an institutional trial node: the owner enters here with the "
                          "node's password, because there is no ORCID.")
    return out


def preflight_line(environ: Optional[Dict[str, str]] = None) -> str:
    """La riga del preflight, o '' quando il modo collaudo è spento."""
    if not on(environ):
        return ""
    from . import node_kind
    door = (" On this institutional node it also opens the field-password door (E.D., 1 Jan "
            "2027): the owner enters with the node's password, there is no ORCID."
            if node_kind.trial_password_door(environ) else "")
    return (f"TRIAL MODE ({VAR}): {EN}{door} Turn it off (remove {VAR}) before real data or "
            "people from outside the project arrive.")
