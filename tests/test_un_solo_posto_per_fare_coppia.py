"""Un solo posto per fare coppia (MICRO del 28 dicembre 2026).

E.D., davanti alla console del nodo CNR: «non mi è chiaro come si aggiunge un
nodo». Quattro punti decisi, e qui le prove di ciascuno:

1. **una pagina sola** — «Trasferimenti» esce dal menu, i suoi gesti (chiave,
   lista di fiducia, pacchetto delle persone) stanno nei gesti a mano di
   «Sincronizzazione», e il vecchio indirizzo `#transfers` porta lì;
2. **la pagina parla dal nodo in cui sei** — istituzionale: «Aggiungi un nodo da
   campo»; campo: «Collega questo nodo al centro»; il gesto dell'altro nodo si
   spiega, non si offre; un nodo senza tipo dichiarato vede quello di prima;
3. **il preventivo prima di partire** — file e GB, lo spazio **di là** (il pari
   lo misura sul suo disco e lo dice nella risposta alla bussata), il tempo alla
   velocità misurata; quello che non si sa si dice;
4. **due difetti della salute** — `speaks` e `capabilities` non si leggono più
   «[object Object]»; un indirizzo pubblico in `http` su un nodo `https` lo
   vede chi installa (`preflight`) e chi gestisce (la console).
"""

from __future__ import annotations

import json
import pathlib
import re
import shutil
import subprocess

import pytest
from fastapi.testclient import TestClient

from app import assets as assets_module
from app import main as main_module
from app import node_health, node_kind, preflight
from app import peers as peers_module
from app import transfer as transfer_module
from app.main import app
from tests.test_locales import LOCALES
from tests.test_preflight import complete

ADMIN = pathlib.Path(main_module.__file__).parent / "node_admin"
MODULE = (ADMIN / "modules" / "sincronizzazione.js").read_text(encoding="utf-8")
PIECES = (ADMIN / "people_package.js").read_text(encoding="utf-8")
SHELL = (ADMIN / "console.js").read_text(encoding="utf-8")
BOOT = (ADMIN / "boot.js").read_text(encoding="utf-8")
HEALTH = (ADMIN / "modules" / "health.js").read_text(encoding="utf-8")
AUTH = {"Authorization": "Bearer t"}


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def somewhere(monkeypatch):
    def at(address):
        monkeypatch.setattr(peers_module, "address_of", lambda name: address if name == "altro" else None)
        monkeypatch.setattr(peers_module, "ca_of", lambda name: "")
    return at


def _both(key: str) -> None:
    for code in ("en", "it"):
        assert LOCALES[code].get(key), f"{code}: {key}"


def _keys(source: str) -> set:
    return set(re.findall(r'\bt\("([a-zA-Z][\w.]*)"', source))


# ── 1 · una pagina sola ─────────────────────────────────────────────────────

def test_trasferimenti_non_e_piu_una_voce_del_menu():
    assert '"./modules/transfers.js"' not in BOOT
    assert not (ADMIN / "modules" / "transfers.js").exists(), "a file in modules/ is a panel"
    assert "register(" not in PIECES, "the pieces register nothing"


def test_i_suoi_gesti_stanno_nei_gesti_a_mano():
    assert 'import { peoplePackage, trustList } from "../people_package.js"' in MODULE
    hand = MODULE[MODULE.index("function byHand("):MODULE.index("// 2 · THE POLICIES")]
    assert "trustList(trusted, again)" in hand and "peoplePackage(me, rooms, again)" in hand
    # le rotte dei vecchi «Trasferimenti», tutte ancora chiamate
    for route in ("/admin/trusted-nodes/", "/admin/people-transfer/export",
                  "/admin/people-transfer/preview", "/admin/people-transfer/import"):
        assert route in PIECES, route


def test_ogni_frase_dei_gesti_a_mano_c_e_in_inglese_e_in_italiano():
    for key in _keys(PIECES):
        _both(key)
    _both("transfers.receive.why")   # «un pacchetto di che cosa?»
    assert "password" in LOCALES["it"]["transfers.receive.why"]


def test_il_vecchio_indirizzo_porta_alla_pagina_nuova_coi_gesti_aperti():
    assert 'aliases: ["transfers"]' in MODULE
    # la shell legge l'indirizzo e conosce gli alias, senza nominare i moduli
    assert "(m.aliases || []).includes(id)" in SHELL
    assert "transfers" not in SHELL and "sincronizzazione" not in SHELL
    assert "module.render(panel, api, arrived)" in SHELL
    # arrivati da lì: i gesti a mano aperti, e una riga che dice dove sono finiti
    assert 'arrived.alias === "transfers"' in MODULE
    assert "if (open) box.open = true" in MODULE
    _both("sync.moved")
    # `#room=…` resta della casa: l'indirizzo di un pannello è solo un nome
    assert r"/^[a-z][a-z0-9-]*$/i" in SHELL


def test_il_consiglio_del_campo_non_manda_piu_a_trasferimenti():
    said = node_kind.checks({"EM_NODE_KIND": "field"}, node_name="campo", kc_configured=True)
    (trusts,) = [c for c in said if c["code"] == "trusts-nobody"]
    assert "Sincronizzazione" in trusts["it"] and "Trasferimenti" not in trusts["it"]


# ── 2 · la pagina parla dal nodo in cui sei ─────────────────────────────────

@pytest.mark.parametrize("side", ["institutional", "field"])
def test_ogni_tipo_ha_le_sue_parole(side):
    for key in ("sync.title", "sync.lead", "sync.twin.title", "sync.twin.lead"):
        _both(f"{key}.{side}")
    assert "t(ctx.side ? `sync.title.${ctx.side}`" in MODULE
    assert "t(side ? `${key}.${side}` : key)" in MODULE


def test_i_titoli_sono_quelli_decisi():
    assert LOCALES["it"]["sync.twin.title.institutional"] == "1 · Aggiungi un nodo da campo"
    assert LOCALES["it"]["sync.twin.title.field"] == "1 · Collega questo nodo al centro"


def test_il_gesto_dell_altro_nodo_si_spiega_e_non_si_offre():
    twin = MODULE[MODULE.index("function twinSection("):MODULE.index("/** «All the people of the node»")]
    inst = twin[twin.index('if (side === "institutional") {'):twin.index('} else if (side === "field") {')]
    field = twin[twin.index('} else if (side === "field") {'):twin.index("} else {\n    const issue")]
    assert "issueCard" in inst and "acceptCard" not in inst
    assert "acceptCard" in field and "issueCard" not in field
    # …a parole, sì: l'istituzionale sa che il biglietto si importa di là
    assert "di là, non qui" in LOCALES["it"]["sync.twin.lead.institutional"]
    assert "Il biglietto lo prepara il centro" in LOCALES["it"]["sync.twin.lead.field"]


def test_un_nodo_che_non_dichiara_il_tipo_vede_quello_di_prima():
    assert 'side: kind === "institutional" || kind === "field" ? kind : ""' in MODULE
    twin = MODULE[MODULE.index("function twinSection("):MODULE.index("/** «All the people of the node»")]
    before = twin[twin.index("} else {\n    const issue"):]
    assert "fold(accept" in before and "fold(issue" in before


def test_la_rete_si_dice():
    _both("sync.net")
    it = LOCALES["it"]["sync.net"]
    assert "stessa rete" in it and "internet" in it and "sede" in it


# ── 3 · il preventivo ───────────────────────────────────────────────────────

def test_lo_spazio_di_una_cartella_si_misura(tmp_path):
    got = assets_module.room_left(assets_module.DirectoryAssetStore(tmp_path))
    assert got["known"] is True and got["where"] == "disk"
    assert 0 < got["free"] <= got["total"] == shutil.disk_usage(tmp_path).total


def test_lo_spazio_di_un_bucket_non_si_inventa(tmp_path):
    bucket = object.__new__(assets_module.S3AssetStore)
    bucket.bucket = "em-assets"
    got = assets_module.room_left(bucket, environ={})
    assert got["known"] is False and got["where"] == "bucket"
    assert "em-assets" in got["why"] and "EM_ASSET_DISK" in got["why"]
    # …a meno che chi installa non dichiari il disco su cui sta il bucket
    declared = assets_module.room_left(bucket, environ={"EM_ASSET_DISK": str(tmp_path)})
    assert declared["known"] is True and declared["where"] == "declared disk"
    gone = assets_module.room_left(bucket, environ={"EM_ASSET_DISK": str(tmp_path / "non-c-e")})
    assert gone["known"] is False and "could not be measured" in gone["why"]


def test_lo_spazio_della_memoria_non_c_e():
    got = assets_module.room_left(assets_module.InMemoryAssetStore())
    assert got["known"] is False and got["where"] == "memory"


def test_la_porta_firmata_dice_lo_spazio_solo_se_glielo_chiedi(client, monkeypatch, tmp_path):
    monkeypatch.setattr(main_module, "ASSET_STORE", assets_module.DirectoryAssetStore(tmp_path))
    asked = {}
    monkeypatch.setattr(transfer_module, "opened",
                        lambda body, fmt: (True, "", {"from": "campo", **asked}))
    plain = client.post("/v1/sync/ask", json={}).json()
    assert "space" not in plain
    asked["space"] = True
    said = client.post("/v1/sync/ask", json={}).json()
    assert said["space"]["known"] is True and said["space"]["free"] > 0


def test_la_bussata_porta_lo_spazio_del_pari_e_il_proprio(client, somewhere, monkeypatch):
    somewhere("https://192.168.1.214:8443/em")
    sent = []

    def answer(where, path, context, body, headers, timeout):
        sent.append(json.loads(body))
        return {"held": [], "missing": [], "space": {"known": True, "where": "disk",
                                                     "free": 5 * 2**30, "total": 64 * 2**30, "why": ""}}, ""

    monkeypatch.setattr(peers_module, "_post", answer)
    k = client.post("/v1/admin/peers/altro/knock", headers=AUTH).json()
    assert k["reached"] is True
    assert sent[0]["space"] is True and sent[0]["refs"] == [], "one trip, no digest, the question"
    assert k["space"]["free"] == 5 * 2**30 and k["space"]["known"] is True
    assert k["space_here"] is not None and "known" in k["space_here"]


def test_un_pari_di_prima_non_dice_lo_spazio_e_si_dice(client, somewhere, monkeypatch):
    somewhere("https://192.168.1.214:8443/em")
    monkeypatch.setattr(peers_module, "_post", lambda *a: ({"held": [], "missing": []}, ""))
    k = client.post("/v1/admin/peers/altro/knock", headers=AUTH).json()
    assert k["reached"] is True and k["space"]["known"] is False
    assert "older" in k["space"]["why"]


def test_un_pari_muto_non_ha_spazio(client, somewhere, monkeypatch):
    somewhere("https://192.168.1.214:8443/em")
    monkeypatch.setattr(peers_module, "_post", lambda *a: ({}, "https://… did not answer: refused"))
    k = client.post("/v1/admin/peers/altro/knock", headers=AUTH).json()
    assert k["reached"] is False and k["space"] is None


def test_la_velocita_e_misurata_e_non_inventata(client, somewhere, monkeypatch):
    somewhere("https://192.168.1.214:8443/em")
    monkeypatch.setattr(peers_module, "_post", lambda *a: ({"held": [], "missing": []}, ""))
    monkeypatch.setattr(main_module, "_SYNC_LAST", {})
    assert client.post("/v1/admin/peers/altro/knock", headers=AUTH).json()["speed"] is None
    # pochi byte: il tempo è quello delle strette di mano, non della linea
    main_module._sync_failed({"room_id": "scavo", "done": True, "sent": ["a"], "bytes_sent": 4096,
                              "seconds": {"bytes": 0.5}, "peer_reached": True}, "altro", how="by hand")
    assert client.post("/v1/admin/peers/altro/knock", headers=AUTH).json()["speed"] is None
    # un ritiro vero: 40 MiB in 8 s
    main_module._sync_failed({"room_id": "scavo", "done": True, "push_skipped": "not here yet",
                              "pull": {"done": True, "taken": ["x"] * 3, "bytes_taken": 40 * 2**20,
                                       "seconds": {"bytes": 8.0}}}, "altro", how="twinning round")
    speed = client.post("/v1/admin/peers/altro/knock", headers=AUTH).json()["speed"]
    assert speed["bytes_per_second"] == 5 * 2**20 and speed["direction"] == "taken"
    assert speed["bytes"] == 40 * 2**20 and speed["at"] and speed["room"] == "scavo"
    # un altro pari non presta la sua velocità
    assert main_module._sync_speed("un-altro") is None


def test_il_preventivo_dice_le_quattro_cose_e_quello_che_non_sa():
    for key in ("sync.est.title", "sync.est.files", "sync.est.filesDown", "sync.est.space",
                "sync.est.spaceUnknown", "sync.est.spaceField", "sync.est.time",
                "sync.est.timeUnknown", "sync.est.timeField", "sync.est.short", "sync.est.alone",
                "sync.time.minutes", "sync.time.hoursMinutes", "sync.est.go"):
        _both(key)
    assert "stima" in LOCALES["it"]["sync.est.time"], "an estimate, said so"
    assert "misurata" in LOCALES["it"]["sync.est.time"]
    # i numeri vengono da rotte che esistono: l'inventario, ciò che il centro
    # tiene per il campo, la bussata, il giro
    for call in ("`/rooms/${encodeURIComponent(id)}/inventory`",
                 "`/admin/twinning/peers/${encodeURIComponent(peer)}/waiting`",
                 "`/admin/peers/${encodeURIComponent(name)}/knock`",
                 "`/admin/twinning/peers/${encodeURIComponent(peer)}/round`"):
        assert call in MODULE, call


def test_tutta_la_stanza_senza_altre_scelte():
    _both("sync.issue.whole")
    card = MODULE[MODULE.index("function issueCard("):MODULE.index("/** The field side")]
    # le scelte di prima restano, piegate sotto «più avanti»
    later = card.index('t("sync.issue.later")')
    assert card.index('id="k-s-all"') > later and card.index('id="k-s-auto"') > later
    # e sul nodo dichiarato il giro automatico parte acceso: le stanze scendono da sole
    assert 'id="k-s-auto" ${side ? "checked" : ""}' in card


def _run_js(function_source: str, name: str, calls: list) -> list:
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    script = (function_source.replace("export function", "function")
              + "\nconst t = (k, v) => k + (v ? JSON.stringify(v) : '');"
              + f"\nconsole.log(JSON.stringify({json.dumps(calls)}.map((a) => {name}(...a))));")
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=20)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def _function(source: str, name: str) -> str:
    start = source.index(f"export function {name}(")
    return source[start:source.index("\n}\n", start) + 3]


def test_il_tempo_si_dice_arrotondato():
    got = _run_js(_function(MODULE, "about"), "about", [[30], [61], [9 * 60], [23 * 60], [3 * 3600 + 7 * 60], [7200]])
    assert got == ['sync.time.underMinute', 'sync.time.minutes{"n":2}', 'sync.time.minutes{"n":9}',
                   'sync.time.minutes{"n":25}', 'sync.time.hoursMinutes{"h":3,"m":10}', 'sync.time.hours{"h":2}']


# ── 4 · la salute del nodo ──────────────────────────────────────────────────

def test_speaks_e_capabilities_si_leggono_in_parole():
    got = _run_js(_function(HEALTH, "versionText"), "versionText", [
        [{"emjson": "3", "datamodel": "1.6.90", "connector_api": "1.1.0"}],
        [{"validate": True, "export_ttl": True, "room_holds": False}],
        ["1.6.0.dev182"], [None], [{}], [0]])
    assert got == ["emjson 3 · datamodel 1.6.90 · connector api 1.1.0",
                   "validate, export ttl · not: room holds", "1.6.0.dev182", "—", "—", "0"]
    assert not any("[object Object]" in g for g in got)


def test_i_fatti_e_le_versioni_passano_dalla_stessa_funzione():
    facts = HEALTH[HEALTH.index("function factsRow("):HEALTH.index("function human(")]
    assert "versionText(value)" in facts and "String(value)" not in facts
    assert "escapeHtml(versionText(value))" in HEALTH[HEALTH.index("function versions("):]


def test_un_volto_in_http_su_un_nodo_https_si_vede():
    env = {"EM_EMSTUDIO_WEB_URL": "http://strativerse-test.ispc.cnr.it/em/studio",
           "EM_CATALOG_PUBLIC": "https://strativerse-test.ispc.cnr.it/catalog"}
    assert node_health.plain_http_faces("https://strativerse-test.ispc.cnr.it/em", env) == [
        ("EM_EMSTUDIO_WEB_URL", "http://strativerse-test.ispc.cnr.it/em/studio")]
    # un nodo servito in http non ha niente da rimproverare ai suoi volti
    assert node_health.plain_http_faces("http://localhost:8000", env) == []


def test_chi_installa_lo_vede_nel_preflight(tmp_path, monkeypatch):
    env = complete(tmp_path)
    env["EM_EMSTUDIO_WEB_URL"] = "http://em.example.org/em/studio"
    found = preflight.problems(env)
    assert any("EM_EMSTUDIO_WEB_URL" in line and "https://" in line for line in found), found
    env["EM_EMSTUDIO_WEB_URL"] = "https://em.example.org/em/studio"
    assert preflight.problems(env) == []


def test_chi_gestisce_lo_vede_nella_console():
    said = node_kind.checks({"EM_NODE_KIND": "institutional",
                             "EM_EMSTUDIO_WEB_URL": "http://em.example.org/em/studio"},
                            public_base="https://em.example.org/em", node_name="cnr", kc_configured=True)
    (line,) = [c for c in said if c["code"] == "plain-http-face"]
    assert line["level"] == "warn" and "EM_EMSTUDIO_WEB_URL" in line["it"]
