"""La classe del nodo: il nodo si guarda la macchina, si collauda e dice che classe è
(E.D., 29 dic 2026, punto 3 delle decisioni).

1 · la lettura: una macchina finta piccola e una grande, senza la macchina vera;
    la memoria del container distinta da quella della macchina; dove un dato
    non si legge, «non lo so» e non un numero inventato;
2 · le soglie in un posto solo, con la provenienza e la data; A «da misurare»;
3 · il verdetto: sotto il minimo «non arrivi alla classe A», e il collaudo non
    la cambia; un requisito non letto non concede la classe, il collaudo sì;
4 · il collaudo mancante lascia comunque una classe onesta, e dice perché;
5 · il collaudo con un motore finto: mediana dallo Stop, «non finisce», preso
    su un'altra macchina non vale; si tiene con data e macchina;
6 · le porte: la carta del nodo, `GET /v1/node/class`, i gestori, e la pagina.
"""

from __future__ import annotations

import asyncio
import pathlib
import struct
import wave

import pytest
from fastapi.testclient import TestClient

from app import main as main_module, node_class as nc

GIB = 1024 ** 3
ADMIN = pathlib.Path(main_module.__file__).parent / "node_admin"


class FakeHost(nc.Host):
    """Una macchina che non è questa: file e comandi a dizionario."""

    def __init__(self, *, platform="linux", files=None, commands=None, cpus=8, arch="x86_64",
                 dirs=None):
        self.platform = platform
        self.files = files or {}
        self.commands = commands or {}
        self.cpus = cpus
        self._arch = arch
        self.dirs = dirs or {}

    def read(self, path):
        return self.files.get(path)

    def exists(self, path):
        return path in self.files

    def listdir(self, path):
        return self.dirs.get(path, [])

    def run(self, argv, timeout=5.0):
        return self.commands.get(argv[0])

    def arch(self):
        return self._arch

    def cpu_count(self):
        return self.cpus


def _meminfo(gib: float) -> str:
    return f"MemTotal:       {int(gib * 1024 * 1024)} kB\nMemFree: 1 kB\n"


DISK_BIG = {"known": True, "where": "disk", "free": 500 * 10 ** 9, "total": 10 ** 12, "why": ""}
DISK_SMALL = {"known": True, "where": "disk", "free": 20 * 10 ** 9, "total": 64 * 10 ** 9, "why": ""}


def pi5():
    """Un Raspberry Pi 5 da 8 GB, a nudo: 4 cuori, nessuna GPU."""
    return FakeHost(arch="aarch64", cpus=4, files={
        "/proc/cpuinfo": "processor\t: 0\nCPU implementer\t: 0x41\nModel\t\t: Raspberry Pi 5 Model B Rev 1.0\n",
        "/proc/meminfo": _meminfo(7.9),
        "/proc/version": "Linux version 6.6.51+rpt-rpi-2712",
    })


def desktop_c(*, in_container=False, wsl=True):
    """Il desktop di classe C: i7-3820 (8 processori logici), 64 GB, RTX 3070."""
    files = {
        "/proc/cpuinfo": "model name\t: Intel(R) Core(TM) i7-3820 CPU @ 3.60GHz\n",
        "/proc/meminfo": _meminfo(62.8),
        "/proc/version": ("Linux version 5.15.167.4-microsoft-standard-WSL2" if wsl
                          else "Linux version 6.8.0"),
    }
    commands = {}
    if in_container:
        files["/.dockerenv"] = ""
    else:
        commands["nvidia-smi"] = "NVIDIA GeForce RTX 3070, 8192\n"
    return FakeHost(cpus=8, files=files, commands=commands)


def colima_b(limit_gib=None):
    """Il container sul Mac: 8 CPU, la macchina virtuale da 16 GB, nessun nome."""
    files = {
        "/proc/cpuinfo": "processor\t: 0\nCPU implementer\t: 0x61\nCPU part\t: 0x000\n",
        "/proc/meminfo": _meminfo(15.58),
        "/proc/version": "Linux version 6.8.0-64-generic (buildd@bos03-arm64-062)",
        "/.dockerenv": "",
        "/sys/fs/cgroup/memory.max": "max\n" if limit_gib is None else str(int(limit_gib * GIB)),
        "/sys/fs/cgroup/cpu.max": "max 100000\n",
    }
    return FakeHost(arch="aarch64", cpus=8, files=files)


# ── 1 · la lettura ───────────────────────────────────────────────────────────

def test_una_macchina_piccola_finta_si_legge_e_non_arriva_alla_classe_A():
    m = nc.read_machine(pi5(), disk=DISK_BIG, environ={})
    assert m["cpu"]["model"] == "Raspberry Pi 5 Model B Rev 1.0"
    assert m["cpu"]["cpus"] == 4 and m["arch"] == "aarch64"
    assert m["container"] is False and m["wsl"] is False
    assert m["gpu"]["state"] == "none"
    v = nc.verdict(m)
    # 4 cuori e 8 GB passano il minimo, ma A ne chiede 16: sotto A
    assert v["class"] == "below_a"
    assert nc.card(v, m)["commands"] == "off" and nc.card(v, m)["voice"] is False


def test_una_macchina_grande_finta_e_di_classe_C_coi_requisiti_e_lo_dice_WSL():
    m = nc.read_machine(desktop_c(), disk=DISK_BIG, environ={})
    assert m["gpu"]["state"] == "seen"
    assert m["gpu"]["devices"][0]["memory_bytes"] == 8192 * 1024 * 1024
    assert m["wsl"] is True
    v = nc.verdict(m)
    assert v["class"] == "C" and v["basis"] == "requirements"
    card = nc.card(v, m)
    assert card["commands"] == "both" and card["streaming"] and card["diary"]
    assert card["wsl"] is True
    assert any("WSL" in n["it"] and "riavvio" in n["it"] for n in v["notes"])


def test_la_memoria_del_container_e_distinta_da_quella_della_macchina():
    m = nc.read_machine(colima_b(limit_gib=6), disk=DISK_BIG, environ={})
    assert m["memory"]["machine_bytes"] > 15 * GIB
    assert m["memory"]["limit_bytes"] == 6 * GIB
    assert m["memory"]["bytes"] == 6 * GIB          # la classe guarda quella assegnata
    assert nc.verdict(m)["class"] == "below_a"
    free = nc.read_machine(colima_b(), disk=DISK_BIG, environ={})
    assert free["memory"]["limit_bytes"] is None    # «max»: nessun limite, non zero


def test_la_VM_da_16_GB_che_ne_dichiara_15_6_resta_classe_B():
    m = nc.read_machine(colima_b(), disk=DISK_BIG, environ={})
    assert m["cpu"]["model"].startswith("Apple")
    assert nc.verdict(m)["class"] == "B"


def test_quello_che_non_si_legge_si_dice_e_non_si_indovina():
    m = nc.read_machine(FakeHost(cpus=None, files={}), disk={"known": False, "why": "bucket"},
                        environ={})
    assert m["cpu"]["model"] is None and m["cpu"]["cpus"] is None
    assert m["memory"]["bytes"] is None
    whats = {u["what"] for u in m["unknown"]}
    assert {"cpu.model", "cpu.cpus", "memory", "disk", "wsl"} <= whats
    v = nc.verdict(m)
    assert v["minimum"]["met"] is None
    assert v["class"] == "below_a" and v["provisional"]


def test_dentro_un_container_la_GPU_non_vista_e_non_lo_so_non_nessuna():
    m = nc.read_machine(desktop_c(in_container=True), disk=DISK_BIG, environ={})
    assert m["gpu"]["state"] == "unknown"
    v = nc.verdict(m)
    # senza collaudo la GPU non letta non concede C: B, e «potrebbe essere C»
    assert v["class"] == "B" and v["could_be"] == "C"
    assert any("Potrebbe essere classe C" in n["it"] for n in v["notes"])


def test_i_modelli_del_diario_si_contano_se_la_cartella_e_dichiarata(tmp_path):
    assert nc._models({})["state"] == "unknown"
    (tmp_path / "blob").write_bytes(b"x" * 1000)
    got = nc._models({"EM_NODE_CLASS_MODELS_DIR": str(tmp_path)})
    assert got["state"] == "partial" and got["bytes"] == 1000
    assert nc._models({"EM_NODE_CLASS_MODELS_DIR": str(tmp_path / "no")})["state"] == "absent"


# ── 2 · le soglie ────────────────────────────────────────────────────────────

def test_le_soglie_stanno_in_un_posto_solo_con_provenienza_e_data():
    assert nc.THRESHOLDS["date"] == "2026-12-29"
    assert "le-soglie-delle-classi-del-nodo" in nc.THRESHOLDS["source"]
    assert nc.MINIMUM == {"ram_gb": 8, "cpus": 4, "disk_free_gb": 40}
    rows = {r["id"]: r for r in nc.CLASSES}
    assert rows["A"]["status"] == "estimated"
    assert rows["B"]["status"] == rows["C"]["status"] == "measured"
    assert rows["B"]["probe_max_s"] == 4.0 and rows["C"]["probe_max_s"] == 1.0
    assert "3,49" in rows["B"]["measured"] and "0,73" in rows["C"]["measured"]
    assert rows["C"]["commands"] == "both" and rows["B"]["commands"] == "rec"
    source = pathlib.Path(nc.__file__).read_text(encoding="utf-8")
    # nessun'altra copia dei numeri nel server
    main = pathlib.Path(main_module.__file__).read_text(encoding="utf-8")
    assert "probe_max_s" not in main and "ram_gb" not in main
    assert "da misurare" in source


def test_cambiare_la_tabella_cambia_la_classe_e_nient_altro(monkeypatch):
    m = nc.read_machine(colima_b(), disk=DISK_BIG, environ={})
    assert nc.verdict(m)["class"] == "B"
    rows = [dict(r) for r in nc.CLASSES]
    rows[1] = dict(rows[1], requires={"ram_gb": 24, "cpus": 8})
    monkeypatch.setattr(nc, "CLASSES", tuple(rows))
    # B ora chiede 24 GB: la stessa macchina scende ad A, che ne chiede 16
    assert nc.verdict(m)["class"] == "A"


# ── 3 · il verdetto ──────────────────────────────────────────────────────────

def _probe(m, seconds, state="measured"):
    return {"state": state, "seconds": seconds, "fingerprint": m["fingerprint"],
            "at": "2026-12-29T10:00:00+00:00", "runs": [{"file": "a.wav", "seconds": seconds}]}


def test_sotto_il_minimo_il_collaudo_non_cambia_la_risposta():
    m = nc.read_machine(colima_b(), disk=DISK_SMALL, environ={})
    v = nc.verdict(m, _probe(m, 0.5))
    assert v["class"] == "below_a" and v["basis"] == "minimum"
    assert any("Non arriva alla classe A" in n["it"] and "spazio libero" in n["it"]
               for n in v["notes"])


def test_il_collaudo_decide_entro_quello_che_i_requisiti_permettono():
    m = nc.read_machine(colima_b(), disk=DISK_BIG, environ={})
    assert nc.verdict(m, _probe(m, 3.49))["class"] == "B"
    assert nc.verdict(m, _probe(m, 6.0))["class"] == "A"
    assert nc.verdict(m, _probe(m, 12.0))["class"] == "below_a"
    assert nc.verdict(m, _probe(m, None, "did_not_finish"))["class"] == "below_a"
    fast = nc.verdict(m, _probe(m, 0.7))
    # il motore è da C, ma la memoria no: B, e lo dice
    assert fast["class"] == "B" and fast["by_probe"] == "C"
    assert any("classe C" in n["it"] and "memoria" in n["it"] for n in fast["notes"])


def test_la_GPU_che_dal_container_non_si_vede_la_conferma_il_collaudo():
    m = nc.read_machine(desktop_c(in_container=True), disk=DISK_BIG, environ={})
    v = nc.verdict(m, _probe(m, 0.73))
    assert v["class"] == "C" and v["basis"] == "probe" and not v["provisional"]
    assert nc.card(v, m)["probe_seconds"] == 0.73


def test_un_collaudo_preso_su_un_altra_macchina_non_vale():
    m = nc.read_machine(colima_b(), disk=DISK_BIG, environ={})
    other = dict(_probe(m, 0.5), fingerprint="altra")
    v = nc.verdict(m, other)
    assert v["basis"] == "requirements" and v["class"] == "B"
    assert any("un'altra macchina" in n["it"] for n in v["notes"])
    assert nc.card(v, m)["probe_seconds"] is None


# ── 4 · il collaudo mancante ─────────────────────────────────────────────────

def test_il_collaudo_mancante_lascia_una_classe_onesta_e_dice_perche():
    m = nc.read_machine(colima_b(), disk=DISK_BIG, environ={})
    record = nc.run_probe(m, environ={})
    assert record["state"] == "no_engine"
    v = nc.verdict(m, record)
    assert v["class"] == "B" and v["basis"] == "requirements" and v["provisional"]
    said = " ".join(n["it"] for n in v["notes"])
    assert "Manca la prova vocale" in said and "EM_ARC_STREAM_URL" in said
    assert "potrebbe scendere" in said
    card = nc.card(v, m)
    assert card["class"] == "B" and card["probe_seconds"] is None


def test_senza_i_file_del_kit_il_collaudo_lo_dice():
    m = nc.read_machine(colima_b(), disk=DISK_BIG, environ={})
    record = nc.run_probe(m, environ={"EM_ARC_STREAM_URL": "ws://motore.invalid/ws"})
    assert record["state"] == "no_samples" and "EM_NODE_CLASS_SAMPLES" in record["why_it"]


# ── 5 · il collaudo con un motore finto ──────────────────────────────────────

def _kit(folder: pathlib.Path, n=4, rate=16000):
    folder.mkdir(exist_ok=True)
    for i in range(n):
        with wave.open(str(folder / f"A0{i}.wav"), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(rate)
            w.writeframes(struct.pack("<h", 0) * rate)
    return folder


def test_il_collaudo_tiene_la_mediana_dallo_Stop_e_non_manda_il_token_fuori(tmp_path):
    kit = _kit(tmp_path / "kit")
    with wave.open(str(kit / "zz-44k.wav"), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(44100)
        w.writeframes(b"\0\0" * 100)
    times = iter([3.6, 3.4, 3.5, 9.0])
    seen = []

    def fake(url, token, language, pcm, timeout):
        seen.append((url, token, language, len(pcm)))
        return next(times), {"transcription": "US 105 limo sabbioso"}

    m = nc.read_machine(colima_b(), disk=DISK_BIG, environ={})
    env = {"EM_ARC_STREAM_URL": "ws://motore:8020/ws", "EM_ARC_TOKEN": "segreto",
           "EM_NODE_CLASS_SAMPLES": str(kit)}
    record = nc.run_probe(m, environ=env, send=fake)
    assert record["state"] == "measured"
    assert len(record["runs"]) == 4 and record["seconds"] == pytest.approx(3.55)
    assert seen[0][1] == "segreto" and seen[0][2] == "it" and seen[0][3] == 32000
    assert record["engine"] == "motore:8020"
    assert "segreto" not in repr(record)
    assert record["fingerprint"] == m["fingerprint"] and record["at"]


def test_un_motore_che_non_risponde_e_uno_che_non_finisce(tmp_path):
    kit = _kit(tmp_path / "kit")
    env = {"EM_ARC_STREAM_URL": "ws://motore/ws", "EM_NODE_CLASS_SAMPLES": str(kit)}
    m = nc.read_machine(colima_b(), disk=DISK_BIG, environ={})

    def refused(*a):
        raise ConnectionRefusedError("no")
    assert nc.run_probe(m, environ=env, send=refused)["state"] == "unreachable"

    calls = []

    def slow(*a):
        calls.append(1)
        if len(calls) > 1:
            raise TimeoutError()
        return 3.0, {"transcription": "x"}
    record = nc.run_probe(m, environ=env, send=slow)
    assert record["state"] == "did_not_finish"
    assert nc.verdict(m, record)["class"] == "below_a"


def test_il_collaudo_si_tiene_e_il_migliore_e_l_ultimo_misurato_qui(tmp_path, monkeypatch):
    monkeypatch.setattr(nc, "_path", lambda: tmp_path / "node_class.json")
    m = nc.read_machine(colima_b(), disk=DISK_BIG, environ={})
    nc.keep(_probe(m, 3.5))
    nc.keep({"state": "unreachable", "fingerprint": m["fingerprint"], "at": "x"})
    assert nc.best_probe(m)["seconds"] == 3.5
    assert nc.stored()["last"]["state"] == "unreachable"
    assert (tmp_path / "node_class.json").is_file()


def test_il_giro_in_sottofondo_non_rifa_un_collaudo_che_c_e(monkeypatch):
    m = nc.read_machine(colima_b(), disk=DISK_BIG, environ={})
    monkeypatch.setattr(nc, "_path", lambda: None)
    monkeypatch.setattr(nc, "_MEMORY", {"measured": _probe(m, 3.5)})
    monkeypatch.setattr(nc, "machine_now", lambda force=False: m)
    monkeypatch.setenv("EM_NODE_CLASS_PROBE_DELAY", "0")
    ran = []
    monkeypatch.setattr(nc, "run_probe", lambda *a, **k: ran.append(1) or {})
    asyncio.run(nc.loop())
    assert ran == []


def test_il_giro_in_sottofondo_collauda_una_macchina_nuova_e_si_ferma(monkeypatch):
    m = nc.read_machine(colima_b(), disk=DISK_BIG, environ={})
    monkeypatch.setattr(nc, "_path", lambda: None)
    monkeypatch.setattr(nc, "_MEMORY", {})
    monkeypatch.setattr(nc, "machine_now", lambda force=False: m)
    monkeypatch.setenv("EM_NODE_CLASS_PROBE_DELAY", "0")
    monkeypatch.setattr(nc, "run_probe", lambda machine: _probe(machine, 3.4))
    asyncio.run(nc.loop())
    assert nc.stored()["measured"]["seconds"] == 3.4


# ── 6 · le porte e la pagina ─────────────────────────────────────────────────

@pytest.fixture()
def macchina_b(monkeypatch):
    m = nc.read_machine(colima_b(), disk=DISK_BIG, environ={})
    monkeypatch.setattr(nc, "machine_now", lambda force=False: m)
    monkeypatch.setattr(nc, "_path", lambda: None)
    monkeypatch.setattr(nc, "_MEMORY", {"measured": _probe(m, 3.49)})
    return m


def test_la_classe_sta_nella_carta_del_nodo_e_nella_sua_porta(macchina_b):
    client = TestClient(main_module.app)
    node = client.get("/v1/node").json()
    card = node["node_class"]
    assert card["class"] == "B" and card["commands"] == "rec"
    assert card["probe_seconds"] == 3.49 and card["basis"] == "probe"
    assert card["thresholds"] == nc.THRESHOLDS["version"]
    alone = client.get("/v1/node/class").json()
    assert alone == card
    # la porta pubblica non porta la macchina
    assert "machine" not in alone and "notes" not in alone


def test_una_lettura_caduta_non_porta_giu_la_carta(monkeypatch):
    def boom(force=False):
        raise RuntimeError("niente /proc")
    monkeypatch.setattr(nc, "machine_now", boom)
    node = TestClient(main_module.app).get("/v1/node")
    assert node.status_code == 200 and node.json()["node_class"] == {}


def test_i_gestori_vedono_la_macchina_e_possono_rifare_il_collaudo(macchina_b, monkeypatch):
    client = TestClient(main_module.app)
    full = client.get("/v1/admin/node-class").json()
    assert full["class"] == "B" and full["machine"]["cpu"]["cpus"] == 8
    assert full["card"]["class"] == "B" and full["probe_is_here"]
    assert full["engine"]["declared"] is False
    started = []
    monkeypatch.setattr(nc, "start_probe", lambda: started.append(1) or True)
    got = client.post("/v1/admin/node-class/probe")
    assert got.status_code == 202 and got.json()["started"] is True and started


def test_la_pagina_sta_in_cima_a_salute_del_nodo_e_risorse_ci_rimanda():
    health = (ADMIN / "modules" / "health.js").read_text(encoding="utf-8")
    assert '"/admin/node-class"' in health and "/admin/node-class/probe" in health
    top = health.index("classCard(klass")
    assert top < health.index("kindCard(kind))")
    resources = (ADMIN / "modules" / "resources.js").read_text(encoding="utf-8")
    assert 'href="#health"' in resources
    i18n = (ADMIN / "i18n.js").read_text(encoding="utf-8")
    assert "Questa macchina è un nodo di classe {c}" in i18n
    assert "Questa macchina non arriva alla classe A" in i18n
    console = (ADMIN / "console.js").read_text(encoding="utf-8")
    assert "hashchange" in console
    # nessuna voce nuova nel menu
    assert 'register({ id: "class"' not in health


def test_le_porte_sono_scritte_in_REST_API():
    doc = (pathlib.Path(main_module.__file__).parent.parent / "docs" / "REST-API.md").read_text(
        encoding="utf-8")
    for path in ("GET /v1/node/class", "GET /v1/admin/node-class",
                 "POST /v1/admin/node-class/probe", "node_class"):
        assert path in doc


def test_un_collaudo_preso_a_macchina_carica_lo_dice():
    m = nc.read_machine(colima_b(), disk=DISK_BIG, environ={})
    busy = dict(_probe(m, 4.4), load=55.2)
    v = nc.verdict(m, busy)
    assert v["class"] == "A"
    assert any("era carica" in n["it"] and "55,2" in n["it"] for n in v["notes"])
    quiet = nc.verdict(m, dict(_probe(m, 3.5), load=1.0))
    assert not any("era carica" in n["it"] for n in quiet["notes"])
