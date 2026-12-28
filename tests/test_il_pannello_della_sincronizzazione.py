"""Il pannello «Sincronizzazione» della console (MICRO del 28 dicembre 2026).

Il pannello accende rotte che c'erano già (biglietto, ritiro, politiche, piano,
persone) e ne aggiunge due piccole, che sono quello che qui si prova:

* **la bussata** `POST /v1/admin/peers/{name}/knock` — il terzo passo del
  gemellaggio, «raggiunto» oppure perché no; e quando il nome dell'altro nodo
  non si risolve (il `.local` fra Pi e Mac, ancora aperto) lo dice **per nome**,
  con ciò che la risoluzione ha risposto e la strada dell'indirizzo numerico.
  La stessa frase arriva al piano e alla consegna, perché passano dallo stesso
  `_post`;
* **l'ultimo esito** `GET /v1/admin/sync/last` — l'ultima consegna riuscita e il
  perché dell'ultima fallita, per stanza e pari, **in memoria e da quando il
  processo è acceso**: non un registro, e niente lo legge per decidere.

E le guardie del modulo: ogni frase che usa c'è in inglese e in italiano, e ogni
rotta che chiama esiste nel server (il pannello non inventa porte).
"""

from __future__ import annotations

import pathlib
import re

import pytest
from fastapi.testclient import TestClient

from app import main as main_module
from app import peers as peers_module
from app.main import app
from tests.test_locales import LOCALES

ADMIN = pathlib.Path(main_module.__file__).parent / "node_admin"
MODULE = (ADMIN / "modules" / "sincronizzazione.js").read_text(encoding="utf-8")
AUTH = {"Authorization": "Bearer t"}
BRUNO = "0000-0001-5109-3700"
ANNA = "0000-0002-1825-0097"


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def somewhere(monkeypatch):
    """A peer named «altro» living at the address given — without touching the
    node's registers (the trust list and the address book stay as they are)."""
    def at(address):
        monkeypatch.setattr(peers_module, "address_of", lambda name: address if name == "altro" else None)
        monkeypatch.setattr(peers_module, "ca_of", lambda name: "")
    return at


# ── la bussata ──────────────────────────────────────────────────────────────

def test_la_bussata_a_un_nodo_senza_indirizzo_dice_che_cosa_manca(client):
    k = client.post("/v1/admin/peers/nessuno/knock", headers=AUTH).json()
    assert k["reached"] is False and k["resolution"] is None
    assert "has no address" in k["why"] and "public key" in k["why"]


def test_il_nome_che_non_si_risolve_si_dice_per_nome(client, somewhere):
    """Il caso della coppia: il nome non si risolve dal contenitore del server.
    `.invalid` non si risolve mai (RFC 6761), e senza aspettare."""
    somewhere("https://altro-nodo.invalid:8443/em")
    k = client.post("/v1/admin/peers/altro/knock", headers=AUTH).json()
    assert k["reached"] is False
    res = k["resolution"]
    assert res["host"] == "altro-nodo.invalid" and res["ok"] is False and res["numeric"] is False
    assert res["error"], "what the resolver answered, word for word"
    # la frase del pari muto dice QUALE nome e CHE COSA fare
    assert "«altro-nodo.invalid» does not resolve from this node" in k["why"]
    assert "the resolver said" in k["why"]
    assert "numeric address" in k["why"] and "numeric address" in k["hint"]


def test_il_suggerimento_per_un_nome_local_parla_di_mdns():
    hint = peers_module.name_hint("mac-dev.local")
    assert "mDNS" in hint and "container" in hint and "numeric address" in hint
    assert "«mac-dev.local»" in hint
    assert "mDNS" not in peers_module.name_hint("nodo.example.org")


def test_la_bussata_raggiunta_e_una_misura(client, somewhere, monkeypatch):
    """Un indirizzo numerico non ha niente da risolvere; il pari risponde alla
    domanda firmata a lista vuota: «raggiunto», con i secondi."""
    somewhere("https://192.168.1.214:8443/em")
    asked = []

    def answer(where, path, context, body, headers, timeout):
        asked.append((where, path))
        return {"held": [], "missing": []}, ""

    monkeypatch.setattr(peers_module, "_post", answer)
    k = client.post("/v1/admin/peers/altro/knock", headers=AUTH).json()
    assert k["reached"] is True and k["why"] == ""
    assert k["resolution"] == {"host": "192.168.1.214", "numeric": True, "ok": True,
                               "addresses": ["192.168.1.214"], "error": ""}
    assert asked == [("https://192.168.1.214:8443/em", "/v1/sync/ask")], "one trip, nothing moved"
    assert k["hint"] == ""


def test_il_certificato_rifiutato_e_un_altra_frase(client, somewhere, monkeypatch):
    """Il nome si risolve, il pari risponde, il certificato no: la bussata dice
    la frase del certificato e NON il suggerimento del nome."""
    somewhere("https://192.168.1.214:8443/em")
    monkeypatch.setattr(peers_module, "_post", lambda *a: ({}, (
        "https://192.168.1.214:8443/em answered, and its certificate was refused (IP address "
        "mismatch). A field node signs with its own certificate authority: declare …")))
    k = client.post("/v1/admin/peers/altro/knock", headers=AUTH).json()
    assert k["reached"] is False and "certificate was refused" in k["why"]
    assert k["resolution"]["ok"] is True and k["hint"] == ""


def test_la_stessa_frase_arriva_al_piano_e_alla_consegna(somewhere):
    """Non solo la bussata: il piano (e quindi la consegna, il giro automatico,
    la riconciliazione, il ritiro) passano da `_post`, e dicono il nome."""
    somewhere("https://altro-nodo.invalid:8443/em")
    held, awaited, why = peers_module.ask_plan("altro", ["a" * 64], sender="questo")
    assert held == {} and awaited == []
    assert why.startswith("https://altro-nodo.invalid:8443/em did not answer: ")
    assert "«altro-nodo.invalid» does not resolve" in why
    # «did not answer» resta in testa: chi già lo cercava (il ritiro) lo trova
    _b, why_raw = peers_module._post_raw("https://altro-nodo.invalid:8443/em", "/v1/sync/pull",
                                         None, b"{}", {}, 5)
    assert "does not resolve" in why_raw


def test_il_certificato_rifiutato_dentro_urlopen_non_e_un_pari_muto():
    """Misurato sul Pi all'indirizzo numerico: `urlopen` avvolge il certificato
    rifiutato in un `URLError`, e la frase diceva «did not answer» a un pari
    che aveva risposto."""
    import ssl
    import urllib.error

    refused = ssl.SSLCertVerificationError(1, "certificate verify failed")
    refused.verify_message = "unable to get local issuer certificate"
    why = peers_module.did_not_answer("https://192.168.1.192:8443/em", urllib.error.URLError(refused))
    assert why.startswith("https://192.168.1.192:8443/em answered, and its certificate was refused")
    assert "unable to get local issuer certificate" in why and "root certificate" in why
    assert "did not answer" not in why


def test_la_risoluzione_che_non_risponde_non_appende_la_bussata(monkeypatch):
    import time

    def slow(*_a, **_k):
        time.sleep(2)
        return []

    monkeypatch.setattr("socket.getaddrinfo", slow)
    started = time.monotonic()
    res = peers_module.resolve("lento.example", timeout=0.2)
    assert time.monotonic() - started < 1.5
    assert res["ok"] is False and "no answer from the resolver" in res["error"]


# ── l'ultimo esito, in memoria ──────────────────────────────────────────────

def test_l_ultimo_esito_per_stanza_e_pari(client, monkeypatch):
    monkeypatch.setattr(main_module, "_SYNC_LAST", {})
    main_module._sync_failed({"room_id": "scavo", "done": True, "mode": "all", "sent": ["a", "b"],
                              "bytes_sent": 2048, "peer_reached": True}, "pi-isn", how="by hand")
    main_module._sync_failed({"room_id": "scavo", "done": False, "peer_reached": False,
                              "why": "https://pi-isn.local:8443/em did not answer: …"},
                             "pi-isn", how="automatic")
    last = client.get("/v1/admin/sync/last", headers=AUTH).json()
    assert last["kept"] == "memory" and last["since"]
    (row,) = last["rooms"]
    assert row["room"] == "scavo" and row["peer"] == "pi-isn"
    assert row["ok"]["sent"] == 2 and row["ok"]["bytes_sent"] == 2048 and row["ok"]["how"] == "by hand"
    assert row["failed"]["how"] == "automatic" and "did not answer" in row["failed"]["why"]
    # una riuscita dopo non cancella il perché dell'ultima fallita: sono due colonne
    main_module._sync_failed({"room_id": "scavo", "done": True, "sent": [], "peer_reached": True},
                             "pi-isn", how="automatic")
    (row,) = client.get("/v1/admin/sync/last", headers=AUTH).json()["rooms"]
    assert row["ok"]["how"] == "automatic" and row["failed"]["how"] == "automatic"


def test_il_ritiro_ha_il_suo_esito_e_la_stanza_ancora_assente_non_e_un_guasto(client, monkeypatch):
    monkeypatch.setattr(main_module, "_SYNC_LAST", {})
    main_module._sync_failed({"room_id": "nuova", "done": True, "push_skipped": "not here yet",
                              "pull": {"done": True, "taken": ["x"], "bytes_taken": 10}},
                             "centro", how="twinning round")
    (row,) = client.get("/v1/admin/sync/last", headers=AUTH).json()["rooms"]
    assert "failed" not in row
    assert row["pull"]["done"] is True and row["pull"]["taken"] == 1


def test_le_due_rotte_nuove_sono_degli_operatori(client, monkeypatch):
    class Enforcing:
        enforcing = True

        def describe(self):
            return "keycloak"

    from app import ws as ws_module
    for module in (ws_module, main_module):
        monkeypatch.setattr(module.authenticator, "settings", Enforcing())
        monkeypatch.setattr(module.authenticator, "verify", lambda token: {"orcid": ANNA})
    monkeypatch.setenv("EM_OPERATORS", BRUNO)
    assert client.get("/v1/admin/sync/last").status_code == 401
    assert client.get("/v1/admin/sync/last", headers=AUTH).status_code == 403
    assert client.post("/v1/admin/peers/x/knock", headers=AUTH).status_code == 403


# ── il modulo ───────────────────────────────────────────────────────────────

def test_ogni_frase_del_pannello_c_e_in_inglese_e_in_italiano():
    keys = set(re.findall(r'\bt\("([a-zA-Z][\w.]*)"', MODULE))
    # le chiavi composte al volo, con tutti i valori che il server può dare
    for prefix, values in (("sync.does", ("all", "graph", "nothing")),
                           ("sync.outside", ("nothing", "graph")),
                           ("sync.how", ("by_hand", "automatic", "twinning_round")),
                           ("sync.mode", ("all", "graph")),
                           ("sync.state", ("expected", "seen", "expired", "ended"))):
        assert f"t(`{prefix}.${{" in MODULE, prefix
        keys |= {f"{prefix}.{v}" for v in values}
    keys |= {"sync.name.isNumeric", "sync.name.resolved"}
    assert len(keys) > 150
    for code in ("en", "it"):
        missing = sorted(k for k in keys if not LOCALES[code].get(k))
        assert not missing, f"{code}: {missing}"


def _routes():
    """From the published schema: the routers are nested, and what the server
    declares to the world is what the panel may call."""
    out = set()
    for path, methods in app.openapi()["paths"].items():
        for method in methods:
            out.add((method.upper(), re.sub(r"\{[^}]+\}", "{}", path)))
    return out


def test_ogni_rotta_che_il_pannello_chiama_esiste():
    """Il pannello accende, non riscrive: ogni chiamata va a una rotta del server."""
    verbs = {"get": "GET", "post": "POST", "put": "PUT", "del": "DELETE"}
    calls = re.findall(r'api\.(get|post|put|del)\((["`])(/[^"`]*)\2', MODULE)
    assert len(calls) >= 18
    known = _routes()
    for verb, _q, path in calls:
        path = re.sub(r"\$\{[^}]+\}", "{}", path.split("?")[0])
        assert (verbs[verb], "/v1" + path) in known, f"{verbs[verb]} /v1{path}"


def test_il_pannello_e_degli_operatori_e_prende_il_posto_dei_trasferimenti():
    assert 'register({ id: "sincronizzazione"' in MODULE
    assert "everyone" not in MODULE, "operators only, like transfers were"
    boot = (ADMIN / "boot.js").read_text(encoding="utf-8")
    # 28 Dec 2026: «Trasferimenti» is no longer a panel; this one answers its address
    assert '"./modules/transfers.js"' not in boot
    assert 'aliases: ["transfers"]' in MODULE


def test_lo_stato_si_legge_dal_piano_e_non_si_scrive_da_nessuna_parte():
    """La regola del guidatore: nessun secondo posto dove la verità è scritta.
    Il pannello chiede il piano al momento e non tiene niente sul dispositivo."""
    assert "/sync-plan?peer=" in MODULE
    assert "localStorage" not in MODULE and "sessionStorage" not in MODULE
