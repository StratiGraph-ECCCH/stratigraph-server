"""bump-s3dgraphy.sh counts one more iteration of the server when it moves the pin (W3).

Measured on 4 Oct 2026: `/v1/health` said `"version": "1.6.0.dev1"` while the
pin had gone from dev17 to dev35 — a number nobody moved, so it said nothing.
Now the script that moves the pin (run by `./em.sh release` at step 6, through
`./em.sh propagate --pins`) also moves the server's own `1.6.0.devN` to
`devN+1`, in `app/__init__.py` and pyproject.toml's `version`, once per commit.

Run on a COPY of the five files in a throwaway git repository: no `.venv`
there, so the script's own pytest guard is skipped, and nothing here is built.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
FILES = ["bump-s3dgraphy.sh", "pyproject.toml", "Dockerfile",
         "dev-stack/docker-compose.dev.yml", "app/__init__.py"]

pytestmark = pytest.mark.skipif(not shutil.which("git") or not shutil.which("bash"),
                                reason="git and bash are needed")


def _git(cwd, *args):
    return subprocess.run(["git", "-c", "user.name=T", "-c", "user.email=t@example.org",
                           "-c", "commit.gpgsign=false", *args],
                          cwd=cwd, check=True, capture_output=True, text=True).stdout


@pytest.fixture
def copy(tmp_path):
    for f in FILES:
        (tmp_path / f).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO / f, tmp_path / f)
    _git(tmp_path, "init", "-q")
    # L'IDENTITÀ VA SCRITTA NEL REPO DI PROVA (9 dic 2026). `_git` la passa con
    # `-c` alle SUE chiamate, ma il commit lo fa lo script, con la configurazione
    # che trova: su un Mac git se la indovina da solo, su un runner di CI no, e
    # il commit falliva. La prova misurava il Mac e non la CI, che è rimasta
    # rossa dal 1° dicembre.
    _git(tmp_path, "config", "user.name", "T")
    _git(tmp_path, "config", "user.email", "t@example.org")
    _git(tmp_path, "config", "commit.gpgsign", "false")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "start")
    return tmp_path


def _senza_identita(where):
    """Toglie al repo ogni modo di sapere chi commetta: la configurazione del
    repo, quella globale e di sistema (le due variabili), e il ripiego con cui
    git la indovina dal sistema (`user.useConfigOnly`). È lo stato di un runner
    di CI."""
    _git(where, "config", "--unset-all", "user.name")
    _git(where, "config", "--unset-all", "user.email")
    _git(where, "config", "user.useConfigOnly", "true")
    return {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null"}


def _bump(where, v, *flags, env=None, atteso=0):
    import os
    r = subprocess.run(["bash", "bump-s3dgraphy.sh", v, *flags],
                       cwd=where, capture_output=True, text=True,
                       env={**os.environ, **env} if env else None)
    assert r.returncode == atteso, r.stdout + r.stderr
    return r.stdout + r.stderr


def _versions(where):
    own = re.search(r'(?m)^__version__ = "([^"]+)"', (where / "app/__init__.py").read_text()).group(1)
    meta = re.search(r'(?m)^version\s*=\s*"([^"]+)"', (where / "pyproject.toml").read_text()).group(1)
    pin = re.search(r'"s3dgraphy\[[a-z,]*\]==([^"]+)"', (where / "pyproject.toml").read_text()).group(1)
    return own, meta, pin


def _next(v):
    head, n = v.rsplit(".dev", 1)
    return f"{head}.dev{int(n) + 1}"


def test_moving_the_pin_counts_one_iteration_in_both_places(copy):
    own, _, _ = _versions(copy)
    said = _bump(copy, "1.6.0.dev990")
    assert _versions(copy) == (_next(own), _next(own), "1.6.0.dev990")
    assert f"{own} → {_next(own)}" in said


def test_the_same_pin_again_counts_nothing(copy):
    _bump(copy, "1.6.0.dev990")
    after_first = _versions(copy)
    _bump(copy, "1.6.0.dev990")
    assert _versions(copy) == after_first


def test_once_per_commit(copy):
    """La regola è «un'iterazione per commit», e dal 1 dicembre 2026 lo
    scenario in cui si vede è `--no-commit`: con il commit automatico ogni
    bump È un commit, quindi contarne una per bump è contarne una per commit.
    Qui si tiene fermo il caso dei bump che restano nell'albero."""
    own, _, _ = _versions(copy)
    _bump(copy, "1.6.0.dev990", "--no-commit")
    _bump(copy, "1.6.0.dev991", "--no-commit")  # not committed yet: already counted
    assert _versions(copy) == (_next(own), _next(own), "1.6.0.dev991")
    _git(copy, "commit", "-q", "-am", "Pin")
    _bump(copy, "1.6.0.dev992", "--no-commit")  # a new commit, a new iteration
    assert _versions(copy)[:2] == (_next(_next(own)),) * 2


# ── e il commit che lo script fa da sé (1 dic 2026) ─────────────────────────
#
# Lo script scriveva quattro file e non committava: la versione restava in
# sospeso nell'albero e finiva dentro il commit di qualcun altro, mentre il
# rilascio — che è il cambio di versione — era già partito. Queste prove
# tengono fermo il comportamento nuovo e il suo confine.

def _ultimo_messaggio(where):
    return _git(where, "log", "-1", "--format=%s").strip()


def _sporco(where):
    return _git(where, "status", "--porcelain").strip()


def test_il_bump_si_committa_da_se(copy):
    own, _, _ = _versions(copy)
    _bump(copy, "1.6.0.dev990")
    assert _sporco(copy) == "", "il bump non deve restare in sospeso nell'albero"
    assert _ultimo_messaggio(copy) == f"s3dgraphy pin to 1.6.0.dev990, server {_next(own)}"


def test_con_no_commit_resta_da_committare_come_prima(copy):
    _bump(copy, "1.6.0.dev990", "--no-commit")
    assert "pyproject.toml" in _sporco(copy)
    assert _ultimo_messaggio(copy) == "start"


def test_un_bump_che_non_cambia_niente_non_fa_un_commit_vuoto(copy):
    _bump(copy, "1.6.0.dev990")
    primo = _ultimo_messaggio(copy)
    _bump(copy, "1.6.0.dev990")
    assert _ultimo_messaggio(copy) == primo and _sporco(copy) == ""


def test_committa_e_NON_spinge(copy):
    """Spingere è rilasciare, e quella resta una decisione di chi guarda il
    diff: il commento della riga `git commit` lo dice, e qui si tiene fermo
    che nello script non ci sia nessun `git push`."""
    testo = (REPO / "bump-s3dgraphy.sh").read_text(encoding="utf-8")
    righe = [r for r in testo.splitlines() if not r.lstrip().startswith("#")]
    assert not [r for r in righe if re.search(r"\bgit\s+push\b", r)]


def test_se_il_commit_non_riesce_lo_script_lo_dice_e_fallisce(copy):
    """Il guasto misurato in CI il 9 dicembre: senza identità git il commit non
    avveniva, i quattro file restavano stagiati e lo script usciva 0 dicendo di
    sì. Adesso esce 1 e nomina lo stato in cui ha lasciato l'albero."""
    env = _senza_identita(copy)
    detto = _bump(copy, "1.6.0.dev990", env=env, atteso=1)
    assert "non è riuscito" in detto and "STAGIATI" in detto
    assert _ultimo_messaggio(copy) == "start"
    # i quattro file restano stagiati INSIEME: è l'unico stato onesto, perché
    # pyproject.toml da solo porterebbe il pin e lascerebbe indietro gli altri.
    sporco = _sporco(copy).splitlines()
    assert sorted(r.split()[-1] for r in sporco) == [
        "Dockerfile", "app/__init__.py", "dev-stack/docker-compose.dev.yml",
        "pyproject.toml"]
    assert all(r.startswith("M ") for r in sporco)


def test_a_new_language_starts_the_server_at_dev1(copy):
    _bump(copy, "1.7.0.dev1")
    assert _versions(copy) == ("1.7.0.dev1", "1.7.0.dev1", "1.7.0.dev1")
