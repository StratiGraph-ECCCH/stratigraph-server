"""L'indirizzo con cui il nodo è acceso resta, anche fuori da fcn-up.sh.

Il guasto, misurato il 22 dicembre 2026. Alle 22:00 la pila di `mac-dev` è
stata accesa con `./fcn-up.sh 192.168.1.214 --offline`. Alle 23:33 un
`docker compose up -d --build` del solo StratiField, lanciato senza passare da
`fcn-up.sh`, ha riportato quel contenitore ai valori di fabbrica —
`em.localhost` — mentre il server restava sull'indirizzo vero. Dal telefono:
«offline», e la firma che apre Safari su un nome che da lì non esiste.

La causa non era il comando sbagliato: era che **l'indirizzo viveva solo nelle
variabili esportate da una corsa**. Un export vale per i processi che quella
corsa genera e per nessun altro, quindi chiunque accenda un servizio dopo
riparte dai valori di fabbrica, in silenzio.

Il rimedio, e quello che queste prove tengono fermo: le chiavi dell'indirizzo
NON stanno più fra le variabili interpolate di `environment:`, ma in due
`env_file` dichiarati nel compose — i valori di fabbrica versionati, e sopra
quelli il file che `fcn-up.sh` riscrive a ogni corsa. Dichiarati nel compose e
non nell'invocazione: è la sola forma che vale anche per chi accende un
servizio per conto suo, comunque lo accenda.
"""

from __future__ import annotations

import pathlib
import re

DEV = pathlib.Path(__file__).resolve().parents[1] / "dev-stack"
COMPOSE = (DEV / "docker-compose.dev.yml").read_text(encoding="utf-8")

#: le chiavi che dicono DOVE sta il nodo, e che un contenitore deve leggere
#: uguali a chiunque lo accenda
DELL_INDIRIZZO = ("OIDC_ISSUER", "EM_PUBLIC_BASE", "EM_ROOM_SERVERS", "EM_SERVER_URL")


def test_nessuna_chiave_dell_indirizzo_torna_in_environment():
    """Il verso in cui il guasto rientrerebbe: basta riscrivere una di queste
    righe in `environment:` perché quel servizio ricominci a prendere
    l'indirizzo da una variabile di corsa."""
    tornate = [k for k in DELL_INDIRIZZO
               if re.search(rf"^\s+{k}:\s", COMPOSE, re.MULTILINE)]
    assert tornate == [], (
        f"{tornate} sono tornate in environment: l'indirizzo tornerebbe a "
        "vivere in una variabile di corsa, e un compose diretto lo perderebbe")


def test_i_servizi_dell_indirizzo_leggono_i_due_file_nell_ordine_giusto():
    """Tre servizi leggono l'indirizzo: il server, StratiField e il catalogo.
    L'ordine conta — più tardi vince — quindi il generato sta SOTTO al
    versionato, e il generato non è obbligatorio perché un nodo mai acceso con
    un indirizzo proprio deve restare ai valori di fabbrica."""
    blocchi = re.findall(
        r"env_file:\n\s+- path: fcn-indirizzo\.default\.env\n"
        r"\s+- path: \.fcn-indirizzo\.env\n\s+required: false\n", COMPOSE)
    assert len(blocchi) == 3, f"i blocchi env_file dell'indirizzo sono {len(blocchi)}, attesi 3"


def test_i_valori_di_fabbrica_ci_sono_tutti_e_sono_letterali():
    """Un `env_file` si legge alla lettera: niente `${…}` dentro, o il
    contenitore riceve la stringa col dollaro invece dell'indirizzo."""
    default = (DEV / "fcn-indirizzo.default.env").read_text(encoding="utf-8")
    righe = dict(r.split("=", 1) for r in default.splitlines()
                 if r.strip() and not r.startswith("#"))
    assert set(righe) == set(DELL_INDIRIZZO)
    for chiave, valore in righe.items():
        assert "$" not in valore, f"{chiave} porta un'interpolazione, che qui non avviene"
        assert "em.localhost" in valore or "stratigraph-server" in valore


def test_fcn_up_scrive_il_file_e_rispetta_le_manopole():
    su = (DEV / "fcn-up.sh").read_text(encoding="utf-8")
    assert 'INDIRIZZO_FILE=".fcn-indirizzo.env"' in su
    for chiave in DELL_INDIRIZZO:
        assert f'echo "{chiave}=' in su, f"{chiave} non viene scritta nel file generato"
    #: le manopole di `.env.dev` restano manopole
    assert 'env_dev_val EM_STRATIFIELD_SERVER_URL' in su
    assert 'env_dev_val EM_STRATIFIELD_ROOM_SERVERS' in su


def test_il_generato_non_entra_nel_repo():
    ignorati = (DEV.parent / ".gitignore").read_text(encoding="utf-8")
    assert "dev-stack/.fcn-indirizzo.env" in ignorati


def test_la_verifica_degli_indirizzi_esiste_e_distingue_tre_esiti():
    """Concordi, discordi, o una metà muta: tre esiti perché chiedono tre cose
    diverse — niente da fare, rimettere d'accordo, oppure accendere."""
    prova = DEV / "verifica-gli-indirizzi.sh"
    assert prova.exists()
    testo = prova.read_text(encoding="utf-8")
    assert "/em/v1/auth-config" in testo.replace("${BASE}", "").replace('"$1"', "em") or "auth-config" in testo
    for uscita in ("exit 0", "exit 1", "exit 2"):
        assert uscita in testo
    #: e fcn-up.sh la chiama alla fine, sul nodo acceso
    assert "./verifica-gli-indirizzi.sh" in (DEV / "fcn-up.sh").read_text(encoding="utf-8")
