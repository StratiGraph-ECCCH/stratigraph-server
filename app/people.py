"""THE PEOPLE OF A NODE — who is known here, and with which profile.

Decided by E.D. on 30 October 2026, with the node console's desk in front of
him. Two levels answer «what may you do», and they are kept apart on purpose:

* a **role in a room** (`access.py`) says what a person may do with one study;
* a **profile on the node** (this module) says what a person may do with the
  node as a whole.

## The three profiles

* **super** — looks after the node: people, every room's lifecycle, storage.
  The capability `operators.py` has always called the OPERATOR.
* **creator** — the *node editor*: creates rooms (and becomes their owner) and
  creates groups (and manages them).
* **user** — the starting profile: enters the rooms where somebody gave them a
  role, or where an invitation brought them.

**Nobody becomes a creator by accident.** A person added without a profile is a
user, and from today creating a room or a group needs the creator profile (or
super). The rule is a node setting, `EM_CREATE_POLICY`: `editors` (the default)
or `anyone` (the behaviour before 30 October, for a node that wants it).

## Where a profile comes from

1. the deployment: the realm role `em-operator` or `EM_OPERATORS` make a super,
   the realm role `em-creator` (`EM_CREATOR_ROLE`) makes a creator. Fixed by
   whoever runs the realm; the console shows them and does not change them;
2. **this registry**: `people.json` beside the access lists, written only by
   the node console, i.e. only by somebody who is already super.

The registry can make somebody a super, and that does not break the rule
`operators.py` protects — *the capability cannot be self-granted*: the console
refuses a change to the caller's own profile, and refuses to demote the last
super of the node.

## Test people

A node in development may hold **test people**: identities with an iD in the
range ORCID never issues (`0000-0000-…`), marked `test`, given a password
directly instead of through ORCID. Only where `EM_ALLOW_TEST_PEOPLE` is on —
never on a production node, where every person is somebody ORCID verified once.
"""

from __future__ import annotations

import datetime
import json
import os
import pathlib
import sys
import threading
from typing import Any, Dict, Iterable, List, Optional, Protocol, Tuple

from .accredited import check_digit_ok, normalize

PROFILES = ("user", "creator", "super")

#: `Person.name_from`: an ORCID sign-in, or a person's hand
NAME_SOURCES = ("orcid", "hand")
_RANK = {"user": 0, "creator": 1, "super": 2}

DEFAULT_CREATOR_ROLE = "em-creator"


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat()


def _env(environ: Optional[Dict[str, str]]) -> Dict[str, str]:
    return environ if environ is not None else os.environ  # type: ignore[return-value]


def creator_role(environ: Optional[Dict[str, str]] = None) -> str:
    env = _env(environ)
    return (env.get("EM_CREATOR_ROLE") or DEFAULT_CREATOR_ROLE).strip() or DEFAULT_CREATOR_ROLE


def create_policy(environ: Optional[Dict[str, str]] = None) -> str:
    """`editors` (default) or `anyone`. Anything else reads as `editors`:
    a typo must close the door, not open it."""
    value = (_env(environ).get("EM_CREATE_POLICY") or "editors").strip().lower()
    return "anyone" if value == "anyone" else "editors"


def test_people_switch(environ: Optional[Dict[str, str]] = None) -> bool:
    """What the configuration asks for, before the node's kind has its say."""
    return (_env(environ).get("EM_ALLOW_TEST_PEOPLE") or "").strip().lower() in ("1", "true", "yes", "on")


def test_people_allowed(environ: Optional[Dict[str, str]] = None) -> bool:
    """On only where the configuration asks for it AND the node is not
    institutional: an institutional node refuses fictitious people whatever the
    switch says (`app/node_kind.py`)."""
    from . import node_kind
    return test_people_switch(environ) and node_kind.kind(environ) != "institutional"


def is_test_orcid(orcid: Optional[str]) -> bool:
    """The range ORCID does not issue (`0000-0000-…`): safe for fictitious people."""
    return bool(orcid) and str(orcid).startswith("0000-0000-")


def test_orcid(n: int) -> str:
    """The n-th test iD, with a correct ISO 7064 11,2 check digit."""
    base = f"00000000{int(n):07d}"[-15:]
    total = 0
    for ch in base:
        total = (total + int(ch)) * 2
    result = (12 - total % 11) % 11
    check = "X" if result == 10 else str(result)
    digits = base + check
    return f"{digits[0:4]}-{digits[4:8]}-{digits[8:12]}-{digits[12:16]}"


def is_trial_user(person: Optional["Person"]) -> bool:
    """UN UTENTE DI COLLAUDO (E.D., 1 gen 2027): una persona del registro segnata
    dal gestore (`trial_at`), o con un iD di prova (`0000-0000-…`), che lo è per
    definizione. Un alias corretto non conta: la persona vive all'iD giusto."""
    if person is None or person.corrected_to:
        return False
    return bool(person.trial_at) or is_test_orcid(person.orcid)


def trial_users(register: Optional[Dict[str, "Person"]] = None) -> List["Person"]:
    """Gli utenti di collaudo del registro, in ordine di iD. Letti, non creduti:
    la dichiarazione del nodo è questo numero (`app/trial.py`)."""
    people = register if register is not None else registry().all()
    return [people[k] for k in sorted(people) if is_trial_user(people[k])]


class Person:
    """One person the node knows. Data, with the iD normalised."""

    def __init__(self, orcid: str, name: str = "", profile: str = "user",
                 added_by: Optional[str] = None, added_at: Optional[str] = None,
                 updated_at: Optional[str] = None, test: bool = False,
                 verified_by: Optional[str] = None, verified_at: Optional[str] = None,
                 orcid_verified_at: Optional[str] = None,
                 unverified_at: Optional[str] = None, unverified_by: Optional[str] = None,
                 presented_by: Optional[str] = None, presented_at: Optional[str] = None,
                 corrected_to: Optional[str] = None, corrected_at: Optional[str] = None,
                 corrected_by: Optional[str] = None, name_from: Optional[str] = None,
                 added_at_sign_in: Optional[str] = None,
                 presented_how: Optional[str] = None,
                 presented_declared_by: Optional[str] = None,
                 presented_declared_at: Optional[str] = None,
                 trial_at: Optional[str] = None, trial_by: Optional[str] = None,
                 trial_why: Optional[str] = None,
                 lang: Optional[str] = None, lang_at: Optional[str] = None,
                 picture_at: Optional[str] = None,
                 picture_sha: Optional[str] = None,
                 lang_from: Optional[str] = None, lang_boot: Optional[str] = None,
                 picture_from: Optional[str] = None, picture_boot: Optional[str] = None,
                 picture_by: Optional[str] = None,
                 picture_wait_sha: Optional[str] = None,
                 picture_wait_at: Optional[str] = None,
                 picture_wait_from: Optional[str] = None,
                 name_at: Optional[str] = None,
                 name_proposal: Optional[str] = None,
                 name_proposal_at: Optional[str] = None,
                 name_proposal_from: Optional[str] = None,
                 name_proposal_came: Optional[str] = None,
                 name_left: Optional[str] = None,
                 name_left_at: Optional[str] = None,
                 name_left_by: Optional[str] = None) -> None:
        self.orcid = normalize(orcid) or ""
        self.name = str(name or "").strip()
        self.profile = profile if profile in PROFILES else "user"
        self.added_by = normalize(added_by)
        self.added_at = added_at or _now()
        self.updated_at = updated_at or self.added_at
        self.test = bool(test)
        #: the TRUSTED node that attests ORCID verified this iD (a person who
        #: arrived in a signed transfer package, `transfer.py`). None when this
        #: node verified them itself, or nobody did.
        self.verified_by = verified_by or None
        #: when the attestation arrived here (a package, or a reconciliation)
        self.verified_at = verified_at or None
        #: when THIS node saw ORCID verify the iD: an ORCID sign-in here
        #: (`GET /v1/whoami` with `auth_mode: orcid`) or the account's link to
        #: the realm's ORCID provider. Never on a field node, which does not
        #: talk to ORCID (E.D., 26 Dec 2026).
        self.orcid_verified_at = orcid_verified_at or None
        #: «I know who this is, there is no network, I cannot verify»: the node
        #: manager said so when adding the person (`PUT /v1/admin/people/{orcid}`
        #: with `unverified: true`). History, kept after the attestation arrives.
        self.unverified_at = unverified_at or None
        self.unverified_by = normalize(unverified_by)
        #: on the INSTITUTIONAL node: the field node that presented this iD for
        #: verification at a reconciliation (`POST /v1/sync/people`)
        self.presented_by = presented_by or None
        self.presented_at = presented_at or None
        #: the iD was wrong and is corrected to this one. The record stays, as
        #: an alias: what the wrong iD signed stays signed by it, and whoever
        #: reads the signature is told who it is (`correct()`).
        self.corrected_to = normalize(corrected_to)
        self.corrected_at = corrected_at or None
        self.corrected_by = corrected_by or None
        #: WHERE THE NAME COMES FROM (E.D., 28 Dec 2026): `orcid` — written by
        #: an ORCID sign-in here, and refreshed by the next one · `hand` —
        #: written by somebody who looks after the node (the console), and never
        #: overwritten by a sign-in. Absent on an entry written before 28 Dec
        #: 2026 or by a package or the accredited list: a sign-in fills such a
        #: name only when it is empty (`note_orcid_sign_in`)
        self.name_from = name_from if name_from in NAME_SOURCES else None
        #: the entry was CREATED by an ORCID sign-in, not by a person: the node
        #: keeps the name, and nothing else changes — such an entry does not
        #: make an iD accredited, nor «on the node» for the rescue of a room.
        #: Cleared as soon as a person (console, package, list) writes it
        self.added_at_sign_in = added_at_sign_in or None
        #: on the INSTITUTIONAL node, from the field's presentation (E.D., 29 Dec
        #: 2026): HOW the field added the person (`field_code` — its manager
        #: issued an enrolment code declaring this iD; `by_hand` — added without
        #: a network), WHO on the field declared the iD and WHEN. History: the
        #: human step here (People → create) still decides
        self.presented_how = presented_how or None
        self.presented_declared_by = normalize(presented_declared_by)
        self.presented_declared_at = presented_declared_at or None
        #: UTENTE DI COLLAUDO (E.D., 1 gen 2027): il gestore l'ha segnato con un
        #: gesto esplicito, con un perché (`trial_why`), chi (`trial_by`) e
        #: quando (`trial_at`). Vale una password più corta di quella del nodo
        #: e, su un istituzionale, la porta della password per lui soltanto; il
        #: nodo conta questi segni e lo dice (`app/trial.py`). Si toglie
        #: togliendo il segno o la persona. Un iD di prova (`0000-0000-…`) è
        #: utente di collaudo per definizione, senza segno (`is_trial_user`)
        self.trial_at = trial_at or None
        self.trial_by = normalize(trial_by) if trial_by else None
        self.trial_why = str(trial_why).strip() if trial_why else None
        #: IL MIO ACCOUNT QUI (1 gen 2027, MICRO-angolo-4, `app/my_account.py`):
        #: la lingua che la persona ha scelto su questo nodo, e quando; la sua
        #: immagine (i byte stanno accanto al registro, `pictures/<iD>.jpg`),
        #: quando l'ha messa e l'impronta dei byte. Li scrive solo la persona;
        #: il gestore può togliere l'immagine, non metterla
        self.lang = str(lang).strip() if lang else None
        self.lang_at = lang_at or None
        self.picture_at = picture_at or None
        self.picture_sha = picture_sha or None
        #: LA PERSONA CHE VIAGGIA (1 gen 2027, MICRO-angolo-5, `app/travelling.py`):
        #: il nodo dove la persona ha fatto il cambio (`*_from`) e la macchina
        #: accesa allora (`*_boot`, il `boot_id` di Linux: se cambia, l'ora di
        #: quel dato è di un orologio che non c'è più). `picture_at` senza
        #: `picture_sha` è un'immagine TOLTA, con la sua data: viaggia quanto
        #: una messa. `picture_by: manager` — l'ha tolta il gestore: vale qui e
        #: non viaggia. `picture_wait_*` — l'immagine annunciata da un altro
        #: nodo, i cui byte non sono ancora arrivati
        self.lang_from = lang_from or None
        self.lang_boot = lang_boot or None
        self.picture_from = picture_from or None
        self.picture_boot = picture_boot or None
        self.picture_by = picture_by if picture_by == "manager" else None
        self.picture_wait_sha = picture_wait_sha or None
        self.picture_wait_at = picture_wait_at or None
        self.picture_wait_from = picture_wait_from or None
        #: IL NOME CHE VIAGGIA COME PROPOSTA (1 gen 2027, E.D. 18:11,
        #: `app/travelling.py` §5). `name_at`: quando ORCID ha scritto il nome
        #: qui (`name_from: orcid`). `name_proposal*`: il nome che ORCID dà a
        #: questa persona su un altro nodo, arrivato come PROPOSTA — il valore,
        #: quando ORCID l'ha scritto là (`_at`, all'orologio di qui), il nodo
        #: (`_from`), quando è arrivato qui (`_came`). Il nome in uso non
        #: cambia finché il gestore non accetta. `name_left*`: il ricordo della
        #: proposta che il gestore ha lasciato (il valore, quando, chi): la
        #: stessa proposta non torna, ne torna solo una diversa
        self.name_at = name_at or None
        self.name_proposal = str(name_proposal).strip() if name_proposal else None
        self.name_proposal_at = name_proposal_at or None
        self.name_proposal_from = name_proposal_from or None
        self.name_proposal_came = name_proposal_came or None
        self.name_left = str(name_left).strip() if name_left else None
        self.name_left_at = name_left_at or None
        self.name_left_by = normalize(name_left_by) if name_left_by else None

    _FIELDS = ("verified_by", "verified_at", "orcid_verified_at", "unverified_at",
               "unverified_by", "presented_by", "presented_at", "corrected_to",
               "corrected_at", "corrected_by", "name_from", "added_at_sign_in",
               "presented_how", "presented_declared_by", "presented_declared_at",
               "trial_at", "trial_by", "trial_why",
               "lang", "lang_at", "picture_at", "picture_sha",
               "lang_from", "lang_boot", "picture_from", "picture_boot", "picture_by",
               "picture_wait_sha", "picture_wait_at", "picture_wait_from",
               "name_at", "name_proposal", "name_proposal_at", "name_proposal_from",
               "name_proposal_came", "name_left", "name_left_at", "name_left_by")

    @classmethod
    def from_dict(cls, raw: Dict[str, Any]) -> "Person":
        return cls(raw.get("orcid") or "", raw.get("name") or "", raw.get("profile") or "user",
                   raw.get("added_by"), raw.get("added_at"), raw.get("updated_at"),
                   bool(raw.get("test")), **{k: raw.get(k) for k in cls._FIELDS})

    def as_dict(self) -> Dict[str, Any]:
        out = {"orcid": self.orcid, "name": self.name, "profile": self.profile,
               "added_by": self.added_by, "added_at": self.added_at,
               "updated_at": self.updated_at, "test": self.test,
               "verified_by": self.verified_by}
        # the newer fields only when set: a register written before 28 Dec
        # 2026 reads the same, and one written after reads the same to it
        for k in self._FIELDS[1:]:
            if getattr(self, k):
                out[k] = getattr(self, k)
        return out


# ── the store: one document, like the group registry ─────────────────────────

class PeopleStore(Protocol):
    def load(self) -> Dict[str, Any]: ...

    def save(self, data: Dict[str, Any]) -> None: ...


class InMemoryPeopleStore:
    def __init__(self) -> None:
        self._raw = "{}"
        self._lock = threading.Lock()

    def load(self) -> Dict[str, Any]:
        with self._lock:
            return json.loads(self._raw)

    def save(self, data: Dict[str, Any]) -> None:
        blob = json.dumps(data, sort_keys=True, ensure_ascii=False)
        with self._lock:
            self._raw = blob


class DirectoryPeopleStore:
    """`people.json` beside the access lists, written atomically."""

    def __init__(self, root: str | os.PathLike[str]) -> None:
        self.root = pathlib.Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.path = self.root / "people.json"
        self._lock = threading.Lock()

    def load(self) -> Dict[str, Any]:
        with self._lock:
            if not self.path.is_file():
                return {}
            return json.loads(self.path.read_text(encoding="utf-8"))

    def save(self, data: Dict[str, Any]) -> None:
        with self._lock:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True),
                           encoding="utf-8")
            tmp.replace(self.path)

    def describe(self) -> str:
        return f"directory ({self.path})"


def people_store_from_env(environ: Optional[Dict[str, str]] = None) -> PeopleStore:
    env = _env(environ)
    directory = env.get("EM_PEOPLE_DIR") or env.get("EM_ACL_DIR") or env.get("EM_SNAPSHOT_DIR")
    if directory:
        return DirectoryPeopleStore(directory)
    return InMemoryPeopleStore()


class People:
    """The registry, read through to the store every time (a profile change must
    count at the next request, as a membership change does)."""

    def __init__(self, store: PeopleStore) -> None:
        self.store = store

    def all(self) -> Dict[str, Person]:
        raw = self.store.load() or {}
        out: Dict[str, Person] = {}
        for orcid, entry in (raw.get("people") or {}).items():
            person = Person.from_dict({**entry, "orcid": orcid})
            if person.orcid:
                out[person.orcid] = person
        return out

    def get(self, orcid: Optional[str]) -> Optional[Person]:
        key = normalize(orcid)
        return self.all().get(key) if key else None

    def put(self, person: Person) -> Person:
        raw = self.store.load() or {}
        people = raw.setdefault("people", {})
        person.updated_at = _now()
        entry = person.as_dict()
        entry.pop("orcid", None)
        people[person.orcid] = entry
        self.store.save(raw)
        return person

    def remove(self, orcid: str) -> bool:
        key = normalize(orcid)
        raw = self.store.load() or {}
        people = raw.get("people") or {}
        if key not in people:
            return False
        del people[key]
        raw["people"] = people
        self.store.save(raw)
        return True


#: The process's registry, as `ws.GROUP_STORE` is for groups.
PEOPLE_STORE = people_store_from_env()


def registry() -> People:
    return People(PEOPLE_STORE)


# ── profiles ────────────────────────────────────────────────────────────────

def _roles_in(claims: Dict[str, Any]) -> Iterable[str]:
    from .operators import _roles_in as roles
    return roles(claims)


def registry_profile(orcid: Optional[str]) -> Optional[str]:
    """The profile the registry gives this iD, or None. Never raises: a registry
    that will not read gives nothing, so it can only ever withhold a profile."""
    key = normalize(orcid)
    if not key:
        return None
    try:
        person = registry().get(key)
    except (OSError, ValueError):
        return None
    return person.profile if person else None


def profile_of(claims: Optional[Dict[str, Any]], *,
               environ: Optional[Dict[str, str]] = None) -> str:
    """`super`, `creator` or `user` for this caller. Dev mode is super, for the
    reason `operators.is_operator` gives: no identities, nothing to tell apart."""
    from .identity import identity_of
    from .operators import is_operator
    if not claims:
        return "user"
    if claims.get("em_dev_mode") or is_operator(claims, environ=environ):
        return "super"
    who = identity_of(claims)
    stored = registry_profile(who)
    if stored == "super":
        return "super"
    if stored == "creator" or creator_role(environ) in set(_roles_in(claims)):
        return "creator"
    return "user"


def may_create(claims: Optional[Dict[str, Any]], what: str = "a room", *,
               environ: Optional[Dict[str, str]] = None) -> Optional[str]:
    """None when this caller may create `what`; otherwise the sentence that says
    why not and who can change it."""
    if claims and claims.get("em_dev_mode"):
        return None
    if create_policy(environ) == "anyone":
        return None
    if _RANK[profile_of(claims, environ=environ)] >= _RANK["creator"]:
        return None
    return (f"creating {what} needs the node editor profile: on this node a person "
            "starts as a user, and somebody who looks after the node gives the "
            "editor profile in the console (People). Being given a role in a room "
            "is unchanged.")


def valid_orcid(orcid: Optional[str], *, environ: Optional[Dict[str, str]] = None) -> Optional[str]:
    """The normalised iD, or None when it is not one this node accepts."""
    key = normalize(orcid)
    if not key or not check_digit_ok(key):
        return None
    if is_test_orcid(key) and not test_people_allowed(environ):
        return None
    return key


# ── the node's log: what the console did, and who did it ─────────────────────
#
# One JSON line per act (a person added or changed, a password set, a person
# taken off, a room rescued), beside the register. Never a password, never a
# token: what was done, to whom, by whom, when.

_MEMORY_LOG: List[Dict[str, Any]] = []


def log_event(kind: str, *, by: Optional[str], **fields: Any) -> Dict[str, Any]:
    entry = {"at": _now(), "kind": kind, "by": by, **fields}
    store = PEOPLE_STORE
    root = getattr(store, "root", None)
    if root is None:
        _MEMORY_LOG.append(entry)
        return entry
    try:
        with open(pathlib.Path(root) / "node-log.jsonl", "a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        _MEMORY_LOG.append(entry)
    return entry


def read_log(limit: int = 200) -> List[Dict[str, Any]]:
    root = getattr(PEOPLE_STORE, "root", None)
    lines: List[Dict[str, Any]] = []
    if root is not None:
        path = pathlib.Path(root) / "node-log.jsonl"
        if path.is_file():
            for line in path.read_text(encoding="utf-8").splitlines()[-limit:]:
                try:
                    lines.append(json.loads(line))
                except ValueError:
                    continue
    return (lines + _MEMORY_LOG)[-limit:]


# ── verified, attested, not verified (E.D., 26 Dec 2026) ─────────────────────
#
# The ORCID check happens only on the institutional node: a field node never
# talks to ORCID (no fixed address, often no network). The field inherits the
# trust through the signed people package, and a person who turns up in the
# field without being in it can still be added — discouraged, never forbidden —
# marked «not verified» wherever the name appears, and reconciled at the first
# contact with the institutional node.
#
# The state is READ from the register, never stored as a word of its own: it is
# what the facts say (an ORCID sign-in seen here, an attestation from a node on
# the trust list, a correction), so it cannot drift from them.

#: `orcid` — ORCID verified the iD on this node · `attested` — a node on the
#: trust list says it did · `unverified` — nobody verified it (it may have been
#: declared so knowingly: `unverified_at`) · `corrected` — the iD was wrong,
#: see `corrected_to` · `unknown` — not in the register at all
VERIFICATIONS = ("orcid", "attested", "unverified", "corrected", "unknown")

UNVERIFIED_NOTE = (
    "Not verified: nobody has checked with ORCID that this iD belongs to this person — "
    "this node cannot (a field node never talks to ORCID) and no trusted institutional "
    "node attests it. It is allowed, and discouraged: the person logs in and works, "
    "and what they sign is theirs and counts like any other signature; but the safe way "
    "is to bring people in the institutional node's package before leaving. At the "
    "first contact with the institutional node, reconcile (POST /v1/admin/people/reconcile): "
    "either the person logs in with ORCID there and the attestation comes back, or the "
    "iD is corrected, with a trace in this node's log.")


def trusted_node_names() -> frozenset:
    """The names on the trust list, read beside the register — without the
    signing library, so the command line below runs with a bare `python3`."""
    root = getattr(PEOPLE_STORE, "root", None)
    if root is None:
        from . import transfer
        return frozenset(transfer.trusted())
    path = pathlib.Path(root) / "trusted-nodes.json"
    if not path.is_file():
        return frozenset()
    return frozenset(json.loads(path.read_text(encoding="utf-8")).get("nodes", {}))


def verification(person: Optional[Person], *, trusted: Optional[Iterable[str]] = None,
                 linked_here: bool = False) -> str:
    """One of `VERIFICATIONS` for this register entry. `linked_here` is what
    Keycloak says when somebody asked it (the account is linked to ORCID)."""
    if person is None:
        return "orcid" if linked_here else "unknown"
    if person.corrected_to:
        return "corrected"
    if person.orcid_verified_at or linked_here:
        return "orcid"
    names = frozenset(trusted) if trusted is not None else trusted_node_names()
    if person.verified_by and person.verified_by in names:
        return "attested"
    return "unverified"


def known_by_a_person(person: Optional[Person]) -> bool:
    """In the register because a PERSON put them there (console, package,
    accredited list), not only because they signed in with ORCID. What the
    register meant before 28 Dec 2026, for the checks that still mean it."""
    return person is not None and not person.added_at_sign_in


def note_orcid_sign_in(orcid: Optional[str], name: Optional[str] = None) -> bool:
    """This node saw ORCID verify the iD, and the name ORCID gave with it.

    E.D., 28 Dec 2026: the node KEEPS the name of whoever signs in with ORCID,
    in the register of people (not in the graph). So:

    * an iD the register does not know is ADDED, as a `user`, with the name
      (`name_from: orcid`), `orcid_verified_at`, and `added_at_sign_in` — an
      entry that changes nothing else (`known_by_a_person`);
    * an iD it knows gets `orcid_verified_at` once, as before, and the name when
      the register's is empty or came from ORCID itself (`name_from: orcid`);
    * a name written by hand (`name_from: hand`, the console) is NEVER
      overwritten, and neither is a name of before 28 Dec 2026 or from a
      package or the accredited list: a correction survives every sign-in.

    True when it wrote."""
    key = normalize(orcid)
    if not key:
        return False
    said = str(name or "").strip()
    try:
        reg = registry()
        person = reg.get(key)
        if person is None:
            if not check_digit_ok(key):
                return False      # a register entry is only ever a real iD
            now = _now()
            person = Person(key, said, "user", added_by=None, added_at=now,
                            orcid_verified_at=now, name_from="orcid" if said else None,
                            added_at_sign_in=now, name_at=now if said else None)
            reg.put(person)
            log_event("person.added_at_orcid_sign_in", by=key, orcid=key,
                      **({"name": said} if said else {}))
            return True
        wrote = []
        if not person.orcid_verified_at:
            person.orcid_verified_at = _now()
            wrote.append("person.orcid_verified")
        may_name = person.name_from == "orcid" or (person.name_from is None and not person.name)
        if said and may_name and person.name != said:
            person.name, person.name_from = said, "orcid"
            person.name_at = _now()
            from .travelling import settle
            settle(person)          # la proposta uguale al nome nuovo è fatta
            wrote.append("person.name_from_orcid")
        if not wrote:
            return False
        reg.put(person)
    except (OSError, ValueError):
        return False
    for kind in wrote:
        log_event(kind, by=key, orcid=key,
                  **({"name": said} if kind == "person.name_from_orcid" else {}))
    return True


def password_way(orcid: Optional[str], *, linked_here: bool = False,
                 environ: Optional[Dict[str, str]] = None) -> Tuple[Optional[str], str]:
    """`(way, why_not)` for a field password. The rule the API and
    `dev-stack/offline-password.sh` share (E.D., 26 Dec 2026):

    * `orcid` — ORCID verified the iD HERE (the account is linked, or this node
      saw an ORCID sign-in);
    * `attested` — a node on this node's trust list attests ORCID verified it
      (read from the register, never from Keycloak);
    * `declared` — the node manager added the person knowingly without a
      network (`unverified`): discouraged, never forbidden — the person works,
      and is marked «not verified» until the reconciliation;
    * `test` — a test iD on a node that allows test people;
    * `trial` — a person the node manager marked as a TRIAL USER (E.D., 1 Jan
      2027): on an institutional node this is the only way, and only for them.

    When none holds, `why_not` says what is missing and how to get it."""
    from . import node_kind
    key = normalize(orcid) or ""
    person = registry().get(key)
    marked = person is not None and bool(person.trial_at) and not person.corrected_to
    if not node_kind.gives_field_passwords(environ) and not marked:
        # E.D., 1 Jan 2027: on an institutional node the door opens for the
        # TRIAL USERS only — a mark on a person, not a switch of the node
        return None, ("this node declares itself institutional, and an institutional node gives "
                      "no field passwords: people log in with ORCID here. A node that only "
                      "stands in for an institutional one (a test node without ORCID) gives "
                      "one to the people its manager marks as trial users (POST "
                      f"/v1/admin/people/{key}/trial), and to nobody else")
    if is_test_orcid(key) and test_people_allowed(environ):
        return "test", ""
    if marked:
        # the manager answered for this person, with a reason, and confirmed it
        return "trial", ""
    names = trusted_node_names()
    state = verification(person, trusted=names, linked_here=linked_here)
    if state == "orcid":
        return "orcid", ""
    if state == "attested":
        return "attested", ""
    if state == "corrected":
        return None, (f"{key} was corrected to {person.corrected_to} on this node: the field "
                      f"password goes to the right iD ({person.corrected_to})")
    if person is not None and person.unverified_at:
        return "declared", ""
    field = node_kind.kind(environ) == "field"
    first = (f"(1) ORCID here: {key} never logged in with ORCID on this node"
             + (" — and a field node never talks to ORCID, so on this node that way is closed."
                if field else
                ": the person logs in online with ORCID once, then the password can be given."))
    if person is None:
        second = (f"(2) attested by a trusted institutional node: {key} is not in this node's "
                  "register — import the institutional node's signed people package (People → "
                  "Import, POST /v1/admin/people-transfer/import), with that node on the trust list.")
    elif person.verified_by:
        second = (f"(2) attested by a trusted institutional node: {key} was attested by "
                  f"«{person.verified_by}», which is not on this node's trust list (any more) — put "
                  f"its key back (PUT /v1/admin/trusted-nodes/{person.verified_by}) or import a "
                  "package from a node that is.")
    else:
        second = (f"(2) attested by a trusted institutional node: no node on this node's trust "
                  f"list attests {key} — it arrived «to verify». The person logs in with ORCID "
                  "at the institutional node, and the reconciliation brings the attestation here "
                  "(POST /v1/admin/people/reconcile).")
    third = ("If you know who the person is and there is no network, you may still add them "
             "as not verified (PUT /v1/admin/people/{orcid} with {\"unverified\": true}): "
             "discouraged, never forbidden.").replace("{orcid}", key)
    return None, f"neither way holds for {key}. {first} {second} {third}"


# ── the command line: the same rule, for the scripts of the node ────────────

def _main(argv: List[str]) -> int:
    """`python -m app.people password-way <iD> [--linked]` → one JSON line,
    `{"orcid", "way", "why", "verification", "verified_by", "note"}`; exit 0
    when a field password may be given, 4 when not, 2 when the iD is not one.
    Reads the register where the server would (`EM_PEOPLE_DIR`, `EM_ACL_DIR`,
    `EM_SNAPSHOT_DIR`): inside the server's container it reads the real one."""
    if len(argv) < 2 or argv[0] != "password-way":
        print("usage: python -m app.people password-way <iD> [--linked]", file=sys.stderr)
        return 2
    key = normalize(argv[1])
    if not key or not check_digit_ok(key):
        print(json.dumps({"orcid": argv[1], "way": None, "why": "not an ORCID iD (check digit)"}))
        return 2
    if getattr(PEOPLE_STORE, "root", None) is None:
        print(json.dumps({"orcid": key, "way": None, "why": (
            "this process sees no register (EM_PEOPLE_DIR, EM_ACL_DIR or EM_SNAPSHOT_DIR): "
            "the second way is read from the node's register")}))
        return 5
    way, why = password_way(key, linked_here="--linked" in argv[2:])
    person = registry().get(key)
    state = verification(person, linked_here="--linked" in argv[2:])
    print(json.dumps({"orcid": key, "way": way, "why": why, "verification": state,
                      "verified_by": person.verified_by if person else None,
                      "note": UNVERIFIED_NOTE if way == "declared" else ""},
                     ensure_ascii=False))
    return 0 if way else 4


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv[1:]))
