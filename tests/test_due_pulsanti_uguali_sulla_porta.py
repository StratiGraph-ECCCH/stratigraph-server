"""Due pulsanti uguali sulla porta del nodo (1 gennaio 2027, MICRO).

E.D., guardando la porta di un nodo senza ORCID: «non capisco qua che
differenza c'è tra Entra ed Accedi, mi crea un sacco di confusione». Il
modulo col nome aveva «Entra» (`porta-main`), e sotto la via del realm, senza
ORCID, ripiegava su «Accedi» nudo, anche lei `porta-main`: due pulsanti
identici con due sinonimi e nessuna riga che dicesse dove portano.

La decisione: «Entra» resta il pulsante grosso; la via del realm non si chiama
mai «Accedi» da sola, si chiama «Accedi con l'account del nodo», e dove c'è
il modulo col nome scende in fondo, accanto a «Incolla invece un token», con
un peso minore. Dove è l'unica via (nessun ORCID, nessun ingresso col nome)
resta il pulsante grosso, con la parola nuova. Con ORCID non cambia niente.

Le prove chiedono alla PAGINA vera, in Chrome senza testa (`pagina_vera.py`):
il server vero risponde a `/v1/auth-config` con la combinazione scelta dalla
pagina di prova (un cookie), e `/v1/admin/whoami` dice 401, così la console
disegna la porta. Nessun file della pagina è toccato.

Dal pomeriggio dello stesso giorno (MICRO-angolo-1, i tre verbi: «Accedi» è
del nodo, «Entra» della stanza, E.D. 25 dicembre) il pulsante del modulo dice
«Accedi» («Log in»): resta il solo grosso, e la via del realm tiene il suo
nome lungo, così le due restano diverse.
"""

from __future__ import annotations

import html
import json
import re

import pytest

from pagina_vera import REPO, dom, needs_chrome, server

CONSOLE = REPO / "app" / "node_admin" / "console.js"
I18N = REPO / "app" / "node_admin" / "i18n.js"
CSS = REPO / "app" / "node_admin" / "console.css"

#: il nodo risponde con la combinazione che la pagina di prova ha scritto nel
#: cookie `prova_porta`; chi chiede chi è riceve 401
_TOPPA = '''
import json as _json
from starlette.responses import JSONResponse as _J

_BASE = {"issuer": "http://realm.invalid/realms/em", "client_id": "em-console",
         "redirect_uri": "", "authorization_endpoint": "http://realm.invalid/realms/em/protocol/openid-connect/auth",
         "token_endpoint": "http://realm.invalid/realms/em/protocol/openid-connect/token",
         "end_session_endpoint": "", "scope": "openid", "enforcing": True,
         "orcid_idp": "orcid", "orcid_idp_ready": True, "orcid_idp_why": "",
         "node_name": "", "native_client_id": "", "field_password": True,
         "field_sign_in": False, "password_min_length": 4}
_COMBO = {
    "orcid":            {},
    "orcid-nome":       {"field_sign_in": True},
    "senza-orcid":      {"orcid_idp_ready": False},
    "senza-orcid-nome": {"orcid_idp_ready": False, "field_sign_in": True},
    "senza-alias-nome": {"orcid_idp": "", "orcid_idp_ready": None, "field_sign_in": True},
    "istituzionale":    {"orcid_idp_ready": False, "field_password": False},
}

@m.app.middleware("http")
async def _porta_di_prova(request, call_next):
    combo = request.cookies.get("prova_porta", "")
    if combo and request.url.path.endswith("/v1/auth-config"):
        return _J({**_BASE, **_COMBO[combo]})
    if combo and request.url.path.endswith("/v1/admin/whoami"):
        return _J({"detail": "no token"}, status_code=401)
    return await call_next(request)
'''

#: la pagina di prova: sceglie la combinazione e la lingua dall'hash, evita la
#: prova silenziosa (che porterebbe il browser al realm), apre la console in
#: un iframe e scrive che cosa vede sulla porta
_GUARDA = """<!doctype html><html><body><pre id="out">in attesa</pre>
<iframe id="f" style="width:420px;height:900px"></iframe>
<script>
const [combo, lang] = location.hash.slice(1).split(",");
document.cookie = "prova_porta=" + combo + "; path=/";
sessionStorage.setItem("sg.console.silent-tried", "1");
localStorage.setItem("sg.locale.v1", lang || "it");
const f = document.getElementById("f"), out = document.getElementById("out");
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
f.addEventListener("load", async () => {
  await wait(2500);
  const d = f.contentDocument, box = d.querySelector(".porta-box");
  const buttons = box ? [...box.querySelectorAll("button")].map((b) => ({
    id: b.id, cls: b.className, text: b.textContent.trim(),
    inForm: !!b.closest("form"), inFoot: !!b.closest(".porta-foot"),
    height: Math.round(b.getBoundingClientRect().height),
    weight: getComputedStyle(b).fontWeight,
    bg: getComputedStyle(b).backgroundColor,
  })) : [];
  out.textContent = JSON.stringify({ buttons, hasForm: !!d.getElementById("porta-name"),
    order: box ? [...box.children].map((c) => c.className || c.tagName) : [] });
}, { once: true });
f.src = "/home/";
</script></body></html>"""


def _guarda(base: str, combo: str, lang: str = "it") -> dict:
    page = dom(f"{base}/__prova__/guarda.html#{combo},{lang}", budget_ms=12000)
    found = re.search(r'<pre id="out">(.*?)</pre>', page, re.S)
    assert found and found.group(1).startswith("{"), page[:1500]
    return json.loads(html.unescape(found.group(1)))


@pytest.fixture(scope="module")
def porta(tmp_path_factory):
    """Un nodo solo per tutte le combinazioni: la combinazione sta nel cookie."""
    tmp = tmp_path_factory.mktemp("porta")
    with server(tmp, patch=_TOPPA, pages={"guarda.html": _GUARDA}) as base:
        yield base


def _big(seen: dict) -> list:
    return [b for b in seen["buttons"] if "porta-main" in b["cls"].split()]


# ═══ il guasto: senza ORCID e col nome, due pulsanti uguali ════════════════

@needs_chrome
def test_SENZA_ORCID_E_COL_NOME_UN_PULSANTE_GROSSO_SOLO_ACCEDI(porta):
    seen = _guarda(porta, "senza-orcid-nome")
    big = _big(seen)
    assert [b["text"] for b in big] == ["Accedi"], seen
    assert big[0]["inForm"], seen
    #: la via del realm c'è ancora, detta per quello che è, in fondo
    realm = [b for b in seen["buttons"] if b["id"] == "porta-signin"]
    assert len(realm) == 1, seen
    assert realm[0]["text"] == "Accedi con l'account del nodo", realm
    assert realm[0]["inFoot"] and not realm[0]["inForm"], realm
    #: …con un peso visivo minore: più bassa, più leggera, senza il fondo blu
    assert realm[0]["height"] < big[0]["height"], seen
    assert int(realm[0]["weight"]) < int(big[0]["weight"]), seen
    assert realm[0]["bg"] != big[0]["bg"], seen
    #: «Accedi» da solo lo dice uno, quello del modulo; nessuno dice «Entra»
    assert [b for b in seen["buttons"] if b["text"] == "Accedi"] == [big[0]], seen
    assert all(b["text"] != "Entra" for b in seen["buttons"]), seen


@needs_chrome
def test_IL_REALM_STA_SOTTO_GLI_SCOPI_NON_SOPRA(porta):
    """Il modulo viene prima, la riga del realm dopo «Senza accesso»: chi è in
    cantiere legge dall'alto e si ferma a «Accedi»."""
    order = _guarda(porta, "senza-orcid-nome")["order"]
    assert order.index("porta-name") < order.index("porta-quiet") < order.index("porta-foot"), order
    assert "porta-ways" not in order, order


@needs_chrome
def test_UN_REALM_SENZA_ALIAS_ORCID_E_LO_STESSO_CASO(porta):
    """`orcid_idp` vuoto (alias tolto) vale quanto ORCID non pronto."""
    seen = _guarda(porta, "senza-alias-nome")
    assert [b["text"] for b in _big(seen)] == ["Accedi"], seen
    assert any(b["id"] == "porta-signin" and b["inFoot"] for b in seen["buttons"]), seen


@needs_chrome
def test_IN_INGLESE_LA_STESSA_FORMA(porta):
    seen = _guarda(porta, "senza-orcid-nome", "en")
    assert [b["text"] for b in _big(seen)] == ["Log in"], seen
    realm = [b for b in seen["buttons"] if b["id"] == "porta-signin"]
    assert realm and realm[0]["text"] == "Log in with the node's account", seen


# ═══ senza ORCID e senza nome: il realm è l'unica via, resta grosso ════════

@needs_chrome
@pytest.mark.parametrize("combo", ["senza-orcid", "istituzionale"])
def test_SENZA_ORCID_E_SENZA_NOME_IL_REALM_E_IL_PULSANTE_GROSSO(porta, combo):
    seen = _guarda(porta, combo)
    big = _big(seen)
    assert [b["text"] for b in big] == ["Accedi con l'account del nodo"], seen
    assert big[0]["id"] == "porta-signin" and not big[0]["inFoot"], seen
    assert not seen["hasForm"], seen
    #: la seconda porta non c'è: porterebbe nello stesso posto del primo
    assert not any(b["id"] == "porta-password" for b in seen["buttons"]), seen


# ═══ con ORCID non cambia niente ═══════════════════════════════════════════

@needs_chrome
def test_CON_ORCID_IL_PULSANTE_GROSSO_RESTA_ORCID(porta):
    seen = _guarda(porta, "orcid")
    big = _big(seen)
    assert len(big) == 1 and big[0]["id"] == "porta-signin", seen
    assert big[0]["text"].endswith("Accedi con ORCID"), seen
    local = [b for b in seen["buttons"] if b["id"] == "porta-password"]
    assert local and local[0]["cls"] == "porta-local", seen
    assert not any(b["inFoot"] and b["id"] == "porta-signin" for b in seen["buttons"]), seen


@needs_chrome
def test_CON_ORCID_E_COL_NOME_LE_DUE_PORTE_DI_OGGI(porta):
    seen = _guarda(porta, "orcid-nome")
    texts = [b["text"] for b in _big(seen)]
    assert texts[0] == "Accedi" and texts[1].endswith("Accedi con ORCID"), seen
    assert any(b["id"] == "porta-password" for b in seen["buttons"]), seen
    #: il modulo sta sopra le porte del realm, come prima
    assert seen["order"].index("porta-name") < seen["order"].index("porta-ways"), seen


# ═══ le stringhe ═══════════════════════════════════════════════════════════

def _block(code: str) -> str:
    text = I18N.read_text(encoding="utf-8")
    start = text.index(f"\n  {code}: {{")
    end = text.index("\n  },", start)
    return text[start:end]


def test_LA_PAROLA_DEL_REALM_IN_ITALIANO_E_IN_INGLESE():
    assert '"porta.account": "Accedi con l\'account del nodo"' in _block("it")
    assert '"porta.account": "Log in with the node\'s account"' in _block("en")


def test_L_ACCEDI_NUDO_NON_C_E_PIU():
    """La chiave che diceva «Accedi» da sola è tolta dal sorgente e dalla
    pagina: una chiave senza uso è una parola che un giorno torna."""
    assert '"porta.signin"' not in I18N.read_text(encoding="utf-8")
    assert "porta.signin" not in CONSOLE.read_text(encoding="utf-8")


def test_LE_LINGUE_DEI_PARTNER_NON_SONO_TOCCATE_A_MANO():
    for code in ("ro", "el", "es", "pl"):
        assert "porta." not in _block(code), code


def test_LA_RIGA_IN_FONDO_HA_UNO_STILE_SUO_E_NON_E_UN_PORTA_MAIN():
    css = CSS.read_text(encoding="utf-8")
    assert re.search(r"\.porta-foot\s*\{", css) and re.search(r"\.porta-account\s*\{", css)
    rule = re.search(r"\.porta-account\s*\{([^}]*)\}", css).group(1)
    assert "var(--sg-accent)" not in rule and "background: none" in rule


def test_NODE_CONSOLE_LO_DICE():
    doc = (REPO / "docs" / "NODE-CONSOLE.md").read_text(encoding="utf-8")
    assert "Accedi con l'account del nodo" in doc
