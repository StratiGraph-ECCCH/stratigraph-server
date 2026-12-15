"""Un finto ARC: i due servizi della voce, quanto basta per provare il giro.

**Provvisorio per costruzione.** ARC porta la documentazione vera dei suoi due
servizi — streaming (WebSocket) e offline (REST), entrambi Whisper — entro
circa una settimana dal 15 dicembre 2026, e il codice nell'organizzazione
GitHub del progetto. Questo finto esiste perché il giro si possa provare prima:
StratiField manda, il nodo dà l'indirizzo, qualcosa risponde con un testo e dei
tempi. Quando arriva il contratto vero, questo si butta — e il modo di
accorgersene è che `/health` dice `"mock": true`.

Quello che imita, e NIENTE di più:

* `POST /transcribe` — riceve **l'indirizzo** di un audio (non i byte: è la
  decisione del 28 novembre, l'audio sta nel bucket del nodo e il motore lo
  legge) e rende un testo con i tempi;
* `WS /stream` — manda qualche parziale e poi un finale, come fa un motore in
  streaming mentre qualcuno parla.

Il testo non lo inventa: lo prende da `text` (o da `EM_MOCK_TEXT`), perché un
finto che improvvisa fa passare una prova che il vero non passerebbe.
"""

from __future__ import annotations

import asyncio
import os
from typing import Any, Dict, List

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from pydantic import BaseModel

app = FastAPI(title="arc-asr-mock", version="0.1.0")

DEFAULT_TEXT = os.environ.get(
    "EM_MOCK_TEXT",
    "US 105 lunghezza 2.1 metri larghezza 1.4 metri marrone scuro compatta")


class TranscribeIn(BaseModel):
    #: l'indirizzo che il nodo ha dato: `POST /v1/rooms/{room}/recordings/{ref}/address`
    url: str = ""
    language: str = "it"
    text: str = ""


def _segments(text: str) -> List[Dict[str, Any]]:
    """Una parola al decimo di secondo: tempi finti ma coerenti, che è quello
    che serve a chi li riallinea con l'audio."""
    words = [w for w in text.split() if w]
    out, t = [], 0.0
    for word in words:
        out.append({"start": round(t, 2), "end": round(t + 0.3, 2), "text": word})
        t += 0.4
    return out


@app.get("/health")
def health() -> Dict[str, Any]:
    return {"status": "ok", "mock": True, "engine": "arc-asr-mock",
            "services": ["transcribe", "stream"]}


@app.post("/transcribe")
def transcribe(body: TranscribeIn) -> Dict[str, Any]:
    if not body.url and not body.text:
        return {"error": "a transcription needs the address of the audio "
                         "(`url`), as the node hands it out"}
    said = body.text or DEFAULT_TEXT
    return {"engine": "arc-asr-mock", "mock": True, "language": body.language,
            "text": said, "segments": _segments(said), "read_from": body.url}


@app.websocket("/stream")
async def stream(socket: WebSocket) -> None:
    await socket.accept()
    try:
        asked = await socket.receive_json()
    except (WebSocketDisconnect, ValueError):
        return
    said = str((asked or {}).get("text") or DEFAULT_TEXT)
    words = [w for w in said.split() if w]
    try:
        partial = ""
        for word in words:
            partial = f"{partial} {word}".strip()
            await socket.send_json({"type": "partial", "text": partial})
            await asyncio.sleep(0.05)
        await socket.send_json({"type": "final", "text": said,
                                "segments": _segments(said),
                                "engine": "arc-asr-mock", "mock": True})
    except WebSocketDisconnect:
        return
    await socket.close()
