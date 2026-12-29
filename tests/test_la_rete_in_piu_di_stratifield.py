"""La rete in più di StratiField, dichiarata (E.D., 29 dicembre 2026, MICRO).

Dal nodo di classe C: il backend del diario di ARC ascolta solo su
`127.0.0.1:5011` dell'host, e StratiField lo raggiunge per nome entrando nella
rete `stratigraph-diario_default`. Il `docker network connect` dopo l'`up`
(commit cb70805) non sopravviveva a un `docker compose up` di un servizio solo.
Ora, con `EM_STRATIFIELD_EXTRA_NETWORK` piena e la rete che esiste, `fcn-up.sh`
aggiunge `docker-compose.extra-network.yml`, che DICHIARA la rete.

  · senza la variabile il compose reso è identico a prima;
  · con la variabile e il file il servizio sta su `default` E sulla rete;
  · la rete di fabbrica non cambia nome (`em-dev_default`);
  · una rete che manca non entra nel compose (l'`up` intero fallirebbe);
  · la classe sotto la A si scrive `below_a`, la grafia di chi la emette.
"""
from __future__ import annotations

import pathlib
import shutil
import subprocess

import pytest
import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
DEV = ROOT / "dev-stack"
EXTRA = DEV / "docker-compose.extra-network.yml"
RETE = "stratigraph-diario_default"


def _yaml(path: pathlib.Path) -> dict:
    return yaml.safe_load(path.read_text())


# ═══ 1 · IL FILE ═════════════════════════════════════════════════════════════

def test_IL_FILE_dichiara_stratifield_su_default_e_sulla_rete_esterna():
    doc = _yaml(EXTRA)
    assert set(doc) == {"services", "networks"}
    assert set(doc["services"]) == {"stratifield"}, "tocca solo stratifield"
    reti = doc["services"]["stratifield"]["networks"]
    #: `default` resta nella lista: una lista scritta sostituisce quella implicita
    assert set(reti) == {"default", "stratifield-extra"}
    assert set(doc["services"]["stratifield"]) == {"networks"}
    extra = doc["networks"]["stratifield-extra"]
    assert extra["external"] is True
    #: senza variabile il file NON si rende: fallisce dicendolo, non ripiega
    assert extra["name"].startswith("${EM_STRATIFIELD_EXTRA_NETWORK:?")


def test_LA_RETE_DI_FABBRICA_non_cambia_nome():
    """Il compose di sviluppo non dichiara reti (tutto su `em-dev_default`), e
    nessun file sovrapposto ridichiara `default`: un nome diverso staccherebbe
    tutti i contenitori esistenti."""
    dev = _yaml(DEV / "docker-compose.dev.yml")
    assert dev["name"] == "em-dev"
    assert "networks" not in dev
    for path in sorted(DEV.glob("docker-compose*.yml")):
        doc = yaml.load(path.read_text(), Loader=_Loader)
        assert "default" not in (doc.get("networks") or {}), path.name


class _Loader(yaml.SafeLoader):
    """I tag di Compose (`!reset`, `!override`) letti come valori qualunque."""


_Loader.add_multi_constructor("!", lambda loader, suffix, node: None)


def test_LA_RETE_non_sta_nei_compose_di_sempre():
    for nome in ("docker-compose.dev.yml", "docker-compose.images.yml",
                 "docker-compose.field.yml", "docker-compose.local-s3d.yml"):
        testo = (DEV / nome).read_text()
        assert "EM_STRATIFIELD_EXTRA_NETWORK" not in testo, nome
        assert "stratifield-extra" not in testo, nome


# ═══ 2 · IL COMPOSE RESO (docker-compose config, niente si accende) ════════

def _compose() -> list[str] | None:
    if shutil.which("docker-compose"):
        return ["docker-compose"]
    if shutil.which("docker"):
        r = subprocess.run(["docker", "compose", "version"], capture_output=True)
        if r.returncode == 0:
            return ["docker", "compose"]
    return None


def _config(tmp_path, *files: str, rete: str | None) -> subprocess.CompletedProcess:
    base = _compose()
    if base is None:
        pytest.skip("niente docker compose su questa macchina")
    args = [*base, "--env-file", ".env.dev.example"]
    if rete is not None:
        extra_env = tmp_path / "rete.env"
        extra_env.write_text(f"EM_STRATIFIELD_EXTRA_NETWORK={rete}  # il diario\n")
        args += ["--env-file", str(extra_env)]
    for f in files:
        args += ["-f", f]
    return subprocess.run([*args, "config"], cwd=DEV, capture_output=True, text=True)


@pytest.mark.parametrize("strada", [
    ("docker-compose.dev.yml",),
    ("docker-compose.dev.yml", "docker-compose.images.yml", "docker-compose.field.yml"),
])
def test_SENZA_IL_FILE_il_compose_resta_identico_anche_a_variabile_piena(tmp_path, strada):
    senza = _config(tmp_path, *strada, rete=None)
    con_var = _config(tmp_path, *strada, rete=RETE)
    assert senza.returncode == 0, senza.stderr
    assert con_var.returncode == 0, con_var.stderr
    assert senza.stdout == con_var.stdout
    assert RETE not in senza.stdout


@pytest.mark.parametrize("strada", [
    ("docker-compose.dev.yml",),
    ("docker-compose.dev.yml", "docker-compose.images.yml", "docker-compose.field.yml"),
])
def test_CON_IL_FILE_stratifield_sta_anche_sulla_rete(tmp_path, strada):
    r = _config(tmp_path, *strada, "docker-compose.extra-network.yml", rete=RETE)
    assert r.returncode == 0, r.stderr
    doc = yaml.safe_load(r.stdout)
    #: il commento in coda alla riga di .env.dev non entra nel nome
    assert doc["networks"]["stratifield-extra"] == {"name": RETE, "external": True}
    assert doc["networks"]["default"]["name"] == "em-dev_default"
    assert set(doc["services"]["stratifield"]["networks"]) == {"default", "stratifield-extra"}
    #: gli altri servizi non si accorgono di niente
    for nome, svc in doc["services"].items():
        if nome != "stratifield":
            assert "stratifield-extra" not in (svc.get("networks") or {}), nome


def test_IL_FILE_SENZA_VARIABILE_rifiuta_e_dice_perche(tmp_path):
    r = _config(tmp_path, "docker-compose.dev.yml", "docker-compose.extra-network.yml", rete=None)
    assert r.returncode != 0
    assert "EM_STRATIFIELD_EXTRA_NETWORK" in r.stderr


# ═══ 3 · fcn-up.sh ═══════════════════════════════════════════════════════════

def test_FCN_UP_aggiunge_il_file_solo_a_variabile_piena_e_rete_esistente():
    testo = (DEV / "fcn-up.sh").read_text()
    costruita = testo.index("COMPOSE+=(--env-file .env.dev -f docker-compose.dev.yml)")
    aggiunta = testo.index("COMPOSE+=(-f docker-compose.extra-network.yml)")
    up = testo.index('"${COMPOSE[@]}" --profile https up -d')
    assert costruita < aggiunta < up
    blocco = testo[testo.rindex("EXTRA_NET=", 0, aggiunta):aggiunta]
    assert 'EXTRA_NET="$(sg_extra_network_name)"' in blocco
    assert '[ -n "$EXTRA_NET" ] && docker network inspect "$EXTRA_NET"' in blocco
    #: e il controllo dopo l'up resta, per la rete che mancava
    assert testo.index("sg_connect_extra_network em-dev-stratifield || true") > up


def _nome(tmp_path, *, env_dev: str | None, ambiente: str | None = None) -> str:
    lavoro = tmp_path / "dev"
    lavoro.mkdir(exist_ok=True)
    if env_dev is not None:
        (lavoro / ".env.dev").write_text(env_dev)
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path)}
    if ambiente is not None:
        env["EM_STRATIFIELD_EXTRA_NETWORK"] = ambiente
    r = subprocess.run(
        ["bash", "-c", f'cd "{lavoro}" && . "{DEV}/platform.sh" && sg_extra_network_name'],
        capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stderr
    return r.stdout


def test_IL_NOME_si_legge_da_env_dev_senza_commento_ne_virgolette(tmp_path):
    assert _nome(tmp_path, env_dev=f'EM_STRATIFIELD_EXTRA_NETWORK="{RETE}"  # il diario\n') == RETE


def test_IL_NOME_vuoto_o_assente_e_niente(tmp_path):
    assert _nome(tmp_path, env_dev="EM_STRATIFIELD_EXTRA_NETWORK=\n") == ""
    assert _nome(tmp_path, env_dev="EM_NODE_KIND=field\n") == ""
    assert _nome(tmp_path, env_dev=None) == ""


def test_IL_NOME_dall_ambiente_vince(tmp_path):
    assert _nome(tmp_path, env_dev="EM_STRATIFIELD_EXTRA_NETWORK=altra\n", ambiente=RETE) == RETE


# ═══ 4 · I DOCUMENTI ═════════════════════════════════════════════════════════

def test_I_DOCUMENTI_dicono_il_file_e_l_esempio_del_diario():
    for path in (DEV / "README-DEV.md", DEV / ".env.dev.example",
                 ROOT / "docs" / "ARC-SPEECH-MOCK.md", ROOT / "deploy" / "openshift" / "README.md"):
        testo = path.read_text()
        assert "EM_STRATIFIELD_EXTRA_NETWORK" in testo, path.name
        assert "docker-compose.extra-network.yml" in testo, path.name
        assert RETE in testo, path.name
        assert "stratigraph-diario-backend-1:5000" in testo, path.name


# ═══ 5 · LA GRAFIA: below_a ══════════════════════════════════════════════════

def test_LA_CLASSE_SOTTO_LA_A_si_scrive_below_a_dappertutto():
    """Il nodo emette il valore, quindi vince la sua grafia: minuscola, come
    `off`, `rec` e `both`. Il contratto di StratiField la scriveva con la A maiuscola; la
    correzione dall'altra parte spetta alla chat di StratiField."""
    sbagliata = "below_" + "A"
    dove = [ROOT / "app", ROOT / "docs", ROOT / "tests", ROOT / "README.md",
            ROOT / "deploy", ROOT / "dev-stack"]
    trovate = []
    for radice in dove:
        files = [radice] if radice.is_file() else [
            p for p in radice.rglob("*")
            if p.is_file() and p.suffix in {".py", ".md", ".js", ".html", ".json", ".yml", ".yaml", ".sh"}]
        for p in files:
            if sbagliata in p.read_text(errors="ignore"):
                trovate.append(str(p.relative_to(ROOT)))
    assert not trovate, trovate
    from app import node_class as nc
    assert nc.ORDER[0] == "below_a"
    assert "`below_a`" in (ROOT / "docs" / "REST-API.md").read_text()
