"""Le risposte di E.D. alle dieci domande della notte (27 dicembre 2026).

Quattro diventano codice:

* **A** · una finestra senza fuso (o con un fuso sconosciuto) si RIFIUTA con
  422 e non si scrive niente: l'errore lo vede chi configura, non chi paga la
  bolletta tre giorni dopo. Senza `window` e con `{}` resta come prima;
* **B** · il file in viaggio resta 404 (il byte qui non c'è) ma il corpo dice
  `state: in_transit`, da quale nodo, da quale stanza, da quando — e la testa
  lo dice nelle intestazioni. Un file davvero mancante resta com'era;
* **C** · il biglietto porta chi gestirà il campo (`operators`): l'emissione lo
  mostra, l'accettazione lo applica alle persone che il campo non ha ancora;
  l'import a mano resta una proposta;
* **D** · `fcn-up.sh` scrive `EM_TWINNING_URL` per un nodo istituzionale, e ne
  rispetta una già scritta.
"""

from __future__ import annotations

import pathlib
import subprocess

from fastapi.testclient import TestClient

from app import delivery, main as main_module, transfer
from app import people as people_module

from tests.test_le_politiche_3_e_4 import NOTTE, STANZA, case  # noqa: F401 — fixture per nome
from tests.test_il_guidatore_consegna import FOTO, _documento, _ref, ricevente  # noqa: F401
from tests.test_il_biglietto_e_il_ritiro import (  # noqa: F401 — fixture per nome
    ANNA, CARLA, _accetta, _emetti, coppia,
)

ROOT = pathlib.Path(__file__).resolve().parents[1]


# ══════════════════════════════════════════════════════════════════════════════
# A · LA FINESTRA SENZA FUSO SI RIFIUTA
# ══════════════════════════════════════════════════════════════════════════════

def _porta(client, **window):
    from app import peers
    peers.remember("nodo-mittente", "https://pi-isn.invalid/em", by="prova")
    return client.put("/v1/admin/sync/auto", json={
        "enabled": True, "peer": "nodo-mittente", "rooms": [STANZA], **window})


def test_senza_tz_la_finestra_si_rifiuta_e_non_si_scrive_niente(case):
    client = TestClient(main_module.app)
    assert _porta(client, window=NOTTE).status_code == 200
    for senza in ({"from": "22:00", "to": "06:00", "outside": "graph"},
                  {"from": "22:00", "to": "06:00", "tz": "  "}):
        r = client.put("/v1/admin/sync/auto", json={"enabled": True, "window": senza})
        assert r.status_code == 422, r.text
        detail = r.json()["detail"]
        assert "tz" in detail and "Europe/Rome" in detail and "server" in detail, detail
    assert delivery.auto_policy()["window"]["tz"] == "Europe/Rome", "il rifiuto non scrive"


def test_un_fuso_sconosciuto_si_rifiuta_allo_stesso_modo(case):
    client = TestClient(main_module.app)
    r = _porta(client, window={"from": "22:00", "to": "06:00", "tz": "Europa/Roma"})
    assert r.status_code == 422 and "Europa/Roma" in r.json()["detail"], r.text
    assert delivery.auto_policy()["enabled"] is False, "niente scritto"


def test_senza_finestra_e_con_graffe_vuote_resta_come_prima(case):
    client = TestClient(main_module.app)
    r = _porta(client)
    assert r.status_code == 200 and r.json()["window"] is None
    assert _porta(client, window=NOTTE).json()["window"]["on"] is True
    assert client.put("/v1/admin/sync/auto", json={"enabled": True, "window": {}}).json()["window"] is None


def test_una_finestra_vecchia_senza_fuso_non_impedisce_di_spegnere(case, monkeypatch):
    """Scritta prima di oggi (o a mano nel file): si legge spenta con la sua
    frase, e spegnere il giro, o cambiare le stanze, non la rifiuta."""
    monkeypatch.setattr(delivery, "_MEMORY", {
        "enabled": True, "peer": "nodo-mittente", "rooms": [STANZA], "every": 300,
        "window": {"from": "22:00", "to": "06:00", "outside": "graph"}})
    client = TestClient(main_module.app)
    assert delivery.auto_policy()["window"]["on"] is False
    r = client.put("/v1/admin/sync/auto", json={"enabled": False})
    assert r.status_code == 200, r.text
    assert r.json()["enabled"] is False and "tz" in r.json()["window"]["why"]


def test_il_biglietto_non_si_emette_con_una_finestra_senza_fuso(coppia):
    r = _emetti(coppia, policies={"enabled": True,
                                  "window": {"from": "22:00", "to": "06:00"}})
    assert r.status_code == 422 and "tz" in r.json()["detail"], r.text


# ══════════════════════════════════════════════════════════════════════════════
# B · IL FILE IN VIAGGIO SI DICE
# ══════════════════════════════════════════════════════════════════════════════

def _in_viaggio(client, ref):
    env = transfer.sealed(delivery.ROOM, "nodo-mittente", room=STANZA, title="Scavo",
                          container_refs=[STANZA], created_by=None, acl={},
                          document=_documento(ref), absent=[],
                          in_transit=[{"ref": ref, "home": "scavo-campo", "size": len(FOTO),
                                       "media_type": "image/jpeg"}])
    r = client.post("/v1/sync/room", json=env)
    assert r.status_code == 200, r.text


def test_il_file_in_viaggio_e_404_e_il_corpo_dice_da_dove(case):
    client = TestClient(main_module.app)
    ref = _ref(FOTO)
    _in_viaggio(client, ref)
    since = case["homes"].away(ref)[STANZA]["since"]
    for path in (f"/v1/rooms/{STANZA}/asset/{ref}", f"/v1/assets/{ref}"):
        r = client.get(path)
        assert r.status_code == 404, (path, r.text)
        body = r.json()
        assert body["state"] == "in_transit", body
        assert body["home"] == {"node": "nodo-mittente", "room": "scavo-campo", "since": since}
        assert body["room"] == STANZA
        assert "nodo-mittente" in body["detail"] and ref in body["detail"]
        # la testa: niente corpo, le stesse cose nelle intestazioni
        h = client.head(path)
        assert h.status_code == 404
        assert h.headers["X-EM-State"] == "in_transit"
        assert h.headers["X-EM-From-Node"] == "nodo-mittente"
        assert h.headers["X-EM-From-Room"] == "scavo-campo"


def test_un_file_davvero_mancante_resta_com_era(case):
    client = TestClient(main_module.app)
    ref = _ref(b"mai visto da nessuno")
    r = client.get(f"/v1/assets/{ref}")
    assert r.status_code == 404 and r.json() == {"detail": f"no asset {ref}"}
    h = client.head(f"/v1/assets/{ref}")
    assert h.status_code == 404 and "X-EM-State" not in h.headers


def test_arrivato_il_byte_il_file_si_serve(case):
    client = TestClient(main_module.app)
    ref = _ref(FOTO)
    _in_viaggio(client, ref)
    case["store"].put(FOTO, "image/jpeg")
    r = client.get(f"/v1/rooms/{STANZA}/asset/{ref}")
    assert r.status_code == 200 and r.content == FOTO


def test_chi_non_ha_ruolo_nella_stanza_non_impara_da_dove(case, monkeypatch):
    """Il corpo nomina un nodo e una stanza: lo legge chi ha un ruolo nella
    stanza che aspetta i byte. Per gli altri, il 404 di sempre."""
    client = TestClient(main_module.app)
    ref = _ref(FOTO)
    _in_viaggio(client, ref)
    monkeypatch.setattr(main_module, "authorize", lambda *a, **k: None)
    r = client.get(f"/v1/assets/{ref}")
    assert r.status_code == 404 and r.json() == {"detail": f"no asset {ref}"}


# ══════════════════════════════════════════════════════════════════════════════
# C · IL BIGLIETTO PORTA CHI GESTISCE IL CAMPO
# ══════════════════════════════════════════════════════════════════════════════

def test_il_biglietto_nomina_gli_operatori_e_l_emissione_lo_mostra(coppia):
    r = _emetti(coppia, operators=[ANNA])
    assert r.status_code == 200, r.text
    e = r.json()
    assert e["operators"] == [{"orcid": ANNA, "name": "Anna"}], e
    assert e["ticket"]["operators"] == [ANNA]
    profiles = {p["orcid"]: p["profile"] for p in e["ticket"]["people"]["people"]}
    assert profiles == {ANNA: "super", CARLA: "user"}, "il profilo proposto, per ciascuno"

    preso = _accetta(coppia, e["ticket"], e["fingerprint_spoken"])
    assert preso.status_code == 200, preso.text
    assert preso.json()["people"]["profiles_applied"] == [ANNA]
    with coppia["campo"].attivo():
        reg = people_module.registry().all()
        assert reg[ANNA].profile == "super" and reg[CARLA].profile == "user"


def test_senza_operatori_tutti_arrivano_come_prima(coppia):
    e = _emetti(coppia).json()
    assert e["operators"] == []
    assert {p["profile"] for p in e["ticket"]["people"]["people"]} == {"user"}
    preso = _accetta(coppia, e["ticket"], e["fingerprint_spoken"]).json()
    assert preso["people"]["profiles_applied"] == []


def test_un_operatore_nominato_viaggia_anche_se_non_e_nelle_stanze(coppia):
    DORA = "0000-0001-5109-3700"
    with coppia["centro"].attivo():
        people_module.registry().put(people_module.Person(DORA, "Dora", "user"))
    e = _emetti(coppia, operators=[DORA]).json()
    assert DORA in {p["orcid"] for p in e["ticket"]["people"]["people"]}


def test_il_biglietto_non_cambia_chi_il_campo_ha_gia(coppia):
    with coppia["campo"].attivo():
        people_module.registry().put(people_module.Person(ANNA, "Anna", "user"))
    e = _emetti(coppia, operators=[ANNA]).json()
    preso = _accetta(coppia, e["ticket"], e["fingerprint_spoken"]).json()
    assert preso["people"]["profiles_applied"] == []
    assert any(ANNA in n and "already" in n for n in preso["notes"] + preso["people"]["notes"])
    with coppia["campo"].attivo():
        assert people_module.registry().all()[ANNA].profile == "user"


def test_un_operatore_che_non_e_un_orcid_si_rifiuta(coppia):
    r = _emetti(coppia, operators=["non-un-orcid"])
    assert r.status_code == 422, r.text


def test_l_import_a_mano_resta_una_proposta(coppia):
    e = _emetti(coppia, operators=[ANNA]).json()
    package = e["ticket"]["people"]
    with coppia["campo"].attivo():
        transfer.trust("centro", e["ticket"]["public_key"], by="prova")
        r = coppia["c"].post("/v1/admin/people-transfer/import", json={"package": package})
        assert r.status_code == 200, r.text
        assert r.json()["profiles_applied"] == []
        assert people_module.registry().all()[ANNA].profile == "user"


# ══════════════════════════════════════════════════════════════════════════════
# D · L'INDIRIZZO DEL GEMELLAGGIO, SCRITTO UNA VOLTA
# ══════════════════════════════════════════════════════════════════════════════

def _twinning_url(kind: str, base: str, told: str = "") -> str:
    """`sg_twinning_url` di `dev-stack/platform.sh`, la riga che `fcn-up.sh`
    scrive in `.fcn-indirizzo.env` (letto dal server come env_file)."""
    out = subprocess.run(
        ["bash", "-c", '. ./platform.sh && sg_twinning_url "$1" "$2" "$3"', "_", kind, base, told],
        cwd=ROOT / "dev-stack", check=True, capture_output=True, text=True)
    return out.stdout.strip()


def test_fcn_scrive_l_indirizzo_per_un_istituzionale():
    assert _twinning_url("institutional", "https://pi-isn.local:8443/em") == \
        "https://pi-isn.local:8443/em"


def test_fcn_rispetta_un_indirizzo_gia_detto():
    assert _twinning_url("institutional", "https://pi-isn.local:8443/em",
                         "https://192.168.1.192:8443/em") == "https://192.168.1.192:8443/em"


def test_fcn_non_scrive_niente_per_un_campo_o_un_banco():
    assert _twinning_url("field", "https://mac.local:8443/em") == ""
    assert _twinning_url("", "https://em.localhost:8443/em") == ""


def test_fcn_up_scrive_la_riga_nel_file_degli_indirizzi():
    s = (ROOT / "dev-stack" / "fcn-up.sh").read_text()
    blocco = s[s.index('INDIRIZZO_FILE=".fcn-indirizzo.env"'):s.index('> "$INDIRIZZO_FILE"')]
    assert "sg_twinning_url" in blocco and "EM_TWINNING_URL=${_twin_url}" in blocco
