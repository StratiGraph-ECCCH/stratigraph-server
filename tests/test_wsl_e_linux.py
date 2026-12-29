"""WSL è Linux, con tre eccezioni dichiarate dove si applicano (29 dicembre 2026).

Misurato dalla chat del nodo da campo sul desktop di casa (classe C, Windows +
WSL, server 1.6.0-dev.182): `fcn-get.sh` e `fcn-install.sh --field` si
fermavano perché `sg_os` risponde `wsl` e il ramo «sistema» conosceva solo
`linux` e `macos`. Le eccezioni:

  · avahi non serve: il nome `<pc>.local` lo pubblica Windows via mDNS;
  · la sonda del nome da dentro WSL non lo vede, ed è normale: si dice, e si
    dice come verificarlo da un'altra macchina;
  · la CA va nel negozio di Windows, con il comando esatto da dare là.

Da un Mac WSL non si prova davvero: qui si fingono `uname` e
`WSL_DISTRO_NAME`. La prova sul vero Windows spetta alla chat del nodo da campo.
"""

from __future__ import annotations

import os
import pathlib
import shutil
import subprocess

from test_un_nodo_che_si_accende_altrove import (
    DEV, _chiamati, _clone_finto, _con_curl, _finti, _installa, _run, _uname,
    needs_bash)

WSL = {"WSL_DISTRO_NAME": "Ubuntu"}


def _bin(bin_: pathlib.Path, nome: str, corpo: str) -> None:
    f = bin_ / nome
    f.write_text("#!/usr/bin/env bash\n" + corpo + "\n")
    f.chmod(0o755)


def _sistema_vergine(tmp_path, sistema: str) -> pathlib.Path:
    """Una macchina Debian/Ubuntu con apt e senza i pacchetti: `dpkg -s` dice
    di no a tutto, e apt/systemctl/usermod scrivono nel registro."""
    log = tmp_path / "chiamati.txt"
    bin_ = _finti(tmp_path, docker_ok=True, nomi=("git", "npm"))
    _uname(bin_, sistema)
    _bin(bin_, "dpkg", f'echo "dpkg $*" >> "{log}"; exit 1')
    for nome in ("apt-get", "systemctl", "usermod"):
        _bin(bin_, nome, f'echo "{nome} $*" >> "{log}"; exit 0')
    return bin_


# ═══ 1 · IL RAMO «SISTEMA» DI --field ════════════════════════════════════════

@needs_bash
def test_SU_WSL_IL_RAMO_DI_SISTEMA_E_QUELLO_DI_LINUX_senza_avahi(tmp_path):
    dev = _clone_finto(tmp_path)
    bin_ = _sistema_vergine(tmp_path, "wsl")
    done = _installa(dev, bin_, tmp_path, args=("--field",),
                     extra_env={**WSL, "FCN_REGROUPED": "1"})
    out = done.stdout + done.stderr
    assert "▶ fcn-install · wsl" in out, out
    assert "si installa su Linux" not in out, "WSL fermato come sistema ignoto"
    chiamati = _chiamati(tmp_path)
    #: i pacchetti di Linux, meno avahi
    install = [r for r in chiamati.splitlines() if r.startswith("apt-get install")]
    assert install, chiamati
    assert "git" in install[0] and "python3" in install[0]
    assert "avahi" not in chiamati, chiamati
    assert "su WSL il nome sulla rete lo pubblica Windows" in out, out
    #: …e il resto del ramo Linux c'è: docker acceso, em.localhost guardato
    assert "systemctl enable --now docker" in chiamati


@needs_bash
def test_E_SU_LINUX_AVAHI_RESTA(tmp_path):
    dev = _clone_finto(tmp_path)
    bin_ = _sistema_vergine(tmp_path, "linux")
    _installa(dev, bin_, tmp_path, args=("--field",),
              extra_env={"FCN_REGROUPED": "1"})
    chiamati = _chiamati(tmp_path)
    assert "avahi-daemon" in [r for r in chiamati.splitlines()
                              if r.startswith("apt-get install")][0]
    assert "systemctl enable --now avahi-daemon" in chiamati


# ═══ 2 · IL NOME CHE DA DENTRO WSL NON SI VEDE ═══════════════════════════════

def _accendi_wsl(dev, bin_, tmp_path):
    env = {**os.environ, "HOME": str(tmp_path),
           "PATH": f"{bin_}{os.pathsep}{os.environ['PATH']}", **WSL}
    return subprocess.run(["bash", str(dev / "fcn-up.sh")], capture_output=True,
                          text=True, cwd=str(dev), env=env)


@needs_bash
def test_SU_WSL_IL_NOME_CHE_NON_SI_RISOLVE_E_NORMALE_e_lo_si_dice(tmp_path):
    dev = _clone_finto(tmp_path,
                       fratelli=("stratigraph-stratifield", "stratigraph-catalog"))
    shutil.copy(DEV / ".env.dev.example", dev / ".env.dev")
    bin_ = _con_curl(tmp_path, esito="nome")
    _uname(bin_, "wsl")
    done = _accendi_wsl(dev, bin_, tmp_path)
    assert done.returncode == 0, done.stderr
    out = done.stdout
    #: niente falso allarme
    assert "NON risponde nemmeno da qui" not in out, out
    assert "ED È NORMALE" in out and "Windows" in out, out
    #: …e come si verifica dove la verifica vale
    assert "curl -k https://finta-macchina.local:8443/em/v1/health" in out, out
    assert "ipconfig" in out, "l'IP per /etc/hosts è quello di Windows"


@needs_bash
def test_SU_WSL_UN_NOME_CHE_RISPONDE_si_dice_come_altrove(tmp_path):
    dev = _clone_finto(tmp_path,
                       fratelli=("stratigraph-stratifield", "stratigraph-catalog"))
    shutil.copy(DEV / ".env.dev.example", dev / ".env.dev")
    bin_ = _con_curl(tmp_path, esito="si")
    _uname(bin_, "wsl")
    done = _accendi_wsl(dev, bin_, tmp_path)
    assert "risponde DA QUI" in done.stdout, done.stdout
    assert "ED È NORMALE" not in done.stdout


# ═══ 3 · LA CA NEL NEGOZIO DI WINDOWS ════════════════════════════════════════

def _ca(tmp_path, sistema: str) -> str:
    bin_ = _finti(tmp_path, docker_ok=True)
    _uname(bin_, sistema)
    env = {**os.environ, "PATH": f"{bin_}{os.pathsep}{os.environ['PATH']}"}
    env.pop("WSL_DISTRO_NAME", None)
    if sistema == "wsl":
        env.update(WSL)
    done = subprocess.run(
        ["bash", "-c", f'cd "{DEV}" && . ./platform.sh && sg_tell_ca_untrusted'],
        capture_output=True, text=True, env=env)
    assert done.returncode == 0, done.stderr
    return done.stdout


@needs_bash
def test_SU_WSL_L_AVVISO_DELLA_CA_DICE_IL_NEGOZIO_DI_WINDOWS_e_il_comando(tmp_path):
    out = _ca(tmp_path, "wsl")
    assert "negozio di WINDOWS" in out, out
    assert "PowerShell come Amministratore" in out
    #: PowerShell non espande %USERPROFILE%: la variabile è la sua
    assert ('Import-Certificate -FilePath "$env:USERPROFILE\\caddy-em-root.crt" '
            '-CertStoreLocation Cert:\\LocalMachine\\Root') in out, out
    assert "./fcn-trust-ca.sh" in out


@needs_bash
def test_ALTROVE_L_AVVISO_DELLA_CA_E_QUELLO_DI_PRIMA(tmp_path):
    assert "LA CA NON È FIDATA su questo Mac" in _ca(tmp_path, "macos")
    linux = _ca(tmp_path, "linux")
    assert "LA CA NON È FIDATA su questa macchina" in linux
    assert "Windows" not in linux


@needs_bash
def test_FCN_TRUST_CA_SU_WSL_stampa_il_percorso_vero_su_una_riga(tmp_path):
    """Il comando per PowerShell era `%USERPROFILE%…` e andava a capo con `\\`:
    in PowerShell né l'uno né l'altro funzionano. Adesso porta il percorso che
    Windows ha detto, e sta su una riga."""
    bin_ = _finti(tmp_path, docker_ok=True)
    _uname(bin_, "wsl")
    #: il `cmd.exe` del finto comune passa da `printf` con `\\f` nel formato,
    #: che diventa un salto pagina: qui serve il percorso intatto
    _bin(bin_, "cmd.exe", "printf '%s\\r\\n' 'C:\\Users\\finto'")
    (tmp_path / "winhome").mkdir()
    done = _run("fcn-trust-ca.sh", bin_, tmp_path, extra_env=WSL)
    assert done.returncode == 0, done.stderr
    righe = done.stdout.splitlines()
    ps = [r for r in righe if "Import-Certificate" in r]
    assert ps and 'C:\\Users\\finto\\caddy-em-root.crt' in ps[0], done.stdout
    assert "Cert:\\LocalMachine\\Root" in ps[0] and not ps[0].rstrip().endswith("\\")
    cmd = [r for r in righe if "certutil -addstore" in r]
    assert 'C:\\Users\\finto\\caddy-em-root.crt' in cmd[0]
    #: e il nome del comando nella frase dei DUE STORE c'è: prima era fra
    #: backtick in un heredoc, cioè eseguito, e spariva
    assert "`curl` **dentro WSL**" in done.stdout
    assert (tmp_path / "winhome" / "caddy-em-root.crt").exists()


@needs_bash
def test_FCN_TRUST_CA_SENZA_IL_PERCORSO_usa_la_variabile_di_ogni_shell(tmp_path):
    """Git Bash con un USERPROFILE in forma di questa shell: il percorso di
    Windows non lo so, e ciascun comando porta la variabile nella sua sintassi."""
    bin_ = _finti(tmp_path, docker_ok=True)
    _uname(bin_, "windows")
    casa = tmp_path / "profilo"
    casa.mkdir()
    done = _run("fcn-trust-ca.sh", bin_, tmp_path,
                extra_env={"USERPROFILE": str(casa)})
    assert done.returncode == 0, done.stderr
    assert '"$env:USERPROFILE\\caddy-em-root.crt"' in done.stdout, done.stdout
    assert '"%USERPROFILE%\\caddy-em-root.crt"' in done.stdout


# ═══ 4 · L'AVVIO AUTOMATICO ══════════════════════════════════════════════════

def _autostart(tmp_path, *, systemd: bool):
    bin_ = _finti(tmp_path, docker_ok=True, nomi=("systemctl",))
    _uname(bin_, "wsl")
    _bin(bin_, "tee", f'echo "tee $*" >> "{tmp_path}/chiamati.txt"; cat >/dev/null')
    run = tmp_path / "run-systemd"
    if systemd:
        run.mkdir()
    return _run("fcn-autostart.sh", bin_, tmp_path, args=("on",),
                extra_env={**WSL, "SG_SYSTEMD_RUN": str(run)})


@needs_bash
def test_AUTOSTART_SU_WSL_CON_SYSTEMD_e_il_servizio_di_linux(tmp_path):
    done = _autostart(tmp_path, systemd=True)
    assert done.returncode == 0, done.stderr
    chiamati = _chiamati(tmp_path)
    assert "tee /etc/systemd/system/stratigraph-fcn.service" in chiamati, chiamati
    assert "systemctl enable stratigraph-fcn" in chiamati
    assert "entra in" in done.stdout and "Windows" in done.stdout


@needs_bash
def test_AUTOSTART_SU_WSL_SENZA_SYSTEMD_lo_dice_e_non_scrive(tmp_path):
    done = _autostart(tmp_path, systemd=False)
    assert done.returncode == 1
    assert "systemd=true" in done.stderr and "wsl --shutdown" in done.stderr
    assert "tee" not in _chiamati(tmp_path)


# ═══ 5 · IL CLONE CHE CADE A METÀ ════════════════════════════════════════════

def _get(tmp_path, *, cadute: int, prima=None):
    """`git clone` finto che cade `cadute` volte lasciando una cartella a metà,
    poi riesce e porta un `fcn-install.sh` che dice con che cosa è chiamato."""
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    conta = tmp_path / "cloni"
    _bin(bin_, "git", f'''
if [ "$1" = "clone" ]; then
  dove="${{@: -1}}"
  n=$(( $(cat "{conta}" 2>/dev/null || echo 0) + 1 )); echo $n > "{conta}"
  mkdir -p "$dove/.git"
  if [ $n -le {cadute} ]; then echo "fatal: unexpected disconnect" >&2; exit 128; fi
  mkdir -p "$dove/dev-stack"
  printf '#!/usr/bin/env bash\\necho "INSTALL $*"\\n' > "$dove/dev-stack/fcn-install.sh"
  chmod +x "$dove/dev-stack/fcn-install.sh"; exit 0
fi
[ "${{3:-}}" = "log" ] && echo "abc1234 finto" && exit 0
exit 0''')
    casa = tmp_path / "casa"
    if prima:
        (casa / "stratigraph-server").mkdir(parents=True)
        (casa / "stratigraph-server" / prima).write_text("mio\n")
    env = {**os.environ, "PATH": f"{bin_}{os.pathsep}{os.environ['PATH']}",
           "STRATIGRAPH_HOME": str(casa), "FCN_GET_PAUSA": "0"}
    done = subprocess.run(["bash", str(DEV / "fcn-get.sh")], capture_output=True,
                          text=True, env=env, stdin=subprocess.DEVNULL,
                          start_new_session=True)
    n = int(conta.read_text()) if conta.exists() else 0
    return done, n


@needs_bash
def test_FCN_GET_RITENTA_IL_CLONE_caduto_a_meta(tmp_path):
    done, n = _get(tmp_path, cadute=1)
    assert done.returncode == 0, done.stderr
    assert n == 2
    assert "tentativo 1 di 3" in done.stderr
    assert "INSTALL --field" in done.stdout


@needs_bash
def test_FCN_GET_DOPO_TRE_CADUTE_si_ferma_e_lo_dice(tmp_path):
    done, n = _get(tmp_path, cadute=5)
    assert done.returncode == 1 and n == 3
    assert "tre volte" in done.stderr
    assert not (tmp_path / "casa" / "stratigraph-server").exists()


@needs_bash
def test_FCN_GET_NON_CANCELLA_UNA_CARTELLA_CHE_C_ERA(tmp_path):
    done, n = _get(tmp_path, cadute=1, prima="appunti.txt")
    assert done.returncode == 1 and n == 0
    assert (tmp_path / "casa" / "stratigraph-server" / "appunti.txt").exists()


# ═══ 6 · IL CONTROLLO DEGLI INDIRIZZI, DA DENTRO WSL ═════════════════════════
#
# Il «falso allarme» che la chat del nodo da campo ha visto: alla fine di
# `fcn-up.sh`, `verifica-gli-indirizzi.sh https://Desktop-Casa.local:8443`
# rispondeva «nessuna risposta… un indirizzo che da qui non si raggiunge».

def _verifica(tmp_path, sistema: str):
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    _uname(bin_, sistema)
    #: un `curl` per cui il nome non si risolve (6), ma che con `--resolve`
    #: arriva al nodo e dà lo stesso issuer alle due metà
    _bin(bin_, "curl", f'''echo "curl $*" >> "{tmp_path}/chiamati.txt"
for a in "$@"; do [ "$a" = "--resolve" ] && {{
  echo '{{"issuer": "https://Desktop-Casa.local:8443/realms/em-dev"}}'; exit 0; }}; done
exit 6''')
    env = {**os.environ, "PATH": f"{bin_}{os.pathsep}{os.environ['PATH']}"}
    env.pop("WSL_DISTRO_NAME", None)
    if sistema == "wsl":
        env.update(WSL)
    return subprocess.run(["bash", str(DEV / "verifica-gli-indirizzi.sh"),
                           "https://Desktop-Casa.local:8443"],
                          capture_output=True, text=True, env=env)


@needs_bash
def test_VERIFICA_DEGLI_INDIRIZZI_SU_WSL_chiede_al_nodo_col_suo_nome(tmp_path):
    done = _verifica(tmp_path, "wsl")
    assert done.returncode == 0, done.stdout + done.stderr
    assert "nessuna risposta" not in done.stdout
    assert "ed è normale" in done.stdout and "127.0.0.1" in done.stdout
    assert "✓ le due metà" in done.stdout
    assert "--resolve Desktop-Casa.local:8443:127.0.0.1" in _chiamati(tmp_path)


@needs_bash
def test_VERIFICA_DEGLI_INDIRIZZI_SU_LINUX_resta_com_era(tmp_path):
    done = _verifica(tmp_path, "linux")
    assert done.returncode == 2
    assert "nessuna risposta" in done.stdout
    assert "--resolve" not in _chiamati(tmp_path)
