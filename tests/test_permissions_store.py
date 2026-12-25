"""`room_acl` and `asset_home` in Postgres, behind the interfaces of the files.

What these defend (MICRO-DTC3, E.D. 25 Dec 2026):

* **the same tests on every archive**: memory, the directory of today, and
  Postgres answer the same way to the same calls (ACL: get, put, delete, ids;
  homes: record, move, release, orphan, trash, forget);
* **a read that fails grants nothing**: an ACL that will not read RAISES, a
  home that will not read is «no home known» — on Postgres as on the files;
* **the move reads, writes, reads back and compares**, in one transaction: a
  file that will not read leaves the table empty and the process on the files;
* **the files stay where they are**, and `EM_PERMISSIONS_STORE=files` is the
  way back; `move_back_to_files` copies Postgres into them first.

Postgres runs on the test database (`documents_dsn`), never the live tables.
"""

from __future__ import annotations

import json

import pytest

from app import access, asset_homes
from app import permissions_store as ps
from app.access import (Acl, DirectoryAclStore, InMemoryAclStore,
                        PostgresAclStore, role_of)
from app.asset_homes import (DirectoryAssetHomes, InMemoryAssetHomes,
                             PostgresAssetHomes)

ANNA = "0000-0002-1825-0097"
BRUNO = "0000-0001-5109-3700"
D1, D2 = "ab" * 32, "cd" * 32


@pytest.fixture(params=["memory", "directory", "postgres"])
def acls(request, tmp_path):
    if request.param == "memory":
        return InMemoryAclStore()
    if request.param == "directory":
        return DirectoryAclStore(tmp_path / "acl")
    return PostgresAclStore(request.getfixturevalue("permissions_pg"))


@pytest.fixture(params=["memory", "directory", "postgres"])
def homes(request, tmp_path):
    if request.param == "memory":
        return InMemoryAssetHomes()
    if request.param == "directory":
        return DirectoryAssetHomes(tmp_path / "homes")
    return PostgresAssetHomes(request.getfixturevalue("permissions_pg"))


# ── the ACL, on three archives ───────────────────────────────────────────────

def test_an_acl_goes_in_and_comes_out(acls):
    assert acls.get("scavo") is None
    doc = Acl(owner=ANNA, members={BRUNO: "viewer"}, groups={"squadra": "editor"}).as_dict()
    acls.put("scavo", doc)
    assert acls.get("scavo") == doc
    assert acls.ids() == ["scavo"]
    role = role_of(Acl.from_dict(acls.get("scavo")), BRUNO, "restricted")
    assert role is access.Role.VIEWER


def test_an_acl_rewritten_is_the_new_one_and_deleted_is_gone(acls):
    acls.put("scavo", Acl(owner=ANNA).as_dict())
    acls.put("scavo", Acl(owner=ANNA, members={BRUNO: "editor"}).as_dict())
    assert acls.get("scavo")["members"] == {BRUNO: "editor"}
    if hasattr(acls, "delete"):
        assert acls.delete("scavo") is True
        assert acls.delete("scavo") is False
        assert acls.get("scavo") is None


def test_a_room_with_odd_characters_is_found_by_its_real_name(acls):
    acls.put("scavo nord/2026", Acl(owner=ANNA).as_dict())
    assert acls.get("scavo nord/2026")["owner"] == ANNA


def test_an_acl_that_will_not_read_raises_on_postgres(permissions_pg):
    """Never «no access list»: a row that is not an object is refused loudly."""
    store = PostgresAclStore(permissions_pg)
    with permissions_pg.connection() as conn:
        conn.execute("INSERT INTO room_acl (room_id, acl) VALUES ('rotta', '[1,2]')")
        conn.commit()
    with pytest.raises(ValueError):
        store.get("rotta")


def test_an_acl_that_will_not_read_raises_on_the_files(tmp_path):
    store = DirectoryAclStore(tmp_path)
    (tmp_path / "rotta.acl.json").write_text("{not json", "utf-8")
    with pytest.raises(ValueError):
        store.get("rotta")


# ── the homes, on three archives ─────────────────────────────────────────────

def test_the_first_room_is_the_home_and_a_move_is_written_down(homes):
    assert homes.record(f"sha256:{D1}", "a", ANNA) == "a"
    assert homes.record(D1, "b", BRUNO) == "a"
    assert homes.homes(D1) == {"a": [ANNA], "b": [BRUNO]}
    homes.move(D1, "b", ANNA, at="2026-12-25T17:00:00Z")
    assert homes.home(D1) == "b"
    assert homes.moves(D1)[0]["from"] == "a"
    assert homes.digests() == [D1]


def test_orphan_trash_and_forget(homes):
    homes.record(D1, "a", ANNA)
    homes.release_room(D1, "a", orphan={"origin_room": "a"})
    assert homes.orphan(D1) == {"origin_room": "a"}
    assert list(homes.orphans()) == [D1]
    homes.trash(D1, {"trashed_by": ANNA})
    assert list(homes.trashed()) == [D1]
    assert homes.untrash(D1) is True and homes.in_trash(D1) is None
    assert homes.forget(D1) is True
    assert homes.homes(D1) == {} and homes.digests() == []


def test_a_home_that_will_not_read_is_no_home_known_on_postgres(permissions_pg):
    store = PostgresAssetHomes(permissions_pg)
    with permissions_pg.connection() as conn:
        conn.execute("INSERT INTO asset_home (digest, entry) VALUES (%s, %s)",
                     (D2, json.dumps({"rooms": "not a map"})))
        conn.commit()
    assert store.home(D2) is None and store.homes(D2) == {}


def test_a_postgres_that_does_not_answer_is_no_home_known():
    class Broken:
        conninfo = ""

        def connection(self, *a, **k):
            raise OSError("no database")

    store = PostgresAssetHomes.__new__(PostgresAssetHomes)
    store.pool = Broken()
    import threading
    store._lock = threading.RLock()
    assert store.home(D1) is None and store.homes(D1) == {}


# ── the move: read, write, read again, compare ───────────────────────────────

def _files_with_records(tmp_path):
    acl_files = DirectoryAclStore(tmp_path / "snap")
    acl_files.put("scavo", Acl(owner=ANNA, members={BRUNO: "viewer"}).as_dict())
    acl_files.put("altra stanza", Acl(owner=BRUNO).as_dict())
    home_files = DirectoryAssetHomes(tmp_path / "snap" / "asset-homes")
    home_files.record(D1, "scavo", ANNA)
    home_files.record(D2, "altra stanza", BRUNO)
    home_files.move(D2, "scavo", BRUNO, at="2026-12-25T17:00:00Z")
    return acl_files, home_files


def test_the_move_copies_everything_and_it_reads_back_the_same(tmp_path, permissions_pg):
    acl_files, home_files = _files_with_records(tmp_path)
    done = ps.move_into_postgres("acl", acl_files, permissions_pg)
    assert done["copied"] == 2 and done["skipped"] is None
    done = ps.move_into_postgres("homes", home_files, permissions_pg)
    assert done["copied"] == 2
    pg_acl, pg_homes = PostgresAclStore(permissions_pg), PostgresAssetHomes(permissions_pg)
    assert pg_acl.get("scavo") == acl_files.get("scavo")
    assert pg_acl.get("altra stanza") == acl_files.get("altra stanza")
    assert pg_homes.home(D2) == "scavo" and pg_homes.moves(D2) == home_files.moves(D2)
    for kind, files, pg in (("acl", acl_files, pg_acl), ("homes", home_files, pg_homes)):
        diff = ps.verify(kind, files, pg)
        assert diff["only_files"] == diff["only_postgres"] == diff["differ"] == []
    # the files are where they were
    assert (tmp_path / "snap" / "scavo.acl.json").is_file()
    assert (tmp_path / "snap" / "asset-homes" / D1[:2] / f"{D1}.json").is_file()


def test_a_table_with_rows_is_left_alone(tmp_path, permissions_pg):
    acl_files, _ = _files_with_records(tmp_path)
    PostgresAclStore(permissions_pg).put("già", Acl(owner=ANNA).as_dict())
    done = ps.move_into_postgres("acl", acl_files, permissions_pg)
    assert done["skipped"] == "not empty" and done["copied"] == 0
    assert PostgresAclStore(permissions_pg).ids() == ["già"]


def test_a_dry_run_writes_nothing(tmp_path, permissions_pg):
    acl_files, _ = _files_with_records(tmp_path)
    done = ps.move_into_postgres("acl", acl_files, permissions_pg, dry_run=True)
    assert done["records"] == 2 and done["copied"] == 0
    assert PostgresAclStore(permissions_pg).ids() == []


def test_an_acl_file_that_will_not_read_stops_the_move_and_nothing_is_written(
        tmp_path, permissions_pg):
    acl_files, _ = _files_with_records(tmp_path)
    (tmp_path / "snap" / "rotta.acl.json").write_text("{not json", "utf-8")
    with pytest.raises(ValueError):
        ps.move_into_postgres("acl", acl_files, permissions_pg)
    assert PostgresAclStore(permissions_pg).ids() == [], "one transaction: all or nothing"


def test_a_home_file_that_will_not_read_is_reported_and_not_copied(tmp_path, permissions_pg):
    _, home_files = _files_with_records(tmp_path)
    bad = "ef" * 32
    (tmp_path / "snap" / "asset-homes" / bad[:2]).mkdir(parents=True, exist_ok=True)
    (tmp_path / "snap" / "asset-homes" / bad[:2] / f"{bad}.json").write_text("{", "utf-8")
    done = ps.move_into_postgres("homes", home_files, permissions_pg)
    assert done["copied"] == 2 and done["unread"] == [bad]


def test_a_copy_that_does_not_come_back_identical_rolls_back(tmp_path, permissions_pg):
    """A trigger in the TEST database changes one row on its way in: the read
    back sees it, and nothing stays written."""
    acl_files, _ = _files_with_records(tmp_path)
    with permissions_pg.connection() as conn:
        conn.execute("""
            CREATE OR REPLACE FUNCTION em_test_lie() RETURNS trigger AS $$
            BEGIN
                IF NEW.room_id = 'scavo' THEN NEW.acl := '{"owner": null}'::jsonb; END IF;
                RETURN NEW;
            END $$ LANGUAGE plpgsql;
            CREATE TRIGGER em_test_lie BEFORE INSERT ON room_acl
                FOR EACH ROW EXECUTE FUNCTION em_test_lie();""")
        conn.commit()
    try:
        with pytest.raises(ps.MoveRefused):
            ps.move_into_postgres("acl", acl_files, permissions_pg)
        assert PostgresAclStore(permissions_pg).ids() == []
    finally:
        with permissions_pg.connection() as conn:
            conn.execute("DROP TRIGGER em_test_lie ON room_acl; DROP FUNCTION em_test_lie()")
            conn.commit()


def test_back_to_the_files_copies_what_changed_after_the_move(tmp_path, permissions_pg):
    acl_files, home_files = _files_with_records(tmp_path)
    ps.move_into_postgres("acl", acl_files, permissions_pg)
    ps.move_into_postgres("homes", home_files, permissions_pg)
    pg_acl, pg_homes = PostgresAclStore(permissions_pg), PostgresAssetHomes(permissions_pg)
    pg_acl.put("scavo", Acl(owner=ANNA, members={BRUNO: "editor"}).as_dict())
    pg_homes.record("11" * 32, "scavo", ANNA)
    assert ps.move_back_to_files("acl", pg_acl, acl_files)["copied"] == 2
    assert ps.move_back_to_files("homes", pg_homes, home_files)["copied"] == 3
    assert acl_files.get("scavo")["members"] == {BRUNO: "editor"}
    assert home_files.home("11" * 32) == "scavo"


# ── choosing at start, and the way back ──────────────────────────────────────

def _env(tmp_path, documents_dsn, **more):
    return {"EM_SNAPSHOT_DIR": str(tmp_path / "snap"),
            "EM_DOCUMENTS_DSN": documents_dsn, **more}


def test_no_postgres_means_the_files_of_today(tmp_path):
    env = {"EM_SNAPSHOT_DIR": str(tmp_path)}
    assert ps.backend(env) == "files"
    assert isinstance(access.acl_store_from_env(env), DirectoryAclStore)
    assert isinstance(asset_homes.asset_homes_from_env(env), DirectoryAssetHomes)
    assert isinstance(access.acl_store_from_env({}), InMemoryAclStore)


def test_an_unknown_word_or_postgres_without_a_database_is_refused():
    with pytest.raises(RuntimeError):
        ps.backend({"EM_PERMISSIONS_STORE": "postgress"})
    with pytest.raises(RuntimeError):
        ps.backend({"EM_PERMISSIONS_STORE": "postgres"})


def test_with_postgres_the_files_move_in_at_start_and_files_is_the_way_back(
        tmp_path, documents_dsn, permissions_pg, monkeypatch):
    monkeypatch.setattr(ps, "_POOLS", {documents_dsn: permissions_pg})
    acl_files, home_files = _files_with_records(tmp_path)
    env = _env(tmp_path, documents_dsn)
    acl = access.acl_store_from_env(env)
    homes = asset_homes.asset_homes_from_env(env)
    assert isinstance(acl, PostgresAclStore) and isinstance(homes, PostgresAssetHomes)
    assert access.describe(acl) == "postgres (room_acl)"
    assert acl.get("scavo") == acl_files.get("scavo") and homes.home(D2) == "scavo"
    back = dict(env, EM_PERMISSIONS_STORE="files")
    assert isinstance(access.acl_store_from_env(back), DirectoryAclStore)
    assert isinstance(asset_homes.asset_homes_from_env(back), DirectoryAssetHomes)


def test_a_refused_move_leaves_the_process_on_the_files_and_says_so(
        tmp_path, documents_dsn, permissions_pg, monkeypatch):
    monkeypatch.setattr(ps, "_POOLS", {documents_dsn: permissions_pg})
    _files_with_records(tmp_path)
    (tmp_path / "snap" / "rotta.acl.json").write_text("{not json", "utf-8")
    store = access.acl_store_from_env(_env(tmp_path, documents_dsn))
    assert isinstance(store, DirectoryAclStore)
    assert "move into Postgres was refused" in access.describe(store)
    assert PostgresAclStore(permissions_pg).ids() == []
    ps.FELL_BACK.clear()


def test_the_command_line_dry_run_writes_nothing_even_with_postgres_chosen(
        tmp_path, documents_dsn, permissions_pg):
    """MICRO-DTC7, measured in the rehearsal: with `EM_PERMISSIONS_STORE=postgres`
    the import of `asset_homes` built its archive — which IS the move — and
    `migrate --dry-run` copied every home before saying what it would copy."""
    import os
    import subprocess
    import sys
    from pathlib import Path

    _files_with_records(tmp_path)
    repo = Path(__file__).resolve().parent.parent
    env = {k: v for k, v in os.environ.items() if not k.startswith("EM_")}
    checkout = repo.parent / "s3Dgraphy" / "src"
    env.update({"EM_DOCUMENTS_DSN": documents_dsn,
                "EM_SNAPSHOT_DIR": str(tmp_path / "snap"),
                "EM_PERMISSIONS_STORE": "postgres",
                "PYTHONPATH": os.pathsep.join(
                    [str(checkout)] if checkout.is_dir() else [])})
    done = subprocess.run([sys.executable, "-m", "app.permissions_store", "migrate",
                           "--dry-run"], cwd=repo, env=env, capture_output=True,
                          text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    said = [json.loads(line) for line in done.stdout.splitlines() if line.startswith("{")]
    assert [(s["kind"], s["records"], s["copied"], s["skipped"]) for s in said] == [
        ("acl", 2, 0, None), ("homes", 2, 0, None)]
    with permissions_pg.connection() as conn:
        assert conn.execute("SELECT count(*) FROM room_acl").fetchone()[0] == 0
        assert conn.execute("SELECT count(*) FROM asset_home").fetchone()[0] == 0
    assert "PythonFinalizationError" not in done.stderr, "the pool is closed by us"
