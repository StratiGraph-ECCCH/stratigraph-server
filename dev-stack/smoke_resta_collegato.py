#!/usr/bin/env python3
"""«Resta collegato su questo computer», provato su un Keycloak vero e usa-e-getta.

MICRO-angolo-6, 1 gennaio 2027. Non tocca la pila: vuole un Keycloak 24.0.4
suo, con il jar e la funzione `scripts`, per esempio

    docker create --name kc-resta -p 127.0.0.1:18090:8080 \\
      -e KEYCLOAK_ADMIN=admin -e KEYCLOAK_ADMIN_PASSWORD=solo-per-prova \\
      quay.io/keycloak/keycloak:24.0.4 start-dev --http-port=8080 --features=scripts
    docker cp dev-stack/keycloak/providers/em-remember.jar kc-resta:/opt/keycloak/providers/
    docker start kc-resta
    SMOKE_KC=http://127.0.0.1:18090 SMOKE_KC_ADMIN_PASSWORD=solo-per-prova \\
      .venv/bin/python dev-stack/smoke_resta_collegato.py
    docker rm -f kc-resta

Crea due realm suoi (`prova-resta`, e `finto-orcid` che fa la parte di
ORCID), porta l'impostazione con `app.stay_logged_in` come su un nodo già
montato, e guarda:

1. con la spunta, browser chiuso e riaperto dopo la fine di una sessione
   normale: si rientra senza password (`prompt=none`, quello che EMStudio fa
   all'apertura); senza la spunta no. Con la password e con «ORCID»;
2. i gettoni d'accesso durano quanto prima (900 s su `em-console`);
3. uscire cancella il ricordo; una password cambiata dal nodo
   (`keycloak_admin.set_password`) e una persona tolta (`set_enabled(False)`)
   chiudono tutte le sessioni, anche le lunghe;
4. con `--chrome`, lo stesso punto 1 in un Chrome vero: profilo su disco,
   Chrome chiuso e riaperto.

L'orologio non si sposta (è quello della macchina, lo stesso della pila): si
accorcia la sessione NORMALE a 20 s di inattività e 40 s al massimo, e si
aspettano 50 s. Passati quelli, una sessione normale è finita come lo sarebbe
dopo una notte; quella lunga ne ha ancora quattordici giorni. Alla fine i due
realm si tolgono.
"""

from __future__ import annotations

import argparse
import base64
import warnings
import hashlib
import html
import http.server
import json
import os
import pathlib
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse

import httpx

REPO = pathlib.Path(__file__).resolve().parent.parent
warnings.filterwarnings("ignore", category=DeprecationWarning, module="websockets")
warnings.filterwarnings("ignore", message="connect\\(\\) must be used")
sys.path.insert(0, str(REPO))

R, F = "prova-resta", "finto-orcid"
NORMAL_IDLE, NORMAL_MAX, WAIT = 20, 40, 50
failures: list[str] = []


def check(what: str, ok: bool, seen: object = "") -> None:
    print(f"  {'ok  ' if ok else 'FAIL'} {what}" + (f"  ({seen})" if seen != "" else ""))
    if not ok:
        failures.append(what)


# ── il ritorno: una pagina locale che registra il codice ─────────────────────

class _Back(http.server.BaseHTTPRequestHandler):
    seen: list[dict] = []

    def do_GET(self):  # noqa: N802
        url = urllib.parse.urlparse(self.path)
        if url.path == "/cb":
            # solo il ritorno: Chrome chiede anche /favicon.ico, e quella
            # richiesta, contata, copriva il codice appena arrivato
            q = urllib.parse.parse_qs(url.query)
            _Back.seen.append({k: v[0] for k, v in q.items()})
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(b"<html><body>back</body></html>")

    def log_message(self, *a):
        pass


def start_back() -> str:
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Back)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{srv.server_address[1]}/cb"


# ── il realm di prova ────────────────────────────────────────────────────────

def admin(kc: str, password: str) -> httpx.Client:
    t = httpx.post(f"{kc}/realms/master/protocol/openid-connect/token",
                   data={"grant_type": "password", "client_id": "admin-cli",
                         "username": os.environ.get("SMOKE_KC_ADMIN_USER", "admin"),
                         "password": password}).json()["access_token"]
    return httpx.Client(base_url=f"{kc}/admin/realms", timeout=30,
                        headers={"Authorization": f"Bearer {t}"})


def setup(a: httpx.Client, kc: str, inner: str, cb: str) -> None:
    for name in (R, F):
        a.delete(f"/{name}")
    a.post("", json={"realm": F, "enabled": True, "sslRequired": "none"}).raise_for_status()
    a.post(f"/{F}/clients", json={
        "clientId": "kc-broker", "publicClient": False, "secret": "solo-per-prova",
        "redirectUris": [f"{kc}/realms/{R}/broker/orcid/endpoint"]}).raise_for_status()
    a.post(f"/{F}/users", json={
        "username": "ricercatrice", "enabled": True, "email": "r@example.org",
        "emailVerified": True, "firstName": "Rita", "lastName": "Prova",
        "credentials": [{"type": "password", "value": "orcid-di-prova", "temporary": False}]
    }).raise_for_status()
    # la sessione NORMALE corta: l'orologio in scala (vedi la testa)
    a.post("", json={"realm": R, "enabled": True, "sslRequired": "none",
                     "ssoSessionIdleTimeout": NORMAL_IDLE,
                     "ssoSessionMaxLifespan": NORMAL_MAX,
                     "internationalizationEnabled": True, "supportedLocales": ["it", "en"],
                     "defaultLocale": "it"}).raise_for_status()
    a.post(f"/{R}/clients", json={
        "clientId": "em-console", "publicClient": True, "standardFlowEnabled": True,
        "redirectUris": [cb], "attributes": {"pkce.code.challenge.method": "S256",
                                             "access.token.lifespan": "900"}}).raise_for_status()
    a.post(f"/{R}/users", json={
        "username": "campo", "enabled": True, "email": "c@example.org", "emailVerified": True,
        "firstName": "Carla", "lastName": "Campo",
        "credentials": [{"type": "password", "value": "campo-di-prova", "temporary": False}]
    }).raise_for_status()
    a.post(f"/{R}/identity-provider/instances", json={
        "alias": "orcid", "providerId": "oidc", "enabled": True, "trustEmail": True,
        "config": {"authorizationUrl": f"{kc}/realms/{F}/protocol/openid-connect/auth",
                   "tokenUrl": f"{inner}/realms/{F}/protocol/openid-connect/token",
                   "clientId": "kc-broker", "clientSecret": "solo-per-prova",
                   "clientAuthMethod": "client_secret_post", "defaultScope": "openid",
                   "syncMode": "IMPORT", "validateSignature": "false",
                   "disableUserInfo": "true"}}).raise_for_status()


# ── un browser fatto di cookie ───────────────────────────────────────────────

def pkce():
    v = secrets.token_urlsafe(32)
    return v, base64.urlsafe_b64encode(hashlib.sha256(v.encode()).digest()).rstrip(b"=").decode()


def auth_url(kc, cb, challenge, extra=None):
    q = {"response_type": "code", "client_id": "em-console", "redirect_uri": cb,
         "scope": "openid", "state": "s", "code_challenge": challenge,
         "code_challenge_method": "S256"}
    q.update(extra or {})
    return f"{kc}/realms/{R}/protocol/openid-connect/auth?" + urllib.parse.urlencode(q)


def form_action(page):
    m = re.search(r'<form[^>]*id="kc-form-login"[^>]*action="([^"]+)"', page) or \
        re.search(r'<form[^>]*action="([^"]+)"', page)
    return html.unescape(m.group(1))


def go(c, r, cb):
    while r.status_code in (301, 302, 303):
        loc = r.headers["location"]
        if loc.startswith(cb):
            return r, {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlparse(loc).query).items()}
        r = c.get(urllib.parse.urljoin(str(r.url), loc))
    return r, None


def sign_in(kc, cb, c, way, remember):
    v, ch = pkce()
    extra = {"kc_idp_hint": "orcid", **({"em_remember": "1"} if remember else {})} \
        if way == "orcid" else {}
    r, back = go(c, c.get(auth_url(kc, cb, ch, extra)), cb)
    if back is None:
        data = ({"username": "ricercatrice", "password": "orcid-di-prova"} if way == "orcid"
                else {"username": "campo", "password": "campo-di-prova"})
        if remember and way == "password":
            data["rememberMe"] = "on"
        r, back = go(c, c.post(form_action(r.text), data=data), cb)
    return httpx.post(f"{kc}/realms/{R}/protocol/openid-connect/token", data={
        "grant_type": "authorization_code", "client_id": "em-console", "code": back["code"],
        "redirect_uri": cb, "code_verifier": v}).json()


def silent(kc, cb, c):
    v, ch = pkce()
    r, back = go(c, c.get(auth_url(kc, cb, ch, {"prompt": "none"})), cb)
    if back is None:
        return f"page {r.status_code}"
    return "in" if "code" in back else back.get("error", "?")


def reopened(c):
    n = httpx.Client(follow_redirects=False, timeout=30)
    for ck in c.cookies.jar:
        if ck.expires is not None:
            n.cookies.jar.set_cookie(ck)
    return n


def browser():
    return httpx.Client(follow_redirects=False, timeout=30)


def sessions(a, username):
    u = a.get(f"/{R}/users", params={"username": username, "exact": "true"}).json()[0]
    return a.get(f"/{R}/users/{u['id']}/sessions").json(), u["id"]


# ── un Chrome vero ───────────────────────────────────────────────────────────

class Chrome:
    def __init__(self, binary, profile):
        from websockets.sync.client import connect
        self.port = _free_port()
        self.proc = subprocess.Popen(
            [binary, "--headless=new", "--no-first-run", "--no-default-browser-check",
             f"--user-data-dir={profile}", f"--remote-debugging-port={self.port}",
             "--lang=it-IT", "about:blank"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(100):
            try:
                pages = httpx.get(f"http://127.0.0.1:{self.port}/json/list").json()
                page = [p for p in pages if p.get("type") == "page"][0]
                break
            except Exception:  # noqa: BLE001
                time.sleep(0.1)
        self.ws = connect(page["webSocketDebuggerUrl"], max_size=None)
        self.n = 0

    def send(self, method, **params):
        self.n += 1
        self.ws.send(json.dumps({"id": self.n, "method": method, "params": params}))
        while True:
            msg = json.loads(self.ws.recv())
            if msg.get("id") == self.n:
                return msg.get("result", {})

    def js(self, expr):
        return self.send("Runtime.evaluate", expression=expr,
                         returnByValue=True).get("result", {}).get("value")

    def open(self, url, until, timeout=20):
        self.send("Page.navigate", url=url)
        t = time.time()
        while time.time() - t < timeout:
            time.sleep(0.3)
            try:
                if self.js(until):
                    return True
            except Exception:  # noqa: BLE001
                pass
        return False

    def close(self):
        try:
            browser_ws = httpx.get(f"http://127.0.0.1:{self.port}/json/version").json()
            from websockets.sync.client import connect
            with connect(browser_ws["webSocketDebuggerUrl"]) as b:
                b.send(json.dumps({"id": 1, "method": "Browser.close"}))
        except Exception:  # noqa: BLE001
            self.proc.terminate()
        self.proc.wait(timeout=20)


def _free_port():
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def chrome_round(binary, kc, cb, way, remember):
    """Accesso in un Chrome vero, Chrome chiuso, l'attesa, Chrome riaperto."""
    profile = tempfile.mkdtemp(prefix="resta-")
    try:
        c = Chrome(binary, profile)
        v, ch = pkce()
        extra = {"ui_locales": "it"}
        if way == "orcid":
            extra.update({"kc_idp_hint": "orcid", **({"em_remember": "1"} if remember else {})})
        c.open(auth_url(kc, cb, ch, extra), "!!document.querySelector('#kc-form-login')")
        label = c.js("(document.querySelector('#rememberMe')||{}).parentElement?.textContent?.trim()||''")
        user, pw = (("ricercatrice", "orcid-di-prova") if way == "orcid"
                    else ("campo", "campo-di-prova"))
        tick = ("document.querySelector('#rememberMe').checked=true;"
                if remember and way == "password" else "")
        before = len(_Back.seen)
        c.js(f"document.querySelector('#username').value={json.dumps(user)};"
             f"document.querySelector('#password').value={json.dumps(pw)};{tick}"
             "document.querySelector('#kc-form-login').submit();")
        t = time.time()
        while len(_Back.seen) == before and time.time() - t < 20:
            time.sleep(0.2)
        first = _Back.seen[-1] if len(_Back.seen) > before else {}
        c.close()
        time.sleep(WAIT)
        c = Chrome(binary, profile)
        v, ch = pkce()
        before = len(_Back.seen)
        c.send("Page.navigate", url=auth_url(kc, cb, ch, {"prompt": "none"}))
        t = time.time()
        while len(_Back.seen) == before and time.time() - t < 20:
            time.sleep(0.2)
        again = _Back.seen[-1] if len(_Back.seen) > before else {}
        c.close()
        return label, bool(first.get("code")), ("in" if again.get("code")
                                                 else again.get("error", "nothing came back"))
    finally:
        shutil.rmtree(profile, ignore_errors=True)


# ── il giro ──────────────────────────────────────────────────────────────────

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--chrome", action="store_true", help="also in a real Chrome")
    ap.add_argument("--keep", action="store_true", help="leave the two realms there")
    args = ap.parse_args()
    kc = os.environ.get("SMOKE_KC", "http://127.0.0.1:18090").rstrip("/")
    inner = os.environ.get("SMOKE_KC_INNER", "http://localhost:8080")
    password = os.environ.get("SMOKE_KC_ADMIN_PASSWORD", "")
    if not password:
        print("SMOKE_KC_ADMIN_PASSWORD: the throwaway Keycloak's admin password", file=sys.stderr)
        return 2
    cb = start_back()
    a = admin(kc, password)
    setup(a, kc, inner, cb)
    env = {"EM_KC_ADMIN_URL": kc, "EM_KC_REALM": R,
           "EM_KC_ADMIN_USER": os.environ.get("SMOKE_KC_ADMIN_USER", "admin"),
           "EM_KC_ADMIN_PASSWORD": password}
    from app import keycloak_admin, stay_logged_in as stay
    kca = keycloak_admin.KeycloakAdmin(env)
    try:
        print("1 · the repeatable step, on an existing realm")
        users_before = [u["id"] for u in a.get(f"/{R}/users").json()]
        p = stay.plan(stay.look(kca))
        stay.apply(kca, p["changes"])
        check("applied", not stay.plan(stay.look(kca))["changes"])
        check("people untouched", [u["id"] for u in a.get(f"/{R}/users").json()] == users_before)
        check("the card says 14 days and ORCID",
              stay.read_card(stay.look(kca)) == {"remember_days": 14, "remember_orcid": True},
              stay.read_card(stay.look(kca)))

        print(f"2 · sign in, close the browser, wait {WAIT} s (normal session: "
              f"{NORMAL_IDLE} s idle, {NORMAL_MAX} s at most), reopen")
        kept = {}
        for way in ("password", "orcid"):
            for remember in (True, False):
                c = browser()
                tok = sign_in(kc, cb, c, way, remember)
                # il gettone dura quanto prima, 900 s; Keycloak lo taglia alla
                # fine della sessione, qui accorciata a 40 s senza la spunta
                want = 900 if remember else min(900, NORMAL_MAX)
                check(f"{way}, box {'ticked' if remember else 'empty'}: access token as before "
                      f"({want} s)", tok.get("expires_in") == want, tok.get("expires_in"))
                kept[(way, remember)] = c
        time.sleep(WAIT)
        for (way, remember), c in kept.items():
            got = silent(kc, cb, reopened(c))
            check(f"{way}, box {'ticked' if remember else 'empty'}: reopened → "
                  f"{'in without a password' if remember else 'password asked'}",
                  got == ("in" if remember else "login_required"), got)

        print("3 · sign out, password changed, person removed")
        c = browser()
        sign_in(kc, cb, c, "password", True)
        url = (f"{kc}/realms/{R}/protocol/openid-connect/logout?"
               + urllib.parse.urlencode({"client_id": "em-console",
                                         "post_logout_redirect_uri": cb}))
        r = c.get(url)
        action = html.unescape(re.search(r'<form[^>]*action="([^"]+)"', r.text).group(1))
        fields = dict(re.findall(r'name="([^"]+)"\s+value="([^"]*)"', r.text))
        c.post(urllib.parse.urljoin(str(r.url), action), data={**fields, "confirmLogout": "x"})
        check("signed out: reopened → password asked", silent(kc, cb, reopened(c)) == "login_required")
        for orcid_way in ("password", "orcid"):
            c = browser()
            sign_in(kc, cb, c, orcid_way, True)
            name = "campo" if orcid_way == "password" else "ricercatrice"
            _, uid = sessions(a, name)
            kca.set_password(uid, "una-nuova-di-prova", temporary=False)
            check(f"new password set by the node ({orcid_way} session): reopened → "
                  "password asked", silent(kc, cb, reopened(c)) == "login_required")
            check(f"…and no session left for {name}", sessions(a, name)[0] == [])
        a.put(f"/{R}/users/{sessions(a, 'campo')[1]}/reset-password",
              json={"type": "password", "value": "campo-di-prova", "temporary": False})
        c = browser()
        sign_in(kc, cb, c, "password", True)
        kca.set_enabled("campo", False)
        check("person removed: no session left", sessions(a, "campo")[0] == [])
        kca.set_enabled("campo", True)
        check("person added back: the old long session stays closed",
              silent(kc, cb, reopened(c)) == "login_required")

        if args.chrome:
            sys.path.insert(0, str(REPO / "tests"))
            from pagina_vera import CHROME
            if not CHROME:
                check("Chrome found", False)
            else:
                print(f"4 · a real Chrome: profile on disk, Chrome closed, {WAIT} s, reopened")
                for way, remember in (("password", True), ("password", False),
                                      ("orcid", True), ("orcid", False)):
                    label, first, again = chrome_round(CHROME, kc, cb, way, remember)
                    if way == "password" and remember:
                        check("the box on the realm's page, in Italian",
                              label == stay.LABELS["it"], label)
                    check(f"Chrome, {way}, box {'ticked' if remember else 'empty'}: signed in",
                          first)
                    check(f"Chrome, {way}, box {'ticked' if remember else 'empty'}: "
                          f"reopened → {'in without a password' if remember else 'password asked'}",
                          again == ("in" if remember else "login_required"), again)
    finally:
        if not args.keep:
            for name in (R, F):
                a.delete(f"/{name}")
    print("FAILED: " + "; ".join(failures) if failures else "all good")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
