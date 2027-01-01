"""WHAT KIND OF NODE THIS IS — declared, never guessed (E.D., 30 Oct 2026).

Every node runs the same StratiGraph Server: same images, same API, same
em.json. What differs is the configuration, and a configuration that fits one
kind of node is a mistake on another — test people on an institutional node, a
field node that trusts nobody and so cannot receive its team. The node therefore
SAYS what it is (`EM_NODE_KIND`), and the server holds it to the safe defaults
of that kind:

* **personal** — one person's computer; files stay in their folders by
  reference. Nothing to manage.
* **field** — the Field Computing Node: a laptop or a box on the excavation,
  often without a network. People sign in with a field password; the team
  arrives in a signed package from the institutional node.
* **institutional** — the node of an institution, reachable on the internet
  under a public name. People sign in with ORCID; it prepares the packages for
  the field and receives them back.

Undeclared reads as `node`: the server works as before and the console asks the
manager to declare the kind. `EM_NODE_PROFILE=personal` (the older setting)
still means personal.

What the kind CHANGES, and nothing more:

* an **institutional** node refuses test people even when
  `EM_ALLOW_TEST_PEOPLE` is on, because a fictitious person with a password on a
  public node is a door;
* an **institutional** node gives no field passwords, and does not offer one at
  its entrance (E.D., 19 Dec 2026) — see `gives_field_passwords()` — UNLESS it
  declares itself a TRIAL node (`EM_NODE_TRIAL`, E.D., 1 Jan 2027): a node that
  stands in for an institutional one without being it (the Pi of the tests)
  says so, and then its owner enters by the field door;
* everything else is ADVICE: `checks()` lists what is missing for this kind, in
  sentences, and the console shows it. A node is never stopped by advice.

Two rules enforced, then, and both say the same thing in two voices: a way in
that exists because there is no network has no business on a node whose whole
reason is to be reachable.
"""

from __future__ import annotations

import os
import urllib.parse
from typing import Any, Dict, List, Optional

KINDS = ("personal", "field", "institutional")

#: what each kind is called, for people
WORDS = {
    "personal": ("nodo personale", "personal node"),
    "field": ("nodo da campo", "field node"),
    "institutional": ("nodo istituzionale", "institutional node"),
    "node": ("tipo non dichiarato", "kind not declared"),
}


def _env(environ: Optional[Dict[str, str]]) -> Dict[str, str]:
    return environ if environ is not None else os.environ  # type: ignore[return-value]


def kind(environ: Optional[Dict[str, str]] = None) -> str:
    env = _env(environ)
    declared = (env.get("EM_NODE_KIND") or "").strip().lower()
    if declared in KINDS:
        return declared
    older = (env.get("EM_NODE_PROFILE") or "").strip().lower()
    if older in KINDS:
        return older
    return "node"


def gives_field_passwords(environ: Optional[Dict[str, str]] = None) -> bool:
    """Whether this node gives people a password of its own — and offers one.

    E.D., 19 December 2026: the field password is a FALLBACK FOR HAVING NO
    NETWORK. On a field node it is the way in; on an institutional node, which
    exists to be reachable under a public name and to authenticate with ORCID,
    it is a second door that nobody asked for — so it is absent from the
    interface AND from the functionality, not merely discouraged.

    This is a rule and not advice, for the same reason the test-people rule is:
    advice leaves the door standing. The door of a node is not a matter of
    taste.

    `personal` keeps it (one person's computer, often with no network at all)
    and so does an undeclared node, which goes on working as it did — the
    console already asks its manager to declare the kind.
    """
    if kind(environ) != "institutional":
        return True
    # E.D., 1 Jan 2027: an institutional node that DECLARES itself a trial node
    # (`EM_NODE_TRIAL`, `app/trial.py`) gives the field password. The door is
    # tied to the declaration on purpose: it cannot open without the node saying
    # «trial» on its card, in its console and in its preflight — no separate
    # switch that opens a password door on a node that calls itself the real one.
    from . import trial
    return trial.on(environ)


def trial_password_door(environ: Optional[Dict[str, str]] = None) -> bool:
    """An institutional node whose field-password door is open only because it
    declares itself a trial node (E.D., 1 Jan 2027)."""
    from . import trial
    return kind(environ) == "institutional" and trial.on(environ)


def _check(level: str, code: str, it: str, en: str) -> Dict[str, str]:
    return {"level": level, "code": code, "it": it, "en": en}


def _public_name_is_local(base: str) -> bool:
    host = (urllib.parse.urlsplit(base).hostname or "").lower()
    return (not host or host in ("localhost", "127.0.0.1", "::1")
            or host.endswith((".localhost", ".local", ".test", ".lan", ".internal")))


def checks(environ: Optional[Dict[str, str]] = None, *, public_base: str = "",
           kc_configured: bool = False, kc_alive: Optional[bool] = None,
           kc_why: str = "", trusted_nodes: int = 0,
           test_people_on: bool = False, node_name: str = "") -> List[Dict[str, str]]:
    """What this node lacks for its kind, as sentences. Levels: `bad` (a rule
    the server enforces, or a real risk), `warn` (it works, but not as the kind
    needs), `info` (worth knowing)."""
    k = kind(environ)
    out: List[Dict[str, str]] = []
    # il modo collaudo (29 dic 2026, `app/trial.py`): detto per ogni tipo di
    # nodo, prima di tutto il resto — è la prima cosa che chi gestisce deve
    # ricordarsi di togliere
    from . import trial
    if trial.on(environ):
        out.append(_check("warn", "trial-mode",
                          trial.IT + f" Spegnilo (togli {trial.VAR}) prima che arrivino dati "
                          "veri o persone esterne al progetto.",
                          trial.EN + f" Turn it off (remove {trial.VAR}) before real data or "
                          "people from outside the project arrive."))
    if k == "node":
        out.append(_check("warn", "undeclared",
                          "Il tipo di nodo non è dichiarato. Imposta EM_NODE_KIND a field (nodo da campo) "
                          "o institutional (nodo istituzionale): il nodo applica le impostazioni prudenti di quel tipo.",
                          "The node kind is not declared. Set EM_NODE_KIND to field or institutional: the node "
                          "then applies that kind's safe defaults."))
        return out
    if k == "personal":
        return out
    if not node_name:
        out.append(_check("info", "no-name",
                          "Il nodo non ha un nome proprio (EM_NODE_NAME) né un indirizzo pubblico: "
                          "gli altri nodi lo conosceranno con un nome generico.",
                          "The node has no name of its own (EM_NODE_NAME) nor a public address: other nodes "
                          "will know it by a generic name."))
    if not kc_configured:
        out.append(_check("warn", "no-kc-admin",
                          "Il server non può gestire gli account di Keycloak (manca EM_KC_ADMIN_URL con le "
                          "credenziali): le password locali si danno solo con gli script del nodo.",
                          "The server cannot manage Keycloak accounts (EM_KC_ADMIN_URL and credentials are "
                          "missing): local passwords can only be given with the node's scripts."))
    elif kc_alive is False:
        # CONFIGURED AND NOT ANSWERING is the state that cost a day on 26
        # November 2026: the settings were all there, so nothing warned, and
        # the node quietly created nobody until the first sign-in failed with
        # `user_not_found`. `bad`, not `warn`: a node that cannot create people
        # cannot do what an institutional node is for.
        out.append(_check("bad", "kc-admin-refused",
                          f"Le credenziali di Keycloak ci sono ma Keycloak non le accetta ({kc_why}): "
                          f"il nodo non può creare nessuno, e il primo accesso con ORCID fallirà. "
                          f"Di solito la password dell'amministratore è cambiata e EM_KC_ADMIN_PASSWORD no; "
                          f"ricrea il contenitore, perché un restart riusa le variabili vecchie.",
                          f"The Keycloak credentials are there but Keycloak refuses them ({kc_why}): "
                          f"this node can create nobody, and the first ORCID sign-in will fail. "
                          f"Usually the admin password changed and EM_KC_ADMIN_PASSWORD did not; "
                          f"recreate the container, because a restart reuses the old variables."))
    if k == "institutional":
        if trial.on(environ):
            out.append(_check("warn", "trial-password-door",
                              "Questo nodo istituzionale si dichiara di prova, e per questo dà password "
                              "sue: il proprietario entra con la porta del campo, perché qui ORCID non "
                              f"c'è. Su un nodo istituzionale vero togli {trial.VAR}: la porta si chiude "
                              "con la dichiarazione.",
                              "This institutional node declares itself a trial node, and so it gives "
                              "passwords of its own: the owner enters by the field door, because there is "
                              f"no ORCID here. On a real institutional node remove {trial.VAR}: the door "
                              "closes with the declaration."))
        if test_people_on:
            out.append(_check("bad", "test-people-refused",
                              "EM_ALLOW_TEST_PEOPLE è acceso, ma su un nodo istituzionale le persone di prova "
                              "sono rifiutate comunque. Spegnilo nella configurazione.",
                              "EM_ALLOW_TEST_PEOPLE is on, but an institutional node refuses test people anyway. "
                              "Turn it off in the configuration."))
        if not public_base:
            out.append(_check("warn", "no-public-name",
                              "Il nodo istituzionale non dichiara il suo indirizzo pubblico (EM_PUBLIC_BASE).",
                              "The institutional node does not declare its public address (EM_PUBLIC_BASE)."))
        elif _public_name_is_local(public_base) or not public_base.startswith("https://"):
            out.append(_check("warn", "local-name",
                              f"L'indirizzo {public_base} non è un nome pubblico in https: dall'esterno non si raggiunge.",
                              f"The address {public_base} is not a public https name: it cannot be reached from outside."))
    if public_base:
        # the faces published in plain http on an https node (28 Dec 2026,
        # the CNR node's EMStudio): advice here, a refusal in `preflight.py`
        from . import node_health
        for var, url in node_health.plain_http_faces(public_base, environ):
            out.append(_check("warn", "plain-http-face",
                              f"{var} è {url}, in http su un nodo servito in https: il collegamento "
                              f"che la pagina mostra si rompe o il browser lo rifiuta. Scrivilo in https://.",
                              f"{var} is {url}, plain http on a node served in https: the link the page "
                              f"shows breaks, or the browser refuses it. Write it in https://."))
    if k == "field":
        if test_people_on:
            out.append(_check("info", "test-people-on",
                              "Le persone di prova sono accese: va bene per le prove, spegnile prima di andare sul campo.",
                              "Test people are on: fine for trials, turn them off before going to the field."))
        if trusted_nodes == 0:
            out.append(_check("warn", "trusts-nobody",
                              "Il nodo da campo non ha ancora nessun nodo di fiducia: aggiungi la chiave del nodo "
                              "istituzionale (Sincronizzazione) prima di partire, finché c'è rete.",
                              "The field node trusts no node yet: add the institutional node's key (Synchronisation) "
                              "before leaving, while there is a network."))
    return out


def describe(environ: Optional[Dict[str, str]] = None, **facts: Any) -> Dict[str, Any]:
    k = kind(environ)
    it, en = WORDS[k]
    return {"kind": k, "declared": k != "node", "word_it": it, "word_en": en,
            "checks": checks(environ, **facts)}
