#!/usr/bin/env bash
# Vendor what THE NODE'S STORE takes from EMStudio — the training's engine, the
# one list of the store, the common fixture of the contract — and the copy of
# the training paths and of the vocabularies (tiers A and B) the image carries
# from its first start (MICRO «la scorta del nodo», E.D. 23–24 Dec 2026).
# Same shape and same reasoning as `sync-phrasebook.sh`: the server does not
# read another repository at runtime, so the files are COPIED in and committed.
#
#   ./sync-scorta.sh                       # from the sibling checkouts
#   ./sync-scorta.sh ../EMStudio           # EMStudio from an explicit path
#   ./sync-scorta.sh --no-seed             # only the engine, the list, the fixture
#
# What it copies, and from where:
#
# * `EMStudio/tools/em_training.py` → `app/vendor/training/em_training.py` — the
#   engine, TAKEN AS IT IS (it is not rewritten here and it does not go into
#   s3Dgraphy: it is a tool's instrument, not a piece of the ontological graph);
# * `EMStudio/tools/training_contract.py` → `app/vendor/training/` — the replay
#   of the fixture, so the node can be proved where EMStudio is not checked out
#   (the Pi);
# * `EMStudio/frontend/testdata/training-contract.json` → `app/vendor/training/`
#   — the 30 cases the bridge and the node answer alike;
# * `EMStudio/docs/scorta.json` → `app/vendor/scorta/scorta.json` — THE ONE LIST.
#   The node keeps a copy of it and never writes its own: two lists of the same
#   thing are how, a month from now, nobody knows which one is in charge;
# * the SEED (unless `--no-seed`): `em-training/catalogo.json` and the packages it
#   names from `em-training/dist/` (each sha256 checked against the catalogue,
#   or the sync stops), and the vocabulary packages of tiers A and B of the
#   central catalogue, downloaded and checked — so the image has them on its
#   first start without a network. Tier C is never taken.
#
# Never edit `app/vendor/training/` or `app/vendor/scorta/` by hand: the next sync
# overwrites them.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PARENT="$(cd "$HERE/.." && pwd)"
SEED=1
EMS=""
for a in "$@"; do
  case "$a" in
    --no-seed) SEED=0 ;;
    *) EMS="$a" ;;
  esac
done
EMS="${EMS:-$PARENT/EMStudio}"
TRAINING_REPO="$PARENT/em-training"

for f in tools/em_training.py tools/training_contract.py frontend/testdata/training-contract.json docs/scorta.json; do
  [ -f "$EMS/$f" ] || { echo "no $f under '$EMS' — EMStudio after MICRO-PT110, or pass its path" >&2; exit 1; }
done

T="$HERE/app/vendor/training"
S="$HERE/app/vendor/scorta"
mkdir -p "$T" "$S"
cp "$EMS/tools/em_training.py" "$T/em_training.py"
cp "$EMS/tools/training_contract.py" "$T/training_contract.py"
cp "$EMS/frontend/testdata/training-contract.json" "$T/training-contract.json"
cp "$EMS/docs/scorta.json" "$S/scorta.json"

COMMIT="$(git -C "$EMS" rev-parse --short HEAD 2>/dev/null || echo unknown)"
BRANCH="$(git -C "$EMS" rev-parse --abbrev-ref HEAD 2>/dev/null || echo unknown)"
DIRTY="$(git -C "$EMS" status --porcelain -- tools/em_training.py tools/training_contract.py frontend/testdata/training-contract.json docs/scorta.json 2>/dev/null | head -1)"

if [ "$SEED" = 1 ]; then
  [ -f "$TRAINING_REPO/catalogo.json" ] || { echo "no em-training/catalogo.json beside this repo (or pass --no-seed)" >&2; exit 1; }
  python3 - "$TRAINING_REPO" "$S/seed" <<'PY'
import hashlib, json, os, shutil, sys, urllib.parse, urllib.request
repo, seed = sys.argv[1], sys.argv[2]
tdir, vdir = os.path.join(seed, "training"), os.path.join(seed, "vocabularies")
for d in (tdir, vdir):
    shutil.rmtree(d, ignore_errors=True)
    os.makedirs(d)
cat = json.load(open(os.path.join(repo, "catalogo.json"), encoding="utf-8"))
for p in cat["paths"]:
    src = os.path.join(repo, "dist", f"{p['id']}.emtraining")
    data = open(src, "rb").read()
    got = hashlib.sha256(data).hexdigest()
    if got != p["sha256"]:
        sys.exit(f"{p['id']}: dist/ is not the published package (sha256 {got[:12]}… ≠ {p['sha256'][:12]}…)")
    open(os.path.join(tdir, f"{p['id']}.emtraining"), "wb").write(data)
    print(f"  training {p['id']} {p['release']} · {len(data)} bytes · sha256 ok")
json.dump(cat, open(os.path.join(tdir, "catalogo.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
URL = "https://github.com/ExtendedMatrix/vocabularies/releases/latest/download/catalog.json"
with urllib.request.urlopen(URL, timeout=60) as r:
    vcat = json.loads(r.read().decode("utf-8"))
# a relative `url` is resolved against the catalogue's DECLARED address: the
# address GitHub redirects to is a signed CDN link, and a name joined to it is a 618
base = URL
kept = []
for p in vcat.get("packages") or []:
    if p.get("tier") not in ("A", "B"):
        print(f"  vocabulary {p.get('id')}: tier {p.get('tier')} — never taken")
        continue
    url = urllib.parse.urljoin(base, p["url"])
    with urllib.request.urlopen(url, timeout=120) as r:
        data = r.read()
    got = hashlib.sha256(data).hexdigest()
    if got != p.get("sha256"):
        sys.exit(f"{p['id']}: sha256 {got[:12]}… ≠ the catalogue's")
    name = os.path.basename(urllib.parse.urlparse(url).path)
    open(os.path.join(vdir, name), "wb").write(data)
    kept.append({**p, "url": name})
    print(f"  vocabulary {p['id']} {p['version']} (tier {p['tier']}) · {len(data)} bytes · sha256 ok")
json.dump({**{k: v for k, v in vcat.items() if k != "packages"}, "packages": kept, "origin": base},
          open(os.path.join(vdir, "catalog.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
import datetime
json.dump({"taken_at": datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat(),
           "training": [p["id"] for p in cat["paths"]], "vocabularies": [p["id"] for p in kept],
           "about": "the copy the image carries (sync-scorta.sh): the node has it from its first start, without a network"},
          open(os.path.join(seed, "seed.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
PY
fi

python3 - "$T/em_training.py" "$S/scorta.json" "$COMMIT" "$BRANCH" "${DIRTY:+dirty}" <<'PY'
import json, re, sys
eng = re.search(r'^ENGINE_VERSION = "([^"]+)"', open(sys.argv[1], encoding="utf-8").read(), re.M).group(1)
lst = json.load(open(sys.argv[2], encoding="utf-8"))
print(f"em_training {eng} · scorta.json format {lst['format']} written {lst['written']} ({len(lst['items'])} items) · "
      f"EMStudio {sys.argv[4]} {sys.argv[3]}{' (uncommitted changes)' if sys.argv[5] else ''}")
PY
echo "→ $T, $S — review the diff, commit it."
