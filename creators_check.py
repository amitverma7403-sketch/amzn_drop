"""
creators_check.py - why does the Creators API say no?  python3 creators_check.py [account number] [ASIN]
Shows each account as the program reads it (secrets are NEVER printed, only their length), then asks Amazon for a token on every
region and makes one real GetItems call, then a second call asking for every offer field to see whether the API shows coupons. Read-only.
"""
import asyncio
import re
import sys

import httpx

import creators as C
from common import env


def slot_report() -> None:
    print("Slots in .env (secrets are never printed):")
    for n in range(1, C.MAX_ACCOUNTS + 1):
        vals = {k: (env(f"CREATORS_{n}_{k}") or "").strip().strip("\"'") for k in ("ID", "SECRET", "TAG")}
        if n == 1:
            vals["ID"] = vals["ID"] if vals["ID"] and not C._placeholder(vals["ID"]) else (env("CREATORS_CREDENTIAL_ID") or "").strip().strip("\"'")
            vals["SECRET"] = vals["SECRET"] if vals["SECRET"] and not C._placeholder(vals["SECRET"]) else (env("CREATORS_CREDENTIAL_SECRET") or "").strip().strip("\"'")
            vals["TAG"] = vals["TAG"] if vals["TAG"] and not C._placeholder(vals["TAG"]) else (env("CREATORS_PARTNER_TAG") or "").strip().strip("\"'")
        if not any(vals.values()):
            if n <= 3:
                print(f"  slot {n}: not set")
            continue
        bad = [k for k, v in vals.items() if C._placeholder(v)]
        state = "READY" if not bad else "NOT USED - " + ", ".join(bad) + " empty or placeholder"
        print(f"  slot {n}: ID {len(vals['ID'])} chars, SECRET {len(vals['SECRET'])} chars, TAG '{vals['TAG']}'  -> {state}")
    print()


async def main() -> None:
    slot_report()
    accs = C.load_accounts()
    args = sys.argv[1:]
    only = next((int(x) for x in args if x.isdigit() and len(x) <= 2), 0)          # a small number = which account
    asin = next((x for x in args if re.fullmatch(r"[A-Z0-9]{10}", x.upper())), "B0GL867NV5").upper()
    if only:
        accs = [a for a in accs if a.n == only]
    if only and not accs:
        print(f"Account {only} is not set up (see the slot list above), so there is nothing to test. Add it in the dashboard: API & limit -> Add or change an account.")
        return
    if not accs:
        print("No usable account. CREATORS_1_ID / _SECRET / _TAG must all be filled (not empty, not ...).")
        for n in range(1, C.MAX_ACCOUNTS + 1):
            if env(f"CREATORS_{n}_ID") or env(f"CREATORS_{n}_SECRET") or env(f"CREATORS_{n}_TAG"):
                print(f"  slot {n}: ID {len(env(f'CREATORS_{n}_ID'))} chars, SECRET {len(env(f'CREATORS_{n}_SECRET'))} chars, TAG '{env(f'CREATORS_{n}_TAG')}'")
        return
    async with httpx.AsyncClient(timeout=30) as http:
        for a in accs:
            raw_id = env(f"CREATORS_{a.n}_ID")
            print(f"\n=== account {a.n}  tag={a.tag}  version={a.version}  marketplace={a.marketplace}")
            print(f"    ID     : {a.cid[:14]}...{a.cid[-4:]}  ({len(a.cid)} chars){'  <- had quotes/spaces around it, cleaned' if raw_id != a.cid else ''}")
            print(f"    SECRET : {len(a.secret)} chars, starts '{a.secret[:8]}'")
            if not a.cid.startswith("amzn1."):
                print("    note   : a Login-with-Amazon (v3.x) credential id starts with 'amzn1.application-oa2-client.' - this one does not (old v2.x?)")
            if env("CREATORS_TOKEN_URL") or env(f"CREATORS_{a.n}_TOKEN_URL"):
                print("    note   : CREATORS_TOKEN_URL is set in .env and overrides the region guess")
            ok = None
            for ver, url in C.DEFAULT_TOKEN_URL.items():
                body = {"grant_type": "client_credentials", "client_id": a.cid, "client_secret": a.secret, "scope": "creatorsapi::default"}
                r = await http.post(url, json=body)
                try:
                    j = r.json()
                    short = j.get("error") or ("token received" if "access_token" in j else str(j)[:80])
                except Exception:  # noqa: BLE001
                    short = r.text[:80]
                print(f"    token  : version {ver}  {url.split('/')[2]:22} -> HTTP {r.status_code}  {short}")
                if r.status_code == 200 and "access_token" in r.text and not ok:
                    ok = (ver, url, r.json()["access_token"])
            if not ok:
                body = {"grant_type": "client_credentials", "client_id": a.cid, "client_secret": a.secret, "scope": "creatorsapi/default"}
                r = await http.post("https://creatorsapi.auth.us-east-1.amazoncognito.com/oauth2/token", data=body)
                print(f"    token  : old v2.x style                                  -> HTTP {r.status_code} {r.text[:60]}")
                print("    RESULT : no region accepts this ID + secret. Make a NEW credential in Associates Central (Tools -> Creators API), copy ID and secret again, and keep the version it shows.")
                continue
            ver, url, tok = ok
            print(f"    RESULT : token OK with version {ver}  -> set  CREATORS_{a.n}_VERSION={ver}")
            r = await http.post(C.API_HOST + "/catalog/v1/getItems", headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json", "x-marketplace": a.marketplace},
                                json={"itemIds": [asin], "itemIdType": "ASIN", "resources": ["itemInfo.title", "offersV2.listings.price"], "partnerTag": a.tag, "marketplace": a.marketplace})
            body = r.text
            print(f"    getItems: HTTP {r.status_code}  {re.sub(chr(10), ' ', body[:200])}")
            if r.status_code == 403:
                print("    hint   : 403 = the account is not allowed to use the API yet (needs qualifying sales / approved Associates account), or the tag does not belong to this account")
            # does the API show a clip-coupon ("Apply Rs 2,000 coupon") for this product? Ask for every offer resource and look for coupon / promotion data.
            ALL = ["itemInfo.title", "offersV2.listings.price", "offersV2.listings.dealDetails", "offersV2.listings.availability", "offersV2.listings.condition",
                   "offersV2.listings.isBuyBoxWinner", "offersV2.listings.loyaltyPoints", "offersV2.listings.merchantInfo", "offersV2.listings.type"]
            r2 = await http.post(C.API_HOST + "/catalog/v1/getItems", headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json", "x-marketplace": a.marketplace},
                                 json={"itemIds": [asin], "itemIdType": "ASIN", "resources": ALL, "partnerTag": a.tag, "marketplace": a.marketplace})
            print(f"    coupon test: HTTP {r2.status_code} for {asin}")
            if r2.status_code == 200:
                import json as _j
                data = r2.json()

                def paths(o, pre=""):
                    if isinstance(o, dict):
                        for k, v in o.items():
                            yield from paths(v, pre + "." + k)
                    elif isinstance(o, list):
                        for v in o[:1]:
                            yield from paths(v, pre + "[]")
                    else:
                        yield pre
                ps = sorted(set(paths(data)))
                print("    fields the API returned for this product:")
                for x in ps:
                    print("      " + x)
                hit = re.findall(r'"[^"]*(?:coupon|promo|voucher|clip)[^"]*"', r2.text, re.I)
                print("    COUPON DATA IN THE API ANSWER: " + ("YES -> " + ", ".join(sorted(set(hit))[:8]) if hit else "NO - the API does not show this product's coupon. Coupons are only read from the product page (COUPON_TIERS / COUPON_EVERY_MINUTES)."))
            else:
                print("    " + re.sub(chr(10), " ", r2.text[:200]))


asyncio.run(main())
