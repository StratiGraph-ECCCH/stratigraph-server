"""«Resta collegato su questo computer» — la sessione lunga, scelta da chi entra.

Decisione di E.D., 1 gennaio 2027, 13:55: «mi sto deloggando su una macchina
con un browser che sto usando io». MICRO-angolo-6.

## Com'era, misurato il 1 gennaio 2027 su Keycloak 24.0.4

Il realm non dichiarava niente sulle sessioni (solo `accessTokenLifespan`),
quindi valevano i valori di fabbrica: sessione di 30 minuti senza attività e
di 10 ore al massimo (`ssoSessionIdleTimeout` 1800, `ssoSessionMaxLifespan`
36000), «Remember me» spento. Il cookie della sessione (`KEYCLOAK_IDENTITY`)
era un cookie di sessione del browser: chiuso il browser, spariva, e il giorno
dopo si ripeteva la password.

## Come è adesso

* **La casella**, vuota di fabbrica, nella pagina d'accesso del realm
  («Resta collegato su questo computer — spuntala solo su un computer tuo»).
  Con la spunta la sessione dura `DAYS` giorni anche a browser chiuso
  (`ssoSessionIdleTimeoutRememberMe` e `ssoSessionMaxLifespanRememberMe`);
  senza, tutto come prima. I gettoni d'accesso durano quanto prima: si allunga
  solo la sessione del realm.
* **Chi entra con ORCID.** Keycloak 24 ignora la casella su quella strada
  (misurato: la sessione nasce corta anche con la casella spuntata, perché il
  pulsante del fornitore è un collegamento e non manda il modulo). La porta del
  nodo e EMStudio mettono la casella PRIMA di mandare a ORCID e la passano come
  `em_remember=1` (`PARAM`); un autenticatore di poche righe in Java
  (`dev-stack/keycloak/providers/em-remember.jar`, sorgenti accanto), nel
  flusso che il realm fa girare dopo ogni accesso con ORCID, la porta alla
  sessione. Keycloak lo carica da `/opt/keycloak/providers` senza nessuna
  funzione d'anteprima (MICRO «l'autenticatore in Java», 1 gen 2027: prima era
  JavaScript e chiedeva `--features=scripts`). Senza il
  parametro la sessione resta corta: nessuna durata lunga per tutti.
* **Uscire** («Esci dal nodo») cancella il ricordo su quel browser (lo fa il
  realm); **una password cambiata** o **una persona tolta** chiudono tutte le
  sue sessioni, anche le lunghe (`keycloak_admin.end_sessions`).

## Perché il flusso dopo ORCID NON sta nel file del realm

Misurato: un realm importato con quel flusso e senza il jar si importa bene, e
poi **rompe l'accesso con ORCID** (`IDENTITY_PROVIDER_POST_LOGIN_ERROR`). Il
file del realm porta solo le impostazioni sicure ovunque (la casella, i
giorni, le frasi); il flusso lo aggancia questo modulo, e soltanto dove
Keycloak ha caricato l'autenticatore. Se un giorno l'autenticatore manca e il
flusso è agganciato, `--apply` lo stacca: l'accesso con ORCID viene prima del
ricordo.

## Il passo ripetibile, per i nodi già montati

Un realm si importa una volta sola. Questo porta l'impostazione su un realm
che esiste, con l'API d'amministrazione, senza toccare persone né password:

    python -m app.stay_logged_in            # guarda e dice che cosa cambierebbe
    python -m app.stay_logged_in --apply    # lo fa
    python -m app.stay_logged_in --apply --days 14

Usa le credenziali del server (`EM_KC_ADMIN_URL`, `EM_KC_REALM` e il client di
servizio o l'amministratore, come `keycloak_admin`), che devono poter
cambiare il realm (`manage-realm`), non solo le persone.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import json
import sys
import threading
import time
import urllib.parse
from typing import Any, Dict, List, Optional

from . import keycloak_admin

#: quanto dura la sessione con la spunta (E.D., 1 gen 2027: quattordici giorni)
DAYS = 14
#: il parametro che la porta aggiunge alla richiesta quando la casella è spuntata
PARAM = "em_remember"
#: il flusso che il realm fa girare dopo ogni accesso con ORCID
FLOW_ALIAS = "em remember after orcid"
#: l'autenticatore del jar, come Keycloak lo chiama (`EmRememberAuthenticatorFactory.ID`)
PROVIDER = "em-remember"
#: il nome della prima versione, in JavaScript (angolo-6, 1 gen 2027): un passo
#: così in un flusso si toglie, perché senza `--features=scripts` Keycloak non
#: lo trova più e il flusso dopo ORCID si romperebbe
OLD_SCRIPT_PROVIDER = "script-em-remember.js"
#: l'etichetta della casella nella pagina del realm. Keycloak 24 ne disegna una
#: sola e la scappa: la riga «spuntala solo su un computer tuo» sta lì dentro
LABELS = {
    "it": "Resta collegato su questo computer — spuntala solo su un computer tuo",
    "en": "Stay logged in on this computer — tick it only on a computer of your own",
}
LABEL_KEY = "rememberMe"
DAY = 86400


# ── che cosa c'è ─────────────────────────────────────────────────────────────

def is_our_step(execution: Dict[str, Any]) -> bool:
    """Il passo del jar in un elenco di `…/executions`: `providerId` in chiaro
    (misurato su 24.0.4 col jar in Java). Nasce DISABLED anche lui: `apply` lo
    accende."""
    return execution.get("providerId") == PROVIDER


def is_old_script_step(execution: Dict[str, Any]) -> bool:
    """Il passo della prima versione in JavaScript.

    Misurato su 24.0.4: un autenticatore in JavaScript compare col nome
    codificato in base32 in `providerId` (`ONRXE2LQ…` = `script-em-remember.js`)
    e col nome in chiaro in `authenticationConfig`."""
    if OLD_SCRIPT_PROVIDER in (execution.get("providerId"),
                               execution.get("authenticationConfig")):
        return True
    raw = str(execution.get("providerId") or "")
    try:
        return base64.b32decode(raw + "=" * (-len(raw) % 8)).decode() == OLD_SCRIPT_PROVIDER
    except (binascii.Error, ValueError, UnicodeDecodeError):
        return False


def look(kc: keycloak_admin.KeycloakAdmin) -> Dict[str, Any]:
    """Legge dal realm quello che serve. Solo letture."""
    status, realm = kc._api("GET", "")
    if status != 200 or not isinstance(realm, dict):
        raise keycloak_admin.KeycloakError(
            f"reading the realm failed (HTTP {status}): the credentials need to see the realm",
            status)
    texts: Dict[str, Dict[str, str]] = {}
    for locale in LABELS:
        s, payload = kc._api("GET", f"/localization/{locale}")
        texts[locale] = payload if s == 200 and isinstance(payload, dict) else {}
    s, providers = kc._api("GET", "/authentication/authenticator-providers")
    provider = s == 200 and any(p.get("id") == PROVIDER for p in providers or [])
    s, flows = kc._api("GET", "/authentication/flows")
    flow = any(f.get("alias") == FLOW_ALIAS for f in (flows or [])) if s == 200 else False
    steps: List[str] = []
    old = False
    if flow:
        q = urllib.parse.quote(FLOW_ALIAS, safe="")
        s, ex = kc._api("GET", f"/authentication/flows/{q}/executions")
        ex = (ex or []) if s == 200 else []
        # il passo conta solo se è acceso (REQUIRED): spento è come assente
        steps = [PROVIDER if is_our_step(e) and e.get("requirement") == "REQUIRED"
                 else OLD_SCRIPT_PROVIDER if is_old_script_step(e)
                 else (e.get("providerId") or "") for e in ex]
        old = any(is_old_script_step(e) for e in ex)
    s, idp = kc._api("GET", f"/identity-provider/instances/{urllib.parse.quote(kc.orcid_idp)}")
    return {"realm": realm, "texts": texts, "provider": bool(provider), "flow": flow,
            "flow_steps": steps, "old_script_step": old, "idp": idp if s == 200 and isinstance(idp, dict) else None,
            "idp_alias": kc.orcid_idp}


# ── che cosa cambierebbe (puro) ──────────────────────────────────────────────

def plan(state: Dict[str, Any], days: int = DAYS) -> Dict[str, Any]:
    """Da quello che c'è a quello che serve. Funzione pura: niente rete.
    → `{"changes": [...], "notes": [...]}`; ogni cambio dice che cosa e perché."""
    realm = state.get("realm") or {}
    changes: List[Dict[str, Any]] = []
    notes: List[str] = []
    want = {"rememberMe": True,
            "ssoSessionIdleTimeoutRememberMe": days * DAY,
            "ssoSessionMaxLifespanRememberMe": days * DAY}
    differ = {k: v for k, v in want.items() if realm.get(k) != v}
    if differ:
        changes.append({"what": "realm", "set": differ,
                        "before": {k: realm.get(k) for k in differ}})
    for locale, label in LABELS.items():
        if (state.get("texts") or {}).get(locale, {}).get(LABEL_KEY) != label:
            changes.append({"what": "label", "locale": locale, "key": LABEL_KEY, "value": label})
    idp = state.get("idp")
    alias = state.get("idp_alias") or "orcid"
    ours = bool(idp) and idp.get("postBrokerLoginFlowAlias") == FLOW_ALIAS
    if idp is None:
        notes.append(f"no identity provider «{alias}» in this realm: the box works on the "
                     "password page only")
    elif not state.get("provider"):
        if ours:
            changes.append({"what": "idp-detach", "alias": alias})
            notes.append("the authenticator is not loaded and the ORCID provider pointed at it: "
                         "detached, because signing in with ORCID comes before remembering")
        notes.append(f"ORCID: the authenticator «{PROVIDER}» is not loaded in this Keycloak, so "
                     "the box does not travel through ORCID yet. Put "
                     "dev-stack/keycloak/providers/em-remember.jar in /opt/keycloak/providers "
                     "(no preview feature is needed), restart Keycloak, then run this again")
    else:
        if not state.get("flow"):
            changes.append({"what": "flow", "alias": FLOW_ALIAS})
        elif PROVIDER not in (state.get("flow_steps") or []) or state.get("old_script_step"):
            changes.append({"what": "flow-step", "alias": FLOW_ALIAS})
            if state.get("old_script_step"):
                notes.append("the flow still had the JavaScript step of the first version: "
                             "replaced by the Java one")
        other = (idp.get("postBrokerLoginFlowAlias") or "").strip()
        if other and other != FLOW_ALIAS:
            notes.append(f"the ORCID provider already runs another flow after sign-in («{other}»): "
                         "left as it is. Add the step «EM remember after ORCID» to that flow by "
                         "hand")
        elif not ours:
            changes.append({"what": "idp-attach", "alias": alias, "flow": FLOW_ALIAS})
    return {"changes": changes, "notes": notes}


# ── farlo ────────────────────────────────────────────────────────────────────

def _ok(status: int, what: str) -> None:
    # 202: la risposta di 24.0.4 al cambio d'obbligo di un passo (misurato)
    if status not in (200, 201, 202, 204):
        raise keycloak_admin.KeycloakError(f"{what} failed (HTTP {status})", status)


def apply(kc: keycloak_admin.KeycloakAdmin, changes: List[Dict[str, Any]]) -> List[str]:
    """Fa i cambi del piano. Tocca il realm, le sue frasi, un flusso e il
    fornitore ORCID: mai persone, mai password, mai sessioni."""
    done: List[str] = []
    for c in changes:
        if c["what"] == "realm":
            status, _ = kc._api("PUT", "", dict(c["set"]))
            _ok(status, "updating the realm's sessions")
            done.append("realm: " + ", ".join(f"{k}={v}" for k, v in c["set"].items()))
        elif c["what"] == "label":
            status, _ = kc._api("PUT", f"/localization/{c['locale']}/{c['key']}", text=c["value"])
            _ok(status, f"writing the {c['locale']} label")
            done.append(f"label {c['locale']}: {c['value']}")
        elif c["what"] in ("flow", "flow-step"):
            q = urllib.parse.quote(FLOW_ALIAS, safe="")
            if c["what"] == "flow":
                status, _ = kc._api("POST", "/authentication/flows", {
                    "alias": FLOW_ALIAS, "providerId": "basic-flow", "topLevel": True,
                    "builtIn": False,
                    "description": "Stay logged in on this computer, carried through ORCID "
                                   "(em_remember=1). StratiGraph, 1 Jan 2027"})
                _ok(status, "creating the flow")
            status, execs = kc._api("GET", f"/authentication/flows/{q}/executions")
            # la prima versione, in JavaScript: senza `--features=scripts`
            # Keycloak non la trova più, e un passo che manca rompe il flusso
            for e in [e for e in (execs or []) if is_old_script_step(e)]:
                status, _ = kc._api("DELETE", f"/authentication/executions/{e['id']}")
                _ok(status, "removing the JavaScript step of the first version")
                done.append("removed the JavaScript step of the first version")
            if not any(is_our_step(e) for e in (execs or [])):
                status, _ = kc._api("POST", f"/authentication/flows/{q}/executions/execution",
                                    {"provider": PROVIDER})
                _ok(status, "adding the step")
                status, execs = kc._api("GET", f"/authentication/flows/{q}/executions")
            mine = [e for e in (execs or []) if is_our_step(e)]
            if not mine:
                raise keycloak_admin.KeycloakError("the step was added and the realm does not "
                                                   "list it", 502)
            for e in mine:
                if e.get("requirement") != "REQUIRED":
                    status, _ = kc._api("PUT", f"/authentication/flows/{q}/executions",
                                        {**e, "requirement": "REQUIRED"})
                    _ok(status, "making the step required")
            done.append(f"flow «{FLOW_ALIAS}» with «{PROVIDER}»")
        elif c["what"] in ("idp-attach", "idp-detach"):
            path = f"/identity-provider/instances/{urllib.parse.quote(c['alias'])}"
            status, idp = kc._api("GET", path)
            _ok(status, "reading the ORCID provider")
            idp = dict(idp or {})
            idp["postBrokerLoginFlowAlias"] = FLOW_ALIAS if c["what"] == "idp-attach" else ""
            status, _ = kc._api("PUT", path, idp)
            _ok(status, "updating the ORCID provider")
            done.append(("ORCID provider now runs «%s» after sign-in" % FLOW_ALIAS)
                        if c["what"] == "idp-attach" else
                        "ORCID provider detached from the missing authenticator")
    return done


# ── la carta del nodo ────────────────────────────────────────────────────────

def read_card(state: Dict[str, Any]) -> Dict[str, Any]:
    """`remember_days` e `remember_orcid` da quello che il realm dice."""
    realm = state.get("realm") or {}
    if not realm.get("rememberMe"):
        days = 0
    else:
        longest = int(realm.get("ssoSessionMaxLifespanRememberMe") or 0) or \
            int(realm.get("ssoSessionMaxLifespan") or 0)
        days = longest // DAY
    idp = state.get("idp") or {}
    orcid = bool(days and state.get("provider") and state.get("flow")
                 and PROVIDER in (state.get("flow_steps") or [])
                 and idp.get("postBrokerLoginFlowAlias") == FLOW_ALIAS)
    return {"remember_days": days, "remember_orcid": orcid}


UNKNOWN = {"remember_days": None, "remember_orcid": None}
#: la carta è pubblica e letta spesso: il realm si legge al più ogni cinque
#: minuti, e un realm che non risponde ogni minuto
_FRESH, _STALE_FAILED = 300.0, 60.0
_cache: Dict[str, Any] = {}
_lock = threading.Lock()


def card(environ: Optional[Dict[str, str]] = None, *, now: Optional[float] = None) -> Dict[str, Any]:
    """Quello che il nodo dichiara. `None` quando non lo sa (il server non
    parla col realm come amministratore, o il realm non risponde): non si
    promette una casella che forse manca."""
    try:
        kc = keycloak_admin.admin(environ)
        if not kc.configured():
            return dict(UNKNOWN)
        key = f"{getattr(kc, 'base', '')}|{getattr(kc, 'realm', '')}"
    except Exception:  # noqa: BLE001 — la carta non si rompe per il realm
        return dict(UNKNOWN)
    t = time.monotonic() if now is None else now
    with _lock:
        hit = _cache.get(key)
        if hit and t - hit["at"] < (_FRESH if hit["ok"] else _STALE_FAILED):
            return dict(hit["value"])
    try:
        value, ok = read_card(look(kc)), True
    except Exception:  # noqa: BLE001 — un realm che non risponde dice molte cose
        value, ok = dict(UNKNOWN), False
    with _lock:
        _cache[key] = {"at": t, "ok": ok, "value": value}
    return dict(value)


def forget() -> None:
    """Dimentica la lettura (dopo `--apply`, e nelle prove)."""
    with _lock:
        _cache.clear()


# ── la riga di comando ───────────────────────────────────────────────────────

def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        prog="python -m app.stay_logged_in",
        description="Brings «Stay logged in on this computer» to an existing realm, without "
                    "touching people or passwords. Without --apply it only looks.")
    ap.add_argument("--apply", action="store_true", help="make the changes (default: only look)")
    ap.add_argument("--days", type=int, default=DAYS, help=f"how long (default {DAYS})")
    ap.add_argument("--json", action="store_true", help="answer in JSON")
    args = ap.parse_args(argv)
    if args.days < 1 or args.days > 365:
        print("--days: between 1 and 365", file=sys.stderr)
        return 2
    kc = keycloak_admin.admin()
    if not kc.configured():
        print("the server does not speak to Keycloak as an administrator: set EM_KC_ADMIN_URL, "
              "EM_KC_REALM and EM_KC_ADMIN_CLIENT_ID/SECRET or EM_KC_ADMIN_USER/PASSWORD",
              file=sys.stderr)
        return 2
    try:
        state = look(kc)
        p = plan(state, args.days)
        done = apply(kc, p["changes"]) if args.apply else []
        after = read_card(look(kc)) if args.apply else read_card(state)
    except keycloak_admin.KeycloakError as exc:
        print(f"Keycloak: {exc}", file=sys.stderr)
        return 1
    forget()
    out = {"realm": kc.realm, "applied": bool(args.apply), "changes": p["changes"],
           "done": done, "notes": p["notes"], "card": after}
    if args.json:
        print(json.dumps(out, indent=2, ensure_ascii=False))
        return 0
    print(f"realm {kc.realm} at {kc.base}")
    if not p["changes"]:
        print("nothing to change")
    for c in p["changes"]:
        verb = "done" if args.apply else "would change"
        print(f"  {verb}: {json.dumps(c, ensure_ascii=False)}")
    for n in p["notes"]:
        print(f"  note: {n}")
    print(f"the node's card says: remember_days={after['remember_days']}, "
          f"remember_orcid={after['remember_orcid']}")
    if not args.apply and p["changes"]:
        print("run again with --apply to make these changes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
