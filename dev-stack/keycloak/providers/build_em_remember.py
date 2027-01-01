#!/usr/bin/env python3
"""Costruisce `em-remember.jar` dalle due sorgenti in `em-remember/`.

Il jar è un archivio zip con due file di testo (niente Java da compilare), ed
è fatto sempre uguale: date fisse, ordine fisso. Così il jar nel repository è
la copia esatta delle sorgenti e una prova lo controlla
(`tests/test_resta_collegato.py`).

    python3 dev-stack/keycloak/providers/build_em_remember.py          # riscrive il jar
    python3 dev-stack/keycloak/providers/build_em_remember.py --check  # 0 se è uguale
"""

from __future__ import annotations

import io
import pathlib
import sys
import zipfile

HERE = pathlib.Path(__file__).resolve().parent
SOURCES = HERE / "em-remember"
JAR = HERE / "em-remember.jar"
FILES = ("META-INF/keycloak-scripts.json", "em-remember.js")
FIXED = (2027, 1, 1, 0, 0, 0)


def build() -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as z:
        for name in FILES:
            info = zipfile.ZipInfo(name, date_time=FIXED)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            z.writestr(info, (SOURCES / name).read_bytes())
    return out.getvalue()


def main(argv: list[str]) -> int:
    data = build()
    if "--check" in argv:
        same = JAR.exists() and JAR.read_bytes() == data
        print("em-remember.jar matches its sources" if same
              else "em-remember.jar differs from its sources: rebuild it")
        return 0 if same else 1
    JAR.write_bytes(data)
    print(f"wrote {JAR} ({len(data)} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
