#!/usr/bin/env python3
"""I timbri già nel bucket entrano nell'indice — e i byte nel bucket restano.

MICRO-DTC1, punto 8 (E.D., 25 dicembre 2026). Fino a oggi
`POST …/objects/{sha}/stamp` metteva il timbro **nel bucket**, come oggetto suo,
e scriveva sul nodo risorsa dell'oggetto il legame `data.dtc_stamp`. Da oggi il
timbro vive nell'indice (`app/stamp_index.py`). Questo script legge i legami
che il registro ha, prende i byte dal bucket e li **scioglie** nell'indice con
`via = "migration"`.

    python scripts/migra_timbri_nell_indice.py            # prova a secco: dice, non scrive
    python scripts/migra_timbri_nell_indice.py --apply    # scrive nell'indice

Gira con la configurazione del nodo (le stesse `EM_*` del server): stesso
registro, stesso bucket, stesso indice.

**I byte nel bucket restano** finché la reidratazione non è provata su quel
nodo: lo script non cancella niente, e lo dice.

**Il limite, dichiarato.** I byte che il bucket ha sono quelli che la porta di
prima ha **riscritto** (chiavi in ordine, niente spazi): il file originale è
perso, e nell'indice entra quella riscrittura, che è comunque un timbro valido
dello stesso fatto. Misurato sul nodo di sviluppo il 25 dicembre 2026: **zero**
legami `dtc_stamp`, quindi zero timbri da muovere.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys
from typing import Any, Dict, List

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))


def links(register: Dict[str, Any]) -> List[Dict[str, str]]:
    """Ogni `data.dtc_stamp` del registro: `[{object, stamp}]`."""
    found = []
    for node in (register or {}).get("nodes") or []:
        data = node.get("data") if isinstance(node, dict) else None
        if not isinstance(data, dict):
            continue
        stamp = str(data.get("dtc_stamp") or "").strip()
        obj = str(data.get("checksum") or "").strip()
        if stamp and obj:
            found.append({"object": obj, "stamp": stamp})
    return found


def migrate(register: Dict[str, Any], store: Any, homes: Any, *,
            apply: bool) -> Dict[str, Any]:
    """→ `{links, moved, already, missing, refused, left_in_bucket}`.

    The walk is `stamp_index.dissolve_links`, the same one a delivery from a
    peer that still sends stamps as objects runs (MICRO-DTC5)."""
    from app import stamp_index

    return stamp_index.dissolve_links(register, store, homes, via="migration",
                                      apply=apply)


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--apply", action="store_true",
                        help="scrive nell'indice (senza: prova a secco)")
    args = parser.parse_args(argv)

    from app import asset_homes, stamp_index
    from app import main as server

    report = migrate(server.RESIDENT.read(), server.ASSET_STORE,
                     asset_homes.ASSET_HOMES, apply=args.apply)
    # the index is opened only to write: a dry run creates no table anywhere
    if args.apply:
        report["index"] = stamp_index.describe(stamp_index.index())
    report["dry_run"] = not args.apply
    print(json.dumps(report, ensure_ascii=False, indent=1))
    if report["left_in_bucket"]:
        print(f"{report['left_in_bucket']} timbri restano anche nel bucket: si "
              f"tolgono a mano quando GET …/objects/{{sha}}/stamp li ha resi "
              f"identici su questo nodo.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
