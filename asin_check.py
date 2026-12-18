"""
asin_check.py - look at ONE product in full: Creators API (title, stock, all sellers/offers, raw JSON) + the normal httpx
calls (all-offers page, EMI popup, payment-offers popup) and the final amount after the best card / No Cost EMI offer.
Only reads and prints. The raw answers are saved as files so you can open them:  raw/<ASIN>_api.json, _aod.html, _emi.html, _offers.html

  python3 asin_check.py B0GL867NV5
  python3 asin_check.py B0GL867NV5 --bank HDFC
  python3 asin_check.py B0GL867NV5 --print-html      # also print the raw HTML answers on screen (long)
  python3 asin_check.py B0GL867NV5 --api-only
"""
import argparse
import asyncio
import json
import os
import re
import sys
from typing import Any, Dict, List, Optional

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tracker as T                                   # noqa: E402
import creators as H                                  # noqa: E402

FULL_RESOURCES = H.RESOURCES + ["offersV2.listings.merchantInfo", "offersV2.listings.condition", "offersV2.listings.type"]
RAW_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "raw")


def save(name: str, text: str) -> str:
    os.makedirs(RAW_DIR, exist_ok=True)
    path = os.path.join(RAW_DIR, name)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return path


def all_sellers(aod_html: str) -> List[Dict[str, Any]]:
    """Best effort: every offer row of the all-offers page (the pinned buy-box offer + the others) -> seller, price."""
    rows = []
    for marker in ('id="aod-pinned-offer"', 'id="aod-offer"'):
        for blk in aod_html.split(marker)[1:]:
            blk = blk[:7000]
            m = re.search(r'a-offscreen">\s*(\u20b9[^<]+)<', blk)
            txt = T._text(blk)
            sm = re.search(r"Sold by\s+(.+?)(?:\s+Ships from|\s+Returns|\s+Payment|\s+Delivery|\s+Add to Cart|$)", txt)
            cond = re.search(r"\b(New|Used - [A-Za-z ]+|Renewed)\b", txt)
            rows.append({"buybox": marker.startswith('id="aod-pinned'), "price": T._inr(m.group(1)) if m else None,
                         "seller": sm.group(1)[:60] if sm else None, "condition": cond.group(1) if cond else None})
    return rows


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("asin")
    ap.add_argument("--bank", default="HDFC")
    ap.add_argument("--print-html", action="store_true")
    ap.add_argument("--api-only", action="store_true")
    args = ap.parse_args()
    asin, bank = args.asin.strip().upper(), args.bank
    summary: Dict[str, Any] = {"asin": asin}

    # ---------------------------------------------------------------- Creators API
    print(f"\n######## {asin} ########\n\n=== 1. Creators API ===")
    c = H.CreatorsClient()
    miss = c.configured()
    if miss:
        print("API skipped, missing in .env:", ", ".join(miss))
    else:
        try:
            try:
                raw = await c.get_items([asin], FULL_RESOURCES)
                print("(asked for: title, price, availability, buy-box flag, deal, merchant, condition, offer type)")
            except RuntimeError as e:
                print("extended resources refused -> trying the basic set:", str(e)[:200])
                raw = await c.get_items([asin])
            print("path:", save(f"{asin}_api.json", json.dumps(raw, indent=2, ensure_ascii=False)))
            print("--- FULL RAW API RESPONSE ---")
            print(json.dumps(raw, indent=2, ensure_ascii=False))
            print("answered by:", c.last_account.label() if c.last_account else "?", "| link used in alerts:", H.product_link(asin))
            got = H.parse_items(raw).get(asin)
            if got:
                summary["api"] = got
            print("--- ALL OFFER LISTINGS (every seller the API returned) ---")
            items = H.ci_get(raw, "itemsResult", "items") or []
            for it in items:
                for l in H.ci_get(it, "offersV2", "listings") or []:
                    print("  seller:", H.ci_get(l, "merchantInfo", "name"), "| price:", H.ci_get(l, "price", "money", "displayAmount"),
                          "| buy box:", H.ci_get(l, "isBuyBoxWinner"), "| condition:", H.ci_get(l, "condition", "value") or H.ci_get(l, "condition"),
                          "| stock:", H.ci_get(l, "availability", "type"), "| type:", H.ci_get(l, "type"))
        except Exception as e:  # noqa: BLE001
            print("API FAILED:", e)
        finally:
            await c.close()
    if args.api_only:
        return

    # ---------------------------------------------------------------- httpx
    print("\n=== 2. httpx: all-offers page ===")
    eng = T.Engine(T.Store(":memory:"))
    cards: Dict[str, Any] = {"full": [], "emi": []}
    emi: List[Dict[str, Any]] = []
    aod: Dict[str, Any] = {}
    try:
        r = await eng.fetch_aod(asin)
        why = T.block_reason(r.status_code, r.text)
        print(f"HTTP {r.status_code}, {len(r.text):,} bytes, {why or 'normal answer'} ->", save(f"{asin}_aod.html", r.text))
        if args.print_html:
            print(r.text)
        if not why:
            aod = T.parse_aod(r.text)
            shown = {k: v for k, v in aod.items() if k != "image"}
            print("parsed:", json.dumps(shown, indent=2, ensure_ascii=False))
            print("--- ALL SELLERS ON THE PAGE (best effort, check against the raw file) ---")
            for row in all_sellers(r.text):
                print("  ", row)
            summary["aod"] = aod
            print("\n=== 3. httpx: EMI popup ===")
            r2 = await eng.fetch_emi(asin, aod.get("seller_id"))
            print(f"HTTP {r2.status_code}, {len(r2.text):,} bytes ->", save(f"{asin}_emi.html", r2.text))
            if args.print_html:
                print(r2.text)
            emi = T.parse_emi(r2.text)
            for b in emi:
                nc = ", ".join(f"{p['tenure']}m x {T.fmt_inr(p['monthly'])}" + (f" (disc {T.fmt_inr(p['discount'])})" if p.get("discount") else "") for p in b["nocost"])
                print(f"  {b['bank']:<34} No Cost EMI: {nc or 'none'}   | standard plans: {len(b['standard'])}")
            if aod.get("listing_id"):
                print("\n=== 4. httpx: payment-offers popup ===")
                r3 = await eng.fetch_offers(asin, aod["listing_id"])
                print(f"HTTP {r3.status_code}, {len(r3.text):,} bytes ->", save(f"{asin}_offers.html", r3.text))
                if args.print_html:
                    print(r3.text)
                cards = T.parse_offer_page(r3.text)
                print("instant / cashback offers:")
                for x in cards["full"]:
                    print(f"   {x['bank']:<34} save {T.fmt_inr(x['saving'])} ({x['kind']})  {x['terms'][:90]}")
                print("No Cost EMI offers (bank's own extra saving):")
                for x in cards["emi"]:
                    print(f"   {x['bank']:<34} {x['tenure']}m x {T.fmt_inr(x['monthly'])}  saving {T.fmt_inr(x['saving'])}  total {T.fmt_inr(x['total'])}")
    except Exception as e:  # noqa: BLE001
        print("httpx part FAILED:", type(e).__name__, e)
    finally:
        await eng.http.aclose()

    # ---------------------------------------------------------------- summary
    print("\n=== SUMMARY ===")
    api = summary.get("api") or {}
    price = aod.get("price") or api.get("price")
    print(f"title (API)   : {api.get('title')}")
    print(f"title (page)  : {aod.get('title')}")
    print(f"stock         : API = {('IN STOCK' if api.get('in_stock') else 'out of stock / no offer') if api else 'n/a'} | page = {'IN STOCK' if aod.get('in_stock') else 'out of stock / no offer'}")
    print(f"price         : API = {H.money(api.get('price'))} | page = {H.money(aod.get('price'))} | MRP = {H.money(aod.get('mrp') or api.get('mrp'))}")
    print(f"seller        : page = {aod.get('seller')} ({aod.get('seller_id')}) | API = {api.get('seller')}")
    print(f"link          : {H.product_link(asin)}")
    if price:
        best = T.best_upfront(price, cards, emi)
        print(f"FINAL AMOUNT  : {T.fmt_inr(best['amount'])}  (price {T.fmt_inr(price)}" + (f" - {T.fmt_inr(price - best['amount'])} via {best['how']})" if best["how"] else ", no card offer lowers it)"))
        # every bank's No Cost EMI from the EMI popup (the offers popup does not list every bank)
        plans = [(price - (p.get("discount") or 0.0), bk["bank"], p["tenure"], p["monthly"]) for bk in emi for p in bk["nocost"] if p.get("discount")]
        if plans:
            low = min(x[0] for x in plans)
            tied = sorted({x[1] for x in plans if abs(x[0] - low) < 1})
            print(f"lowest EMI    : blocked on card {T.fmt_inr(low)} | banks at this amount: {', '.join(tied)}")
        mine = [x for x in plans if bank.lower() in x[1].lower()]
        inst = [(price - x["saving"], f"{x['bank']} instant discount") for x in cards["full"] if x["kind"] == "instant" and bank.lower() in x["bank"].lower()]
        opts = [(x[0], f"{x[1]} No Cost EMI {x[2]}M x {T.fmt_inr(x[3])}/m") for x in mine] + inst
        if opts:
            o = min(opts)
            print(f"{bank} only    : {T.fmt_inr(o[0])}  via {o[1]}")
        else:
            print(f"{bank} only    : no {bank} offer on this product")
        for line in T.best_emi_lines(emi, 6, cards, price):
            print("  ", line)
    print("\nRaw files are in:", RAW_DIR)


if __name__ == "__main__":
    asyncio.run(main())
