"""Che classe è questa macchina: la lettura, le soglie, il collaudo (E.D., 29 dic 2026).

Punto 3 delle decisioni di E.D. del 29 dicembre 2026: il nodo guarda la macchina
su cui gira e dice «sei classe A / B / C» oppure «non arrivi alla classe A», e
che cosa aspettarsi. Serve a chi accende un nodo per la prima volta e non sa
che cosa può chiedere al computer che ha davanti.

Tre pezzi, in quest'ordine:

1. **la lettura della macchina** (`read_machine`): processore e cuori, memoria
   (quella della macchina e quella del container, tenute distinte), GPU NVIDIA
   e la sua memoria, disco libero, architettura, se si gira dentro WSL. Da
   `/proc`, `/sys`, `sysctl`, `nvidia-smi` quando c'è. **Dove un dato non si
   legge, si scrive che non lo si sa** — e il perché — invece di indovinarlo;
2. **le soglie, in un posto solo** (`MINIMUM`, `CLASSES`, `BELOW_A`): copiate
   dalla tabella della chat «Il nodo da campo» con la provenienza e la data.
   Cambiare le soglie vuol dire cambiare quella tabella e nient'altro: anche le
   parole di «che cosa aspettarsi» stanno lì;
3. **il collaudo breve** (`run_probe`): tre o quattro file vocali mandati al
   motore di ARC in modo `rec`, cronometrati dallo Stop. Gira in sottofondo
   (`loop`, avviato da `_lifespan`), non ritarda l'accensione e non la può
   impedire. I numeri si tengono con la data e la macchina su cui sono stati
   presi (`<registro>/node_class.json`): la pagina mostra quelli misurati lì.

Senza collaudo la classe si dà lo stesso, sui requisiti, e si dice che la prova
vocale manca e che cosa cambierebbe averla. Un requisito che non si è potuto
leggere non concede la classe da solo: la può concedere il collaudo, che misura
proprio quello che il requisito voleva garantire.
"""

from __future__ import annotations

import base64
import datetime as _dt
import hashlib
import json
import math
import os
import pathlib
import shutil
import statistics
import subprocess
import sys
import threading
import time
import wave
from typing import Any, Callable, Dict, List, Optional, Tuple

# ── LE SOGLIE ────────────────────────────────────────────────────────────────
#
# Provenienza: brain/sistema/handoff/2026-12-29-per-la-chat-del-server-le-soglie-
# delle-classi-del-nodo.md, dalla chat «Il nodo da campo · la coppia che si
# sincronizza», 29 dicembre 2026. Soglie PROVVISORIE scelte da E.D. il 29 dic
# alle 09:10: B e C misurate (28 dic, 115 file vocali veri del kit), A stimata e
# «da misurare» finché non c'è un mini-PC ARM da 16 GB. Le aggiorna quella chat,
# quando arrivano la classe A e il portatile (MacBook Pro Intel 2020, 64 GB).
#
# Le unità: la memoria in GiB, il disco in GB (10^9, come lo scrivono i dischi).
# I «cuori» sono i processori logici che il nodo può usare, limiti del
# container compresi: il desktop di classe C (i7-3820, 4 core e 8 thread) ne ha 8.

THRESHOLDS = {
    "version": "2026-12-29-provvisorie",
    "date": "2026-12-29",
    "source": ("brain/sistema/handoff/2026-12-29-per-la-chat-del-server-le-soglie-"
               "delle-classi-del-nodo"),
}

#: Sotto anche uno solo di questi, la risposta è subito «non arrivi alla classe
#: A», senza collaudo: il collaudo non la cambia.
MINIMUM = {"ram_gb": 8, "cpus": 4, "disk_free_gb": 40}

#: Le classi dalla più piccola alla più grande. `requires` sono i requisiti
#: minimi della tabella, così come sono scritti (non cumulativi: la classe C
#: chiede la GPU e la memoria, non i cuori). `probe_max_s` è il tempo dei
#: comandi in `rec` dallo Stop, mediana del collaudo, entro cui la classe vale.
#: `local_model: None` vuol dire che la tabella non lo dice: «da misurare».
CLASSES: Tuple[Dict[str, Any], ...] = (
    {
        "id": "A",
        "status": "estimated",
        "requires": {"ram_gb": 16, "cpus": 6, "disk_free_gb": 64},
        # la tabella dice «entro circa 6 s (stima)» per A e «oltre 8 s» per
        # sotto A: lo spazio fra i due va ad A, che è anch'essa una stima
        "probe_max_s": 8.0,
        "probe_said": {"it": "entro circa 6 s (stima)", "en": "within about 6 s (estimate)"},
        "measured": None,
        "commands": "rec", "voice": True, "streaming": False, "diary": False,
        "local_model": False,
        "expect": {
            "it": ["Comandi a voce, con un'attesa che si sente.",
                   "Niente diario dettato: il diario offline vuole una GPU.",
                   "Niente modello linguistico sul nodo.",
                   "Fotogrammetria di serie piccole."],
            "en": ["Spoken commands, with a noticeable wait.",
                   "No dictated diary: the offline diary needs a GPU.",
                   "No language model on the node.",
                   "Photogrammetry of small sets."],
        },
    },
    {
        "id": "B",
        "status": "measured",
        "requires": {"ram_gb": 16, "cpus": 8},
        "probe_max_s": 4.0,
        "probe_said": {"it": "entro 4 s (misurati 3,5)", "en": "within 4 s (measured 3.5)"},
        "measured": "3,49 s · Mac M4 Max, Colima 8 CPU / 16 GB, solo CPU · 28 dic 2026",
        "commands": "rec", "voice": True, "streaming": False, "diary": False,
        "local_model": None,
        "expect": {
            "it": ["Comandi a voce comodi: il testo arriva in pochi secondi dallo Stop.",
                   "Niente diario dettato finché il motore del diario vuole una GPU NVIDIA.",
                   "Modello linguistico sul nodo: non ancora provato su questa classe.",
                   "Fotogrammetria di serie medie."],
            "en": ["Comfortable spoken commands: the text arrives a few seconds after Stop.",
                   "No dictated diary while the diary engine needs an NVIDIA GPU.",
                   "Language model on the node: not yet tried on this class.",
                   "Photogrammetry of medium sets."],
        },
    },
    {
        "id": "C",
        "status": "measured",
        "requires": {"vram_gb": 8, "ram_gb": 32},
        "probe_max_s": 1.0,
        "probe_said": {"it": "entro 1 s (misurati 0,73)", "en": "within 1 s (measured 0.73)"},
        "measured": ("0,73 s · desktop i7-3820, 64 GB, RTX 3070 8 GB · 28 dic 2026 · "
                     "diario 24 s per 27 s di audio"),
        "commands": "both", "voice": True, "streaming": True, "diary": True,
        "local_model": None,
        "expect": {
            "it": ["Voce quasi immediata, con la didascalia in diretta mentre si parla.",
                   "Diario dettato offline in circa tempo reale (24 s per 27 s di audio).",
                   "Modello linguistico sul nodo: non ancora provato su questa classe.",
                   "Fotogrammetria almeno come la classe B (da misurare)."],
            "en": ["Near-immediate voice, with live captions while speaking.",
                   "Offline dictated diary in about real time (24 s for 27 s of audio).",
                   "Language model on the node: not yet tried on this class.",
                   "Photogrammetry at least as class B (to be measured)."],
        },
    },
)

#: Sotto la classe A: il nodo sale lo stesso, la voce resta spenta.
BELOW_A: Dict[str, Any] = {
    "id": "below_a",
    "status": "measured",
    "requires": {},
    "probe_max_s": None,
    "probe_said": {"it": "comandi oltre 8 s, o il collaudo non finisce",
                   "en": "commands beyond 8 s, or the test does not finish"},
    "measured": "Raspberry Pi 5 8 GB e NUC Celeron 2 core 4 GB, giudizio di E.D.",
    "commands": "off", "voice": False, "streaming": False, "diary": False,
    "local_model": False,
    "expect": {
        "it": ["Il nodo funziona: archivio, stanze, sincronizzazione, StratiField a testo.",
               "La voce resta spenta: questa macchina non regge il riconoscimento vocale.",
               "Fotogrammetria solo con poche foto piccole."],
        "en": ["The node works: archive, rooms, synchronisation, StratiField by text.",
               "Voice stays off: this machine cannot carry speech recognition.",
               "Photogrammetry only with a few small photographs."],
    },
}

ORDER = ("below_a", "A", "B", "C")

#: I modelli del diario offline (circa 3,5 GB, una ventina di minuti sulla rete
#: di casa al primo lavoro). Si dicono presenti da 3 GB in su.
MODELS_EXPECTED_BYTES = int(3.5e9)
MODELS_PRESENT_BYTES = int(3.0e9)

#: `MemTotal` non conta la memoria che il kernel tiene per sé: la macchina
#: virtuale «da 16 GB» di Colima ne dichiara 15,6. Un requisito di N GB vale da
#: N × questo in su, per la RAM e per la memoria della GPU.
MEMORY_SLACK = 0.9

GIB = 1024 ** 3
GB = 10 ** 9


def _row(class_id: str) -> Dict[str, Any]:
    for row in CLASSES:
        if row["id"] == class_id:
            return row
    return BELOW_A


def _rank(class_id: str) -> int:
    return ORDER.index(class_id) if class_id in ORDER else 0


# ── LA LETTURA DELLA MACCHINA ────────────────────────────────────────────────

class Host:
    """Le fonti della lettura, in un posto solo perché le prove le possano
    sostituire: una macchina piccola e una grande senza dipendere da questa."""

    platform = sys.platform

    def read(self, path: str) -> Optional[str]:
        try:
            return pathlib.Path(path).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None

    def exists(self, path: str) -> bool:
        return os.path.exists(path)

    def listdir(self, path: str) -> List[str]:
        try:
            return sorted(os.listdir(path))
        except OSError:
            return []

    def run(self, argv: List[str], timeout: float = 5.0) -> Optional[str]:
        if shutil.which(argv[0]) is None:
            return None
        try:
            done = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
        except (OSError, subprocess.SubprocessError):
            return None
        return done.stdout if done.returncode == 0 else None

    def arch(self) -> str:
        return os.uname().machine if hasattr(os, "uname") else ""

    def cpu_count(self) -> Optional[int]:
        try:
            return len(os.sched_getaffinity(0))  # type: ignore[attr-defined]
        except (AttributeError, OSError):
            return os.cpu_count()


#: le case dei processori ARM come le scrive /proc/cpuinfo («CPU implementer»)
_ARM_MAKERS = {"0x61": "Apple", "0x41": "ARM", "0x51": "Qualcomm", "0x48": "HiSilicon"}


def _cpuinfo_field(text: str, name: str) -> Optional[str]:
    for line in text.splitlines():
        key, _, value = line.partition(":")
        if key.strip() == name and value.strip() and value.strip() != "-":
            return value.strip()
    return None


def _cpu(host: Host, unknown: List[Dict[str, str]]) -> Dict[str, Any]:
    model: Optional[str] = None
    if host.platform == "darwin":
        model = (host.run(["sysctl", "-n", "machdep.cpu.brand_string"]) or "").strip() or None
    else:
        info = host.read("/proc/cpuinfo") or ""
        model = _cpuinfo_field(info, "model name") or _cpuinfo_field(info, "Model")
        if not model:
            board = (host.read("/proc/device-tree/model") or "").strip("\x00 \n")
            model = board or None
        if not model:
            maker = _ARM_MAKERS.get((_cpuinfo_field(info, "CPU implementer") or "").lower())
            if maker:
                model = f"{maker} (il nome del modello da qui non si legge)"
    if not model:
        unknown.append({"what": "cpu.model",
                        "it": "Il modello del processore da qui non si legge.",
                        "en": "The processor model cannot be read from here."})
    machine = host.cpu_count()
    limit = _cgroup_cpus(host)
    usable = min(x for x in (machine, limit) if x) if (machine or limit) else None
    if usable is None:
        unknown.append({"what": "cpu.cpus", "it": "Quanti cuori ha il processore non si legge.",
                        "en": "How many cores the processor has cannot be read."})
    return {"model": model, "machine_cpus": machine, "limit_cpus": limit, "cpus": usable}


def _cgroup_cpus(host: Host) -> Optional[int]:
    text = host.read("/sys/fs/cgroup/cpu.max")
    if text:
        quota, _, period = text.strip().partition(" ")
        if quota != "max":
            try:
                return max(1, math.ceil(int(quota) / int(period or 100000)))
            except ValueError:
                return None
        return None
    quota = host.read("/sys/fs/cgroup/cpu/cpu.cfs_quota_us")
    period = host.read("/sys/fs/cgroup/cpu/cpu.cfs_period_us")
    try:
        if quota and period and int(quota) > 0:
            return max(1, math.ceil(int(quota) / int(period)))
    except ValueError:
        pass
    return None


def _memory(host: Host, unknown: List[Dict[str, str]]) -> Dict[str, Any]:
    machine: Optional[int] = None
    if host.platform == "darwin":
        try:
            machine = int((host.run(["sysctl", "-n", "hw.memsize"]) or "").strip())
        except ValueError:
            machine = None
    else:
        for line in (host.read("/proc/meminfo") or "").splitlines():
            if line.startswith("MemTotal:"):
                try:
                    machine = int(line.split()[1]) * 1024
                except (IndexError, ValueError):
                    machine = None
    limit: Optional[int] = None
    raw = host.read("/sys/fs/cgroup/memory.max")
    if raw is None:
        raw = host.read("/sys/fs/cgroup/memory/memory.limit_in_bytes")
    if raw and raw.strip() != "max":
        try:
            value = int(raw.strip())
            limit = value if value < 2 ** 60 else None    # cgroup v1 «senza limite»
        except ValueError:
            limit = None
    present = [x for x in (machine, limit) if x]
    usable = min(present) if present else None
    if usable is None:
        unknown.append({"what": "memory", "it": "Quanta memoria ha questa macchina non si legge.",
                        "en": "How much memory this machine has cannot be read."})
    return {"machine_bytes": machine, "limit_bytes": limit, "bytes": usable}


def _container(host: Host) -> Optional[bool]:
    if host.platform != "linux":
        return False
    if host.exists("/.dockerenv") or host.exists("/run/.containerenv"):
        return True
    cgroup = host.read("/proc/1/cgroup") or ""
    if any(word in cgroup for word in ("docker", "containerd", "kubepods", "libpod")):
        return True
    return False


def _wsl(host: Host) -> Optional[bool]:
    if host.platform == "win32":
        return None
    if host.platform != "linux":
        return False
    version = (host.read("/proc/version") or "").lower()
    if not version:
        return None
    return "microsoft" in version or "wsl" in version or host.exists(
        "/proc/sys/fs/binfmt_misc/WSLInterop")


def _gpu(host: Host, container: Optional[bool]) -> Dict[str, Any]:
    out = host.run(["nvidia-smi", "--query-gpu=name,memory.total",
                    "--format=csv,noheader,nounits"])
    if out:
        devices = []
        for line in out.strip().splitlines():
            name, _, mem = line.rpartition(",")
            try:
                memory = int(float(mem.strip())) * 1024 * 1024
            except ValueError:
                memory = None
            devices.append({"name": name.strip(), "memory_bytes": memory})
        if devices:
            return {"state": "seen", "devices": devices, "via": "nvidia-smi", "why": ""}
    folder = "/proc/driver/nvidia/gpus"
    seen = host.listdir(folder)
    if seen:
        devices = []
        for bus in seen:
            info = host.read(f"{folder}/{bus}/information") or ""
            devices.append({"name": _cpuinfo_field(info, "Model") or "NVIDIA",
                            "memory_bytes": None})
        return {"state": "seen", "devices": devices, "via": "driver",
                "why": "la memoria della GPU si legge solo con nvidia-smi, che qui manca"}
    if host.platform == "darwin":
        return {"state": "none", "devices": [], "via": "",
                "why": "un Mac non ha GPU NVIDIA, e il motore vocale non usa ancora la sua"}
    if container:
        return {"state": "unknown", "devices": [], "via": "",
                "why": ("questo nodo gira in un container, e da dentro un container una GPU che "
                        "non gli è stata passata non si vede: il collaudo lo può dire")}
    return {"state": "none", "devices": [], "via": "",
            "why": "nessuna GPU NVIDIA: né nvidia-smi né il driver rispondono"}


def _models(environ: Dict[str, str]) -> Dict[str, Any]:
    """I modelli del diario (circa 3,5 GB): dove li ha messi ARC lo sa chi ha
    montato la cartella al server (`EM_NODE_CLASS_MODELS_DIR`). Senza, non si sa."""
    where = (environ.get("EM_NODE_CLASS_MODELS_DIR") or "").strip()
    if not where:
        return {"state": "unknown", "bytes": None, "expected": MODELS_EXPECTED_BYTES,
                "why": ("i modelli stanno nei container del motore vocale, che il server non vede: "
                        "si può montare la loro cartella e dichiararla (EM_NODE_CLASS_MODELS_DIR)")}
    root = pathlib.Path(where)
    if not root.is_dir():
        return {"state": "absent", "bytes": 0, "expected": MODELS_EXPECTED_BYTES,
                "why": f"la cartella dichiarata {where} non c'è"}
    total = 0
    for dirpath, _dirs, files in os.walk(root, followlinks=False):
        for name in files:
            try:
                total += (pathlib.Path(dirpath) / name).stat().st_size
            except OSError:
                pass
    state = "present" if total >= MODELS_PRESENT_BYTES else ("partial" if total else "absent")
    return {"state": state, "bytes": total, "expected": MODELS_EXPECTED_BYTES, "why": ""}


def _disk() -> Dict[str, Any]:
    """Lo spazio libero dove il nodo tiene i file (`assets.room_left`); per un
    bucket senza disco dichiarato, il disco del server, e lo si dice."""
    from . import assets, transfer
    room = dict(assets.room_left())
    if room.get("known"):
        return room
    root = transfer._root()
    if root is None:
        return room
    try:
        usage = shutil.disk_usage(root)
    except OSError:
        return room
    return {"known": True, "where": "server disk", "free": int(usage.free),
            "total": int(usage.total),
            "why": ("misurato sul disco del server: " + str(room.get("why") or "")).strip()}


def read_machine(host: Optional[Host] = None, *, disk: Optional[Dict[str, Any]] = None,
                 environ: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """Tutto quello che il nodo sa della sua macchina, e quello che non sa."""
    host = host or Host()
    env = environ if environ is not None else dict(os.environ)
    unknown: List[Dict[str, str]] = []
    container = _container(host)
    wsl = _wsl(host)
    machine = {
        "os": {"linux": "linux", "darwin": "macos", "win32": "windows"}.get(host.platform,
                                                                          host.platform),
        "arch": host.arch() or None,
        "container": container,
        "wsl": wsl,
        "cpu": _cpu(host, unknown),
        "memory": _memory(host, unknown),
        "gpu": _gpu(host, container),
        "disk": disk if disk is not None else _disk(),
        "models": _models(env),
    }
    if machine["gpu"]["state"] == "unknown":
        unknown.append({"what": "gpu", "it": "Se c'è una GPU NVIDIA, da qui non si vede.",
                        "en": "Whether there is an NVIDIA GPU cannot be seen from here."})
    if not machine["disk"].get("known"):
        unknown.append({"what": "disk", "it": "Lo spazio libero per i file non si legge.",
                        "en": "The free space for files cannot be read."})
    if wsl is None:
        unknown.append({"what": "wsl", "it": "Se si gira dentro WSL non si legge.",
                        "en": "Whether this runs inside WSL cannot be read."})
    machine["unknown"] = unknown
    machine["fingerprint"] = fingerprint(machine)
    return machine


def fingerprint(machine: Dict[str, Any]) -> str:
    """La macchina su cui un collaudo è stato preso: architettura, processore,
    cuori, memoria arrotondata al GiB, GPU. Non il disco, che cambia ogni ora."""
    gpu = machine.get("gpu") or {}
    parts = {
        "arch": machine.get("arch"),
        "cpu": (machine.get("cpu") or {}).get("model"),
        "cpus": (machine.get("cpu") or {}).get("cpus"),
        "ram": round(((machine.get("memory") or {}).get("bytes") or 0) / GIB),
        "gpu": sorted(d.get("name") or "" for d in gpu.get("devices") or []),
    }
    text = json.dumps(parts, sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()[:16]


# ── I REQUISITI ──────────────────────────────────────────────────────────────

def _have(machine: Dict[str, Any], what: str) -> Optional[float]:
    if what == "ram_gb":
        value = (machine.get("memory") or {}).get("bytes")
        return value / GIB if value else None
    if what == "cpus":
        return (machine.get("cpu") or {}).get("cpus")
    if what == "disk_free_gb":
        disk = machine.get("disk") or {}
        return disk["free"] / GB if disk.get("known") and disk.get("free") is not None else None
    if what == "vram_gb":
        gpu = machine.get("gpu") or {}
        if gpu.get("state") == "none":
            return 0.0
        sizes = [d.get("memory_bytes") for d in gpu.get("devices") or []]
        if gpu.get("state") == "seen" and sizes and all(s is not None for s in sizes):
            return max(sizes) / GIB
        return None
    return None


def _need(what: str, value: float) -> float:
    return value * MEMORY_SLACK if what in ("ram_gb", "vram_gb") else value


def check(requires: Dict[str, float], machine: Dict[str, Any]) -> Dict[str, Any]:
    """Ogni requisito con quello che c'è: vero, falso, o non si sa (`None`)."""
    rows = []
    for what, value in requires.items():
        have = _have(machine, what)
        met = None if have is None else have >= _need(what, value)
        rows.append({"what": what, "need": value,
                     "have": None if have is None else round(have, 1), "met": met})
    if any(r["met"] is False for r in rows):
        met: Optional[bool] = False
    elif any(r["met"] is None for r in rows):
        met = None
    else:
        met = True
    return {"met": met, "rows": rows}


def probe_class(seconds: Optional[float], finished: bool = True) -> str:
    if not finished or seconds is None:
        return "below_a"
    for row in reversed(CLASSES):          # dalla più alta: la prima rispettata
        if seconds <= row["probe_max_s"]:
            return row["id"]
    return "below_a"


# ── IL VERDETTO ──────────────────────────────────────────────────────────────

_WHAT = {
    "ram_gb": ("memoria", "memory", "GB"), "cpus": ("cuori", "cores", ""),
    "disk_free_gb": ("spazio libero", "free space", "GB"),
    "vram_gb": ("memoria della GPU NVIDIA", "NVIDIA GPU memory", "GB"),
}


def _num(value: float, lang: str) -> str:
    text = f"{value:.1f}".rstrip("0").rstrip(".") if isinstance(value, float) else str(value)
    return text.replace(".", ",") if lang == "it" else text


def _fails(rows: List[Dict[str, Any]], lang: str, met: Optional[bool]) -> str:
    out = []
    for r in rows:
        if r["met"] is met:
            it, en, unit = _WHAT[r["what"]]
            word = it if lang == "it" else en
            have = "?" if r["have"] is None else _num(r["have"], lang)
            out.append(f"{word} {have}{' ' + unit if unit else ''} "
                       f"({'ne servono' if lang == 'it' else 'needs'} {_num(r['need'], lang)})")
    return ", ".join(out)


def verdict(machine: Dict[str, Any], probe: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """La classe, su che cosa poggia, e che cosa aspettarsi.

    * sotto i requisiti minimi: «non arrivi alla classe A», e il collaudo non la cambia;
    * con un collaudo preso su questa macchina: la più bassa fra quella che i
      requisiti permettono (un requisito non letto non la ferma) e quella del tempo;
    * senza: la più alta i cui requisiti sono tutti letti e rispettati.
    """
    notes: List[Dict[str, str]] = []
    minimum = check(MINIMUM, machine)
    per_class = {row["id"]: check(row["requires"], machine) for row in CLASSES}
    strict = "below_a"
    open_ = "below_a"
    for row in CLASSES:
        met = per_class[row["id"]]["met"]
        if minimum["met"] is not False and met is True and minimum["met"] is True:
            strict = row["id"] if _rank(row["id"]) > _rank(strict) else strict
        if minimum["met"] is not False and met is not False:
            open_ = row["id"] if _rank(row["id"]) > _rank(open_) else open_

    usable_probe = None
    if probe and probe.get("state") in ("measured", "did_not_finish"):
        if probe.get("fingerprint") == machine.get("fingerprint"):
            usable_probe = probe
        else:
            notes.append({"level": "warn",
                          "it": (f"Il collaudo che ho è stato preso il {_day(probe.get('at'))} su "
                                 f"un'altra macchina: non lo uso. Rifallo da questa pagina."),
                          "en": (f"The test I have was taken on {_day(probe.get('at'))} on "
                                 f"another machine: not used. Run it again from this page.")})

    by_probe = None
    if minimum["met"] is False:
        klass, basis = "below_a", "minimum"
        notes.append({"level": "bad",
                      "it": ("Non arriva alla classe A: " + _fails(minimum["rows"], "it", False)
                             + ". Il collaudo non cambierebbe la risposta."),
                      "en": ("Does not reach class A: " + _fails(minimum["rows"], "en", False)
                             + ". The test would not change the answer.")})
    elif usable_probe is not None:
        by_probe = probe_class(usable_probe.get("seconds"),
                               usable_probe.get("state") == "measured")
        klass = ORDER[min(_rank(open_), _rank(by_probe))]
        basis = "probe"
        if _rank(by_probe) > _rank(open_):
            row = _row(by_probe)
            notes.append({"level": "info",
                          "it": (f"Il tempo dei comandi arriverebbe alla classe {by_probe}, ma "
                                 f"{_fails(per_class[by_probe]['rows'], 'it', False)}."),
                          "en": (f"The command time would reach class {by_probe}, but "
                                 f"{_fails(per_class[row['id']]['rows'], 'en', False)}.")})
    else:
        klass, basis = strict, "requirements"
        if _rank(open_) > _rank(strict):
            unread = _fails(per_class[open_]["rows"], "it", None)
            unread_en = _fails(per_class[open_]["rows"], "en", None)
            notes.append({"level": "info",
                          "it": (f"Potrebbe essere classe {open_}: non ho potuto leggere "
                                 f"{unread}. Il collaudo lo direbbe."),
                          "en": (f"It could be class {open_}: I could not read {unread_en}. "
                                 f"The test would tell.")})
    row = _row(klass)
    if klass == "A":
        notes.append({"level": "info",
                      "it": ("Le soglie della classe A sono stimate: vanno misurate su un "
                             "mini-PC ARM da 16 GB."),
                      "en": ("Class A thresholds are estimates: they are to be measured on "
                             "a 16 GB ARM mini-PC.")})
    return {
        "class": klass,
        "basis": basis,
        "provisional": basis == "requirements" or row["status"] == "estimated",
        "by_requirements": strict,
        "could_be": open_ if basis == "requirements" and _rank(open_) > _rank(strict) else None,
        "by_probe": by_probe,
        "minimum": {"requires": MINIMUM, **minimum},
        "classes": [{"id": r["id"], "status": r["status"], "requires": r["requires"],
                     "probe_max_s": r["probe_max_s"], "probe_said": r["probe_said"],
                     "measured": r["measured"], **per_class[r["id"]]} for r in CLASSES],
        "expect": {k: row[k] for k in ("commands", "voice", "streaming", "diary",
                                       "local_model", "expect", "probe_said", "status")},
        "probe": _probe_summary(usable_probe or probe),
        "probe_is_here": usable_probe is not None,
        "notes": notes + _machine_notes(machine, probe, basis),
        "thresholds": THRESHOLDS,
    }


def _day(iso: Optional[str]) -> str:
    return (iso or "?")[:10]


def _gb(value: Optional[int], lang: str) -> str:
    if value is None:
        return "?"
    return _num(round(value / GB, 1), lang) + " GB"


def _machine_notes(machine: Dict[str, Any], probe: Optional[Dict[str, Any]],
                   basis: str) -> List[Dict[str, str]]:
    notes: List[Dict[str, str]] = []
    if basis == "requirements":
        why = (probe or {}).get("why_it")
        notes.append({"level": "warn",
                      "it": ("Manca la prova vocale"
                             + (f" ({why})" if why else "")
                             + ". La classe qui sopra viene solo dai requisiti. Con il collaudo la "
                             "pagina mostrerebbe il tempo dei comandi misurato su questa macchina, "
                             "e la classe potrebbe scendere se il motore vocale è lento."),
                      "en": ("The voice test is missing"
                             + (f" ({(probe or {}).get('why_en')})" if (probe or {}).get("why_en") else "")
                             + ". The class above comes from the requirements only. With the test "
                             "the page would show the command time measured on this machine, and "
                             "the class could drop if the voice engine is slow.")})
    if machine.get("wsl"):
        notes.append({"level": "warn",
                      "it": ("Questa macchina è Windows con WSL. La classe è quella, ma Windows va "
                             "in sospensione, si aggiorna e si riavvia da solo, e dopo un riavvio il "
                             "nodo torna solo quando qualcuno entra in Windows. Per un cantiere "
                             "servono l'alimentazione sempre accesa e l'accesso automatico."),
                      "en": ("This machine is Windows with WSL. The class stands, but Windows "
                             "sleeps, updates and restarts by itself, and after a restart the node "
                             "comes back only when somebody signs in to Windows. On a dig it needs "
                             "power always on and automatic sign-in.")})
    load, cpus = (probe or {}).get("load"), (machine.get("cpu") or {}).get("cpus")
    if basis == "probe" and load is not None and cpus and load > cpus:
        notes.append({"level": "warn",
                      "it": (f"Durante il collaudo la macchina era carica (carico {_num(load, 'it')} "
                             f"su {cpus} cuori): il tempo dei comandi può essere peggiore del "
                             f"solito. Rifallo a macchina ferma."),
                      "en": (f"The machine was busy during the test (load {_num(load, 'en')} on "
                             f"{cpus} cores): the command time may be worse than usual. Run it "
                             f"again on an idle machine.")})
    models = machine.get("models") or {}
    state = models.get("state")
    if state == "present":
        notes.append({"level": "info",
                      "it": f"I modelli del diario ci sono ({_gb(models.get('bytes'), 'it')}).",
                      "en": f"The diary models are here ({_gb(models.get('bytes'), 'en')})."})
    elif state in ("partial", "absent"):
        notes.append({"level": "warn",
                      "it": (f"I modelli del diario non ci sono tutti ({_gb(models.get('bytes'), 'it')} "
                             f"di circa 3,5). Al primo lavoro si scaricano, una ventina di minuti con "
                             f"una buona rete: un nodo che va in cantiere senza rete li deve avere già."),
                      "en": (f"The diary models are not all here ({_gb(models.get('bytes'), 'en')} "
                             f"of about 3.5). They download at the first job, some twenty minutes on a "
                             f"good network: a node going to a dig without a network must have them.")})
    else:
        notes.append({"level": "info",
                      "it": ("Se i modelli del diario (circa 3,5 GB) sono già scaricati non lo so: "
                             + str(models.get("why") or "") + ". Un nodo che va in cantiere senza "
                             "rete li deve avere già."),
                      "en": ("Whether the diary models (about 3.5 GB) are already downloaded I do "
                             "not know: they live in the voice engine's containers. A node going "
                             "to a dig without a network must have them already.")})
    disk = machine.get("disk") or {}
    if disk.get("known"):
        free = disk.get("free") or 0
        notes.append({"level": "info" if free >= MINIMUM["disk_free_gb"] * GB else "warn",
                      "it": (f"Spazio libero per i file: {_gb(free, 'it')}. Una sincronizzazione "
                             f"chiede per un momento il doppio del file più grande: qui il file più "
                             f"grande che si può ricevere è di circa {_gb(free // 2, 'it')}."),
                      "en": (f"Free space for files: {_gb(free, 'en')}. A synchronisation needs "
                             f"twice the largest file for a moment: here the largest file that can "
                             f"be received is about {_gb(free // 2, 'en')}.")})
    else:
        notes.append({"level": "warn",
                      "it": ("Lo spazio libero per i file non lo so: " + str(disk.get("why") or "")
                             + ". Per i file grandi conta più del processore."),
                      "en": ("I do not know the free space for files. For large files it matters "
                             "more than the processor.")})
    return notes


def card(full: Dict[str, Any], machine: Dict[str, Any]) -> Dict[str, Any]:
    """La classe nella carta del nodo (`GET /v1/node`) e in `GET /v1/node/class`:
    quello che un cliente come StratiField legge per scegliere da sé."""
    expect = full["expect"]
    probe = full.get("probe") or {}
    return {
        "class": full["class"],
        "basis": full["basis"],
        "provisional": full["provisional"],
        "could_be": full.get("could_be"),
        "commands": expect["commands"],
        "voice": expect["voice"],
        "streaming": expect["streaming"],
        "diary": expect["diary"],
        "local_model": expect["local_model"],
        "probe_seconds": probe.get("seconds") if full.get("probe_is_here") else None,
        "probe_at": probe.get("at") if full.get("probe_is_here") else None,
        "wsl": machine.get("wsl"),
        "thresholds": THRESHOLDS["version"],
    }


# ── IL COLLAUDO ──────────────────────────────────────────────────────────────

#: quanti file al massimo, e quanto si aspetta ognuno prima di dire «non finisce»
PROBE_FILES = 4
PROBE_FILE_TIMEOUT = float(os.environ.get("EM_NODE_CLASS_PROBE_TIMEOUT", "30"))


def engine(environ: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """Il motore vocale che il nodo usa: `EM_ARC_STREAM_URL` (ws://…/ws) e
    `EM_ARC_TOKEN`; per comodità della pila di sviluppo anche le variabili di
    StratiField, se il server le vede. Il token non esce mai da qui."""
    env = environ if environ is not None else os.environ
    url = (env.get("EM_ARC_STREAM_URL") or env.get("EM_STRATIFIELD_ARC_STREAM_URL") or "").strip()
    token = (env.get("EM_ARC_TOKEN") or env.get("EM_STRATIFIELD_ARC_TOKEN") or "").strip()
    return {"url": url, "token": token,
            "language": (env.get("EM_NODE_CLASS_LANGUAGE") or "it").strip() or "it",
            "samples": (env.get("EM_NODE_CLASS_SAMPLES") or "").strip()}


def _host_of(url: str) -> str:
    from urllib.parse import urlsplit
    try:
        return urlsplit(url).netloc.rsplit("@", 1)[-1]
    except ValueError:
        return ""


def samples(folder: str) -> Tuple[List[Tuple[str, bytes, float]], List[str]]:
    """I file del collaudo: WAV a 16 kHz, mono, 16 bit, i primi quattro in
    ordine di nome. Quelli in un altro formato si saltano, e si dice."""
    out: List[Tuple[str, bytes, float]] = []
    skipped: List[str] = []
    root = pathlib.Path(folder)
    if not folder or not root.is_dir():
        return out, skipped
    for path in sorted(root.glob("*.wav")):
        try:
            with wave.open(str(path)) as w:
                if (w.getframerate(), w.getnchannels(), w.getsampwidth()) != (16000, 1, 2):
                    skipped.append(f"{path.name}: non è 16 kHz mono 16 bit")
                    continue
                frames = w.readframes(w.getnframes())
                out.append((path.name, frames, w.getnframes() / 16000.0))
        except (wave.Error, OSError, EOFError) as exc:
            skipped.append(f"{path.name}: {exc}")
        if len(out) >= PROBE_FILES:
            break
    return out, skipped


def _send_rec(url: str, token: str, language: str, pcm: bytes,
              timeout: float) -> Tuple[float, Dict[str, Any]]:
    """Un comando in `rec`, come lo manda StratiField: tutto l'audio allo Stop,
    una risposta. Il tempo va dal momento in cui l'audio parte alla risposta."""
    from websockets.sync.client import connect   # arriva con uvicorn[standard]
    sep = "&" if "?" in url else "?"
    address = f"{url}{sep}token={token}" if token else url
    started = time.monotonic()
    with connect(address, max_size=None, open_timeout=min(timeout, 10)) as sock:
        sock.send(json.dumps({"command": "start", "type": "rec", "model": "generic",
                              "language": language,
                              "audio_data": base64.b64encode(pcm).decode()}))
        answer = json.loads(sock.recv(timeout=timeout))
    return time.monotonic() - started, answer


def _now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")


def run_probe(machine: Optional[Dict[str, Any]] = None, *,
              environ: Optional[Dict[str, str]] = None,
              send: Optional[Callable[..., Tuple[float, Dict[str, Any]]]] = None,
              ) -> Dict[str, Any]:
    """Il collaudo breve. Non solleva mai: ogni esito è un resoconto, con il
    perché in parole quando la prova non si è potuta fare."""
    machine = machine or read_machine()
    cfg = engine(environ)
    send = send or _send_rec
    record: Dict[str, Any] = {"at": _now(), "fingerprint": machine.get("fingerprint"),
                              "machine": _machine_summary(machine),
                              "engine": _host_of(cfg["url"]), "language": cfg["language"],
                              "runs": [], "seconds": None}

    def _say(state: str, it: str, en: str) -> Dict[str, Any]:
        record.update(state=state, why_it=it, why_en=en)
        return record

    if not cfg["url"]:
        return _say("no_engine", "il motore vocale non è dichiarato (EM_ARC_STREAM_URL)",
                    "the voice engine is not declared (EM_ARC_STREAM_URL)")
    files, skipped = samples(cfg["samples"])
    record["skipped"] = skipped
    if not files:
        return _say("no_samples",
                    "mancano i file vocali del collaudo (EM_NODE_CLASS_SAMPLES: una cartella di "
                    "WAV a 16 kHz, mono, 16 bit)",
                    "the test's voice files are missing (EM_NODE_CLASS_SAMPLES: a folder of "
                    "16 kHz mono 16-bit WAV files)")
    for name, pcm, audio_s in files:
        try:
            seconds, answer = send(cfg["url"], cfg["token"], cfg["language"], pcm,
                                   PROBE_FILE_TIMEOUT)
        except TimeoutError:
            record["runs"].append({"file": name, "audio_s": round(audio_s, 2), "seconds": None})
            return _say("did_not_finish",
                        f"il motore non ha risposto entro {int(PROBE_FILE_TIMEOUT)} s",
                        f"the engine did not answer within {int(PROBE_FILE_TIMEOUT)} s")
        except Exception as exc:   # noqa: BLE001 — un collaudo non rompe niente
            if record["runs"]:
                return _say("did_not_finish", f"il motore si è fermato a metà ({exc})",
                            f"the engine stopped half way ({exc})")
            return _say("unreachable", f"il motore vocale non risponde ({type(exc).__name__})",
                        f"the voice engine does not answer ({type(exc).__name__})")
        text = str(answer.get("transcription") or answer.get("text") or "")
        record["runs"].append({"file": name, "audio_s": round(audio_s, 2),
                               "seconds": round(seconds, 3), "words": len(text.split())})
    record["seconds"] = round(statistics.median(r["seconds"] for r in record["runs"]), 3)
    record["load"] = _load()
    record["state"] = "measured"
    record["why_it"] = record["why_en"] = ""
    return record


def _load() -> Optional[float]:
    """Il carico della macchina alla fine del collaudo (media di un minuto).
    Misurato il 29 dic sul Mac: lo stesso motore dà 3,5 s a macchina quieta e
    4,4–4,8 s con un carico di 55 su 16 cuori — il tempo dice anche questo."""
    try:
        return round(os.getloadavg()[0], 1)
    except (AttributeError, OSError):
        return None


def _machine_summary(machine: Dict[str, Any]) -> Dict[str, Any]:
    gpu = machine.get("gpu") or {}
    return {"arch": machine.get("arch"), "cpu": (machine.get("cpu") or {}).get("model"),
            "cpus": (machine.get("cpu") or {}).get("cpus"),
            "memory_bytes": (machine.get("memory") or {}).get("bytes"),
            "gpu": [d.get("name") for d in gpu.get("devices") or []],
            "wsl": machine.get("wsl"), "container": machine.get("container")}


def _probe_summary(probe: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not probe:
        return None
    keep = ("at", "state", "seconds", "runs", "engine", "language", "why_it", "why_en",
            "machine", "skipped", "load")
    return {k: probe.get(k) for k in keep if k in probe}


# ── DOVE SI TIENE ────────────────────────────────────────────────────────────

_lock = threading.Lock()
_MEMORY: Dict[str, Any] = {}
RUNNING: Dict[str, Any] = {}


def _path() -> Optional[pathlib.Path]:
    from . import transfer
    root = transfer._root()
    return (root / "node_class.json") if root is not None else None


def stored() -> Dict[str, Any]:
    """`{"last": <ultimo collaudo>, "measured": <ultimo misurato>}`."""
    path = _path()
    if path is None:
        return dict(_MEMORY)
    try:
        return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    except (OSError, ValueError):
        return {}


def keep(record: Dict[str, Any]) -> None:
    with _lock:
        data = stored()
        data["last"] = record
        if record.get("state") in ("measured", "did_not_finish"):
            data["measured"] = record
        path = _path()
        if path is None:
            _MEMORY.clear()
            _MEMORY.update(data)
            return
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True),
                       encoding="utf-8")
        tmp.replace(path)


def best_probe(machine: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Il collaudo che conta: l'ultimo misurato su questa macchina; se non c'è,
    l'ultimo tentato (che dice perché la prova manca)."""
    data = stored()
    measured = data.get("measured")
    if measured and measured.get("fingerprint") == machine.get("fingerprint"):
        return measured
    return data.get("last") or measured


# la lettura costa (nvidia-smi, la cartella dei modelli) e la carta del nodo è
# chiesta spesso: un minuto di memoria
_CACHE: Dict[str, Any] = {}
CACHE_SECONDS = 60.0


def machine_now(force: bool = False) -> Dict[str, Any]:
    with _lock:
        if not force and _CACHE and time.monotonic() - _CACHE["at"] < CACHE_SECONDS:
            return _CACHE["machine"]
    machine = read_machine()
    with _lock:
        _CACHE.update(at=time.monotonic(), machine=machine)
    return machine


def report(force: bool = False) -> Dict[str, Any]:
    """Il resoconto intero, per i gestori: la macchina, il verdetto, il collaudo."""
    machine = machine_now(force)
    full = verdict(machine, best_probe(machine))
    cfg = engine()
    full.update(machine=machine, card=card(full, machine),
                running=dict(RUNNING) or None,
                engine={"declared": bool(cfg["url"]), "host": _host_of(cfg["url"]),
                        "samples": bool(cfg["samples"]), "language": cfg["language"]})
    return full


def public() -> Dict[str, Any]:
    machine = machine_now()
    return card(verdict(machine, best_probe(machine)), machine)


def start_probe() -> bool:
    """Fa partire il collaudo in un filo suo; `False` se ne gira già uno."""
    with _lock:
        if RUNNING:
            return False
        RUNNING.update(since=_now())

    def _go() -> None:
        try:
            keep(run_probe(machine_now(force=True)))
        finally:
            with _lock:
                RUNNING.clear()

    threading.Thread(target=_go, name="node-class-probe", daemon=True).start()
    return True


def enabled() -> bool:
    return os.environ.get("EM_NODE_CLASS_PROBE", "1") != "0"


async def loop() -> None:
    """In sottofondo, come il giro del cestino: aspetta che il nodo e il motore
    siano su (`EM_NODE_CLASS_PROBE_DELAY`, 60 s), poi fa il collaudo se su
    questa macchina non ce n'è uno; se il motore non risponde riprova ogni
    mezz'ora (`EM_NODE_CLASS_PROBE_RETRY`). Mai in mezzo all'accensione."""
    import asyncio
    import logging
    log = logging.getLogger("stratigraph.node_class")
    delay = float(os.environ.get("EM_NODE_CLASS_PROBE_DELAY", "60"))
    retry = float(os.environ.get("EM_NODE_CLASS_PROBE_RETRY", "1800"))
    await asyncio.sleep(delay)
    while True:
        try:
            machine = await asyncio.to_thread(machine_now, True)
            have = stored().get("measured") or {}
            if have.get("fingerprint") == machine.get("fingerprint"):
                return
            record = await asyncio.to_thread(run_probe, machine)
            await asyncio.to_thread(keep, record)
            log.info("node class probe: %s %s", record.get("state"), record.get("seconds"))
            if record.get("state") != "unreachable":
                return
        except asyncio.CancelledError:
            raise
        except Exception as exc:   # noqa: BLE001 — il collaudo non ferma il nodo
            log.warning("node class probe failed: %s", exc)
            return
        await asyncio.sleep(retry)
