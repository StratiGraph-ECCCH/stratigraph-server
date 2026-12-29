"""La voce vera sul nodo regge un riavvio (E.D., 29 dicembre 2026, MICRO).

Sul nodo di classe C la voce vera era accesa, ma due pezzi non sopravvivevano a
un `fcn-up.sh` rilanciato da zero: StratiField alla dev.18 stava in un override
fuori dal repository, e il collegamento di `em-dev-stratifield` alla rete del
diario di ARC era un `docker network connect` dato a mano.

  · la strada delle immagini è alla dev.18, e le variabili della voce le
    arrivano dal compose di sviluppo, che sta sotto (compose fonde
    `environment` ed `extra_hosts`): non si ripetono;
  · `EM_STRATIFIELD_EXTRA_NETWORK` in `.env.dev` → `fcn-up.sh` collega il
    contenitore dopo ogni accensione (`sg_connect_extra_network`), e non il
    compose, dove una rete esterna mancante farebbe fallire l'`up` intero.
"""
from __future__ import annotations

import os
import pathlib
import subprocess

import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
DEV = ROOT / "dev-stack"


class _Loader(yaml.SafeLoader):
    """I tag di Compose (`!reset`, `!override`) letti come valori qualunque."""


_Loader.add_multi_constructor("!", lambda loader, suffix, node: None)


def _immagini() -> dict:
    return yaml.load((DEV / "docker-compose.images.yml").read_text(), Loader=_Loader)


# ═══ 1 · LA DEV.18 SULLA STRADA DELLE IMMAGINI ══════════════════════════════

def test_STRATIFIELD_e_alla_dev18_sulla_strada_delle_immagini():
    doc = _immagini()
    assert doc["services"]["stratifield"]["image"] == \
        "ghcr.io/stratigraph-eccch/stratigraph-stratifield:1.6.0-dev.18"


def test_LA_VOCE_non_si_ripete_nel_compose_delle_immagini():
    """Le variabili e l'`extra_hosts` vivono in un posto solo, il compose di
    sviluppo; quello delle immagini non li ridichiara (una copia è una copia
    che invecchia) e non li toglie (`!reset`/`!override` su `environment` o
    `extra_hosts` li cancellerebbe sulla strada del campo)."""
    testo = (DEV / "docker-compose.images.yml").read_text()
    sf = _immagini()["services"]["stratifield"]
    assert "extra_hosts" not in sf
    assert not any(k.startswith("EM_STRATIFIELD_ARC") for k in sf.get("environment", {}))
    dev = yaml.safe_load((DEV / "docker-compose.dev.yml").read_text())["services"]["stratifield"]
    assert sf.get("environment") is not None  # c'è, ed è una mappa (niente `!reset`)
    for k in ("EM_STRATIFIELD_ARC_STREAM_URL", "EM_STRATIFIELD_ARC_OFFLINE_URL",
              "EM_STRATIFIELD_ARC_TOKEN", "EM_STRATIFIELD_ARC_ENGINE",
              "EM_STRATIFIELD_ARC_COMMAND_MODE", "EM_STRATIFIELD_ARC_STREAM_MOCK",
              "EM_STRATIFIELD_ARC_OFFLINE_MOCK"):
        assert k in dev["environment"], k
    #: e il servizio stratifield del file delle immagini non azzera le liste
    blocco = testo.split("  stratifield:", 1)[1].split("\n  stratigraph-catalog:", 1)[0]
    assert "environment: !" not in blocco and "extra_hosts: !" not in blocco


def test_LA_RETE_IN_PIU_non_sta_nel_compose():
    """I due compose di sempre non nominano la rete del diario. Dal MICRO «la
    rete in più» (stesso giorno) la dichiara un file a sé,
    `docker-compose.extra-network.yml`, che `fcn-up.sh` aggiunge solo a
    variabile piena e rete esistente: `test_la_rete_in_piu_di_stratifield.py`."""
    for nome in ("docker-compose.dev.yml", "docker-compose.images.yml"):
        testo = (DEV / nome).read_text()
        assert "EM_STRATIFIELD_EXTRA_NETWORK" not in testo, nome
        assert "stratigraph-diario_default" not in testo, nome


# ═══ 2 · sg_connect_extra_network ════════════════════════════════════════════

def _docker_finto(tmp_path: pathlib.Path, *, rete: bool, box: bool = True,
                  gia: bool = False, connect_ok: bool = True) -> pathlib.Path:
    bin_ = tmp_path / "bin"
    bin_.mkdir(exist_ok=True)
    log = tmp_path / "docker.log"
    corpo = f"""#!/bin/bash
echo "$*" >> "{log}"
case "$1 $2" in
  "network inspect") {"exit 0" if rete else "exit 1"} ;;
  "container inspect")
    {"" if box else "exit 1"}
    if [ "$3" = "-f" ]; then echo "{"stratigraph-diario_default " if gia else ""}stratigraph-dev_default "; fi
    exit 0 ;;
  "network connect") {"exit 0" if connect_ok else "exit 1"} ;;
esac
exit 0
"""
    (bin_ / "docker").write_text(corpo)
    (bin_ / "docker").chmod(0o755)
    return bin_


def _collega(tmp_path, bin_, *, env_dev: str | None = None, ambiente: str | None = None):
    lavoro = tmp_path / "dev"
    lavoro.mkdir(exist_ok=True)
    if env_dev is not None:
        (lavoro / ".env.dev").write_text(env_dev)
    env = {"PATH": f"{bin_}:/usr/bin:/bin", "HOME": str(tmp_path)}
    if ambiente is not None:
        env["EM_STRATIFIELD_EXTRA_NETWORK"] = ambiente
    r = subprocess.run(
        ["bash", "-c", f'cd "{lavoro}" && . "{DEV}/platform.sh" && sg_connect_extra_network em-dev-stratifield'],
        capture_output=True, text=True, env=env)
    log = tmp_path / "docker.log"
    return r, (log.read_text() if log.exists() else "")


def test_VUOTA_non_chiama_nemmeno_docker(tmp_path):
    bin_ = _docker_finto(tmp_path, rete=True)
    r, log = _collega(tmp_path, bin_, env_dev="EM_NODE_KIND=field\nEM_STRATIFIELD_EXTRA_NETWORK=\n")
    assert r.returncode == 0 and r.stdout == "" and r.stderr == ""
    assert log == ""


def test_DA_ENV_DEV_collega_il_contenitore(tmp_path):
    bin_ = _docker_finto(tmp_path, rete=True)
    r, log = _collega(tmp_path, bin_,
                      env_dev="EM_STRATIFIELD_EXTRA_NETWORK=stratigraph-diario_default  # il diario\n")
    assert r.returncode == 0, r.stderr
    assert "network connect stratigraph-diario_default em-dev-stratifield" in log
    assert "collegato alla rete stratigraph-diario_default" in r.stdout


def test_L_AMBIENTE_vince_su_env_dev(tmp_path):
    bin_ = _docker_finto(tmp_path, rete=True)
    r, log = _collega(tmp_path, bin_, env_dev="EM_STRATIFIELD_EXTRA_NETWORK=altra\n",
                      ambiente="stratigraph-diario_default")
    assert "network connect stratigraph-diario_default em-dev-stratifield" in log


def test_GIA_COLLEGATO_non_ricollega(tmp_path):
    bin_ = _docker_finto(tmp_path, rete=True, gia=True)
    r, log = _collega(tmp_path, bin_, ambiente="stratigraph-diario_default")
    assert r.returncode == 0
    assert "network connect" not in log
    assert "già sulla rete" in r.stdout


def test_RETE_CHE_NON_CE_lo_dice_e_il_nodo_resta_acceso(tmp_path):
    """ARC spento, o un nodo senza ARC: una riga che dice cosa fare, e 0."""
    bin_ = _docker_finto(tmp_path, rete=False)
    r, log = _collega(tmp_path, bin_, ambiente="stratigraph-diario_default")
    assert r.returncode == 0
    assert "network connect" not in log
    assert "non c'è" in r.stderr
    assert "docker network connect stratigraph-diario_default em-dev-stratifield" in r.stderr


def test_CONTENITORE_CHE_NON_CE_non_si_collega(tmp_path):
    bin_ = _docker_finto(tmp_path, rete=True, box=False)
    r, log = _collega(tmp_path, bin_, ambiente="stratigraph-diario_default")
    assert r.returncode == 0
    assert "network connect" not in log


def test_CONNECT_FALLITO_lo_dice_con_il_comando(tmp_path):
    bin_ = _docker_finto(tmp_path, rete=True, connect_ok=False)
    r, _ = _collega(tmp_path, bin_, ambiente="stratigraph-diario_default")
    assert r.returncode == 1
    assert "docker network connect stratigraph-diario_default em-dev-stratifield" in r.stderr


def test_FCN_UP_collega_dopo_l_accensione_e_non_si_ferma():
    testo = (DEV / "fcn-up.sh").read_text()
    up = testo.index('"${COMPOSE[@]}" --profile https up -d')
    chiamata = testo.index("sg_connect_extra_network em-dev-stratifield || true")
    assert chiamata > up


# ═══ 3 · I DOCUMENTI ═════════════════════════════════════════════════════════

def test_L_ESEMPIO_porta_la_rete_commentata():
    esempio = (DEV / ".env.dev.example").read_text()
    assert "# EM_STRATIFIELD_EXTRA_NETWORK=stratigraph-diario_default" in esempio
    assert "# EM_STRATIFIELD_ARC_OFFLINE_URL=http://stratigraph-diario-backend-1:5000" in esempio
    assert not any(r.startswith("EM_STRATIFIELD_EXTRA_NETWORK=") for r in esempio.splitlines())
    #: accanto al blocco del motore vero, non altrove
    assert esempio.index("EM_STRATIFIELD_EXTRA_NETWORK") > esempio.index("EM_STRATIFIELD_HOST_ALIAS")


def test_ARC_SPEECH_MOCK_dice_la_rete_e_la_versione():
    doc = (ROOT / "docs" / "ARC-SPEECH-MOCK.md").read_text()
    assert "EM_STRATIFIELD_EXTRA_NETWORK=stratigraph-diario_default" in doc
    assert "sg_connect_extra_network" in doc
    assert "1.6.0-dev.18" in doc
