"""«Log in» in tutta la console, e un consiglio del preflight (1 gen 2027,
MICRO «le parole e un consiglio»; E.D.: «si seguono le vostre proposte»).

LE PAROLE. I tre verbi: «Verifica la firma» per ORCID da soli, «Accedi» per il
nodo, «Entra» per la stanza; in inglese «Verify the signature», «Log in»,
«Enter». Misurato prima, sul codice di b073a66: la porta diceva già «Accedi» e
«Log in», il resto della console inglese diceva «Sign in», «sign-in», «signed
in» in 36 frasi; la console italiana diceva «Firma» per l'accesso al nodo (il
pulsante, la porta di ripiego, il realm) e «entrare» per il nodo in sei frasi
(il reset del Campo, la cartolina, la password del gestore). Le lingue dei
partner restano vuote, e ricadono sull'inglese: non si toccano a mano.

IL CONSIGLIO. «Chi gestisce questo nodo» nasce vuota e il nodo non la riempie
mai da sé. Sui nodi da campo e istituzionali il preflight lo dice come
consiglio (mai un errore, mai un avvio impedito), e il controllo del tipo di
nodo nella console lo dice allo stesso livello del nome che manca (`info`).
Sul personale no.
"""

from __future__ import annotations

import json
import os
import pathlib
import re
import subprocess
import sys

from app import node_card, node_kind, preflight
from tests.test_il_biglietto_e_il_ritiro import coppia  # noqa: F401 — la fixture
from tests.test_preflight import complete

REPO = pathlib.Path(__file__).resolve().parent.parent
I18N = REPO / "app" / "node_admin" / "i18n.js"


def _block(code: str) -> str:
    text = I18N.read_text(encoding="utf-8")
    start = text.index(f"\n  {code}: {{")
    end = text.index("\n  },", start)
    return text[start:end]


def _values(code: str) -> dict:
    return {k: json.loads(v) for k, v in
            re.findall(r'"([^"]+)":\s*("(?:[^"\\]|\\.)*")', _block(code))}


# ═══ le parole ══════════════════════════════════════════════════════════════

SIGN_IN = re.compile(r"\b[Ss]ign(s|ed|ing)?[- ]?(in|out)\b")


def test_LA_CONSOLE_INGLESE_NON_DICE_PIU_SIGN_IN():
    en = _values("en")
    left = {k: v for k, v in en.items() if SIGN_IN.search(v)}
    assert left == {}, left
    assert en["action.signin"] == "Log in" and en["casa.out"] == "Log out"
    assert en["console.session.again"] == "Log in again"
    assert "«Log out» ends it" in en["porta.rememberWhy"]


def test_LA_CONSOLE_ITALIANA_DICE_ACCEDI_PER_IL_NODO():
    it = _values("it")
    assert it["action.signin"] == "Accedi"
    assert it["console.signin.realm"] == "Accedi con il realm del nodo"
    assert it["enrol.in"] == "Accedi adesso"
    #: «Firma» resta del lavoro firmato, non dell'accesso al nodo
    accesso = [k for k in it if k.startswith(("gate.", "console.signin.", "console.session.",
                                               "session.", "vetrina.", "console.not"))]
    assert not [k for k in accesso if re.search(r"\b[Ff]irm", it[k])], accesso
    #: «Entra» resta della stanza
    nodo = ("campo.reset.why", "campo.reset.done", "campo.code.name", "enrol.done",
            "enrol.in", "people.password.why", "sync.people.discourage")
    assert not [k for k in nodo if re.search(r"\b[Ee]ntr|\brientr", it[k])], nodo
    assert it["rooms.verb"] == "entra" and it["go.work.sub"].startswith("Entra in una stanza")


def test_LE_LINGUE_DEI_PARTNER_RESTANO_VUOTE():
    for code in ("ro", "el", "es", "pl"):
        assert set(_values(code).values()) == {""}, code


def test_LA_CONSOLE_NON_HA_SIGN_IN_SCRITTO_A_MANO():
    console = (REPO / "app/node_admin/console.js").read_text(encoding="utf-8")
    assert "Sign-in did not complete" not in console
    assert 't("session.incomplete", { error: result.error })' in console
    vetrina = (REPO / "app/vetrina/index.html").read_text(encoding="utf-8")
    assert ">Sign in<" not in vetrina and vetrina.count(">Log in<") == 2


def test_LE_FRASI_DEL_NODO_PER_LE_PERSONE_DICONO_LOG_IN():
    """Fra virgolette nel codice del nodo: restano le descrizioni di OpenAPI
    (`summary=`, per chi programma), i nomi delle rotte e dei campi
    (`field-sign-in`, `sign_in`), e Windows, che si chiama così da sé."""
    found = []
    for path in sorted((REPO / "app").glob("*.py")):
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            stripped = line.strip()
            if stripped.startswith("#") or "summary=" in line or "description" in line:
                continue
            for literal in re.findall(r'"([^"]*)"', line):
                #: una frase ha spazi; `signin` da solo è una chiave
                if " " in literal and SIGN_IN.search(literal.replace("field-sign-in", "")) \
                        and "Windows" not in line and "automatic sign-in" not in literal:
                    found.append(f"{path.name}:{n}: {literal}")
    # le docstring sono fra tre virgolette, e restano prosa per chi legge il codice
    found = [f for f in found if '"""' not in f]
    assert found == [], "\n".join(found)


def test_LE_FRASI_ITALIANE_DEL_NODO_DICONO_ACCEDE(monkeypatch):
    from app import access_requests, field_entry
    monkeypatch.setattr(access_requests, "receives", lambda environ=None: True)
    told = access_requests.card({"EM_NODE_KIND": "institutional"})
    assert "chi accede con ORCID" in told["it"] and "whoever logs in with ORCID" in told["en"]
    ist = field_entry.declaration({"EM_NODE_KIND": "institutional"})
    assert ist["it"].startswith("Su questo nodo si accede con ORCID"), ist
    assert ist["en"].startswith("On this node people log in with ORCID"), ist
    for name in ("field_entry.py", "my_account.py", "trial.py", "access_requests.py"):
        src = (REPO / "app" / name).read_text(encoding="utf-8")
        assert not re.search(r'"[^"]*(si entra con ORCID|entrano con)', src), name


def test_IL_REALM_DICE_LOG_IN_A_CHI_NON_E_ACCREDITATO():
    for path in sorted((REPO / "dev-stack" / "keycloak").glob("realm-em-dev*.json")):
        text = path.read_text(encoding="utf-8")
        assert "then sign in again" not in text, path.name


# ═══ il consiglio, nel preflight ════════════════════════════════════════════

def _card(directory: pathlib.Path, text: str) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "node-card.json").write_text(
        json.dumps({"managed_by": {"text": text, "set_by": "x", "set_at": "2027-01-01T00:00:00Z"}}),
        encoding="utf-8")


def test_IL_CONSIGLIO_COMPARE_QUANDO_LA_RIGA_E_VUOTA_E_SPARISCE_QUANDO_C_E(tmp_path):
    for kind in ("field", "institutional"):
        env = {**complete(tmp_path), "EM_NODE_KIND": kind}
        (said,) = preflight.advice(env)
        assert said.startswith("Nobody has written who manages this node"), said
        _card(pathlib.Path(env["EM_SNAPSHOT_DIR"]), "Ufficio scavi CNR-ISPC")
        assert preflight.advice(env) == []
        _card(pathlib.Path(env["EM_SNAPSHOT_DIR"]), "   ")
        assert len(preflight.advice(env)) == 1


def test_SUL_NODO_PERSONALE_IL_CONSIGLIO_NON_SERVE(tmp_path):
    env = {**complete(tmp_path), "EM_NODE_KIND": "personal"}
    assert preflight.advice(env) == []
    #: e un tipo non dichiarato ha già il suo rifiuto, che dice altro
    assert preflight.advice({}) == []


def test_IL_CONSIGLIO_NON_E_MAI_UN_RIFIUTO(tmp_path):
    env = complete(tmp_path)
    assert preflight.problems(env) == [] and len(preflight.advice(env)) == 1


def test_LA_PAGINA_DEL_REGISTRO_E_QUELLA_DEL_SERVER(tmp_path):
    """EM_PEOPLE_DIR vince su EM_SNAPSHOT_DIR, come in `people_store_from_env`;
    niente si crea per leggere."""
    env = {**complete(tmp_path), "EM_PEOPLE_DIR": str(tmp_path / "persone")}
    _card(pathlib.Path(env["EM_SNAPSHOT_DIR"]), "nella cartella sbagliata")
    assert len(preflight.advice(env)) == 1
    _card(tmp_path / "persone", "Simone")
    assert preflight.advice(env) == []
    assert node_card.managed_by_on_disk({"EM_NODE_KIND": "field"}) == ""
    assert node_card.managed_by_on_disk({"EM_SNAPSHOT_DIR": str(tmp_path / "non-c-e")}) == ""
    assert not (tmp_path / "non-c-e").exists()


def _run(env: dict) -> subprocess.CompletedProcess:
    base = {k: v for k, v in os.environ.items()
            if not k.startswith(("EM_", "OIDC_", "TOKEN_ENDPOINT", "CLIENT_ID_"))}
    base["PYTHONPATH"] = os.pathsep.join(p for p in sys.path if p)
    return subprocess.run([sys.executable, "-m", "app.preflight"], cwd=REPO,
                          env={**base, **env}, capture_output=True, text=True, timeout=120)


def test_IL_PREFLIGHT_VERO_LO_DICE_E_PARTE_E_LO_DICE_ANCHE_QUANDO_NON_PARTE(tmp_path):
    env = complete(tmp_path)
    for key in ("EM_ASSET_S3_ENDPOINT", "EM_ASSET_S3_BUCKET",
                "EM_ASSET_S3_ACCESS_KEY", "EM_ASSET_S3_SECRET_KEY"):
        del env[key]
    env["EM_ASSET_DIR"] = str(tmp_path / "assets")
    ok = _run(env)
    assert ok.returncode == 0, ok.stderr
    assert "preflight: advice — Nobody has written who manages this node" in ok.stderr
    assert "configuration complete — starting" in ok.stderr
    #: un nodo che per altre ragioni non parte: il consiglio resta un consiglio
    refused = _run({k: v for k, v in env.items() if k != "OIDC_AUDIENCE"})
    assert refused.returncode == 2
    assert "preflight: advice — Nobody has written" in refused.stderr
    assert "thing(s) missing" in refused.stderr
    missing = refused.stderr.split("thing(s) missing", 1)[1]
    assert "Nobody has written" not in missing, "the advice was counted as a refusal"
    #: scritta la riga, il consiglio tace
    _card(pathlib.Path(env["EM_SNAPSHOT_DIR"]), "Ufficio scavi")
    quiet = _run(env)
    assert quiet.returncode == 0 and "advice" not in quiet.stderr, quiet.stderr


# ═══ il consiglio, nel controllo del tipo di nodo ═══════════════════════════

def _codes(env, **facts):
    return {c["code"]: c for c in node_kind.checks(env, **facts)}


def test_NEL_CONTROLLO_DEL_TIPO_DI_NODO_E_UN_CONSIGLIO_COME_IL_NOME_CHE_MANCA():
    campo = _codes({"EM_NODE_KIND": "field"}, managed_by="")
    assert campo["no-manager"]["level"] == "info" == campo["no-name"]["level"]
    assert "«non sei in elenco»" in campo["no-manager"]["it"]
    assert "«not on the list»" in campo["no-manager"]["en"]
    #: sull'istituzionale non c'è l'ingresso col nome: la frase non lo nomina
    ist = _codes({"EM_NODE_KIND": "institutional"}, managed_by="")["no-manager"]
    assert ist["level"] == "info" and "elenco" not in ist["it"] and "list" not in ist["en"]
    assert "no-manager" not in _codes({"EM_NODE_KIND": "field"}, managed_by="Simone")
    assert "no-manager" not in _codes({"EM_NODE_KIND": "personal"}, managed_by="")
    #: non letto, non detto
    assert "no-manager" not in _codes({"EM_NODE_KIND": "field"})


def test_LA_CONSOLE_LO_LEGGE_DAL_NODO_E_SPARISCE_QUANDO_LA_RIGA_C_E(coppia, monkeypatch):
    monkeypatch.setenv("EM_NODE_KIND", "field")
    with coppia["campo"].attivo():
        c = coppia["c"]
        codes = [x["code"] for x in c.get("/v1/admin/node-kind").json()["checks"]]
        assert "no-manager" in codes
        assert c.put("/v1/admin/node-card", json={"managed_by": "Simone"}).status_code == 200
        codes = [x["code"] for x in c.get("/v1/admin/node-kind").json()["checks"]]
        assert "no-manager" not in codes


# ═══ i documenti ════════════════════════════════════════════════════════════

def test_IL_MANUALE_DEL_NODO_LO_METTE_FRA_LE_COSE_DEL_PRIMO_GIORNO():
    text = (REPO / "docs" / "NODE-MAINTAINER.md").read_text(encoding="utf-8")
    assert "Who manages this node" in text and "no-manager" in text
    console = (REPO / "docs" / "NODE-CONSOLE.md").read_text(encoding="utf-8")
    assert "no-manager" in console
