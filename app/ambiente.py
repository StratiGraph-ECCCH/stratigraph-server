"""I nomi vecchi delle variabili, accettati finché servono.

StratiField si chiamava «chatbot», e le variabili che lo configurano portavano
quel nome. Il nome è cambiato il 30 novembre 2026; i file `.env` scritti dalle
persone che stanno installando un nodo in questi giorni, no.

La regola di questo modulo, in una riga: **il nome nuovo si aggiunge, non
sostituisce**. Si legge prima il nuovo e poi il vecchio — mai al contrario, o
un operatore che scrive il nome nuovo accanto a un vecchio dimenticato si
ritroverebbe obbedito il dimenticato — e nessun nome vecchio si toglie finché
non è ragionevole credere che nessuno là fuori lo stia ancora usando.

Un processo che si accende trovando nomi vecchi lo dice **una volta sola**
(`warn_once`): una riga che li elenca e dice come si chiamano adesso. Una per
accensione, non una per lettura, perché un avviso ripetuto a ogni richiesta è
un avviso che nessuno legge.
"""

from __future__ import annotations

import logging
import os
from typing import Dict, Mapping, Optional, Tuple

#: Nome nuovo → nome vecchio, per le variabili che QUESTO repository legge.
#: Le altre `EM_STRATIFIELD_*` vivono nel compose del dev stack e nei `.env`:
#: le legge StratiField, che ha la sua copia di questa regola. Tenerle qui
#: dentro vorrebbe dire dichiarare al preflight che il server le legge, che non
#: è vero.
ALIASES: Dict[str, str] = {
    "EM_STRATIFIELD_INTERNAL": "EM_CHATBOT_INTERNAL",
}

_warned = False


def value(name: str, environ: Optional[Mapping[str, str]] = None) -> str:
    """Il valore di *name*, o quello del suo nome vecchio se il nuovo è vuoto."""
    env = environ if environ is not None else os.environ
    fresh = (env.get(name) or "").strip()
    if fresh:
        return fresh
    older = ALIASES.get(name)
    return (env.get(older) or "").strip() if older else ""


def old_names_in_use(environ: Optional[Mapping[str, str]] = None) -> Tuple[str, ...]:
    """I nomi vecchi presenti nell'ambiente, in ordine, nomi nuovi esclusi: se
    una variabile ha già il nome nuovo, il vecchio accanto non è un problema da
    segnalare, è un residuo innocuo."""
    env = environ if environ is not None else os.environ
    found = []
    for fresh, older in sorted(ALIASES.items()):
        if (env.get(older) or "").strip() and not (env.get(fresh) or "").strip():
            found.append(older)
    return tuple(found)


def warn_once(environ: Optional[Mapping[str, str]] = None,
              log: Optional[logging.Logger] = None) -> str:
    """Una riga sola, alla prima chiamata, se l'ambiente usa nomi vecchi.

    Ritorna la frase detta (vuota se non c'era niente da dire o se è già stata
    detta), così un test può misurarla senza leggere i log."""
    global _warned
    if _warned:
        return ""
    _warned = True
    old = old_names_in_use(environ)
    if not old:
        return ""
    pairs = ", ".join(f"{name} → {fresh}"
                      for fresh, name in sorted(ALIASES.items()) if name in old)
    message = ("these variable names changed when the field assistant took its "
               f"own name: {pairs}. The old names still work and will keep "
               "working; the new ones are what the documentation says.")
    (log or logging.getLogger("stratigraph-server")).warning(message)
    return message
