"""Bussare a un nodo fidato: la busta firmata, e l'indirizzo scritto a parte.

E.D., 19 dicembre 2026, scegliendo la coppia su cui lavorare — il nodo
istituzionale del CNR più un solo nodo da campo. Perché la sincronizzazione
parta serve che un nodo possa CHIEDERE qualcosa all'altro, e qui si decide come
lo fa.

Un pacchetto di persone lo porta una persona, che sa anche accedere. Un nodo
che chiede «di questi digest quali hai?» non ha nessuno che lo porti e nessuno
che digiti una password, e tenere il token di un altro nodo nella propria
configurazione vorrebbe dire custodire il segreto di qualcun altro. Allora
parla la chiave che il nodo ha già: la stessa firma Ed25519 e la stessa lista
di fiducia dei pacchetti di persone, con una parola diversa dentro la busta.

E l'indirizzo sta in un registro suo, perché **la fiducia e la strada sono due
fatti diversi**: la chiave la guarda un gestore una volta sola, l'indirizzo lo
scrive lui e nessun messaggio glielo cambia sotto le mani. Da cui la regola:
prima l'impronta, poi la strada; e togliere la fiducia spegne subito anche la
strada, senza dover ripulire un secondo file.
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from app import main as main_module
from app import peers, reconcile, transfer

client = TestClient(main_module.app)

UN_DIGEST = "sha256:" + "0" * 64


@pytest.fixture(autouse=True)
def pulisci():
    for name in list(transfer.trusted()):
        transfer.distrust(name)
    for name in list(peers.all()):
        peers.forget(name)
    yield


def _fidati_di_me(nome="scavo"):
    """Questo nodo si fida della propria chiave sotto un altro nome: basta a
    provare la porta, perché la firma è la stessa che un pari produrrebbe."""
    transfer.trust(nome, transfer.public_b64(), by="prova")
    return nome


def test_la_strada_si_scrive_solo_per_chi_e_gia_fidato():
    with pytest.raises(ValueError) as caduta:
        peers.remember("sconosciuto", "https://em.example.org/em", by="prova")
    assert "trust list" in str(caduta.value)
    _fidati_di_me("scavo")
    got = peers.remember("scavo", "https://em.example.org/em/", by="prova")
    assert got["address"] == "https://em.example.org/em"      # la barra si toglie una volta


def test_un_indirizzo_non_porta_segreti():
    _fidati_di_me("scavo")
    for brutto in ("https://em.example.org/em?token=abc", "ftp://em.example.org",
                   "https://em.example.org/em#qui", "non-un-indirizzo", ""):
        with pytest.raises(ValueError):
            peers.remember("scavo", brutto, by="prova")


def test_togliere_la_fiducia_spegne_anche_la_strada():
    _fidati_di_me("scavo")
    peers.remember("scavo", "https://em.example.org/em", by="prova")
    assert peers.address_of("scavo") == "https://em.example.org/em"
    transfer.distrust("scavo")
    assert peers.address_of("scavo") is None, \
        "una strada verso un nodo non più fidato non è una strada"


def test_la_busta_firmata_apre_la_porta():
    nome = _fidati_di_me("scavo")
    busta = transfer.sealed(reconcile.ASK, nome, refs=[UN_DIGEST])
    answer = client.post("/v1/sync/ask", json=busta)
    assert answer.status_code == 200
    detto = answer.json()
    # dal 28 dic 2026 la porta firmata dice anche la sua ora (l'orologio del campo)
    assert detto.pop("now").endswith("Z")
    assert detto == {"held": [], "missing": [UN_DIGEST], "asked": 1}


def test_una_busta_di_un_nodo_sconosciuto_resta_fuori():
    busta = transfer.sealed(reconcile.ASK, "mai-visto", refs=[UN_DIGEST])
    answer = client.post("/v1/sync/ask", json=busta)
    assert answer.status_code == 403
    assert "trust list" in answer.json()["detail"]


def test_una_busta_ritoccata_dopo_la_firma_resta_fuori():
    nome = _fidati_di_me("scavo")
    busta = transfer.sealed(reconcile.ASK, nome, refs=[UN_DIGEST])
    busta["refs"] = ["sha256:" + "1" * 64]
    answer = client.post("/v1/sync/ask", json=busta)
    assert answer.status_code == 403
    assert "changed after it was signed" in answer.json()["detail"]


def test_ogni_porta_conosce_una_parola_sola():
    """Un pacchetto di persone non entra dalla sincronizzazione, e viceversa:
    il formato si verifica contro quello che la porta si aspetta, mai contro
    quello che la busta dichiara di essere."""
    nome = _fidati_di_me("scavo")
    altra = transfer.sealed(transfer.FORMAT, nome, people=[])
    answer = client.post("/v1/sync/ask", json=altra)
    assert answer.status_code == 403
    assert reconcile.ASK in answer.json()["detail"]
    buona, _why, _p = transfer.check(transfer.sealed(reconcile.ASK, nome, refs=[]))
    assert buona is False


def test_il_pacchetto_di_persone_continua_a_funzionare():
    nome = _fidati_di_me("scavo")
    buona, why, payload = transfer.check(transfer.sealed(transfer.FORMAT, nome, people=[]))
    assert buona is True and why == "" and payload["from"] == nome


def test_gli_indirizzi_si_elencano_e_si_dimenticano():
    _fidati_di_me("scavo")
    client.put("/v1/admin/peers/scavo", json={"address": "https://em.example.org/em"})
    elenco = client.get("/v1/admin/peers").json()
    assert [p["name"] for p in elenco] == ["scavo"]
    assert elenco[0]["address"] == "https://em.example.org/em" and elenco[0]["trusted"] is True
    assert client.delete("/v1/admin/peers/scavo").json()["forgotten"] is True
    assert client.get("/v1/admin/peers").json() == []


def test_una_strada_per_uno_sconosciuto_si_rifiuta_con_una_frase():
    answer = client.put("/v1/admin/peers/sconosciuto", json={"address": "https://em.example.org/em"})
    assert answer.status_code == 409
    assert "public key first" in answer.json()["detail"]


# ── il piano, che guarda e non muove ─────────────────────────────────────────

def test_un_pari_muto_lascia_le_famiglie_vuote_e_dice_perche(monkeypatch):
    """Un pari che non risponde **non** è un pari che non ha niente. Se le
    famiglie si riempissero lo stesso, il piano proporrebbe di rimandargli
    tutto quanto — il modo più costoso possibile di sbagliare."""
    _fidati_di_me("scavo")
    peers.remember("scavo", "https://nessuno.invalid/em", by="prova")
    risposta, perche = peers.ask("scavo", ["sha256:" + "0" * 64], sender="qui", timeout=1)
    assert risposta == {} and "did not answer" in perche


def test_senza_indirizzo_la_frase_dice_che_cosa_manca():
    _fidati_di_me("scavo")
    risposta, perche = peers.ask("scavo", [UN_DIGEST], sender="qui")
    assert risposta == {} and "has no address" in perche


def test_la_domanda_si_fa_a_pagine(monkeypatch):
    """Una stanza con molte foto non diventa un corpo di richiesta illeggibile:
    la risposta non dipende dall'ordine, quindi si chiede a pagine."""
    _fidati_di_me("scavo")
    peers.remember("scavo", "https://em.example.org/em", by="prova")
    pagine = []

    class _Risposta:
        def __init__(self, payload): self._p = payload
        def read(self): import json as j; return j.dumps(self._p).encode()
        def __enter__(self): return self
        def __exit__(self, *a): return False

    import urllib.request as ur

    def apri(request, timeout=0, context=None):
        import json as j
        busta = j.loads(request.data.decode())
        pagine.append(len(busta["refs"]))
        return _Risposta({"held": [], "missing": busta["refs"], "asked": len(busta["refs"])})

    monkeypatch.setattr(ur, "urlopen", apri)
    molti = [f"sha256:{n:064x}" for n in range(7)]
    risposta, perche = peers.ask("scavo", molti, sender="qui", chunk=3)
    assert perche == "" and pagine == [3, 3, 1]
    assert risposta == {r: False for r in molti}


# ── la radice del pari, e il bussare che bussa davvero (20 dic 2026) ─────────
#
# Dal banco Mac↔Pi: due dev-stack sono due autorità di certificazione diverse,
# il piano rispondeva `CERTIFICATE_VERIFY_FAILED` e l'unico rimedio era toccare
# a mano il magazzino di radici dentro al contenitore — una toppa che il primo
# riavvio cancella. E, peggio, una stanza senza file dichiarava il pari
# raggiunto mentre quel canale era rotto.

def _una_radice_vera():
    """Un certificato autofirmato, fatto qui: provare la radice di qualcun
    altro vorrebbe dire provare la sua scadenza insieme al nostro codice."""
    import datetime
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ed25519
    from cryptography.x509.oid import NameOID

    key = ed25519.Ed25519PrivateKey.generate()
    chi = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "prova")])
    ora = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(chi).issuer_name(chi)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(ora - datetime.timedelta(days=1))
            .not_valid_after(ora + datetime.timedelta(days=30))
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
            .sign(key, None))
    return cert.public_bytes(serialization.Encoding.PEM).decode()


def test_la_radice_si_dichiara_con_la_strada():
    _fidati_di_me("scavo")
    pem = _una_radice_vera()
    got = peers.remember("scavo", "https://pi.local:8443/em", by="prova", ca=pem)
    assert got["ca"] == pem.strip()
    assert peers.ca_of("scavo") == pem.strip()


def test_una_radice_che_non_carica_si_rifiuta_subito():
    """Meglio adesso, con una frase, che la sera in cui la rete c'è."""
    _fidati_di_me("scavo")
    for finta in ("-----BEGIN CERTIFICATE-----\nnon sono un certificato\n-----END CERTIFICATE-----",
                  "una password incollata per sbaglio"):
        with pytest.raises(ValueError) as caduta:
            peers.remember("scavo", "https://pi.local:8443/em", by="prova", ca=finta)
        assert "PEM certificate" in str(caduta.value)


def test_senza_fiducia_cade_anche_la_radice():
    _fidati_di_me("scavo")
    peers.remember("scavo", "https://pi.local:8443/em", by="prova", ca=_una_radice_vera())
    transfer.distrust("scavo")
    assert peers.ca_of("scavo") == "" and peers.address_of("scavo") is None


def test_la_lista_dice_se_una_radice_c_e_senza_ripeterla():
    _fidati_di_me("scavo")
    pem = _una_radice_vera()
    fatto = client.put("/v1/admin/peers/scavo",
                       json={"address": "https://pi.local:8443/em", "ca": pem}).json()
    assert fatto["ca_declared"] is True
    elenco = client.get("/v1/admin/peers").json()
    assert elenco[0]["ca_declared"] is True
    assert pem not in json.dumps(elenco), "la radice non si riecheggia: basta sapere che c'è"


def test_una_radice_storta_dalla_rotta_e_un_rifiuto_con_una_frase():
    _fidati_di_me("scavo")
    answer = client.put("/v1/admin/peers/scavo",
                        json={"address": "https://pi.local:8443/em", "ca": "boh"})
    assert answer.status_code == 409 and "PEM certificate" in answer.json()["detail"]


def test_si_bussa_anche_senza_niente_da_chiedere(monkeypatch):
    """Il difetto misurato: con zero digest il ciclo delle pagine girava a
    vuoto e la risposta tornava senza che nessuno avesse parlato con nessuno —
    «raggiunto» era una supposizione. Adesso è un viaggio, quindi una misura."""
    _fidati_di_me("scavo")
    peers.remember("scavo", "http://em.example.org/em", by="prova")
    bussate = []

    class _Risposta:
        def read(self): return b'{"held": [], "missing": [], "asked": 0}'
        def __enter__(self): return self
        def __exit__(self, *a): return False

    import urllib.request as ur
    monkeypatch.setattr(ur, "urlopen", lambda request, timeout=0, context=None:
                        (bussate.append(request.full_url), _Risposta())[1])
    risposta, perche = peers.ask("scavo", [], sender="qui")
    assert perche == "" and risposta == {}
    assert bussate == ["http://em.example.org/em/v1/sync/ask"]
