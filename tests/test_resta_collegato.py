"""«Resta collegato su questo computer» (1 gen 2027, MICRO-angolo-6).

Decisione di E.D. del 1 gennaio 2027, 13:55: «mi sto deloggando su una
macchina con un browser che sto usando io». Misurato prima su Keycloak
24.0.4: il realm non dichiarava niente sulle sessioni (30 minuti senza
attività, 10 ore al massimo, «Remember me» spento, cookie di sessione del
browser); la casella, accesa, non passava per ORCID; `reset-password` non
chiudeva le sessioni aperte.

Queste prove guardano i pezzi che vivono nel repository: il realm, il jar e le
sue sorgenti, la pila e OpenShift che lo caricano, il piano del passo
ripetibile, la carta e `/v1/auth-config`, le sessioni chiuse da una password
nuova o da una persona tolta, la casella sulla porta della console (in Chrome
senza testa). La prova su un Keycloak vero è `dev-stack/smoke_resta_collegato.py`.

MICRO «l'autenticatore in Java» (1 gen 2027): il jar non è più JavaScript ma
Java, e la pila e OpenShift non accendono più `--features=scripts`. Sono
cambiate qui soltanto le prove che guardavano dentro il jar o quella funzione,
e il realm finto, che risponde come 24.0.4 col jar in Java (`providerId` in
chiaro); tutto il resto è com'era. Le prove nuove sono in
`tests/test_l_autenticatore_in_java.py`.
"""

from __future__ import annotations

import html
import io
import json
import pathlib
import re
import sys
import zipfile

import pytest

from app import keycloak_admin
from app import stay_logged_in as stay

REPO = pathlib.Path(__file__).resolve().parent.parent
REALM = REPO / "dev-stack" / "keycloak" / "realm-em-dev.json"
PROVIDERS = REPO / "dev-stack" / "keycloak" / "providers"


def _realm():
    return json.loads(REALM.read_text(encoding="utf-8"))


# ═══ il realm ════════════════════════════════════════════════════════════════

def test_IL_REALM_PORTA_LA_CASELLA_E_QUATTORDICI_GIORNI():
    r = _realm()
    assert r["rememberMe"] is True
    assert r["ssoSessionIdleTimeoutRememberMe"] == 14 * 86400
    assert r["ssoSessionMaxLifespanRememberMe"] == 14 * 86400
    assert stay.DAYS == 14


def test_SENZA_LA_SPUNTA_TUTTO_COME_PRIMA():
    """La sessione normale resta quella di fabbrica (non dichiarata), e i
    gettoni durano quanto prima: si allunga solo la sessione con la spunta."""
    r = _realm()
    for key in ("ssoSessionIdleTimeout", "ssoSessionMaxLifespan"):
        assert key not in r, f"{key}: la sessione senza spunta resta quella di fabbrica"
    assert r["accessTokenLifespan"] == 3600
    life = {c["clientId"]: c.get("attributes", {}).get("access.token.lifespan")
            for c in r["clients"]}
    assert life["em-console"] == "900"
    assert life["em-tools"] == "900"
    assert life["stratifield-breve"] == "60"


def test_LE_PAROLE_DELLA_CASELLA_IN_ITALIANO_E_IN_INGLESE():
    texts = _realm()["localizationTexts"]
    assert texts["it"]["rememberMe"] == stay.LABELS["it"]
    assert texts["en"]["rememberMe"] == stay.LABELS["en"]
    assert stay.LABELS["it"].startswith("Resta collegato su questo computer")
    assert "solo su un computer tuo" in stay.LABELS["it"]
    assert stay.LABELS["en"].startswith("Stay logged in on this computer")
    # un apostrofo in un testo del realm va raddoppiato (MessageFormat)
    assert "'" not in stay.LABELS["it"] + stay.LABELS["en"]


def test_IL_FLUSSO_DOPO_ORCID_NON_STA_NEL_REALM():
    """Misurato: importato senza il jar, quel flusso rompe l'accesso con ORCID
    (`IDENTITY_PROVIDER_POST_LOGIN_ERROR`). Lo aggancia il passo ripetibile."""
    r = _realm()
    assert stay.FLOW_ALIAS not in [f["alias"] for f in r["authenticationFlows"]]
    for idp in r["identityProviders"]:
        assert not idp.get("postBrokerLoginFlowAlias")
    assert stay.PROVIDER not in REALM.read_text(encoding="utf-8")


# ═══ il jar ══════════════════════════════════════════════════════════════════

def _builder():
    sys.path.insert(0, str(PROVIDERS))
    try:
        import build_em_remember  # noqa: WPS433
        return build_em_remember
    finally:
        sys.path.pop(0)


def test_IL_JAR_E_LA_COPIA_DELLE_SUE_SORGENTI():
    # senza Java: le impronte delle sorgenti dentro il jar. La costruzione byte
    # per byte, che chiede Docker, è in test_l_autenticatore_in_java.py
    assert _builder().check()


def test_IL_JAR_FA_UNA_COSA_SOLA():
    z = zipfile.ZipFile(io.BytesIO((PROVIDERS / "em-remember.jar").read_bytes()))
    assert [n for n in z.namelist() if n.endswith(".class")] == [
        "org/stratigraph/keycloak/EmRememberAuthenticator.class",
        "org/stratigraph/keycloak/EmRememberAuthenticatorFactory.class"]
    src = PROVIDERS / "em-remember" / "org" / "stratigraph" / "keycloak"
    java = (src / "EmRememberAuthenticator.java").read_text(encoding="utf-8")
    factory = (src / "EmRememberAuthenticatorFactory.java").read_text(encoding="utf-8")
    assert f'ID = "{stay.PROVIDER}"' in factory
    assert f'"client_request_param_{stay.PARAM}"' in java
    assert 'REMEMBER_ME = "remember_me"' in java
    assert "session.setAuthNote(REMEMBER_ME, \"true\")" in java
    assert "context.getRealm().isRememberMe()" in java
    assert "context.success()" in java
    assert "getUser" not in java and "failure" not in java, "non decide chi entra"


def test_LA_PILA_E_OPENSHIFT_CARICANO_IL_JAR():
    compose = (REPO / "dev-stack" / "docker-compose.dev.yml").read_text()
    assert "- --features=scripts" not in compose, "Java: nessuna funzione d'anteprima"
    assert ("./keycloak/providers/em-remember.jar:/opt/keycloak/providers/em-remember.jar:ro"
            in compose)
    kc = (REPO / "deploy" / "openshift" / "components" / "keycloak-nostro"
          / "keycloak.yaml").read_text()
    assert "--features=scripts" not in kc
    assert "stratigraph-kc-providers" in kc and "optional: true" in kc
    # un subPath con il ConfigMap assente diventa una cartella col nome del jar
    assert "subPath: em-remember.jar" not in kc


# ═══ il passo ripetibile: il piano ═══════════════════════════════════════════

def _state(**over):
    base = {"realm": {"rememberMe": False, "ssoSessionIdleTimeoutRememberMe": 0,
                      "ssoSessionMaxLifespanRememberMe": 0, "ssoSessionMaxLifespan": 36000},
            "texts": {"it": {}, "en": {}}, "provider": True, "flow": False, "flow_steps": [],
            "idp": {"alias": "orcid"}, "idp_alias": "orcid"}
    base.update(over)
    return base


def _done_state():
    return _state(realm={"rememberMe": True, "ssoSessionIdleTimeoutRememberMe": 1209600,
                         "ssoSessionMaxLifespanRememberMe": 1209600},
                  texts={loc: {"rememberMe": v} for loc, v in stay.LABELS.items()},
                  flow=True, flow_steps=[stay.PROVIDER],
                  idp={"alias": "orcid", "postBrokerLoginFlowAlias": stay.FLOW_ALIAS})


def test_IL_PIANO_SU_UN_REALM_DI_FABBRICA():
    p = stay.plan(_state())
    what = [c["what"] for c in p["changes"]]
    assert what == ["realm", "label", "label", "flow", "idp-attach"]
    assert p["changes"][0]["set"] == {"rememberMe": True,
                                      "ssoSessionIdleTimeoutRememberMe": 1209600,
                                      "ssoSessionMaxLifespanRememberMe": 1209600}
    assert p["notes"] == []


def test_IL_PIANO_DUE_VOLTE_NON_CAMBIA_NIENTE():
    assert stay.plan(_done_state()) == {"changes": [], "notes": []}


def test_I_GIORNI_SI_SCELGONO():
    p = stay.plan(_done_state(), days=30)
    assert p["changes"][0]["set"]["ssoSessionMaxLifespanRememberMe"] == 30 * 86400


def test_SENZA_IL_JAR_LA_CASELLA_VALE_PER_LA_PASSWORD_E_SI_DICE():
    p = stay.plan(_state(provider=False))
    assert [c["what"] for c in p["changes"]] == ["realm", "label", "label"]
    assert any("no preview feature" in n for n in p["notes"])


def test_AGGANCIATO_SENZA_IL_JAR_SI_STACCA():
    """L'accesso con ORCID viene prima del ricordo."""
    p = stay.plan(_state(provider=False,
                         idp={"alias": "orcid", "postBrokerLoginFlowAlias": stay.FLOW_ALIAS}))
    assert {"what": "idp-detach", "alias": "orcid"} in p["changes"]


def test_UN_FLUSSO_ALTRUI_RESTA_DOVE_STA():
    p = stay.plan(_state(idp={"alias": "orcid", "postBrokerLoginFlowAlias": "della casa"}))
    assert "idp-attach" not in [c["what"] for c in p["changes"]]
    assert any("della casa" in n for n in p["notes"])


def test_SENZA_ORCID_NEL_REALM():
    p = stay.plan(_state(idp=None))
    assert [c["what"] for c in p["changes"]] == ["realm", "label", "label"]
    assert any("password page only" in n for n in p["notes"])


def test_IL_PASSO_SPENTO_SI_ACCENDE():
    p = stay.plan(_state(flow=True, flow_steps=["ONRXE2LQ"],
                         idp={"alias": "orcid", "postBrokerLoginFlowAlias": stay.FLOW_ALIAS}))
    assert [c["what"] for c in p["changes"]][-1] == "flow-step"


def test_IL_PASSO_SI_RICONOSCE_COME_LO_SCRIVE_KEYCLOAK():
    """Misurato su 24.0.4. Il passo in Java: `providerId` in chiaro. Quello in
    JavaScript della prima versione: nome in base32 in `providerId`, in chiaro
    in `authenticationConfig`."""
    assert stay.is_our_step({"providerId": stay.PROVIDER})
    assert not stay.is_our_step({"providerId": "ONRXE2LQOQWWK3JNOJSW2ZLNMJSXELTKOM"})
    assert stay.is_old_script_step({"providerId": "ONRXE2LQOQWWK3JNOJSW2ZLNMJSXELTKOM"})
    assert stay.is_old_script_step({"providerId": "x",
                                    "authenticationConfig": stay.OLD_SCRIPT_PROVIDER})
    assert not stay.is_our_step({"providerId": "auth-cookie"})
    assert not stay.is_old_script_step({"providerId": "auth-cookie"})
    assert not stay.is_old_script_step({"providerId": "!!"})


# ═══ il passo ripetibile: farlo ══════════════════════════════════════════════

class _FintoRealm:
    """Un realm finto: registra le chiamate e risponde come 24.0.4."""

    def __init__(self):
        self.calls = []
        self.orcid_idp = "orcid"
        self.steps = []

    def _api(self, method, path, body=None, *, text=None):
        self.calls.append((method, path, body if text is None else text))
        if method == "GET" and path.endswith("/executions"):
            return 200, list(self.steps)
        if method == "POST" and path.endswith("/executions/execution"):
            self.steps.append({"id": "e1", "requirement": "DISABLED",
                               "providerId": stay.PROVIDER})
            return 201, None
        if method == "PUT" and path.endswith("/executions"):
            self.steps[0]["requirement"] = body["requirement"]
            return 202, None
        if method == "GET" and "/identity-provider/" in path:
            return 200, {"alias": "orcid", "config": {"clientId": "x"}}
        if method == "POST" and path == "/authentication/flows":
            return 201, None
        return 204, None


def test_FARLO_NON_TOCCA_PERSONE_NE_PASSWORD():
    kc = _FintoRealm()
    done = stay.apply(kc, stay.plan(_state())["changes"])
    assert len(done) == 5
    paths = [p for _, p, _ in kc.calls]
    assert not [p for p in paths if "/users" in p or "/sessions" in p or "credential" in p]
    assert ("PUT", "/localization/it/rememberMe", stay.LABELS["it"]) in kc.calls
    assert kc.steps[0]["requirement"] == "REQUIRED", "il passo nasce spento: si accende"
    attach = [b for m, p, b in kc.calls if m == "PUT" and "/identity-provider/" in p]
    assert attach[0]["postBrokerLoginFlowAlias"] == stay.FLOW_ALIAS
    assert attach[0]["config"] == {"clientId": "x"}, "il resto del fornitore resta com'era"


def test_STACCARE_LASCIA_IL_FORNITORE_COM_ERA():
    kc = _FintoRealm()
    stay.apply(kc, [{"what": "idp-detach", "alias": "orcid"}])
    put = [b for m, p, b in kc.calls if m == "PUT"][0]
    assert put["postBrokerLoginFlowAlias"] == "" and put["config"] == {"clientId": "x"}


# ═══ la carta ════════════════════════════════════════════════════════════════

def test_LA_CARTA_DICE_I_GIORNI_E_ORCID():
    assert stay.read_card(_state()) == {"remember_days": 0, "remember_orcid": False}
    assert stay.read_card(_done_state()) == {"remember_days": 14, "remember_orcid": True}
    half = _done_state()
    half["provider"] = False
    assert stay.read_card(half) == {"remember_days": 14, "remember_orcid": False}


def test_SENZA_LE_CHIAVI_DEL_REALM_IL_NODO_NON_PROMETTE():
    assert stay.card({}) == {"remember_days": None, "remember_orcid": None}


def test_LA_CARTA_LEGGE_IL_REALM_AL_PIU_OGNI_CINQUE_MINUTI(monkeypatch):
    stay.forget()
    seen = []
    monkeypatch.setattr(stay, "look", lambda kc: seen.append(1) or _done_state())
    env = {"EM_KC_ADMIN_URL": "http://kc.invalid", "EM_KC_REALM": "r",
           "EM_KC_ADMIN_USER": "a", "EM_KC_ADMIN_PASSWORD": "b"}
    assert stay.card(env, now=1000.0)["remember_days"] == 14
    assert stay.card(env, now=1200.0)["remember_days"] == 14
    assert len(seen) == 1
    stay.card(env, now=1400.0)
    assert len(seen) == 2

    def broken(kc):
        raise keycloak_admin.KeycloakError("no")
    stay.forget()
    monkeypatch.setattr(stay, "look", broken)
    assert stay.card(env, now=0.0) == {"remember_days": None, "remember_orcid": None}
    stay.forget()


def test_LA_CARTA_E_LA_PORTA_LO_DICONO(monkeypatch):
    from fastapi.testclient import TestClient
    from app import main as main_module
    monkeypatch.setattr(stay, "card", lambda *a, **k: {"remember_days": 14,
                                                       "remember_orcid": True})
    card = TestClient(main_module.app).get("/v1/node").json()
    assert card["sign_in"]["remember_days"] == 14
    assert card["sign_in"]["remember_orcid"] is True
    assert main_module._remember_for_doors("http://realm/realms/em") == {
        "remember_days": 14, "remember_param": "em_remember"}
    monkeypatch.setattr(stay, "card", lambda *a, **k: {"remember_days": 14,
                                                       "remember_orcid": False})
    assert main_module._remember_for_doors("http://realm/realms/em")["remember_param"] == ""
    assert main_module._remember_for_doors("") == {"remember_days": None,
                                                   "remember_param": ""}


def test_LA_RICEVUTA_DEL_GEMELLAGGIO_NON_CAMBIA():
    """Il ricordo è del realm di questo nodo: non viaggia nella ricevuta."""
    from app import field_entry
    assert "remember_days" not in field_entry.declaration({})


# ═══ le sessioni si chiudono ═════════════════════════════════════════════════

class _Risposta:
    def __init__(self, status, payload=None):
        self.status = status
        self._raw = json.dumps(payload).encode() if payload is not None else b""

    def read(self):
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _kc(answers):
    calls = []

    def opener(req, timeout=0):
        path = req.full_url.split("/admin/realms/r", 1)[-1]
        calls.append((req.get_method(), path))
        if "openid-connect/token" in req.full_url:
            return _Risposta(200, {"access_token": "t"})
        for (method, tail), status in answers.items():
            if req.get_method() == method and path.endswith(tail):
                return _Risposta(status, {"id": "u1", "username": "x", "enabled": True}
                                 if method == "GET" else None)
        return _Risposta(204)
    env = {"EM_KC_ADMIN_URL": "http://kc", "EM_KC_REALM": "r",
           "EM_KC_ADMIN_USER": "a", "EM_KC_ADMIN_PASSWORD": "b"}
    return keycloak_admin.KeycloakAdmin(env, opener=opener), calls


def test_UNA_PASSWORD_NUOVA_CHIUDE_TUTTE_LE_SESSIONI():
    kc, calls = _kc({})
    kc.set_password("u1", "una-nuova", temporary=False)
    assert ("PUT", "/users/u1/reset-password") in calls
    assert calls[-1] == ("POST", "/users/u1/logout")


def test_SE_LA_CHIUSURA_NON_RIESCE_SI_DICE_CHE_LA_PASSWORD_C_E():
    kc, _ = _kc({("POST", "/logout"): 500})
    with pytest.raises(keycloak_admin.KeycloakError) as err:
        kc.set_password("u1", "una-nuova")
    assert "the password is set" in str(err.value)


def test_UNA_PERSONA_TOLTA_NON_RESTA_DENTRO(monkeypatch):
    kc, calls = _kc({})
    monkeypatch.setattr(kc, "user", lambda orcid: {"id": "u1", "username": orcid})
    kc.set_enabled("0000-0002-1825-0097", False)
    assert calls[-1] == ("POST", "/users/u1/logout")
    calls.clear()
    kc.set_enabled("0000-0002-1825-0097", True)
    assert ("POST", "/users/u1/logout") not in calls


def test_UNA_PASSWORD_TOLTA_CHIUDE_LE_SESSIONI(monkeypatch):
    kc, calls = _kc({})
    monkeypatch.setattr(kc, "_api", lambda m, p, body=None, **k: (
        calls.append((m, p)) or (200, [{"type": "password", "id": "c1"}])
        if m == "GET" else (calls.append((m, p)) or (204, None))))
    assert kc.remove_password("u1") == 1
    assert calls[-1] == ("POST", "/users/u1/logout")


# ═══ la porta della console, in Chrome senza testa ═══════════════════════════

from pagina_vera import dom, needs_chrome, server  # noqa: E402

_TOPPA = '''
from starlette.responses import JSONResponse as _J

@m.app.middleware("http")
async def _porta_di_prova(request, call_next):
    p = request.url.path
    if p.endswith("/v1/auth-config"):
        mode = request.cookies.get("modo", "on")
        base = str(request.base_url).rstrip("/")
        return _J({"issuer": "http://realm.invalid/realms/em", "client_id": "em-console",
                   "redirect_uri": "", "authorization_endpoint": base + "/__prova__/realm.html",
                   "token_endpoint": "", "end_session_endpoint": "", "scope": "openid",
                   "enforcing": True, "orcid_idp": "orcid", "orcid_idp_ready": True,
                   "orcid_idp_why": "", "node_name": "", "native_client_id": "",
                   "field_password": False, "field_sign_in": False, "password_min_length": 8,
                   "remember_days": 14, "remember_param": "" if mode == "none" else "em_remember"})
    if p.endswith("/v1/admin/whoami"):
        return _J({"detail": "no token"}, status_code=401)
    return await call_next(request)
'''

_GUARDA = """<!doctype html><html><body><pre id="out">in attesa</pre>
<iframe id="f" style="width:420px;height:900px"></iframe>
<script>
const [lang, mode] = (location.hash.slice(1) || "it-off").split("-");
sessionStorage.setItem("sg.console.silent-tried", "1");
localStorage.setItem("sg.locale.v1", lang);
document.cookie = "modo=" + (mode === "none" ? "none" : "on") + "; path=/";
const f = document.getElementById("f"), out = document.getElementById("out");
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
let seen = {};
window.arrived = (query) => {
  seen.query = query;
  out.textContent = JSON.stringify(seen);
};
f.addEventListener("load", async () => {
  await wait(2000);
  const d = f.contentDocument, box = d.getElementById("porta-remember");
  seen.box = !!box;
  if (box) {
    seen.checked = box.checked;
    seen.words = box.closest(".porta-remember").textContent;
    if (mode === "on") box.click();
  }
  d.getElementById("porta-signin").click();
  await wait(1500);
  if (!seen.query) out.textContent = JSON.stringify(seen);
}, { once: true });
f.src = "/home/";
</script></body></html>"""

_REALM = """<!doctype html><html><body><script>
parent.arrived(location.search);
</script></body></html>"""


@pytest.fixture(scope="module")
def porta(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("resta")
    with server(tmp, patch=_TOPPA, pages={"guarda.html": _GUARDA,
                                          "realm.html": _REALM}) as base:
        yield base


def _guarda(base, hash_):
    page = dom(f"{base}/__prova__/guarda.html#{hash_}", budget_ms=9000)
    found = re.search(r'<pre id="out">(.*?)</pre>', page, re.S)
    assert found and found.group(1).startswith("{"), page[:1500]
    return json.loads(html.unescape(found.group(1)))


@needs_chrome
@pytest.mark.parametrize("lang", ["it", "en"])
def test_LA_CASELLA_SULLA_PORTA_E_VUOTA_E_SPUNTATA_VIAGGIA(porta, lang):
    off = _guarda(porta, f"{lang}-off")
    assert off["box"] is True and off["checked"] is False, "vuota di fabbrica"
    words = {"it": ("Resta collegato su questo computer", "Spuntala solo su un computer tuo",
                    "14 giorni"),
             "en": ("Stay logged in on this computer", "Tick it only on a computer of your own",
                    "14 days")}[lang]
    for w in words:
        assert w in off["words"]
    assert "kc_idp_hint=orcid" in off["query"]
    assert "em_remember" not in off["query"], "vuota: niente parametro"
    on = _guarda(porta, f"{lang}-on")
    assert "em_remember=1" in on["query"] and "kc_idp_hint=orcid" in on["query"]


@needs_chrome
def test_SENZA_ORCID_CHE_LA_PORTI_LA_CASELLA_NON_C_E(porta):
    none = _guarda(porta, "it-none")
    assert none["box"] is False
    assert "em_remember" not in none["query"]
