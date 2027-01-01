"""L'autenticatore di «Resta collegato» in Java (1 gen 2027, MICRO «l'autenticatore in Java»).

Decisione di E.D. delle 15:38: la via stabile. La prima versione (angolo-6) era
JavaScript, e Keycloak 24 la carica soltanto con la funzione d'anteprima
`scripts`; adesso è un jar con due classi Java, che Keycloak carica dalla
cartella `providers` come qualunque fornitore. Il comportamento è lo stesso: le
prove di angolo-6 (`tests/test_resta_collegato.py`) restano e restano verdi.

Queste guardano quello che è nuovo: che cosa c'è nel jar e per quale Java,
come nasce (ripetibile, fissato per impronta), che la pila e OpenShift non
accendono più la funzione d'anteprima, e che il passo ripetibile toglie il
passo in JavaScript della prima versione quando lo trova. La prova su un
Keycloak vero senza funzione d'anteprima è `dev-stack/smoke_resta_collegato.py`;
la costruzione byte per byte, che chiede Docker, gira con
`EM_TEST_JAVA_BUILD=1`.
"""

from __future__ import annotations

import os
import pathlib
import shutil
import struct
import sys
import zipfile

import pytest

from app import stay_logged_in as stay

REPO = pathlib.Path(__file__).resolve().parent.parent
PROVIDERS = REPO / "dev-stack" / "keycloak" / "providers"
JAR = PROVIDERS / "em-remember.jar"
SERVICES = "META-INF/services/org.keycloak.authentication.AuthenticatorFactory"


def _builder():
    sys.path.insert(0, str(PROVIDERS))
    try:
        import build_em_remember  # noqa: WPS433
        return build_em_remember
    finally:
        sys.path.pop(0)


# ═══ il jar ══════════════════════════════════════════════════════════════════

def test_IL_JAR_E_JAVA_E_NON_PIU_JAVASCRIPT():
    names = zipfile.ZipFile(JAR).namelist()
    assert "META-INF/keycloak-scripts.json" not in names
    assert not [n for n in names if n.endswith(".js")]
    assert not (PROVIDERS / "em-remember" / "em-remember.js").exists()
    assert SERVICES in names


def test_LE_CLASSI_SONO_PER_JAVA_17():
    """Keycloak 24.0.4 gira su Java 17.0.11 (misurato nell'immagine): classi
    di versione 61, né più nuove né più vecchie."""
    z = zipfile.ZipFile(JAR)
    classes = [n for n in z.namelist() if n.endswith(".class")]
    assert len(classes) == 2
    for name in classes:
        data = z.read(name)
        assert data[:4] == b"\xca\xfe\xba\xbe"
        assert struct.unpack(">H", data[6:8])[0] == 61, name


def test_KEYCLOAK_TROVA_LA_FABBRICA_COL_NOME_CHE_IL_PASSO_CERCA():
    z = zipfile.ZipFile(JAR)
    assert z.read(SERVICES).decode().strip() == \
        "org.stratigraph.keycloak.EmRememberAuthenticatorFactory"
    assert "org/stratigraph/keycloak/EmRememberAuthenticatorFactory.class" in z.namelist()
    assert stay.PROVIDER.encode() in \
        z.read("org/stratigraph/keycloak/EmRememberAuthenticatorFactory.class")
    assert stay.PROVIDER == "em-remember"


def test_LE_IMPRONTE_NEL_JAR_SONO_QUELLE_DELLE_SORGENTI():
    b = _builder()
    assert b.check()
    listed = zipfile.ZipFile(JAR).read(b.DIGESTS).decode().splitlines()
    assert [line.split("  ", 1)[1] for line in listed] == [
        "META-INF/services/org.keycloak.authentication.AuthenticatorFactory",
        "org/stratigraph/keycloak/EmRememberAuthenticator.java",
        "org/stratigraph/keycloak/EmRememberAuthenticatorFactory.java"]


def test_UNA_SORGENTE_CAMBIATA_SI_VEDE(tmp_path, monkeypatch):
    b = _builder()
    copy = tmp_path / "em-remember"
    shutil.copytree(b.SOURCES, copy)
    f = copy / "org" / "stratigraph" / "keycloak" / "EmRememberAuthenticator.java"
    f.write_text(f.read_text(encoding="utf-8") + "\n// altro\n", encoding="utf-8")
    monkeypatch.setattr(b, "SOURCES", copy)
    assert not b.check(), "il jar non viene più da queste sorgenti"


def test_L_ARCHIVIO_E_SEMPRE_UGUALE(tmp_path):
    """Date fisse e ordine fisso: le stesse classi danno lo stesso jar."""
    b = _builder()
    classes = tmp_path / "classes"
    with zipfile.ZipFile(JAR) as z:
        for n in z.namelist():
            if n.endswith(".class"):
                (classes / n).parent.mkdir(parents=True, exist_ok=True)
                (classes / n).write_bytes(z.read(n))
    assert b.pack(classes) == b.pack(classes) == JAR.read_bytes()


def test_IL_COMPILATORE_E_FISSATO_E_KEYCLOAK_E_QUELLO_DEI_NODI():
    b = _builder()
    assert b.JDK_IMAGE.startswith("eclipse-temurin:17.0.11_9-jdk@sha256:")
    assert len(b.JDK_IMAGE.rsplit(":", 1)[1]) == 64
    compose = (REPO / "dev-stack" / "docker-compose.dev.yml").read_text()
    kc = (REPO / "deploy" / "openshift" / "components" / "keycloak-nostro"
          / "keycloak.yaml").read_text()
    assert f"image: {b.KC_IMAGE}" in compose and f"image: {b.KC_IMAGE}" in kc
    version = b.KC_IMAGE.rsplit(":", 1)[1]
    assert all(j.endswith(f"-{version}.jar") for j in b.KC_JARS)
    src = (PROVIDERS / "build_em_remember.py").read_text()
    assert '"--release", "17"' in src and "mvn" not in src


@pytest.mark.skipif(os.environ.get("EM_TEST_JAVA_BUILD") != "1" or not shutil.which("docker"),
                    reason="compila in Docker: EM_TEST_JAVA_BUILD=1")
def test_IL_JAR_SI_RIFA_BYTE_PER_BYTE():
    assert _builder().build() == JAR.read_bytes()


# ═══ niente funzione d'anteprima ═════════════════════════════════════════════

def test_LA_PILA_E_OPENSHIFT_NON_ACCENDONO_SCRIPTS():
    compose = (REPO / "dev-stack" / "docker-compose.dev.yml").read_text()
    field = (REPO / "dev-stack" / "docker-compose.field.yml").read_text()
    kc = (REPO / "deploy" / "openshift" / "components" / "keycloak-nostro"
          / "keycloak.yaml").read_text()
    for text in (compose, field, kc):
        assert "--features=scripts" not in text.replace("`--features=scripts`", "")
    assert "./keycloak/providers/em-remember.jar:/opt/keycloak/providers/em-remember.jar:ro" \
        in compose


def test_LE_ISTRUZIONI_CHIEDONO_UN_FILE_E_NESSUNA_FUNZIONE():
    readme = (REPO / "dev-stack" / "keycloak" / "README.md").read_text()
    section = readme.split("### The repeatable step", 1)[1].split("## Re-importing", 1)[0]
    assert "--features=scripts" not in section
    assert "No preview feature" in section
    maint = (REPO / "docs" / "NODE-MAINTAINER.md").read_text()
    assert "em-remember.jar" in maint and "No preview feature" in maint
    assert "--features" not in maint


def test_SENZA_IL_JAR_LA_NOTA_DICE_IL_FILE():
    p = stay.plan({"realm": {}, "texts": {}, "provider": False, "flow": False,
                   "flow_steps": [], "idp": {"alias": "orcid"}, "idp_alias": "orcid"})
    note = [n for n in p["notes"] if "not loaded" in n][0]
    assert "em-remember.jar" in note and "/opt/keycloak/providers" in note
    assert "--features" not in note


# ═══ il passo in JavaScript della prima versione ═════════════════════════════

OLD_STEP = {"id": "vecchio", "requirement": "REQUIRED",
            "providerId": "ONRXE2LQOQWWK3JNOJSW2ZLNMJSXELTKOM",
            "authenticationConfig": "script-em-remember.js"}


def _state(steps, old):
    return {"realm": {"rememberMe": True, "ssoSessionIdleTimeoutRememberMe": 1209600,
                      "ssoSessionMaxLifespanRememberMe": 1209600},
            "texts": {loc: {"rememberMe": v} for loc, v in stay.LABELS.items()},
            "provider": True, "flow": True, "flow_steps": steps, "old_script_step": old,
            "idp": {"alias": "orcid", "postBrokerLoginFlowAlias": stay.FLOW_ALIAS},
            "idp_alias": "orcid"}


def test_UN_FLUSSO_COL_PASSO_IN_JAVASCRIPT_SI_RIFA():
    p = stay.plan(_state([stay.OLD_SCRIPT_PROVIDER], True))
    assert [c["what"] for c in p["changes"]] == ["flow-step"]
    assert any("JavaScript" in n for n in p["notes"])
    assert stay.read_card(_state([stay.OLD_SCRIPT_PROVIDER], True))["remember_orcid"] is False


def test_ANCHE_ACCANTO_A_QUELLO_IN_JAVA_IL_VECCHIO_SI_TOGLIE():
    p = stay.plan(_state([stay.OLD_SCRIPT_PROVIDER, stay.PROVIDER], True))
    assert [c["what"] for c in p["changes"]] == ["flow-step"]


class _RealmColVecchioPasso:
    def __init__(self):
        self.calls = []
        self.steps = [dict(OLD_STEP)]

    def _api(self, method, path, body=None, *, text=None):
        self.calls.append((method, path))
        if method == "GET" and path.endswith("/executions"):
            return 200, [dict(s) for s in self.steps]
        if method == "DELETE" and path.startswith("/authentication/executions/"):
            gone = path.rsplit("/", 1)[1]
            self.steps = [s for s in self.steps if s["id"] != gone]
            return 204, None
        if method == "POST" and path.endswith("/executions/execution"):
            assert body == {"provider": stay.PROVIDER}
            self.steps.append({"id": "nuovo", "requirement": "DISABLED",
                               "providerId": stay.PROVIDER})
            return 201, None
        if method == "PUT" and path.endswith("/executions"):
            for s in self.steps:
                if s["id"] == body["id"]:
                    s["requirement"] = body["requirement"]
            return 202, None
        return 204, None


def test_FARLO_TOGLIE_IL_VECCHIO_E_METTE_IL_NUOVO_ACCESO():
    kc = _RealmColVecchioPasso()
    done = stay.apply(kc, [{"what": "flow-step", "alias": stay.FLOW_ALIAS}])
    assert ("DELETE", "/authentication/executions/vecchio") in kc.calls
    assert kc.steps == [{"id": "nuovo", "requirement": "REQUIRED",
                         "providerId": stay.PROVIDER}]
    assert any("JavaScript" in d for d in done)
    assert not [p for _, p in kc.calls if "/users" in p], "mai persone"
