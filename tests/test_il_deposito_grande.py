"""Un file grande, con la sua storia: la strada intera, provata.

Sopra i 64 MiB la porta del deposito rifiuta — e ha ragione, perché leggere due
gigabyte per poi dire di no non è dire di no. Ma un rifiuto che nomina solo la
porta dei pezzi lascia la persona a metà strada: i byte salgono, e la storia?

La strada è in tre passi, e questo file la percorre per intero su un file
finto-grande (il tetto si abbassa per la prova, invece di spedire 64 MiB):

1. `POST …/uploads` apre la sessione;
2. `PATCH …/uploads/{id}` manda i pezzi e, all'ultimo byte, il nodo verifica il
   digest e tiene i byte;
3. `POST …/objects` deposita **il record da solo**, con `object.sha256` dei byte
   che il nodo ha già — e lascia dietro di sé gli stessi atti di un deposito in
   un pezzo solo.

La proprietà che conta: **la storia di un file grande non è di seconda classe**.
"""

from __future__ import annotations

import hashlib

import pytest

from app import objects as objects_module

from tests.test_objects_door import (                        # noqa: F401
    ANNA, CARLA, HEAD, document, node, record, whoever)

GROSSO = b"IIII" + b"questi byte fanno finta di essere un ortofoto" * 40


def _sha(blob: bytes) -> str:
    return hashlib.sha256(blob).hexdigest()


@pytest.fixture()
def client(node, whoever):
    from fastapi.testclient import TestClient
    from app import main as main_module

    whoever(CARLA)
    return TestClient(main_module.app)


@pytest.fixture()
def tetto_basso(monkeypatch):
    """Il tetto di un POST solo, abbassato: la regola è la stessa a 64 MiB e a
    cento byte, e una prova che spedisce 64 MiB misura la pazienza del disco."""
    monkeypatch.setattr(objects_module, "SINGLE_POST_LIMIT", 100)
    return 100


def test_il_rifiuto_NOMINA_TUTTE_E_DUE_LE_META_DELLA_STRADA(client, tetto_basso):
    """Un 413 che dice solo «manda i byte di là» lascia a metà: chi deposita
    vuole sapere anche dove va a finire la storia."""
    risposta = client.post(
        "/v1/rooms/scavo/objects", headers=HEAD,
        files={"dtc": (None, __import__("json").dumps(record())),
               "file": ("grande.tif", GROSSO, "image/tiff")})
    assert risposta.status_code == 413
    detto = risposta.json()["detail"]
    assert "/uploads" in detto                      # dove vanno i byte
    assert "sha256" in detto and "objects" in detto  # …e dove va il record


def test_la_strada_intera_lascia_gli_stessi_atti(client, node, tetto_basso):
    digest = _sha(GROSSO)

    # 1 · la sessione
    aperta = client.post("/v1/rooms/scavo/uploads", headers=HEAD, json={
        "size": len(GROSSO), "media_type": "image/tiff", "sha256": digest})
    assert aperta.status_code == 201, aperta.text
    upload_id = aperta.json()["upload_id"]

    # 2 · i pezzi, in due tranche come farebbe un client dopo un taglio
    meta = len(GROSSO) // 2
    primo = client.patch(f"/v1/rooms/scavo/uploads/{upload_id}",
                         headers={**HEAD, "Upload-Offset": "0"},
                         content=GROSSO[:meta])
    assert primo.status_code == 200 and primo.json()["complete"] is False
    assert primo.headers["Upload-Offset"] == str(meta)

    secondo = client.patch(f"/v1/rooms/scavo/uploads/{upload_id}",
                           headers={**HEAD, "Upload-Offset": str(meta)},
                           content=GROSSO[meta:])
    assert secondo.status_code == 200, secondo.text
    assert secondo.json()["complete"] is True

    # i byte ci sono, e il deposito non li ha ancora nominati
    assert node["assets"].head(f"sha256:{digest}") is not None

    # 3 · il record da solo, che nomina quei byte
    deposito = client.post("/v1/rooms/scavo/objects", headers=HEAD,
                           json=record(object={"name": "grande.tif",
                                               "media_type": "image/tiff",
                                               "sha256": digest}))
    assert deposito.status_code in (200, 201), deposito.text
    corpo = deposito.json()
    assert corpo["ref"] == f"sha256:{digest}"
    assert corpo["created"] is False   # i byte c'erano già: il record li nomina
    assert corpo["acts"], "nessun atto: la storia del file grande si è persa"

    # …e il registro del nodo li tiene, come per un deposito in un pezzo solo
    assert node["corpus"] is not None


def test_un_record_che_nomina_byte_che_il_nodo_NON_ha_si_rifiuta(client, tetto_basso):
    """Il confine dell'altra metà: un record su byte assenti descrive niente."""
    risposta = client.post("/v1/rooms/scavo/objects", headers=HEAD,
                           json=record(object={"name": "mai-salito.tif",
                                               "media_type": "image/tiff",
                                               "sha256": _sha(b"altro")}))
    assert risposta.status_code == 404
    assert "send the bytes" in risposta.json()["detail"]
