"""EMStudio è il quarto fratello: l'installer lo prepara, `fcn-up` lo accende.

════════════════════════════════════════════════════════════════════════════════
## IL PROBLEMA, MISURATO IL 20 OTTOBRE 2026

`Caddyfile.dev` instrada `/em/studio/*` e `/em/read/*` al dev server Vite di
EMStudio sull'host (`host.docker.internal:5173`), e il catalogo monta
`../../EMStudio/frontend/dist` per il reader della narrativa. EMStudio era già
una dipendenza della stack, ma nessuno script lo sapeva: `fcn-install.sh` non
ne garantiva il checkout e `fcn-up.sh` non accendeva il suo dev server, quindi
`/em/studio/` restava un 502 finché qualcuno non apriva un quarto terminale.

## LA DECISIONE

Il dev server resta SULL'HOST — è supervisione, non containerizzazione. Le
prove qui sotto usano comandi finti (`git`, `npm`, `curl`, `docker`) e girano
senza rete, senza stack e senza toccare il Vite di chi le lancia: la fixture
`_nessun_emstudio_vero` del conftest sposta pid file e checkout in `tmp_path`,
e ogni prova che vuole un EMStudio se lo costruisce.
"""

from __future__ import annotations

import os
import pathlib
import signal
import subprocess
import time

from test_un_nodo_che_si_accende_altrove import (
    COMPOSE_YML, DEV, PATH_MINIMO, _chiamati, _clone_finto, _finti,
    _fratelli_dal_compose, _installa, _run, _uname, needs_bash)


def _scrivi(bin_: pathlib.Path, nome: str, corpo: str) -> None:
    f = bin_ / nome
    f.write_text("#!/usr/bin/env bash\n" + corpo)
    f.chmod(0o755)


def _npm_finto(bin_: pathlib.Path, tmp_path) -> None:
    """`npm install` crea node_modules, `build:reader` crea dist, `run dev`
    dichiara la 5173 aperta e DORME — cioè resta vivo come un Vite vero."""
    _scrivi(bin_, "npm",
            f'echo "npm $* @ $PWD" >> "{tmp_path}/chiamati.txt"\n'
            'case "$*" in\n'
            '  install) mkdir -p node_modules ;;\n'
            '  "run build:reader") mkdir -p dist ;;\n'
            f'  "run dev") touch "{tmp_path}/vite-su"; exec sleep 60 ;;\n'
            'esac\n'
            'exit 0\n')


def _curl_finto(bin_: pathlib.Path, tmp_path) -> None:
    """La 5173 risponde solo se il finto `npm run dev` l'ha aperta; ogni altro
    indirizzo non risponde (il nodo è finto)."""
    _scrivi(bin_, "curl",
            f'echo "curl $*" >> "{tmp_path}/chiamati.txt"\n'
            'case "$*" in\n'
            f'  *:5173*) [ -f "{tmp_path}/vite-su" ] && exit 0; exit 7 ;;\n'
            'esac\n'
            'exit 7\n')


def _dev_stack_ermetico(tmp_path) -> pathlib.Path:
    """Una COPIA di `dev-stack/` con un `.env.dev` finto, nato dal modello.

    Il 31 ottobre 2026 il dev stack di E.D. è passato sull'indirizzo di rete
    locale (`FCN_HOST=192.168.1.214` nel `.env.dev` vero), e le prove che
    leggono l'URL stampato da `fcn-up.sh` hanno cominciato a fallire su quella
    macchina sola. L'URL viene da `.env.dev`, quindi la prova se ne porta uno
    suo: `.env.dev.example` senza `FCN_HOST`, cioè l'host di default
    `em.localhost`. Il `.env.dev` vero, i pid e i log della copia si tolgono
    prima di scriverlo; i fratelli che il compose vuole accanto sono vuoti.
    """
    dev = _clone_finto(tmp_path,
                       fratelli=("stratigraph-stratifield", "stratigraph-catalog"))
    for f in (*dev.glob("*.pid"), *dev.glob("*.log"), dev / ".env.dev"):
        f.unlink(missing_ok=True)
    righe = (DEV / ".env.dev.example").read_text().splitlines()
    (dev / ".env.dev").write_text("".join(
        r + "\n" for r in righe if not r.startswith("FCN_HOST=")))
    return dev


def _run_ermetico(dev: pathlib.Path, script: str, bin_: pathlib.Path, tmp_path,
                  extra_env=None, args=()):
    """`_run`, ma sulla copia di `_dev_stack_ermetico`."""
    env = dict(os.environ)
    env["PATH"] = f"{bin_}{os.pathsep}{env['PATH']}"
    env["HOME"] = str(tmp_path)
    env.pop("WSL_DISTRO_NAME", None)
    if extra_env:
        env.update(extra_env)
    return subprocess.run(["bash", str(dev / script), *args],
                          capture_output=True, text=True, env=env, cwd=str(dev))


def _emstudio_finto(tmp_path, *, node_modules=True, dist=True) -> pathlib.Path:
    ems = tmp_path / "EMStudio"
    fe = ems / "frontend"
    fe.mkdir(parents=True)
    (fe / "package.json").write_text("{}\n")
    if node_modules:
        (fe / "node_modules").mkdir()
    if dist:
        (fe / "dist").mkdir()
    return ems


# ═══ 1 · L'INSTALLER ════════════════════════════════════════════════════════

def test_EMSTUDIO_STA_IN_X_SIBLING_REPOS():
    """Senza `context:`, l'unico posto da cui l'installer sa l'indirizzo."""
    assert _fratelli_dal_compose(COMPOSE_YML).get("EMStudio") == \
        "https://github.com/ExtendedMatrix/EMStudio.git"


@needs_bash
def test_INSTALLER_CLONA_EMSTUDIO_che_manca(tmp_path):
    dev = _clone_finto(tmp_path,
                       fratelli=("stratigraph-stratifield", "stratigraph-catalog"))
    bin_ = _finti(tmp_path, docker_ok=True, plugin=False, autonomo=True,
                  nomi=("git",))
    _uname(bin_, "linux")
    _scrivi(bin_, "git",
            f'echo "git $*" >> "{tmp_path}/chiamati.txt"\n'
            'if [ "${1:-}" = "clone" ]; then mkdir -p "${!#}"; fi\n'
            'exit 0\n')
    done = _installa(dev, bin_, tmp_path)
    chiamati = _chiamati(tmp_path)
    url = _fratelli_dal_compose(dev / "docker-compose.dev.yml")["EMStudio"]
    assert f"git clone --depth 1 {url} {tmp_path}/albero/EMStudio" in chiamati, (
        chiamati + done.stdout + done.stderr)
    assert "EMStudio clonato" in done.stdout, done.stdout


@needs_bash
def test_DRY_RUN_nomina_EMSTUDIO_e_non_fa_niente(tmp_path):
    dev = _clone_finto(tmp_path,
                       fratelli=("stratigraph-stratifield", "stratigraph-catalog"))
    bin_ = _finti(tmp_path, docker_ok=True, plugin=False, autonomo=True,
                  nomi=("git",))
    _uname(bin_, "linux")
    _npm_finto(bin_, tmp_path)
    done = _installa(dev, bin_, tmp_path, args=("--dry-run",))
    assert "clonerei EMStudio da https://github.com/ExtendedMatrix/EMStudio.git" \
        in done.stdout, done.stdout
    chiamati = _chiamati(tmp_path)
    assert "git clone" not in chiamati and "npm " not in chiamati, chiamati


@needs_bash
def test_INSTALLER_FA_NPM_INSTALL_e_BUILD_READER_in_quest_ordine(tmp_path):
    dev = _clone_finto(tmp_path,
                       fratelli=("stratigraph-stratifield", "stratigraph-catalog"))
    fe = tmp_path / "albero" / "EMStudio" / "frontend"
    fe.mkdir(parents=True)
    (fe / "package.json").write_text("{}\n")
    bin_ = _finti(tmp_path, docker_ok=True, plugin=False, autonomo=True,
                  nomi=("git",))
    _uname(bin_, "linux")
    _npm_finto(bin_, tmp_path)
    done = _installa(dev, bin_, tmp_path)
    chiamati = _chiamati(tmp_path)
    assert f"npm install @ {fe}" in chiamati, chiamati + done.stderr
    assert f"npm run build:reader @ {fe}" in chiamati, chiamati
    assert chiamati.index("npm install") < chiamati.index("npm run build:reader")
    assert "501" in done.stdout, "non dice perché serve la dist"
    #: …e al secondo giro non rifà niente
    (tmp_path / "chiamati.txt").unlink()
    _installa(dev, bin_, tmp_path)
    assert "npm " not in _chiamati(tmp_path)


@needs_bash
def test_SENZA_NPM_lo_dice_e_non_lo_installa(tmp_path):
    """La dottrina di Docker: una sorgente di pacchetti non la aggiungo io.
    PATH ridotto ai finti e a quello di sistema, dove npm non c'è."""
    dev = _clone_finto(tmp_path,
                       fratelli=("stratigraph-stratifield", "stratigraph-catalog"))
    fe = tmp_path / "albero" / "EMStudio" / "frontend"
    fe.mkdir(parents=True)
    (fe / "package.json").write_text("{}\n")
    bin_ = _finti(tmp_path, docker_ok=True, plugin=False, autonomo=True,
                  nomi=("git",))
    _uname(bin_, "linux")
    #: `docker-compose config` passa al compose VERO per percorso assoluto,
    #: quindi PATH può restare minimo
    done = _installa(dev, bin_, tmp_path,
                     extra_env={"PATH": f"{bin_}{os.pathsep}"
                                        f"{os.pathsep.join(PATH_MINIMO)}"})
    assert "npm non c'è" in done.stderr, done.stderr
    assert "Non lo installo" in done.stderr
    #: …e non è un guaio: il resto della stack sale lo stesso
    assert done.returncode == 0, done.stdout + done.stderr
    chiamati = _chiamati(tmp_path)
    for vietato in ("brew", "apt", "npm "):
        assert vietato not in chiamati, chiamati


# ═══ 2 · fcn-up / fcn-down ══════════════════════════════════════════════════

@needs_bash
def test_STUDIO_PRETESO_SENZA_CHECKOUT_si_ferma_prima_di_up(tmp_path):
    bin_ = _finti(tmp_path, docker_ok=True, plugin=True, autonomo=False)
    _uname(bin_, "linux")
    done = _run("fcn-up.sh", bin_, tmp_path, args=("--studio",))
    assert done.returncode != 0, done.stdout
    assert "--studio" in done.stderr and "./fcn-install.sh" in done.stderr
    assert "up -d" not in _chiamati(tmp_path)


@needs_bash
def test_SENZA_CHECKOUT_tace(tmp_path):
    """Il default: un nodo di campo non ha EMStudio, e non è rotto."""
    bin_ = _finti(tmp_path, docker_ok=True, plugin=True, autonomo=False)
    _uname(bin_, "linux")
    done = _run("fcn-up.sh", bin_, tmp_path)
    assert done.returncode == 0, done.stderr
    assert "EMStudio" not in done.stdout + done.stderr
    assert "npm" not in _chiamati(tmp_path)


@needs_bash
def test_ACCESO_POI_IDEMPOTENTE_POI_SPENTO(tmp_path):
    ems = _emstudio_finto(tmp_path)
    pf = tmp_path / "emstudio-dev.pid"
    bin_ = _finti(tmp_path, docker_ok=True, plugin=True, autonomo=False)
    _uname(bin_, "linux")
    _npm_finto(bin_, tmp_path)
    _curl_finto(bin_, tmp_path)
    env = {"SG_STUDIO_DIR": str(ems)}
    dev = _dev_stack_ermetico(tmp_path)

    uno = _run_ermetico(dev, "fcn-up.sh", bin_, tmp_path, extra_env=env)
    assert uno.returncode == 0, uno.stderr
    assert "dev server acceso su :5173" in uno.stdout, uno.stdout + uno.stderr
    assert "EMStudio (dev):       https://em.localhost:8443/em/studio/" in uno.stdout
    pid = int(pf.read_text())
    os.kill(pid, 0)                                    # vivo, dopo che lo script è uscito
    #: il pid è un GRUPPO: è quello che fcn-down spegnerà intero
    assert os.getpgid(pid) == pid
    try:
        assert _chiamati(tmp_path).count("npm run dev") == 1
        #: e `up` è venuto PRIMA del lancio
        c = _chiamati(tmp_path)
        assert c.index("up -d --build") < c.index("npm run dev")

        due = _run_ermetico(dev, "fcn-up.sh", bin_, tmp_path, extra_env=env)
        assert due.returncode == 0, due.stderr
        assert f"già attivo su :5173 (pid {pid})" in due.stdout, due.stdout
        assert _chiamati(tmp_path).count("npm run dev") == 1, "un secondo processo"

        giu = _run_ermetico(dev, "fcn-down.sh", bin_, tmp_path, args=("--stop",))
        assert giu.returncode == 0, giu.stderr
        assert f"dev server spento (pid {pid}), prima dei container" in giu.stdout
        assert not pf.exists()
        for _ in range(50):
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                break
            time.sleep(0.05)
        else:
            raise AssertionError(f"il dev server (pid {pid}) è ancora vivo")
    finally:
        try:
            os.killpg(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


@needs_bash
def test_UN_VITE_LANCIATO_A_MANO_non_si_raddoppia_e_non_si_spegne(tmp_path):
    ems = _emstudio_finto(tmp_path)
    (tmp_path / "vite-su").touch()                    # la 5173 risponde già
    bin_ = _finti(tmp_path, docker_ok=True, plugin=True, autonomo=False)
    _uname(bin_, "linux")
    _npm_finto(bin_, tmp_path)
    _curl_finto(bin_, tmp_path)
    done = _run("fcn-up.sh", bin_, tmp_path, extra_env={"SG_STUDIO_DIR": str(ems)})
    assert done.returncode == 0, done.stderr
    assert "non ho acceso io: non ne avvio un secondo" in done.stdout, done.stdout
    assert "npm run dev" not in _chiamati(tmp_path)
    assert "/em/studio/" in done.stdout          # risponde: la riga dell'URL c'è
    giu = _run("fcn-down.sh", bin_, tmp_path, args=("--stop",))
    assert "EMStudio" not in giu.stdout, "ha toccato un processo non suo"


@needs_bash
def test_NO_STUDIO_non_lo_accende(tmp_path):
    ems = _emstudio_finto(tmp_path)
    bin_ = _finti(tmp_path, docker_ok=True, plugin=True, autonomo=False)
    _uname(bin_, "linux")
    _npm_finto(bin_, tmp_path)
    _curl_finto(bin_, tmp_path)
    dev = _dev_stack_ermetico(tmp_path)
    done = _run_ermetico(dev, "fcn-up.sh", bin_, tmp_path, args=("--no-studio",),
                         extra_env={"SG_STUDIO_DIR": str(ems)})
    assert done.returncode == 0, done.stderr
    assert "npm run dev" not in _chiamati(tmp_path)
    assert "/em/studio/" not in done.stdout
