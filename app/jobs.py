"""IL LAVORO, E IL REGISTRO DEI LAVORI — una faccia sola per due mestieri.

E.D., 22 dicembre 2026: ODM e la proiezione dietro un'interfaccia neutra —
lancia, stato, risultati — «così che un domani possa uscire in un servizio a
parte senza cambiare le porte REST».

Questo è l'oggetto «lavoro» che le due porte restituiscono, ed è lo stesso per
tutte e due di proposito: chi ha scritto un client che segue una ricostruzione
sa già seguire una proiezione, e il giorno in cui arriva un terzo mestiere non
nasce un terzo modo di dire «sto lavorando».

Qualche campo nasce dalla fotogrammetria e per una proiezione resta al suo
valore di partenza (`task_uuid`, `image_count`, `mode`). Non è una svista: un
campo in più che vale `null` costa una riga a chi legge, mentre due forme
diverse di lavoro costano un ramo in ogni client. Il giorno in cui un mestiere
vuole dire qualcosa che qui non c'è, si aggiunge a `result`, che è libero.
"""

from __future__ import annotations

import os
import threading
import time
import uuid as _uuid
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

#: quanti lavori finiti ricordare. Piccolo: il registro è una cortesia per un
#: client che ha chiesto tardi, non un archivio — l'ARCHIVIO è il grafo.
JOB_HISTORY = int(os.environ.get("EM_PHOTOGRAMMETRY_HISTORY", "50"))


@dataclass
class Job:
    """One reconstruction, as a client polls it."""

    job_id: str
    room_id: str
    status: str = "queued"          # queued · staging · running · done · failed
    author: Optional[str] = None
    #: dev28 · how the person who asked had entered (`identity.signature_auth`),
    #: stamped on the job's ops by the relay like the author
    auth: Optional[Dict[str, Any]] = None
    mode: str = "local"
    created_at: float = field(default_factory=time.time)
    finished_at: Optional[float] = None
    #: the engine's own id. Present as soon as the task is accepted, and it is
    #: what somebody uses to find a run this process has forgotten.
    task_uuid: Optional[str] = None
    progress: float = 0.0
    image_count: int = 0
    detail: str = ""
    error: Optional[str] = None
    result: Dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> Dict[str, Any]:
        return {"job_id": self.job_id, "room_id": self.room_id,
                "status": self.status, "author": self.author, "mode": self.mode,
                "created_at": self.created_at, "finished_at": self.finished_at,
                "task_uuid": self.task_uuid, "progress": self.progress,
                "image_count": self.image_count, "detail": self.detail,
                "error": self.error, "result": dict(self.result)}


class JobRegistry:
    """The jobs this process knows about. Bounded, and honest about it."""

    def __init__(self, history: int = JOB_HISTORY) -> None:
        self._jobs: "OrderedDict[str, Job]" = OrderedDict()
        self._lock = threading.Lock()
        self._history = max(1, history)

    def new(self, room_id: str, *, author: Optional[str], mode: str,
            auth: Optional[Dict[str, Any]] = None) -> Job:
        job = Job(job_id=_uuid.uuid4().hex, room_id=room_id, author=author, auth=auth,
                  mode=mode)
        with self._lock:
            self._jobs[job.job_id] = job
            self._trim()
        return job

    def trim(self) -> None:
        """Drop the oldest FINISHED jobs past the history. Called on every new
        job; exposed so a caller (and a test) can force it without one."""
        with self._lock:
            self._trim()

    def get(self, job_id: str) -> Optional[Job]:
        with self._lock:
            return self._jobs.get(job_id)

    def list(self, room_id: Optional[str] = None) -> List[Job]:
        with self._lock:
            jobs = list(self._jobs.values())
        if room_id:
            jobs = [j for j in jobs if j.room_id == room_id]
        return sorted(jobs, key=lambda j: j.created_at, reverse=True)

    def _trim(self) -> None:
        # `is not None`, not truthiness: a job that finished at epoch 0 is a job
        # that finished, and the falsy read kept them all for ever (measured).
        finished = [j for j in self._jobs.values() if j.finished_at is not None]
        while len(finished) > self._history:
            oldest = min(finished, key=lambda j: j.finished_at or 0)
            self._jobs.pop(oldest.job_id, None)
            finished.remove(oldest)
