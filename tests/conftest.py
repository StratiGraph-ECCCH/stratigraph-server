"""Import paths for the test suite, in one place.

Two entries, and the order is the point:

* the repo root, so ``app`` is importable without installing StratiGraph Server;
* **the s3Dgraphy checkout ahead of any installed wheel**, because StratiGraph Server is
  developed against the reference implementation as it is *now*. A test that
  silently validated against last week's published dev would pass while the thing
  it describes was already different.

This used to live at the top of each test module. One copy per file is one copy too
many: the day the layout changes, the file nobody remembered keeps the old path and
fails in a way that looks like a code problem.
"""

from __future__ import annotations

import os
import pathlib
import sys

_REPO = pathlib.Path(__file__).resolve().parent.parent
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

# `EM_TEST_S3DGRAPHY=installed` runs the suite against the INSTALLED wheel
# instead — the only way to measure what a pin bump changes (2026-10-24: a
# dev17-vs-dev25 comparison without it ran the checkout twice and agreed with
# itself). Absent, the checkout wins as before.
_CHECKOUT = _REPO.parent / "s3Dgraphy" / "src"
if os.environ.get("EM_TEST_S3DGRAPHY") == "installed":
    _CHECKOUT = None
if _CHECKOUT is not None and _CHECKOUT.is_dir() and str(_CHECKOUT) not in sys.path:
    sys.path.insert(0, str(_CHECKOUT))

# LA SCORTA NON PARTE NELLE PROVE (24 dic 2026). Un test che apre il `lifespan`
# (`with TestClient(app)`) accenderebbe il giro della scorta, che scrive nella
# sua cartella e — su un nodo che si riempie da sé — nella cartella dei
# vocabolari della MACCHINA, condivisa da tutti gli strumenti EM. Misurato: lo
# faceva. Le prove della scorta la chiamano a mano, in cartelle loro.
os.environ.setdefault("EM_SCORTA_LOOP", "0")
os.environ.setdefault("EM_SCORTA_AUTO", "0")
# …e nemmeno il giro che pulisce i mezzi file della sincronizzazione (28 dic
# 2026): userebbe la cartella degli upload del processo, non quella della prova.
# Le sue prove lo accendono da sé (test_il_mezzo_file_sul_nodo_da_campo).
os.environ.setdefault("EM_SYNC_PARTIAL_SWEEP", "0")
# …e nemmeno il giro delle stanze all'accensione (MICRO-DTC7): un test che apre
# il `lifespan` aprirebbe guasti di stanze altrui mentre misura i suoi. Le prove
# del giro lo chiamano a mano (`tests/test_il_giro_all_accensione.py`).
os.environ.setdefault("EM_ROOM_SWEEP", "0")
# …e nemmeno il registro dei problemi (MICRO-DTC8): scriverebbe nella cartella
# o nel database dell'ambiente le rosse volute di mille prove. Le prove del
# registro lo accendono a mano, con un registro loro.
os.environ.setdefault("EM_PROBLEMS", "0")
# …e nemmeno la verifica del deposito (MICRO-LF2): rileggerebbe i byte dello
# store dell'ambiente. Le sue prove la chiamano a mano.
os.environ.setdefault("EM_STORE_CHECK", "0")
# …e nemmeno il collaudo della classe del nodo (29 dic 2026): busserebbe al
# motore vocale vero della macchina. Le sue prove lo chiamano a mano, con un
# motore finto (`tests/test_la_classe_del_nodo.py`).
os.environ.setdefault("EM_NODE_CLASS_PROBE", "0")
# …e nemmeno la pulizia degli audio conservati (29 dic 2026): butterebbe gli
# scaduti dell'archivio dell'ambiente. Le sue prove la chiamano a mano, su un
# archivio in memoria (`tests/test_gli_audio_conservati.py`).
os.environ.setdefault("EM_VOICE_ARCHIVE_PURGE", "0")


# ══════════════════════════════════════════════════════════════════════════
# IL DATABASE DELLE PROVE — suo, usato, e buttato
# ══════════════════════════════════════════════════════════════════════════
#
# **Le prove non scrivono mai nel database vivo.** Non «di solito», non «se uno
# sta attento»: mai. Puntare le prove su `em_documents` sarebbe la comodità che
# prima o poi cancella i 122 documenti di qualcuno — e una fixture che fa
# `DELETE FROM documents WHERE project_id LIKE 'prova-%'` su quel database è già
# a un carattere di distanza dal disastro.
#
# Quindi: il giro di test trova il server, **si crea un database suo** con un
# nome che nessun altro può avere, lo usa, e alla fine lo lascia com'era.
#
# Il server è quello della dev-stack, che pubblica già la 5433 su localhost
# (`POSTGRES_PORT` nel compose, 5433 e non 5432 perché su una macchina da
# archeologi il 5432 è quasi sempre di PyArchInit). Non serve un servizio nuovo:
# serve un database nuovo dentro quello che c'è.

import os as _os
import uuid as _uuid

import pytest as _pytest

#: Come si raggiunge il SERVER (non il database) su cui creare quello di prova.
#: Si legge `EM_TEST_PG_*` e si ripiega sui valori del compose della dev-stack,
#: che sono pubblici e stanno in `docker-compose.dev.yml`: qui un default non è
#: «un posto scelto da nessuno» come in `dsn_from_env`, è *il* posto che questo
#: repo dichiara di avere in piedi per svilupparci sopra.
_PG = {
    "host": _os.environ.get("EM_TEST_PG_HOST", "127.0.0.1"),
    "port": _os.environ.get("EM_TEST_PG_PORT", "5433"),
    "user": _os.environ.get("EM_TEST_PG_USER", "em"),
    "password": _os.environ.get("EM_TEST_PG_PASSWORD", "em"),
}

#: Il database di servizio su cui ci si collega per poterne creare un altro:
#: `CREATE DATABASE` non si può dare stando dentro il database che si crea.
_MAINTENANCE = _os.environ.get("EM_TEST_PG_MAINTENANCE", "postgres")

#: Il database VIVO, che queste prove non devono toccare nemmeno per sbaglio.
#: Serve a un'asserzione, non a una connessione.
DATABASE_VIVO = _os.environ.get("EM_DOCUMENTS_DB", "em_documents")

COME_FARLE_GIRARE = (
    "Serve un Postgres. La dev-stack ne ha già uno: "
    "`cd dev-stack && ./fcn-up.sh` (oppure "
    "`docker compose -f dev-stack/docker-compose.dev.yml up -d postgres`), "
    "poi `python -m pytest`. Il giro si crea un database suo — "
    "em_test_<casuale> — e lo cancella alla fine: il database vivo "
    f"({DATABASE_VIVO}) non viene toccato. "
    "Per puntare altrove: EM_TEST_PG_HOST / _PORT / _USER / _PASSWORD."
)


def _dsn(dbname: str) -> str:
    return " ".join([f"host={_PG['host']}", f"port={_PG['port']}",
                     f"dbname={dbname}", f"user={_PG['user']}",
                     f"password={_PG['password']}"])


def _server_raggiungibile() -> str:
    """`""` se il server c'è, altrimenti la ragione per cui non c'è.

    Si prova a collegarsi al database di **servizio**, non a quello di prova:
    quello di prova non esiste ancora, ed è giusto così.
    """
    try:
        import psycopg  # type: ignore
    except ImportError as exc:
        return (f"manca psycopg ({exc}): pip install -e '.[dev]'")
    try:
        with psycopg.connect(_dsn(_MAINTENANCE), connect_timeout=3):
            return ""
    except Exception as exc:               # noqa: BLE001 — è una diagnosi
        prima_riga = str(exc).strip().splitlines()[0] if str(exc).strip() else exc
        return f"nessun Postgres su {_PG['host']}:{_PG['port']} ({prima_riga})"


@_pytest.fixture(scope="session")
def documents_dsn() -> str:
    """Un database tutto suo, per questo giro di prove. Creato e poi buttato.

    Il nome porta un UUID: due giri in parallelo non si pestano i piedi, e
    nessun database di lavoro può chiamarsi così per caso.

    `ENCODING 'UTF8'` esplicito perché `ensure_schema` lo pretende — e su una
    macchina il cui `template1` non fosse UTF8 la prova fallirebbe con il
    messaggio giusto invece che con uno strano.
    """
    motivo = _server_raggiungibile()
    if motivo:
        _pytest.skip(f"{motivo}. {COME_FARLE_GIRARE}")

    import psycopg  # type: ignore

    nome = "em_test_" + _uuid.uuid4().hex[:16]
    with psycopg.connect(_dsn(_MAINTENANCE), autocommit=True) as conn:
        conn.execute(f'CREATE DATABASE "{nome}" ENCODING \'UTF8\' '
                     f"TEMPLATE template0")
    try:
        yield _dsn(nome)
    finally:
        with psycopg.connect(_dsn(_MAINTENANCE), autocommit=True) as conn:
            #: `WITH (FORCE)` perché il pool delle prove può avere ancora una
            #: connessione aperta quando la sessione finisce, e un database che
            #: non si riesce a cancellare resta lì a sporcare il server di
            #: qualcun altro. Da PostgreSQL 13.
            conn.execute(f'DROP DATABASE IF EXISTS "{nome}" WITH (FORCE)')


def pytest_report_header(config):
    """Dire all'INIZIO se le prove del database gireranno o no.

    Un giro che le salta lo dice in fondo, in una riga che scorre via. Detto in
    testa, chi lancia le prove sa già se sta misurando tutto o una parte.
    """
    motivo = _server_raggiungibile()
    if motivo:
        return [f"documenti: SALTATE — {motivo}", f"documenti: {COME_FARLE_GIRARE}"]
    return [f"documenti: Postgres su {_PG['host']}:{_PG['port']} — "
            f"il giro si crea un database suo (il vivo, {DATABASE_VIVO}, "
            f"non si tocca)"]


def pytest_terminal_summary(terminalreporter, exitstatus, config):
    """E rendere le prove SALTATE visibili alla fine.

    Venti prove che spariscono in fondo a un sommario sono venti prove che
    nessuno rimette in piedi: una prova saltata è una prova che marcisce, e una
    regressione nel codice che copre non si vedrebbe. Qui si elencano per file,
    con il conto, e si dice come farle girare.
    """
    saltate = terminalreporter.stats.get("skipped", [])
    if not saltate:
        return
    per_file: dict = {}
    for report in saltate:
        percorso = str(getattr(report, "nodeid", "?")).split("::")[0]
        per_file[percorso] = per_file.get(percorso, 0) + 1
    terminalreporter.write_sep("=", f"{len(saltate)} PROVE SALTATE", yellow=True)
    for percorso, quante in sorted(per_file.items(), key=lambda kv: -kv[1]):
        terminalreporter.write_line(f"  {quante:>3}  {percorso}")
    motivo = _server_raggiungibile()
    if motivo:
        terminalreporter.write_line("")
        terminalreporter.write_line(f"  {COME_FARLE_GIRARE}")


# ══════════════════════════════════════════════════════════════════════════
# IL VITE DI CHI LANCIA LE PROVE — non si accende e non si spegne
# ══════════════════════════════════════════════════════════════════════════
#
# Diverse prove eseguono `fcn-up.sh` e `fcn-down.sh` sul `dev-stack/` VERO (con
# docker finto). Dal 20 ottobre 2026 `fcn-up.sh` accende il dev server di
# EMStudio se `../../EMStudio/frontend/node_modules` c'è — e su questo Mac c'è —
# e `fcn-down.sh` spegne quello che nomina `dev-stack/emstudio-dev.pid`. Senza
# questa fixture una prova accenderebbe un Vite vero, o spegnerebbe quello su
# cui E.D. sta lavorando. Le due variabili sono la cucitura dichiarata negli
# script, come `SG_ANNOUNCE_PIDFILE`; una prova che vuole EMStudio le riscrive.

@_pytest.fixture(autouse=True)
def _nessun_emstudio_vero(tmp_path, monkeypatch):
    monkeypatch.setenv("SG_STUDIO_DIR", str(tmp_path / "nessun-EMStudio"))
    monkeypatch.setenv("SG_STUDIO_PIDFILE", str(tmp_path / "emstudio-dev.pid"))


# ══════════════════════════════════════════════════════════════════════════
# CHI CREA STANZE E GRUPPI — nelle prove scritte prima del 30 ottobre 2026
# ══════════════════════════════════════════════════════════════════════════
#
# Dal 30 ottobre una persona nasce «utente» e per creare una stanza o un gruppo
# serve il profilo di editor di nodo (`app/people.py`). Le prove scritte prima
# creano stanze con identità qualunque perché misurano altro: la regola che
# provano è quella della stanza, non quella di chi la crea. Qui girano con la
# politica di prima (`EM_CREATE_POLICY=anyone`); le prove della regola nuova
# (`tests/test_people.py`) la rimettono a `editors` da sé, esplicitamente.
@_pytest.fixture(autouse=True)
def _politica_di_creazione_di_prima(monkeypatch):
    monkeypatch.setenv("EM_CREATE_POLICY", "anyone")
    yield


# ══════════════════════════════════════════════════════════════════════════
# IL CESTINO — il contatore della soglia sul blocco riparte a ogni prova
# ══════════════════════════════════════════════════════════════════════════
#
# Dal 6 novembre 2026 il nodo conta quante stanze e quanti byte toglie
# ciascuno nell'arco di un'ora (`app/trash.py`): in una sessione di prove lo
# stesso «dev» ne toglie decine, e la soglia scatterebbe dove nessuno l'ha
# cercata. E il giro che vuota il cestino non parte dentro le prove.
@_pytest.fixture(autouse=True)
def _il_contatore_del_blocco_riparte(monkeypatch):
    monkeypatch.setenv("EM_TRASH_SWEEP", "0")
    try:
        from app import trash as _trash
        _trash.BULK.reset()
    except Exception:  # noqa: BLE001
        pass
    yield


# ══════════════════════════════════════════════════════════════════════════
# L'INDICE DEI TIMBRI — uno nuovo, in memoria, a ogni prova
# ══════════════════════════════════════════════════════════════════════════
#
# `app/stamp_index.py` si costruisce al primo uso dall'ambiente: con
# `EM_DOCUMENTS_*` nell'ambiente di chi lancia le prove sarebbe il Postgres
# vivo. Qui non succede mai: ogni prova ne ha uno suo, in memoria, e le prove
# che vogliono Postgres usano il database di prova (`documents_dsn`).
@_pytest.fixture(autouse=True)
def _un_indice_dei_timbri_suo(monkeypatch):
    from app import stamp_index as _si
    monkeypatch.setattr(_si, "INDEX", _si.InMemoryStampIndex())
    yield


# IL REGISTRO DELLE PERSONE — uno nuovo, in memoria, a ogni prova. Dal 28 dic
# 2026 un ingresso ORCID visto da `/v1/whoami` vi scrive chi entra
# (`people.note_orcid_sign_in`): senza questa fixture una prova lascerebbe le
# sue persone a quella dopo. Chi vuole un registro suo lo rimette da sé.
@_pytest.fixture(autouse=True)
def _un_registro_delle_persone_suo(monkeypatch):
    from app import people as _people
    monkeypatch.setattr(_people, "PEOPLE_STORE", _people.InMemoryPeopleStore())
    yield


# `app/files_index.py` (MICRO-DTC2) si costruisce al primo uso dall'ambiente,
# come l'indice dei timbri: con `EM_DOCUMENTS_*` sarebbe il Postgres vivo. Ogni
# prova ne ha uno suo, in memoria; quelle che vogliono Postgres usano il
# database di prova.
@_pytest.fixture(autouse=True)
def _un_indice_dei_file_suo(monkeypatch):
    from app import files_index as _fx
    monkeypatch.setattr(_fx, "INDEX", _fx.InMemoryFilesIndex())
    monkeypatch.setattr(_fx, "_HEADS", {})
    yield


# `room_acl` e `asset_home` (MICRO-DTC3) nel database di prova: un pool solo per
# il giro, e le due tabelle vuotate prima di ogni prova che le chiede. Mai il
# database vivo: è `documents_dsn`, creato e buttato dal giro.
@_pytest.fixture(scope="session")
def _permissions_pool(documents_dsn):
    from app import documents as _docs
    from app import permissions_store as _ps
    pool = _docs.open_pool(documents_dsn)
    _ps.ensure_schema(pool)
    yield pool
    pool.close()


@_pytest.fixture()
def permissions_pg(_permissions_pool):
    with _permissions_pool.connection() as conn:
        conn.execute("TRUNCATE room_acl, asset_home")
        conn.commit()
    return _permissions_pool


# `digest_rights` (MICRO-DTC3) si costruisce al primo uso dall'ambiente: con
# `EM_DOCUMENTS_*` sarebbe il Postgres vivo. Ogni prova ne ha una in memoria.
@_pytest.fixture(autouse=True)
def _una_fotografia_dei_diritti_sua(monkeypatch):
    from app import digest_rights as _dr
    monkeypatch.setattr(_dr, "PHOTO", _dr.InMemoryDigestRights())
    yield


# L'OROLOGIO DEL CAMPO (28 dic 2026, `app/clock.py`) — uno nuovo a ogni prova.
# Ogni domanda firmata a un pari vi scrive lo scarto fra i due orologi, e il
# primo giro con ciascun pari: senza questa fixture una prova lascerebbe le sue
# misure a quella dopo, e la finestra di quella dopo crederebbe a un orologio
# che nessuno le ha misurato.
@_pytest.fixture(autouse=True)
def _un_orologio_suo(monkeypatch):
    from app import clock as _clock
    monkeypatch.setattr(_clock, "_MEMORY", {})
    yield


# I RISCONTRI SULL'AI (1 gen 2027) stanno nel registro del nodo; con le persone
# in memoria stanno in un dizionario del modulo, che fra una prova e l'altra si
# svuota — senza, un pollice di una prova si conterebbe nella successiva.
# LA CARTA DEL NODO (1 gen 2027, MICRO-angolo-1): chi gestisce il nodo, e il
# gemellaggio da cui la carta legge il genitore, in memoria e nuovi a ogni prova.
@_pytest.fixture(autouse=True)
def _una_carta_del_nodo_sua(monkeypatch):
    from app import node_card as _nc, twinning as _tw
    monkeypatch.setattr(_nc, "_MEMORY", {})
    monkeypatch.setattr(_tw, "_MEMORY", {})
    yield


# CHIEDERE L'ACCESSO (1 gen 2027, MICRO-angolo-3): le richieste e
# l'interruttore, in memoria e nuovi a ogni prova.
@_pytest.fixture(autouse=True)
def _le_richieste_d_accesso_sue(monkeypatch):
    from app import access_requests as _ar
    monkeypatch.setattr(_ar, "_MEMORY", {})
    yield


@_pytest.fixture(autouse=True)
def _un_registro_dei_riscontri_suo(monkeypatch):
    from app import ai_feedback as _af
    monkeypatch.setattr(_af, "_MEMORY", {})
