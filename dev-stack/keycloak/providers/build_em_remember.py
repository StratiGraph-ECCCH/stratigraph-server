#!/usr/bin/env python3
"""Costruisce `em-remember.jar` dalle sorgenti Java in `em-remember/`.

MICRO «l'autenticatore in Java», 1 gennaio 2027 (prima era JavaScript, e
chiedeva a Keycloak la funzione d'anteprima `scripts`; adesso no).

Come nasce il jar, in modo ripetibile:

* **il compilatore** è fissato per impronta: `eclipse-temurin:17.0.11_9-jdk`
  (`JDK_IMAGE`), lo stesso Java 17.0.11 che gira dentro Keycloak 24.0.4;
  `javac --release 17`, sorgenti in UTF-8, nient'altro;
* **le classi di Keycloak** contro cui si compila si prendono dall'immagine
  di Keycloak che i nodi usano (`KC_IMAGE`, `/opt/keycloak/lib/lib/main`):
  niente Maven, niente dipendenze scaricate da altrove, e nessuna differenza
  possibile fra la versione con cui si compila e quella che lo carica;
* **l'archivio** lo fa questo file, con date fisse e ordine fisso, così due
  costruzioni danno lo stesso jar byte per byte. Dentro c'è anche
  `META-INF/em-remember.sources.sha256`, l'impronta di ogni sorgente: una
  prova senza Java (`--check`) controlla che il jar nel repository venga
  dalle sorgenti che ci sono accanto.

Serve Docker, e nient'altro: sul Mac non c'è un JDK (misurato il 1 gennaio).

    python3 dev-stack/keycloak/providers/build_em_remember.py           # compila e riscrive il jar
    python3 dev-stack/keycloak/providers/build_em_remember.py --verify  # compila e confronta, 0 se uguale
    python3 dev-stack/keycloak/providers/build_em_remember.py --check   # senza Java: le impronte
"""

from __future__ import annotations

import hashlib
import io
import pathlib
import shutil
import subprocess
import sys
import tempfile
import zipfile

HERE = pathlib.Path(__file__).resolve().parent
SOURCES = HERE / "em-remember"
JAR = HERE / "em-remember.jar"
FIXED = (2027, 1, 1, 0, 0, 0)

KC_IMAGE = "quay.io/keycloak/keycloak:24.0.4"
JDK_IMAGE = ("eclipse-temurin:17.0.11_9-jdk@sha256:"
             "39fc8112490b67760d2dd3c8d73176f0ed323e99e7a7f09449d44fb8d1b350cc")
KC_JARS = ("org.keycloak.keycloak-common-24.0.4.jar",
           "org.keycloak.keycloak-core-24.0.4.jar",
           "org.keycloak.keycloak-server-spi-24.0.4.jar",
           "org.keycloak.keycloak-server-spi-private-24.0.4.jar")
DIGESTS = "META-INF/em-remember.sources.sha256"
MANIFEST = ("Manifest-Version: 1.0\r\n"
            "Created-By: dev-stack/keycloak/providers/build_em_remember.py\r\n"
            "Implementation-Title: EM remember after ORCID\r\n"
            "\r\n")


def sources() -> list[pathlib.Path]:
    """Le sorgenti, in ordine fisso: i .java e il file dei servizi."""
    return sorted(p for p in SOURCES.rglob("*") if p.is_file()
                  and (p.suffix == ".java" or "META-INF" in p.parts))


def digests() -> str:
    return "".join(f"{hashlib.sha256(p.read_bytes()).hexdigest()}  "
                   f"{p.relative_to(SOURCES).as_posix()}\n" for p in sources())


def _docker(*args: str) -> None:
    subprocess.run(["docker", *args], check=True)


def compile_classes(work: pathlib.Path) -> pathlib.Path:
    """Compila in un contenitore e rende la cartella delle classi.

    Niente volumi montati: si copia dentro e fuori con `docker cp`. Misurato il
    1 gennaio: sul Mac una cartella sotto /tmp montata nel contenitore arriva
    vuota, e Keycloak gira come utente 1000 e non scrive nelle cartelle
    montate. Due contenitori creati e tolti, nessuno resta."""
    if not shutil.which("docker"):
        raise SystemExit("docker is needed to compile (there is no JDK on the Mac)")
    box_in = work / "w"
    (box_in / "kc").mkdir(parents=True)
    shutil.copytree(SOURCES, box_in / "src")
    # 1 · le classi di Keycloak, dall'immagine che i nodi usano
    kc = _create(KC_IMAGE)
    try:
        for j in KC_JARS:
            _docker("cp", "-q", f"{kc}:/opt/keycloak/lib/lib/main/{j}", str(box_in / "kc" / j))
    finally:
        _remove(kc)
    # 2 · javac, nel JDK fissato per impronta
    java = [p.relative_to(SOURCES).as_posix() for p in sources() if p.suffix == ".java"]
    jdk = _create("-w", "/w/src", JDK_IMAGE, "javac", "--release", "17", "-encoding", "UTF-8",
                  "-cp", ":".join(f"/w/kc/{j}" for j in KC_JARS), "-d", "/w/classes", *java)
    try:
        _docker("cp", "-q", f"{box_in}/.", f"{jdk}:/w/")  # /w c'è già: la crea -w
        _docker("start", "-a", jdk)
        _docker("cp", "-q", f"{jdk}:/w/classes", str(work / "classes"))
    finally:
        _remove(jdk)
    return work / "classes"


def _create(*args: str) -> str:
    return subprocess.run(["docker", "create", *args], check=True, capture_output=True,
                          text=True).stdout.strip()


def _remove(box: str) -> None:
    subprocess.run(["docker", "rm", "-f", box], check=False, capture_output=True)


def pack(classes: pathlib.Path) -> bytes:
    """L'archivio, sempre uguale: date fisse, ordine fisso."""
    entries: list[tuple[str, bytes]] = [("META-INF/MANIFEST.MF", MANIFEST.encode())]
    for p in sources():
        rel = p.relative_to(SOURCES).as_posix()
        if rel.startswith("META-INF/"):
            entries.append((rel, p.read_bytes()))
    entries.append((DIGESTS, digests().encode()))
    for p in sorted(classes.rglob("*.class")):
        entries.append((p.relative_to(classes).as_posix(), p.read_bytes()))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as z:
        for name, data in entries:
            info = zipfile.ZipInfo(name, date_time=FIXED)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            z.writestr(info, data)
    return out.getvalue()


def build() -> bytes:
    with tempfile.TemporaryDirectory(prefix="em-remember-") as tmp:
        return pack(compile_classes(pathlib.Path(tmp)))


def check() -> bool:
    """Senza Java: il jar nel repository porta le impronte delle sorgenti di adesso."""
    if not JAR.exists():
        return False
    with zipfile.ZipFile(JAR) as z:
        return z.read(DIGESTS).decode() == digests()


def main(argv: list[str]) -> int:
    if "--check" in argv:
        same = check()
        print("em-remember.jar comes from these sources" if same
              else "em-remember.jar does not match its sources: rebuild it")
        return 0 if same else 1
    data = build()
    if "--verify" in argv:
        same = JAR.exists() and JAR.read_bytes() == data
        print("em-remember.jar rebuilt byte for byte" if same
              else "em-remember.jar differs from a fresh build")
        return 0 if same else 1
    JAR.write_bytes(data)
    print(f"wrote {JAR} ({len(data)} bytes, sha256 {hashlib.sha256(data).hexdigest()})")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
