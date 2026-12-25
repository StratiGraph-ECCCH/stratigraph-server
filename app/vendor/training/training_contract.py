"""MICRO-PT110 (E.D., 25 Dec 2026) · THE COMMON FIXTURE OF THE TRAINING'S
CONTRACT: the requests and the answers of ``/training/open`` and
``/training/check`` that EMStudio's bridge and the StratiGraph node must give
alike (``frontend/testdata/training-contract.json``).

    python tools/training_contract.py write  [--package <.emtraining>]
    python tools/training_contract.py replay --base <url> [--prefix /v1]

``write`` runs the engine (``em_training.answer``) on the PUBLISHED package of
the ABC (em-training's release, ``../em-training/dist/`` by default) and
writes every case with its answer. ``replay`` sends every case to a house —
the bridge (``http://127.0.0.1:<port>``, routes ``/training/…``) or the node
(``…/em`` with ``--prefix /v1``) — and says each difference; exit 1 if any.

WHAT IS IN IT, AND WHAT IS NOT. Only what the public package already says in
clear: every step of the four lessons asked on its STARTING graph (the sealed
steps answer «missing» and nothing of their solution), the steps of kind
«gesto» (their conditions are in clear in the package) drawn right and drawn
with the typical errors, and the refusals (not a zip, an unknown id, an
address on a node, a sha256 that is not the package's). The sealed steps'
right answers are NOT written here: the solutions live in em-academy, which is
private; the page's proof builds them at run time from it, when it is beside
(``check-training-web.mjs``), and compares the bridge and the node on them.
An answer of ``open`` is long (the lessons' images): its canonical JSON's
sha256 is fixed, with its shape.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import sys
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import em_training as T  # noqa: E402

ROOT = os.path.dirname(HERE)
FIXTURE = os.path.join(ROOT, "frontend", "testdata", "training-contract.json")
PACKAGE = os.path.join(os.path.dirname(ROOT), "em-training", "dist", "vr2dch-2027.emtraining")
PATH_ID = "vr2dch-2027"

#: the steps «gesto» of the ABC drawn by hand from their conditions in clear:
#: (lesson, step) → {"right": edits, "wrong": [(name, edits)]}; an edit adds a
#: unit {"unit": name, "type", "epoch"} or an edge {"edge": type, "da", "a"}
GESTI = {
    ("L01-tela", 0): {"right": [{"unit": "SU001", "type": "US", "epoch": "II A.D."}],
                      "wrong": [("SU001 in another epoch", [{"unit": "SU001", "type": "US", "epoch": "Post antiquity"}]),
                                ("SU001 of another type", [{"unit": "SU001", "type": "USVs", "epoch": "II A.D."}])]},
    ("L01-tela", 1): {"right": [{"unit": "SU001", "type": "US", "epoch": "II A.D."}, {"unit": "SU020", "type": "US", "epoch": "XX sec"}],
                      "wrong": [("SU020 in II A.D.", [{"unit": "SU020", "type": "US", "epoch": "II A.D."}])]},
    ("L02-freccia", 0): {"right": [{"edge": "is_after", "da": "SU020", "a": "SU019"}],
                         "wrong": [("the arrow reversed", [{"edge": "is_after", "da": "SU019", "a": "SU020"}]),
                                   ("both ways", [{"edge": "is_after", "da": "SU020", "a": "SU019"}, {"edge": "is_after", "da": "SU019", "a": "SU020"}])]},
    ("L02-freccia", 1): {"right": [{"edge": "is_after", "da": "SU020", "a": "SU019"}, {"edge": "is_after", "da": "SU019", "a": "SU001"}],
                         "wrong": [("the arrow reversed", [{"edge": "is_after", "da": "SU001", "a": "SU019"}])]},
    ("L03-contemporaneita", 0): {"right": [{"edge": "has_same_time", "da": "SU100", "a": "SU101"}],
                                 "wrong": [("a sequence instead", [{"edge": "is_after", "da": "SU100", "a": "SU101"}])]},
}


def canon(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def digest(obj) -> str:
    return hashlib.sha256(canon(obj).encode("utf-8")).hexdigest()


def start_doc(lesson: dict) -> dict:
    """The lesson's starting graph as the page sends it (an em.json header)."""
    raw = copy.deepcopy(lesson.get("partenza")) or {"graph": {"graph_id": "g", "nodes": [], "edges": []}}
    d = {"header": {"format": "em.json", "version": "1.1"}, "graph": raw.get("graph") or raw}
    d["graph"].setdefault("edges", [])
    return d


def edited(doc: dict, edits) -> dict:
    d = copy.deepcopy(doc)
    g = d["graph"]
    byname = {n.get("name"): n["id"] for n in g["nodes"]}
    k = 0
    for e in edits:
        k += 1
        if "unit" in e:
            nid = f"pt110-{e['unit']}"
            if e["unit"] not in byname:
                g["nodes"].append({"id": nid, "node_type": e["type"], "name": e["unit"], "description": "", "data": {}})
                byname[e["unit"]] = nid
            g["edges"].append({"id": f"pt110-e{k}", "edge_type": "has_first_epoch", "source": byname[e["unit"]], "target": byname[e["epoch"]]})
        else:
            g["edges"].append({"id": f"pt110-e{k}", "edge_type": e["edge"], "source": byname[e["da"]], "target": byname[e["a"]]})
    return d


def check_body(pack: dict, step: dict, doc: dict, selected=None) -> dict:
    body = {"doc": doc, "conditions": step["verifica"], "selected": selected or []}
    if step.get("sigillato"):
        body["sale"] = str(pack["manifest"].get("sale") or "")
        body["bravo"] = step.get("bravo_chiuso")
    return body


def build(package_path: str) -> dict:
    raw = open(package_path, "rb").read()
    sha = hashlib.sha256(raw).hexdigest()
    resolve = lambda pid: (raw, sha) if pid == PATH_ID else None  # noqa: E731
    st, pack = T.answer("/training/open", raw)
    assert st == 200, pack
    cases = []

    def add(name, route, body, *, node=True, bridge=True, whole=True):
        b = body if isinstance(body, (bytes, bytearray)) else json.dumps(body, ensure_ascii=False).encode("utf-8")
        status, out = T.answer(route, b, fetch=None, resolve=resolve)
        case = {"name": name, "route": route, "status": status, "node": node, "bridge": bridge}
        if isinstance(body, (bytes, bytearray)):
            case["body_package"] = PATH_ID if body == raw else None
            case["body_b64"] = None if body == raw else __import__("base64").b64encode(body).decode("ascii")
        else:
            case["body"] = body
        if whole:
            case["answer"] = out
        else:
            case["answer_sha256"] = digest(out)
            case["answer_shape"] = {"ok": out.get("ok"), "formato": out.get("formato"), "percorso": out.get("percorso", {}).get("percorso"),
                                    "lezioni": [l["id"] for l in out.get("lezioni") or []],
                                    "passi": [len(l["lezione"].get("passi") or []) for l in out.get("lezioni") or []],
                                    "immagini": sorted(k for l in out.get("lezioni") or [] for k in l["immagini"])}
        cases.append(case)

    # ── open ────────────────────────────────────────────────────────────────
    add("open · the package's bytes", "/training/open", raw, whole=False)
    add("open · {id} of the catalogue", "/training/open", {"id": PATH_ID}, whole=False)
    add("open · {id, sha256} the catalogue's", "/training/open", {"id": PATH_ID, "sha256": sha}, whole=False)
    add("open · {id, sha256} another package's", "/training/open", {"id": PATH_ID, "sha256": "0" * 64})
    add("open · an id nobody has", "/training/open", {"id": "nessuno-2099"})
    add("open · an id that is not one", "/training/open", {"id": "../../etc/passwd"})
    add("open · not a zip", "/training/open", b"PK\x03\x04 not really a zip")
    # an address: the node refuses it; the bridge would download it (not replayed on the bridge: no network in a proof)
    add("open · an address, on a node", "/training/open", {"url": "https://example.org/x.emtraining"}, bridge=False)

    # ── check: every step on its starting graph ─────────────────────────────
    for lesson in pack["lezioni"]:
        doc0 = start_doc(lesson)
        for i, step in enumerate(lesson["lezione"]["passi"]):
            add(f"check · {lesson['id']} step {i} ({step['tipo']}{', sealed' if step.get('sigillato') else ''}) on the starting graph",
                "/training/check", check_body(pack, step, doc0))
            g = GESTI.get((lesson["id"], i))
            if not g:
                continue
            assert step["tipo"] == "gesto" and not step.get("sigillato"), (lesson["id"], i)
            add(f"check · {lesson['id']} step {i} drawn right", "/training/check", check_body(pack, step, edited(doc0, g["right"])))
            for wname, w in g["wrong"]:
                add(f"check · {lesson['id']} step {i} · {wname}", "/training/check", check_body(pack, step, edited(doc0, w)))
    add("check · no conditions", "/training/check", {"doc": {"header": {"format": "em.json", "version": "1.1"}, "graph": {"graph_id": "g", "nodes": [], "edges": []}}, "conditions": []})
    return {
        "about": "MICRO-PT110 · the common fixture of the training's contract (tools/training_contract.py): the same answers from EMStudio's bridge (/training/…) and the StratiGraph node (/v1/training/…). No sealed solution is written here.",
        "engine": T.ENGINE_VERSION,
        "package": {"id": PATH_ID, "sha256": sha, "bytes": len(raw), "release": "training-2026-12-23"},
        "cases": cases,
    }


def ask(base: str, route: str, case: dict, package: bytes) -> tuple:
    if "body" in case:
        data = json.dumps(case["body"], ensure_ascii=False).encode("utf-8")
        ctype = "application/json"
    else:
        data = package if case.get("body_package") else __import__("base64").b64decode(case["body_b64"])
        ctype = "application/zip"
    req = urllib.request.Request(base + route, data=data, method="POST", headers={"Content-Type": ctype})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8") or "{}")


def compare(case: dict, status: int, out: dict) -> list:
    bad = []
    if status != case["status"]:
        bad.append(f"status {status} instead of {case['status']}")
    if "answer" in case:
        want = case["answer"]
        # the words of an error may differ between houses; its code and ok may not
        if want.get("ok") is False:
            for k in ("ok", "code"):
                if out.get(k) != want.get(k):
                    bad.append(f"{k} {out.get(k)!r} instead of {want.get(k)!r}")
        elif canon(out) != canon(want):
            bad.append("answer differs")
    elif digest(out) != case["answer_sha256"]:
        bad.append("answer's sha256 differs")
    return bad


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=("write", "replay"))
    ap.add_argument("--package", default=PACKAGE)
    ap.add_argument("--base", default=None)
    ap.add_argument("--prefix", default="", help="'' for the bridge, '/v1' for the node")
    ap.add_argument("--house", default="bridge", choices=("bridge", "node"))
    ap.add_argument("--fixture", default=FIXTURE)
    a = ap.parse_args(argv)
    if a.what == "write":
        fx = build(a.package)
        with open(a.fixture, "w", encoding="utf-8") as f:
            json.dump(fx, f, ensure_ascii=False, indent=1)
            f.write("\n")
        print(json.dumps({"cases": len(fx["cases"]), "engine": fx["engine"], "to": os.path.relpath(a.fixture, ROOT)}))
        return 0
    fx = json.load(open(a.fixture, encoding="utf-8"))
    package = open(a.package, "rb").read()
    res = []
    for c in fx["cases"]:
        if not c.get(a.house, True):
            continue
        status, out = ask(a.base.rstrip("/") + a.prefix, c["route"], c, package)
        res.append({"name": c["name"], "bad": compare(c, status, out)})
    print(json.dumps({"house": a.house, "cases": len(res), "bad": [r for r in res if r["bad"]]}, ensure_ascii=False))
    return 1 if any(r["bad"] for r in res) else 0


if __name__ == "__main__":
    sys.exit(main())
