"""
hybrid_test.py - one-command check of the "hybrid" idea:

  PART 1  price + title  <- Amazon Creators API (official, many products per call)
  PART 2  HDFC offers    <- the normal httpx calls of this tracker (all-offers + payment-offers popup)

It only READS and PRINTS. It does not touch amazon.db, does not send Telegram messages.

  python3 hybrid_test.py                      # takes 5 products from amazon.db
  python3 hybrid_test.py --n 10
  python3 hybrid_test.py --asins B0CT7J1J3J,B0GRG8SKTT
  python3 hybrid_test.py --api-only           # test just the API (no scraping at all)
  python3 hybrid_test.py --offers-only        # test just the HDFC offer scraping (no API keys needed)
  python3 hybrid_test.py --bank ICICI         # another bank instead of HDFC

.env lines used by PART 1 (create the credentials in Associates Central > Tools > Creators API):
  CREATORS_CREDENTIAL_ID=...
  CREATORS_CREDENTIAL_SECRET=...
  CREATORS_PARTNER_TAG=yourtag-21
  CREATORS_VERSION=3.2                  # shown next to the credential (India = EU region: 3.2, or 2.2 for older credentials)
  CREATORS_TOKEN_URL=                   # optional: copy it from the docs page "Using cURL > Regional Endpoints" if the default fails
  CREATORS_MARKETPLACE=www.amazon.in    # default
"""
import argparse
import asyncio
import json
import os
import sqlite3
import sys
import time
from typing import Any, Dict, List, Optional

import httpx

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tracker as T                      # noqa: E402  (also loads .env)
from common import env                   # noqa: E402

API_HOST = "https://creatorsapi.amazon"
# default token endpoints for the v3.x credentials (Login with Amazon, one per region). Override with CREATORS_TOKEN_URL.
DEFAULT_TOKEN_URL = {"3.1": "https://api.amazon.com/auth/o2/token",
                     "3.2": "https://api.amazon.co.uk/auth/o2/token",
                     "3.3": "https://api.amazon.co.jp/auth/o2/token"}
RESOURCES = ["itemInfo.title", "offersV2.listings.price", "offersV2.listings.availability",
             "offersV2.listings.isBuyBoxWinner", "offersV2.listings.dealDetails"]


def ci_get(d: Any, *path: str) -> Any:
    """Walk a JSON object by key names, ignoring upper/lower case (the docs show camelCase, older docs PascalCase)."""
    for key in path:
        if not isinstance(d, dict):
            return None
        hit = next((v for k, v in d.items() if k.lower() == key.lower()), None)
        d = hit
    return d


class CreatorsClient:
    def __init__(self, transport: Optional[httpx.AsyncBaseTransport] = None):
        self.cid = env("CREATORS_CREDENTIAL_ID")
        self.secret = env("CREATORS_CREDENTIAL_SECRET")
        self.tag = env("CREATORS_PARTNER_TAG")
        self.version = env("CREATORS_VERSION", "3.2")
        self.marketplace = env("CREATORS_MARKETPLACE", "www.amazon.in")
        self.token_url = env("CREATORS_TOKEN_URL") or DEFAULT_TOKEN_URL.get(self.version, "")
        self.http = httpx.AsyncClient(timeout=30, transport=transport)
        self._token: Optional[str] = None
        self._token_until = 0.0

    def configured(self) -> List[str]:
        missing = [n for n, v in (("CREATORS_CREDENTIAL_ID", self.cid), ("CREATORS_CREDENTIAL_SECRET", self.secret),
                                  ("CREATORS_PARTNER_TAG", self.tag)) if not v]
        if not self.token_url:
            missing.append("CREATORS_TOKEN_URL (needed for credential version " + self.version + ")")
        return missing

    async def token(self) -> str:
        if self._token and time.time() < self._token_until - 60:
            return self._token          # tokens last 1 hour - never ask for one per request (the token endpoint is rate-limited)
        v3 = self.version.startswith("3")
        scope = "creatorsapi::default" if v3 else "creatorsapi/default"
        body = {"grant_type": "client_credentials", "client_id": self.cid, "client_secret": self.secret, "scope": scope}
        attempts = [("json", dict(json=body))] if v3 else []
        attempts.append(("form", dict(data=body)))
        last = ""
        for name, kw in attempts:
            r = await self.http.post(self.token_url, **kw)
            if r.status_code == 200 and "access_token" in r.text:
                j = r.json()
                self._token = j["access_token"]
                self._token_until = time.time() + float(j.get("expires_in", 3600))
                return self._token
            last = f"{name} body -> HTTP {r.status_code}: {r.text[:300]}"
        raise RuntimeError("could not get an access token. " + last)

    async def get_items(self, asins: List[str], resources: Optional[List[str]] = None) -> Dict[str, Any]:
        tok = await self.token()
        auth = f"Bearer {tok}" + ("" if self.version.startswith("3") else f", Version {self.version}")
        payload = {"itemIds": asins[:10], "itemIdType": "ASIN", "resources": resources or RESOURCES,
                   "partnerTag": self.tag, "marketplace": self.marketplace}
        r = await self.http.post(API_HOST + "/catalog/v1/getItems", json=payload,
                                 headers={"Authorization": auth, "Content-Type": "application/json", "x-marketplace": self.marketplace})
        if r.status_code != 200:
            raise RuntimeError(f"getItems HTTP {r.status_code}: {r.text[:500]}")
        return r.json()

    async def close(self) -> None:
        await self.http.aclose()


def parse_items(resp: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """-> {asin: {title, price, mrp, available, deal}}  (None where the API did not send a field)"""
    items = ci_get(resp, "itemsResult", "items")
    if not isinstance(items, list):
        items = []
    out: Dict[str, Dict[str, Any]] = {}
    for it in items:
        asin = ci_get(it, "asin")
        if not asin:
            continue
        title = ci_get(it, "itemInfo", "title", "displayValue")
        listings = ci_get(it, "offersV2", "listings") or []
        best = next((l for l in listings if ci_get(l, "isBuyBoxWinner")), listings[0] if listings else None)
        price = mrp = None
        if best:
            amt = ci_get(best, "price", "money", "amount")
            price = float(amt) if amt is not None else None
            mamt = ci_get(best, "price", "savingBasis", "money", "amount")
            mrp = float(mamt) if mamt is not None else None
        av_type = ci_get(best, "availability", "type") if best else None
        av_max = ci_get(best, "availability", "maxOrderQuantity") if best else None
        # no offer listing at all = nobody sells it right now; otherwise trust the availability type the API sends
        in_stock = bool(best) and price is not None and not any(w in str(av_type or "").upper() for w in ("OUT", "UNAVAIL"))
        out[asin] = {"title": title, "price": price, "mrp": mrp, "av_type": av_type, "av_max": av_max, "in_stock": in_stock,
                     "deal": bool(ci_get(best, "dealDetails")) if best else False}
    return out


def pick_asins(args: argparse.Namespace) -> List[str]:
    if args.asins:
        return [a.strip() for a in args.asins.split(",") if a.strip()]
    if os.path.exists(T.DB_PATH):
        db = sqlite3.connect(T.DB_PATH)
        rows = db.execute("SELECT asin FROM products WHERE price IS NOT NULL AND fails=0 ORDER BY RANDOM() LIMIT ?", (args.n,)).fetchall()
        db.close()
        if rows:
            return [r[0] for r in rows]
    return []


def money(v: Optional[float]) -> str:
    return "-" if v is None else "Rs " + format(int(round(v)), ",")


async def part_api(asins: List[str], client: Optional[CreatorsClient] = None) -> Dict[str, Dict[str, Any]]:
    print("\n=== PART 1: Creators API (price + title) ===")
    c = client or CreatorsClient()
    miss = c.configured()
    if miss:
        print("SKIPPED - add these to .env:", ", ".join(miss))
        return {}
    try:
        t0 = time.time()
        resp = await c.get_items(asins)
        got = parse_items(resp)
        ms = (time.time() - t0) * 1000
    except Exception as e:  # noqa: BLE001
        print("FAIL -", e)
        print("Hints: HTTP 401/403 = wrong credential/secret/version, or no API access yet (Amazon asks for recent qualifying sales);"
              " token error = copy the token endpoint from the docs page 'Using cURL > Regional Endpoints' into CREATORS_TOKEN_URL;"
              " HTTP 429 = over the 1 request/second or daily limit.")
        return {}
    finally:
        if client is None:
            await c.close()
    errs = ci_get(resp, "errors")
    print(f"one call for {len(asins)} products took {ms:.0f} ms, returned {len(got)} items" + (f", {len(errs)} error(s): {json.dumps(errs)[:300]}" if errs else ""))
    for a in asins:
        g = got.get(a)
        if not g:
            print(f"  {a}  NOT RETURNED")
            continue
        stock = ("IN STOCK" if g["in_stock"] else "NO OFFER / out of stock") + (f" ({g['av_type']}, max {g['av_max']})" if g["av_type"] else "")
        print(f"  {a}  price {money(g['price']):>10}  mrp {money(g['mrp']):>10}  {stock}  {('deal ' if g['deal'] else '')}{(g['title'] or '')[:50]}")
    ok = sum(1 for g in got.values() if g["price"] is not None)
    print(("PASS" if ok else "FAIL") + f" - {ok} of {len(asins)} products came back with a price")
    return got


async def part_offers(asins: List[str], bank: str, api: Dict[str, Dict[str, Any]], eng: Optional[T.Engine] = None, pause: float = 2.0) -> None:
    print(f"\n=== PART 2: {bank} offers via httpx (all-offers page + payment-offers popup) ===")
    own = eng is None
    if own:
        eng = T.Engine(T.Store(":memory:"))
    good = refused = 0
    for a in asins:
        try:
            r = await eng.fetch_aod(a)
            why = T.block_reason(r.status_code, r.text)
            if why:
                refused += 1
                print(f"  {a}  BLOCKED on the all-offers call: {why}")
                continue
            aod = T.parse_aod(r.text)
            if not aod.get("listing_id"):
                g = api.get(a)
                says = "" if not g else ("  | API says: " + ("IN STOCK (page and API DISAGREE)" if g["in_stock"] else "no offer / out of stock (agrees)"))
                print(f"  {a}  no buy-box offer on the page (out of stock?) - price on page: {money(aod.get('price'))}{says}")
                good += 1 if g and not g["in_stock"] else 0
                continue
            r2 = await eng.fetch_offers(a, aod["listing_id"])
            why2 = T.block_reason(r2.status_code, r2.text)
            if why2 and why2 != "empty 200 response":
                refused += 1
                print(f"  {a}  BLOCKED on the offers popup: {why2}")
                continue
            cards = T.parse_offer_page(r2.text)
        except Exception as e:  # noqa: BLE001
            refused += 1
            print(f"  {a}  ERROR {type(e).__name__}: {e}")
            continue
        good += 1
        hits = [f"{c['bank']}: save {money(c['saving'])} ({c['kind']})" for c in cards["full"] if bank.lower() in c["bank"].lower()]
        hits += [f"{e['bank']}: No Cost EMI {e['tenure']}m, save {money(e['saving'])}" for e in cards["emi"] if bank.lower() in e["bank"].lower()]
        page_price = aod.get("price")
        api_price = (api.get(a) or {}).get("price")
        cmp_txt = ""
        g = api.get(a)
        if g and not g["in_stock"]:
            cmp_txt = "  | STOCK DIFFERS: API says out of stock, page has an offer"
        elif api_price is not None and page_price is not None:
            cmp_txt = "  | API price == page price" if abs(api_price - page_price) < 1 else f"  | PRICE DIFFERS: API {money(api_price)} vs page {money(page_price)}"
        print(f"  {a}  page price {money(page_price)}{cmp_txt}")
        print("      " + ("; ".join(hits) if hits else f"no {bank} offer on this product") + f"   (all banks: {len(cards['full'])} instant/cashback, {len(cards['emi'])} EMI rows)")
        names = sorted({c["bank"] for c in cards["full"]} | {e["bank"] for e in cards["emi"]})
        if names:
            print("      banks seen on this product: " + "; ".join(names))
        await asyncio.sleep(pause)
    print(("PASS" if good else "FAIL") + f" - {good} of {len(asins)} products read, {refused} refused")
    if own:
        await eng.http.aclose()


async def main() -> None:
    ap = argparse.ArgumentParser(description="test Creators API (price/title) + httpx (bank offers)")
    ap.add_argument("--asins", help="comma separated ASINs (default: random products from amazon.db)")
    ap.add_argument("--n", type=int, default=5)
    ap.add_argument("--bank", default="HDFC")
    ap.add_argument("--api-only", action="store_true")
    ap.add_argument("--offers-only", action="store_true")
    args = ap.parse_args()
    asins = pick_asins(args)
    if not asins:
        print("No products: pass --asins B0XXXXXXXX,B0YYYYYYYY (amazon.db is empty or missing).")
        return
    print("testing", len(asins), "products:", ", ".join(asins))
    api: Dict[str, Dict[str, Any]] = {}
    if not args.offers_only:
        api = await part_api(asins)
    if not args.api_only:
        await part_offers(asins, args.bank, api)
    print("\nHow to read it: PART 1 PASS + PART 2 PASS = the hybrid works. API price should match the page price"
          " (small differences are normal when a deal is running).")


if __name__ == "__main__":
    asyncio.run(main())
