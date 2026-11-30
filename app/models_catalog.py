"""WHICH MODELS THIS NODE OFFERS, AND WITH WHAT STANDING.

Decided by E.D. on 30 November 2026 (brain,
«progetti/stratigraph/design/em-design-mcp-e-centralino-dei-modelli»):

    **A sovereign model of StratiGraph is always used. An external — or
    unvalidated — one is not prevented: it is SIGNALLED.**

*Sovereign* needs two things together: the weights run on infrastructure the
ecosystem governs (the person's own computer, the field node, the institutional
node, a partner's platform such as PSNC), **and** the entry is in the list
validated by whoever manages the models, **with the runtime it was validated
with**. Running locally is not enough: the practical risk of a local model is
in the program around it and in the tools it can reach, so the list says with
which runtime an entry was measured. *External* is a third party's service
reached over the network with a key (DeepSeek, Anthropic, OpenAI, Mistral via
API): the data leave.

**This module does not call a model and does not hold a key.** It reads the
node's list, derives `sovereign`, and says what it found. The switchboard that
actually calls a model is the next step; the keys live in the node's secrets.

**Why a YAML subset and not PyYAML** — the same reason as `app/accredited.py`,
measured on 1 October 2026: the host's `python3` has no `yaml` module, and the
server does not declare it. The shape is fixed and anything else is refused
with its line number, because a list of what may answer in the name of this
node must not be read «more or less»::

    models:
      - id: mistral-small:24b
        roles: [sheet_and_commands, translation]
        runs_at: node
        provider: ollama
        endpoint: http://ollama:11434/v1
        licence: Apache-2.0
        validated_by: 0000-0002-5065-7970
        validated_on: 2026-11-30
        runtime: ollama 0.12

Runnable as a file for a check by hand::

    python3 app/models_catalog.py --tsv dev-stack/models.yaml
"""

from __future__ import annotations

import os
import re
import sys
from typing import Any, Dict, List, Optional, Tuple

#: the variable that names the file inside the server process
ENV_FILE = "EM_MODELS_FILE"

#: THE ROLES, CLOSED AND SHORT (E.D., 30 Nov 2026). A client asks for a role,
#: never for a model name: the node knows which model covers the role here and
#: now. Written once, here, so a sixth role is a decision and not a typo.
ROLES: Tuple[str, ...] = ("translation", "sheet_and_commands", "long_reasoning",
                          "transcription", "image_reading")

#: what each role is called, for people
ROLE_WORDS: Dict[str, Tuple[str, str]] = {
    "translation": ("traduzione", "translation"),
    "sheet_and_commands": ("scheda e comandi", "sheet and commands"),
    "long_reasoning": ("ragionamento lungo", "long reasoning"),
    "transcription": ("trascrizione", "transcription"),
    "image_reading": ("lettura di immagini", "image reading"),
}

#: WHERE THE WEIGHTS RUN. `external` is the only one that is never sovereign.
PLACES: Tuple[str, ...] = ("local", "node", "partner", "external")
PLACE_WORDS: Dict[str, Tuple[str, str]] = {
    "local": ("la macchina della persona", "the person's own computer"),
    "node": ("questo nodo", "this node"),
    "partner": ("l'infrastruttura di un partner", "a partner's infrastructure"),
    "external": ("un servizio di terzi", "a third party's service"),
}

#: FAMILIES EXCLUDED FROM THE VALIDATED LIST, with the decision that excluded
#: them. An excluded entry is READ (a node that will not start because somebody
#: wrote one line too many is worse than the problem it avoids), it is never
#: sovereign whatever is written next to it, and `describe` says so.
DENIED: Dict[str, str] = {
    "qwen": "escluso dalla lista validata (E.D., 30 novembre 2026)",
}

#: the keys an entry may carry
KEYS = ("id", "roles", "runs_at", "provider", "endpoint", "licence",
        "size_class", "validated_by", "validated_on", "runtime", "note")

#: the three that travel together: a validation without its runtime is not one
VALIDATION = ("validated_by", "validated_on", "runtime")

_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class ModelsListError(ValueError):
    """The list cannot be read as written. Carries the line number."""


def _value(raw: str) -> str:
    raw = raw.strip()
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "'\"":
        return raw[1:-1]
    if " #" in raw:                       # a trailing comment
        raw = raw.split(" #", 1)[0].rstrip()
    return raw


def _list(raw: str) -> List[str]:
    """`[a, b]` or `a, b` → the items, in order, without repeats."""
    text = (raw or "").strip()
    if text.startswith("[") and text.endswith("]"):
        text = text[1:-1]
    out: List[str] = []
    for part in text.split(","):
        name = _value(part)
        if name and name not in out:
            out.append(name)
    return out


def denied_for(model_id: str) -> str:
    """The reason this id is excluded from the validated list, or ``""``.

    Matched on the FAMILY and on the generation that follows it, because the
    ids in the wild are spelled `qwen3:32b`, `qwen2.5-coder` and `Qwen/Qwen3`:
    a decision about a family that let `qwen3` through would be a decision
    about nothing.
    """
    low = (model_id or "").strip().lower()
    for family, why in DENIED.items():
        if re.match(rf"^{re.escape(family)}[0-9]*([:/._\- ]|$)", low):
            return why
        if re.search(rf"(^|/){re.escape(family)}[0-9]*([:/._\- ]|$)", low):
            return why
    return ""


#: I nomi e gli indirizzi che stanno DI QUA: la macchina stessa, la rete del
#: compose (un nome senza punti è un servizio), le reti private e i nomi di
#: casa. Il gemello è `node_kind._public_name_is_local`, che risponde a una
#: domanda diversa (l'indirizzo pubblico del nodo) e per questo non ha le reti
#: private: qui servono, perché un modello su una VM dell'istituto è di qua.
_CASA = ("localhost", "127.0.0.1", "::1", "host.docker.internal")
_SUFFISSI = (".localhost", ".local", ".test", ".lan", ".internal", ".home.arpa")


def endpoint_is_on_this_side(endpoint: str) -> bool:
    """L'indirizzo è raggiungibile sulla rete di casa, o esce su internet?

    Non è una prova di sovranità e non pretende di esserlo: un indirizzo
    privato può portare a una galleria verso il mondo, e questa funzione non
    lo saprà mai. Serve a una cosa sola, e onesta: accorgersi di una voce che
    **dichiara** di girare di qua e punta a un indirizzo che chiaramente non
    è di qua. Il nodo lo dice fra i problemi e non impedisce niente — chi
    tiene l'elenco sa cose che il server non sa.
    """
    import ipaddress
    import urllib.parse

    host = (urllib.parse.urlsplit(endpoint or "").hostname or "").strip().lower()
    if not host:
        return True                   # nessun indirizzo: niente da dire qui
    if host in _CASA or host.endswith(_SUFFISSI):
        return True
    if "." not in host and ":" not in host:
        return True                   # `ollama`, cioè un nome di servizio
    try:
        indirizzo = ipaddress.ip_address(host)
    except ValueError:
        return False                  # un nome con un punto: è del mondo
    return bool(indirizzo.is_private or indirizzo.is_loopback
                or indirizzo.is_link_local)


def is_sovereign(entry: Dict[str, Any]) -> bool:
    """DERIVED, never written by hand: not external, validated with a runtime,
    and not in an excluded family."""
    if entry.get("runs_at") == "external":
        return False
    if not all(entry.get(key) for key in VALIDATION):
        return False
    return not denied_for(str(entry.get("id") or ""))


def parse(text: str) -> List[Dict[str, Any]]:
    """``[{id, roles, runs_at, …, sovereign}]`` in file order.

    Raises :class:`ModelsListError` with the line number for anything the shape
    does not allow.
    """
    entries: List[Dict[str, Any]] = []
    seen_root = False
    current: Optional[Dict[str, Any]] = None
    for number, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if not seen_root:
            if stripped in ("models:", "models: []"):
                seen_root = True
                continue
            raise ModelsListError(
                f"line {number}: the file starts with `models:` "
                f"(found {stripped!r})")
        if stripped.startswith("- "):
            current = {}
            entries.append(current)
            stripped = stripped[2:].strip()
        elif current is None or not line.startswith((" ", "\t")):
            raise ModelsListError(
                f"line {number}: expected `- id: …` (found {stripped!r})")
        key, sep, raw = stripped.partition(":")
        key = key.strip()
        if not sep or key not in KEYS:
            raise ModelsListError(
                f"line {number}: only {', '.join('`' + k + ':`' for k in KEYS)} "
                f"are read (found {stripped!r})")
        if key in current:
            raise ModelsListError(f"line {number}: `{key}` twice in one entry")
        # `partition` splits on the FIRST colon, so `endpoint:
        # http://ollama:11434/v1` keeps its URL whole in `raw`.
        current[key] = _value(raw)

    seen: Dict[str, int] = {}
    for index, entry in enumerate(entries, 1):
        model_id = str(entry.get("id") or "").strip()
        if not model_id:
            raise ModelsListError(f"entry {index}: no `id:`")
        if model_id in seen:
            raise ModelsListError(
                f"entry {index}: {model_id} is already entry {seen[model_id]}")
        seen[model_id] = index
        entry["id"] = model_id

        roles = _list(str(entry.get("roles") or ""))
        if not roles:
            raise ModelsListError(
                f"entry {index} ({model_id}): no `roles:` — a model is offered "
                f"for a role, never by name alone")
        unknown = [r for r in roles if r not in ROLES]
        if unknown:
            raise ModelsListError(
                f"entry {index} ({model_id}): role {unknown[0]!r} is not one of "
                f"{', '.join(ROLES)}")
        entry["roles"] = roles

        place = str(entry.get("runs_at") or "").strip().lower()
        if place not in PLACES:
            raise ModelsListError(
                f"entry {index} ({model_id}): `runs_at:` is one of "
                f"{', '.join(PLACES)} (found {place or 'nothing'!r})")
        entry["runs_at"] = place

        given = [key for key in VALIDATION if entry.get(key)]
        if given and len(given) != len(VALIDATION):
            missing = [key for key in VALIDATION if not entry.get(key)]
            raise ModelsListError(
                f"entry {index} ({model_id}): a validation carries "
                f"`validated_by`, `validated_on` AND `runtime` together "
                f"(missing {', '.join(missing)}): a validation without the "
                f"runtime it was measured with is not a validation")
        on = str(entry.get("validated_on") or "")
        if on and not _DATE.match(on):
            raise ModelsListError(
                f"entry {index} ({model_id}): `validated_on: {on}` is a date "
                f"written 2026-11-30")

        for key in ("provider", "endpoint", "licence", "size_class", "note"):
            entry[key] = str(entry.get(key) or "").strip()
        for key in VALIDATION:
            entry[key] = str(entry.get(key) or "").strip()

        entry["sovereign"] = is_sovereign(entry)
        entry["denied"] = denied_for(model_id)
    return entries


def load(path: str) -> List[Dict[str, Any]]:
    with open(path, encoding="utf-8") as handle:
        return parse(handle.read())


#: (path, mtime) → entries. The list changes by hand, rarely.
_cache: Dict[str, Tuple[float, List[Dict[str, Any]]]] = {}


def models(environ: Optional[Dict[str, str]] = None) -> Optional[List[Dict[str, Any]]]:
    """The entries of the list named by ``EM_MODELS_FILE``.

    ``None`` when the node names no list: this node offers no model, and says
    so, rather than guessing one. A list that is named but unreadable raises —
    a node must not answer «no models» for a file it could not read.
    """
    env = environ if environ is not None else os.environ
    path = (env.get(ENV_FILE) or "").strip()
    if not path:
        return None
    mtime = os.stat(path).st_mtime
    hit = _cache.get(path)
    if hit and hit[0] == mtime:
        return hit[1]
    found = load(path)
    _cache[path] = (mtime, found)
    return found


def roles_covered(entries: Optional[List[Dict[str, Any]]]) -> List[str]:
    """Which roles this node can cover, in the order roles are declared."""
    have = {role for entry in (entries or []) for role in entry["roles"]}
    return [role for role in ROLES if role in have]


def for_role(role: str, environ: Optional[Dict[str, str]] = None) -> List[Dict[str, Any]]:
    """The entries that cover a role, sovereign ones first — the order the
    switchboard will try them in (step 2). Sovereign first is the decision of
    30 November 2026 in the form of a list."""
    entries = models(environ) or []
    covering = [entry for entry in entries if role in entry["roles"]]
    return sorted(covering, key=lambda entry: (not entry["sovereign"],
                                               entry["runs_at"] == "external"))


def problems(entries: Optional[List[Dict[str, Any]]]) -> List[Dict[str, str]]:
    """What is worth saying about this list, in sentences — the shape
    `app/node_kind.py` uses, so the console can show them side by side."""
    out: List[Dict[str, str]] = []
    if entries is None:
        out.append({"level": "info", "code": "no-list",
                    "it": "Questo nodo non offre modelli: nessun elenco è dichiarato "
                          "(EM_MODELS_FILE).",
                    "en": "This node offers no models: no list is declared "
                          "(EM_MODELS_FILE)."})
        return out
    if not entries:
        out.append({"level": "info", "code": "empty-list",
                    "it": "L'elenco dei modelli è vuoto.",
                    "en": "The list of models is empty."})
    for entry in entries:
        if entry["denied"]:
            out.append({"level": "warn", "code": "denied-family",
                        "it": f"{entry['id']} è {entry['denied']}: resta non sovrano "
                              f"anche con una validazione accanto.",
                        "en": f"{entry['id']} is excluded from the validated list "
                              f"(E.D., 30 November 2026): it stays non-sovereign even "
                              f"with a validation written next to it."})
        elif (entry["runs_at"] != "external"
              and not endpoint_is_on_this_side(entry.get("endpoint", ""))):
            # LA VOCE DICE UNA COSA E L'INDIRIZZO NE DICE UN'ALTRA. Il server
            # si fida dell'elenco, che è di chi gestisce il nodo — ma una
            # dichiarazione che l'indirizzo contraddice vale la pena dirla
            # (chiesto da E.D. il 30 nov 2026, dopo la domanda di Nicolò
            # Paraciani: «come fa a inviare il prompt al modello se non gira
            # in locale?»).
            out.append({"level": "warn", "code": "endpoint-looks-outside",
                        "it": f"{entry['id']} dichiara di girare «{entry['runs_at']}», "
                              f"cioè di qua, e il suo indirizzo esce su internet: "
                              f"se è davvero un servizio di terzi la voce va marcata "
                              f"`runs_at: external`, altrimenti la sovranità che "
                              f"dichiara non è vera.",
                        "en": f"{entry['id']} says it runs «{entry['runs_at']}», that "
                              f"is on this side, and its address goes out to the "
                              f"internet: if it really is a third party's service the "
                              f"entry belongs as `runs_at: external`, and otherwise "
                              f"the sovereignty it claims is not true."})
        elif not entry["sovereign"] and entry["runs_at"] != "external":
            out.append({"level": "warn", "code": "not-validated",
                        "it": f"{entry['id']} gira sull'infrastruttura dell'ecosistema "
                              f"ma non è validato: vale come esterno, quindi si segnala.",
                        "en": f"{entry['id']} runs on the ecosystem's own infrastructure "
                              f"but is not validated: it counts as external, so it is "
                              f"signalled."})
    return out


def describe(environ: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """What this node offers, in the shape the other stores use."""
    env = environ if environ is not None else os.environ
    path = (env.get(ENV_FILE) or "").strip()
    try:
        entries = models(env)
        error = ""
    except (OSError, ModelsListError) as exc:         # named and unreadable
        entries, error = None, str(exc)
    return {
        "file": path,
        "offered": bool(entries),
        "models": len(entries or []),
        "sovereign": sum(1 for e in (entries or []) if e["sovereign"]),
        "external": sum(1 for e in (entries or []) if e["runs_at"] == "external"),
        "roles": roles_covered(entries),
        "error": error,
        "problems": problems(entries) if not error else
        [{"level": "bad", "code": "unreadable",
          "it": f"L'elenco dei modelli non si legge: {error}",
          "en": f"The list of models cannot be read: {error}"}],
    }


def _main(argv: List[str]) -> int:
    """``--tsv FILE``: one ``id<TAB>roles<TAB>runs_at<TAB>sovereign`` per line.
    Errors on stderr, exit 2."""
    if len(argv) == 2 and argv[0] == "--tsv":
        try:
            entries = load(argv[1])
        except (OSError, ModelsListError) as exc:
            print(f"✖ {argv[1]}: {exc}", file=sys.stderr)
            return 2
        for entry in entries:
            print(f"{entry['id']}\t{','.join(entry['roles'])}\t{entry['runs_at']}"
                  f"\t{'sovereign' if entry['sovereign'] else 'signalled'}")
        return 0
    print("usage: models_catalog.py --tsv FILE", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv[1:]))
