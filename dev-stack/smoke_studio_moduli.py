#!/usr/bin/env python3
"""`/em/studio/` answers 200 while the page is broken — so this counts the MODULES.

    python dev-stack/smoke_studio_moduli.py
    python dev-stack/smoke_studio_moduli.py --insieme 600 --giri 3

Every other check of the editor's route asks the FIRST request and is told 200:
the shell arrives, and the shell is not the page. On 23 December an iPad opened
`https://<nodo>:8443/em/studio/` and got a skeleton — menus drawn, nothing
behind them — because between 22 and 94 of the ~500 module requests came back
**502**, different files each time. A check that looked at the first status
would have called that page healthy.

So this one opens the editor the way a browser does: it reads the entry module,
walks one level of its imports, and then asks for all of them AT ONCE. That last
word is the measurement — the same requests made one at a time all succeed, and
that is exactly why the fault survived so long.

Measured on 28 December, on the Mac node. Through Caddy, without any browser:
400 together → 0 bad, 500 together → 47 × 502, 800 together → 74 × 502. The same
burst straight at the Vite dev server comes back as `ECONNRESET` instead of 502
— the same refusal, named by whoever is closest to it. So the upstream is a dev
server with five hundred modules which, above roughly four hundred simultaneous
connections, stops accepting them, and Caddy, which cannot invent an answer,
says 502.

It is NOT the hop to the host through Colima, and that was the standing
suspicion: an equally large page (552 requests) served from the host through the
same Caddy lost nothing in 2208 requests, even forced to a fresh connection per
request, and neither did the same page served from inside the compose network.

How hard it bites depends on how WARM the dev server is, and that is the one
thing to know before trusting a green. Measured the same afternoon, same node,
same burst: cold, straight after `fcn-up.sh`, 900 together lost 4 per round and
600 together lost up to 100; two hours and a dozen runs later, with every module
transformed and held in memory, 900 together came back 900/900, twice. So a
**red here is conclusive and a green is only as good as the state it was taken
in** — run it on a dev server that has just come up, which is also the state a
person opening the editor in the morning will find.

What this means for the exit code: on a node serving the **built** EMStudio
(a handful of files) this passes, and that is the configuration a node for live
trials should be in. On a node serving the dev server it is expected to FAIL,
and the failure is the honest report of a page that will come up half empty on
somebody's iPad. Red here is information, not a broken test.
"""

from __future__ import annotations

import argparse
import pathlib
import re
import ssl
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from smoke_common import Tally, _TLS  # noqa: E402

DEFAULT_BASE = "https://em.localhost:8443"
STUDIO = "/em/studio/"

#: `from "x"`, `import "x"`, `import("x")` — enough of the grammar to walk one
#: level. A parser is not the point: a LIST of real module URLs is.
SPECIFICATORI = re.compile(r"""(?:from|import)\s*\(?\s*["']([^"']+)["']""")


def chiedi(url: str, timeout: int = 30):
    """(status, body). Never raises: the status IS the measurement."""
    try:
        with urllib.request.urlopen(url, context=_TLS, timeout=timeout) as risposta:
            return risposta.status, risposta.read()
    except urllib.error.HTTPError as exc:
        return exc.code, b""
    except Exception as exc:                                 # noqa: BLE001
        return 0, str(exc).encode("utf-8", "replace")


def moduli_della_pagina(base: str, quanti: int) -> list[str]:
    """The editor's modules, walked from the page: entry, then its imports."""
    _status, pagina = chiedi(base + STUDIO)
    ingressi = re.findall(r'<script[^>]+src="([^"]+)"', pagina.decode("utf-8", "replace"))
    ingressi = [i for i in ingressi if i.endswith((".ts", ".js", ".mjs"))] or ingressi
    trovati: list[str] = []
    visti: set[str] = set()
    for ingresso in ingressi:
        url = urllib.parse.urljoin(base + STUDIO, ingresso)
        _s, sorgente = chiedi(url)
        for spec in SPECIFICATORI.findall(sorgente.decode("utf-8", "replace")):
            # a SPECIFIER, not whatever the regex caught inside a template
            # literal: a relative path, and nothing that could not be one
            if not spec.startswith((".", "/")):
                continue
            if any(c in spec for c in ' \t`${}()[]|,;&!?:\'"'):
                continue
            figlio = urllib.parse.urljoin(url, spec)
            if figlio.startswith(base + STUDIO) and figlio not in visti:
                visti.add(figlio)
                trovati.append(figlio)
            if len(trovati) >= quanti:
                return trovati
    return trovati


def raffica(urls: list[str], insieme: int) -> dict:
    """`insieme` requests let go together — a barrier, not a queue."""
    if not urls:
        return {}, {}
    coda = [f"{urls[i % len(urls)]}{'&' if '?' in urls[i % len(urls)] else '?'}banco={i}"
            for i in range(insieme)]
    cancello = threading.Barrier(insieme + 1, timeout=120)
    esiti: dict = {}
    #: status 0 is THIS script failing, not the node: a socket it could not open,
    #: a handshake it could not finish. Kept apart and named, because a prober
    #: that blames the node for its own limits is worse than no prober.
    nostri: dict = {}
    serratura = threading.Lock()

    def una(url: str) -> None:
        cancello.wait()
        status, corpo = chiedi(url, timeout=60)
        with serratura:
            esiti[status] = esiti.get(status, 0) + 1
            if status == 0:
                ragione = corpo.decode("utf-8", "replace")[:60]
                nostri[ragione] = nostri.get(ragione, 0) + 1

    with ThreadPoolExecutor(max_workers=insieme) as pool:
        for url in coda:
            pool.submit(una, url)
        cancello.wait()
    return esiti, nostri


def main() -> int:
    parse = argparse.ArgumentParser(description=__doc__)
    parse.add_argument("--base", default=DEFAULT_BASE,
                       help=f"the node's origin (default {DEFAULT_BASE})")
    parse.add_argument("--insieme", type=int, default=600,
                       help="how many requests are let go together (default 600)")
    parse.add_argument("--giri", type=int, default=3, help="how many rounds (default 3)")
    args = parse.parse_args()
    base = args.base.rstrip("/")
    tally = Tally()

    print(f"\n1 · the editor's shell, at {base}{STUDIO}")
    status, pagina = chiedi(base + STUDIO)
    if status != 200:
        tally.skip("the modules", f"GET {STUDIO} is {status}, not 200 — nothing to count")
        return tally.report("studio-moduli")
    tally.ok(b"<html" in pagina.lower(), "…is a page", f"status {status}")

    print("\n2 · the modules behind it")
    moduli = moduli_della_pagina(base, 400)
    tally.ok(len(moduli) >= 20, "the page's imports are readable",
             f"{len(moduli)} modules found")
    if len(moduli) < 20:
        return tally.report("studio-moduli")

    print(f"\n3 · {args.insieme} of them AT ONCE, {args.giri} rounds")
    cattivi = 0
    for giro in range(1, args.giri + 1):
        esiti, nostri = raffica(moduli, args.insieme)
        fuori = {s: n for s, n in esiti.items() if s not in (200, 0)}
        cattivi += sum(fuori.values())
        tally.ok(not fuori, f"round {giro}: every module answered 200",
                 f"{esiti.get(200, 0)}/{args.insieme} ok" + (f", bad: {fuori}" if fuori else ""))
        if nostri:
            print(f"    · {sum(nostri.values())} requests never left this script "
                  f"({'; '.join(f'{n}× {r}' for r, n in nostri.items())}) — "
                  f"not counted against the node")

    if not cattivi:
        print("\n  · green — but this measures the dev server as it is NOW. One that has just "
              "come up\n    loses modules where a warm one loses none: for an answer that means "
              "something,\n    run this right after `fcn-up.sh`.")
    if cattivi:
        print(f"\n  ✗ {cattivi} requests did not come back 200. On somebody's browser that "
              f"is a page\n    with its menus drawn and nothing behind them, and the first "
              f"request still said 200.\n    See .claude/wip/reports/"
              f"2026-12-28-REPORT-MICRO-i-502-di-emstudio-sul-nodo.md")
    return tally.report("studio-moduli")


if __name__ == "__main__":
    raise SystemExit(main())
