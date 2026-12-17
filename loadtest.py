#!/usr/bin/env python3
"""
loadtest.py - separate concurrency test for the Amazon tracker. It does NOT change tracker.py and does NOT touch your database
(read-only), Telegram or alerts. It imports the same engine (same proxy list, same retry logic) and sends only the stock/price call
(aodAjaxMain) for real ASINs from your database, at rising concurrency levels, and prints one result line per level.

  python loadtest.py                       # levels 20,50,100,150 with 200 requests each (~100 MB through the proxy in total)
  python loadtest.py --levels 50,100 --requests 300
  python loadtest.py --levels 150 --requests 500 --no-stop

It stops climbing on its own when a level looks bad (first-try refusals above --max-refused %, or more than --max-errors % of requests
failing before they reach Amazon), so a bad level does not burn proxy data.
"""
import argparse
import asyncio
import os
import random
import sqlite3
import statistics
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tracker as T  # noqa: E402  (same settings, .env and proxy list as the tracker)


def pick_asins(n: int):
    con = sqlite3.connect(f"file:{T.DB_PATH}?mode=ro", uri=True)
    try:
        rows = con.execute("SELECT asin FROM products WHERE title IS NOT NULL AND title != '' AND COALESCE(price,0) > 0").fetchall()
    finally:
        con.close()
    asins = [r[0] for r in rows]
    random.shuffle(asins)
    if not asins:
        sys.exit("No checked products in the database yet - run the tracker for a few minutes first.")
    return [asins[i % len(asins)] for i in range(n)]


async def run_level(eng, asins, level, max_refused, max_errors, stop_on_bad=True):
    eng.rps = 10_000.0                 # the test measures what Amazon/the proxy accept, so the tracker's own req/s cap is lifted here only
    T.RAMP_REQUESTS = 0
    eng._sent = 0
    sem = asyncio.Semaphore(level)
    ft0, fr0 = T.STATE.get("first_try", 0), T.STATE.get("first_refused", 0)
    sess0 = {k: T.STATE.get(k, 0) for k in ("sess_minted", "sess_failed", "sess_reused", "sess_bytes")}
    res = {"ok": 0, "blocked": 0, "gone": 0, "err": {}, "lat": [], "bytes": 0, "done": 0}
    abort = asyncio.Event()
    recent = []                       # last 50 outcomes: "ok" / "blocked" / "err"

    async def one(asin):
        async with sem:
            if abort.is_set():
                return
            t0 = time.time()
            kind = "ok"
            try:
                r = await eng.fetch_aod(asin)
                res["bytes"] += len(r.content or b"")
                why = T.block_reason(r.status_code, r.text)
                if r.status_code == 404:
                    res["gone"] += 1
                elif why:
                    res["blocked"] += 1
                    kind = "blocked"
                else:
                    res["ok"] += 1
            except Exception as e:  # noqa: BLE001
                kind = "err"
                k = f"{type(e).__name__}: {T._redact(str(e))[:80]}"
                res["err"][k] = res["err"].get(k, 0) + 1
            res["lat"].append((time.time() - t0) * 1000)
            res["done"] += 1
            recent.append(kind)
            del recent[:-50]
            if stop_on_bad and len(recent) >= 50:
                ft, fr = T.STATE.get("first_try", 0) - ft0, T.STATE.get("first_refused", 0) - fr0
                if (ft >= 50 and fr / ft * 100 > max_refused) or recent.count("err") / 50 * 100 > max_errors:
                    abort.set()

    t0 = time.time()
    await asyncio.gather(*(one(a) for a in asins))
    secs = max(0.001, time.time() - t0)
    ft, fr = T.STATE.get("first_try", 0) - ft0, T.STATE.get("first_refused", 0) - fr0
    sess = {k: T.STATE.get(k, 0) - sess0[k] for k in sess0}
    n_err = sum(res["err"].values())
    lat = sorted(res["lat"]) or [0]
    out = {
        "level": level, "sent": res["done"], "secs": secs, "rps": res["done"] / secs,
        "ok": res["ok"], "blocked": res["blocked"], "gone": res["gone"], "errors": n_err, "err_kinds": res["err"],
        "first_refused_pct": (fr / ft * 100) if ft else 0.0,
        "p50": statistics.median(lat), "p95": lat[int(len(lat) * 0.95) - 1] if len(lat) > 1 else lat[0],
        "kb_per_req": res["bytes"] / max(1, res["done"] - n_err) / 1024, "aborted": abort.is_set(),
        "sess": sess,
    }
    return out


def show(o):
    flag = "  <-- STOPPED EARLY (too many refusals/errors)" if o["aborted"] else ""
    print(f"[concurrency {o['level']:>3}] {o['sent']} requests in {o['secs']:.1f}s = {o['rps']:.1f} req/s | OK {o['ok']} | BLOCKED {o['blocked']}"
          f" | removed {o['gone']} | proxy/connection errors {o['errors']} | refused-on-first-try {o['first_refused_pct']:.1f}%"
          f" | latency p50 {o['p50']:.0f} ms, p95 {o['p95']:.0f} ms | {o['kb_per_req']:.0f} KB/request{flag}")
    if T.SESSION_MODE:
        z = o["sess"]
        print(f"      sessions: {z['sess_minted']} opened, {z['sess_failed']} could not be opened, {z['sess_reused']} re-used"
              f" | home-page visits cost {z['sess_bytes'] / 1024 / 1024:.1f} MB of proxy data in this level")
        for k, v in sorted(T.STATE.get("sess_fail_kinds", {}).items(), key=lambda x: -x[1])[:3]:
            print(f"      session not opened x{v}: {k}")
    for k, v in sorted(o["err_kinds"].items(), key=lambda x: -x[1])[:3]:
        print(f"      error x{v}: {k}")


async def main(args, transport=None):
    if args.sessions:
        T.SESSION_MODE = args.sessions == "on"          # this test only: compare per-IP sessions on / off with the same settings
    print(f"per-IP sessions: {'ON' if T.SESSION_MODE else 'off'}")
    eng = T.Engine(T.Store(":memory:"), transport)       # in-memory store: nothing is written to your real database
    if eng.pool is not None:
        print(f"proxy list: {len(eng.pool.entries)} IPs - {eng.pool.summary()}")
    else:
        print("WARNING: no proxy list loaded (proxies.txt missing?) - requests go from your own IP" if transport is None else "self-test with a fake server")
    results = []
    for level in [int(x) for x in args.levels.split(",") if x.strip()]:
        asins = pick_asins(args.requests) if transport is None else [f"B0AAAA{i:04d}" for i in range(args.requests)]
        o = await run_level(eng, asins, level, args.max_refused, args.max_errors, not args.no_stop)
        show(o)
        results.append(o)
        if o["aborted"]:
            print(f"Stopping: concurrency {level} is already too much for now. Last good level: "
                  f"{next((r['level'] for r in reversed(results[:-1])), 'none')}.")
            break
        if level != int(args.levels.split(",")[-1]) and args.pause:
            await asyncio.sleep(args.pause)
    good = [r for r in results if not r["aborted"] and r["errors"] / max(1, r["sent"]) < 0.1 and r["first_refused_pct"] < args.max_refused]
    if good:
        best = max(good, key=lambda r: r["rps"])
        kb = best["kb_per_req"]
        print(f"\nBest clean level: concurrency {best['level']} ({best['rps']:.1f} req/s). One pass over 3,500 products at ~{kb:.0f} KB per request "
              f"is about {3500 * kb / 1024 / 1024:.2f} GB of proxy data and ~{3500 / best['rps'] / 60:.1f} min of checks (stock call only).")
    else:
        print("\nNo level was clean. Send me these lines.")
    await eng.http.aclose()


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--levels", default="20,50,100,150", help="comma-separated concurrency levels, tried in order")
    ap.add_argument("--requests", type=int, default=200, help="requests per level")
    ap.add_argument("--pause", type=int, default=15, help="seconds to rest between levels")
    ap.add_argument("--max-refused", type=float, default=25.0, help="stop if more than this %% of first tries are refused")
    ap.add_argument("--max-errors", type=float, default=30.0, help="stop if more than this %% of recent requests fail before reaching Amazon")
    ap.add_argument("--sessions", choices=["on", "off"], help="override SESSION_MODE for this test, to compare with / without per-IP sessions")
    ap.add_argument("--no-stop", action="store_true", help="never stop early")
    asyncio.run(main(ap.parse_args()))