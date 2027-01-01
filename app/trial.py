"""GLI UTENTI DI COLLAUDO — contati, non dichiarati (E.D., 1 gen 2027).

Dal 29 dicembre 2026 al 1 gennaio 2027 il collaudo era un MODO del nodo
(`EM_NODE_TRIAL`): una variabile che diceva «le password sono deboli per
scelta» e che, dal 1 gennaio, su un istituzionale apriva anche la porta della
password a chiunque. Un modo è una configurazione: invisibile finché non la si
va a leggere, e il suo significato può cambiare sotto i piedi di chi l'ha
acceso — è successo in tre giorni. E non contava niente: un nodo con la
variabile accesa e nessuna persona di prova gridava lo stesso, e un nodo a cui
la variabile era stata tolta dopo aver creato le persone di prova taceva,
mentre quelle restavano nel registro con la loro password.

Decisione di E.D.: **utenti di collaudo, non un modo collaudo.** Un segno sulla
persona (`people.Person.trial_at/by/why`), messo dal gestore con un gesto
esplicito (`POST /v1/admin/people/{orcid}/trial`, con la conferma nel corpo) e
tolto togliendo il segno o la persona. Un iD di prova (`0000-0000-…`) è utente
di collaudo per definizione. Tre conseguenze, e soltanto queste:

1. la password più corta (quella del campo, `field_entry.FIELD_MIN_LENGTH`) è
   della persona, non del nodo (`field_entry.min_length_for`);
2. su un istituzionale la porta della password si apre per quelle persone
   soltanto (`people.password_way` → `trial`); per tutti gli altri la regola
   del 19 dicembre resta intatta;
3. il nodo li CONTA e lo dice: sulla carta (`GET /v1/node` → `trial`: il numero,
   mai i nomi), nella console (grosso e rosso), nel preflight, in
   `/v1/auth-config` e nel `host_info` della stanza, perché anche l'editor lo
   dipinga. I nomi stanno dove stanno già le persone: nella console e in
   `GET /v1/admin/people`.

`EM_NODE_TRIAL` non decide più niente. Se c'è ancora, il preflight e la console
lo dicono (`retired_line`, il controllo `trial-var-retired`), così nessun nodo
resta convinto di avere un avviso che non ha più.
"""

from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

#: la variabile di prima: letta solo per dire che non fa più niente
VAR = "EM_NODE_TRIAL"
_OFF = ("", "0", "false", "no", "off")


def _env(environ: Optional[Dict[str, str]]) -> Dict[str, str]:
    return environ if environ is not None else os.environ  # type: ignore[return-value]


def retired_var_set(environ: Optional[Dict[str, str]] = None) -> bool:
    """La variabile di prima è ancora scritta con un valore che la accendeva."""
    return str(_env(environ).get(VAR) or "").strip().lower() not in _OFF


def _register(environ: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """Il registro delle persone: quello del processo, o — da un processo a sé
    come il preflight, con un ambiente dato — quello che l'ambiente nomina."""
    from . import people
    if environ is None or not any(environ.get(k) for k in (
            "EM_PEOPLE_DIR", "EM_ACL_DIR", "EM_SNAPSHOT_DIR")):
        # un ambiente che non nomina un registro (le prove che passano il solo
        # tipo di nodo) legge quello del processo
        return people.registry().all()
    return people.People(people.people_store_from_env(environ)).all()


def count(environ: Optional[Dict[str, str]] = None,
          register: Optional[Dict[str, Any]] = None) -> int:
    """Quanti utenti di collaudo ha il registro. Alza se il registro non si legge."""
    from . import people
    return len(people.trial_users(register if register is not None else _register(environ)))


def door_open(environ: Optional[Dict[str, str]] = None, *, n: Optional[int] = None) -> bool:
    """Un istituzionale con utenti di collaudo: la porta della password è aperta
    per loro soltanto."""
    from . import node_kind
    if node_kind.kind(environ) != "institutional":
        return False
    return (count(environ) if n is None else n) > 0


def _words(n: int, institutional: bool) -> Dict[str, str]:
    if n == 1:
        it = ("Su questo nodo c'è 1 utente di collaudo attivo: una persona con la password "
              "debole per scelta.")
        en = "There is 1 active trial user on this node: a person with a weak password on purpose."
    else:
        it = (f"Su questo nodo ci sono {n} utenti di collaudo attivi: persone con la password "
              "debole per scelta.")
        en = (f"There are {n} active trial users on this node: people with a weak password on "
              "purpose.")
    it += (" Non metterci dati veri, e toglili (cancella la persona o togli il segno) prima che "
           "arrivino dati veri o persone esterne al progetto.")
    en += (" Do not put real data on it, and remove them (delete the person or remove the mark) "
           "before real data or people from outside the project arrive.")
    if institutional:
        it += (" È un nodo istituzionale: quelle persone, e soltanto quelle, entrano con la "
               "password del nodo invece che con ORCID.")
        en += (" It is an institutional node: those people, and only them, sign in with the "
               "node's password instead of ORCID.")
    return {"it": it, "en": en}


def card(environ: Optional[Dict[str, str]] = None, *,
         register: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Il blocco `trial` della carta del nodo, di `/v1/auth-config` e del
    `host_info`: sempre presente. `on` vero quando il numero è maggiore di zero;
    il numero sì, i nomi no, perché la carta la legge chiunque.

    Un registro che non si legge accende l'avviso: un avviso di troppo si vede
    e si corregge, un avviso che manca non lo vede nessuno."""
    from . import node_kind
    try:
        n = count(environ, register)
    except (OSError, ValueError) as exc:
        return {"on": True, "count": None, "by": "register",
                "it": ("Il nodo non riesce a leggere il suo registro delle persone, e non sa "
                       f"dire quanti utenti di collaudo abbia ({exc.__class__.__name__})."),
                "en": ("The node cannot read its register of people, and cannot say how many "
                       f"trial users it has ({exc.__class__.__name__}).")}
    if n == 0:
        return {"on": False, "count": 0}
    institutional = node_kind.kind(environ) == "institutional"
    out: Dict[str, Any] = {"on": True, "count": n, "by": "register", **_words(n, institutional)}
    if institutional:
        out["password_door"] = True
    return out


def preflight_lines(environ: Optional[Dict[str, str]] = None) -> List[str]:
    """Le righe del preflight: il numero degli utenti di collaudo, letto nel
    registro che l'ambiente nomina, e la variabile di prima se c'è ancora."""
    env = dict(_env(environ))
    out: List[str] = []
    c = card(env)
    if c["on"]:
        door = (" On this institutional node they, and only they, get the node's password door."
                if c.get("password_door") else "")
        if c.get("count") is None:
            out.append(f"TRIAL USERS: {c['en']}")
        else:
            out.append(f"TRIAL USERS: {c['count']} active trial user(s) in the register — weak "
                       f"passwords on purpose.{door} Remove them (delete the person, or remove "
                       "the mark: DELETE /v1/admin/people/{orcid}/trial) before real data or "
                       "people from outside the project arrive.")
    line = retired_line(env)
    if line:
        out.append(line)
    return out


def retired_line(environ: Optional[Dict[str, str]] = None) -> str:
    if not retired_var_set(environ):
        return ""
    return (f"{VAR} IS SET AND DOES NOTHING since 1 January 2027: it opens no door and declares "
            "nothing. A node in trial declares it by marking the people who test it as trial "
            "users (People, POST /v1/admin/people/{orcid}/trial); the node counts them and says "
            f"so. Remove {VAR} from the configuration.")


#: le parole della console e del preflight per la variabile di prima
RETIRED_IT = (f"{VAR} è ancora nella configurazione, e dal 1 gennaio 2027 non fa più niente: non "
              "apre nessuna porta e non dichiara niente. Il collaudo si dichiara segnando le "
              "persone che collaudano come utenti di collaudo (Persone); il nodo le conta e lo "
              f"dice. Togli {VAR}.")
RETIRED_EN = (f"{VAR} is still in the configuration, and since 1 January 2027 it does nothing: it "
              "opens no door and declares nothing. A trial is declared by marking the people who "
              "test as trial users (People); the node counts them and says so. "
              f"Remove {VAR}.")
