"""
creators.py - Amazon Creators API client (price / title / stock for up to 10 ASINs per call) with several accounts.

Accounts are read from .env (up to 5):
    CREATORS_1_ID=...          CREATORS_1_SECRET=...        CREATORS_1_TAG=teamamit-21     CREATORS_1_VERSION=3.2
    CREATORS_2_ID=...          ... (same names with 2, 3, 4, 5)
    CREATORS_TOKEN_URL=        # optional, same for all accounts unless CREATORS_2_TOKEN_URL etc. is set
    CREATORS_MARKETPLACE=www.amazon.in
The old single-account names (CREATORS_CREDENTIAL_ID / _SECRET / CREATORS_PARTNER_TAG) still work as account 1.

Each account is asked at most once per CREATORS_MIN_GAP seconds (default 1.1 = the starting limit of 1 request/second);
the calls are spread over the accounts in turn. An account that answers 429 rests for a minute, one that answers 401/403
(or cannot get a token) rests for 30 minutes - the next account takes over.

LINKS: product_link() ALWAYS uses ONE tag for every product, whatever account fetched the data:
    AMAZON_TAG=teamamit-21     (the same setting the tracker already uses for its alert links)
"""
import asyncio
import collections
import datetime
import time
from typing import Any, Dict, List, Optional

import httpx

from common import IST, env, env_f, log

BASE = "https://www.amazon.in"
API_HOST = "https://creatorsapi.amazon"
DEFAULT_TOKEN_URL = {"3.1": "https://api.amazon.com/auth/o2/token",
                     "3.2": "https://api.amazon.co.uk/auth/o2/token",
                     "3.3": "https://api.amazon.co.jp/auth/o2/token"}
RESOURCES = ["itemInfo.title", "offersV2.listings.price", "offersV2.listings.availability",
             "offersV2.listings.isBuyBoxWinner", "offersV2.listings.dealDetails"]
SEARCH_RESOURCES = ["itemInfo.title", "offersV2.listings.price", "offersV2.listings.isBuyBoxWinner", "offersV2.listings.availability"]
MAX_ACCOUNTS = 10


class NoResults(Exception):
    """SearchItems found nothing (more) for this search."""


def ci_get(d: Any, *path: str) -> Any:
    """Walk a JSON object by key names, ignoring upper/lower case (docs show camelCase, older docs PascalCase)."""
    for key in path:
        if not isinstance(d, dict):
            return None
        d = next((v for k, v in d.items() if k.lower() == key.lower()), None)
    return d


def money(v: Optional[float]) -> str:
    return "-" if v is None else "Rs " + format(int(round(v)), ",")


class Account:
    def __init__(self, n: int, cid: str, secret: str, tag: str, version: str, token_url: str, marketplace: str):
        self.n, self.cid, self.secret, self.tag = n, cid, secret, tag
        self.version, self.token_url, self.marketplace = version, token_url, marketplace
        self.token: Optional[str] = None
        self.token_until = 0.0
        self.rest_until = 0.0
        self.last_call = 0.0
        self.calls = 0
        self.ok = 0
        self.r429 = 0
        self.fails = 0
        self.day = ""
        self.calls_today = 0
        self.r429_today = 0
        self.consec429 = 0           # 429 answers in a row
        self.probation = False       # stopped for 30 min after repeated 429s: the first answer after the stop decides (one more 429 = another 30 min)
        self.paused = False          # paused from the dashboard (CREATORS_n_PAUSED=on in .env): kept, but never used

    def label(self) -> str:
        return f"account {self.n} ({self.tag})"


def day_info(now: Optional[float] = None) -> Any:
    """The quota day, in Indian time: (day label, seconds since the day began, epoch when it ends). It begins at CREATORS_RESET_AT (default 00:00 IST).
    The server's own time zone is NOT used (a German server would otherwise start the day at 04:30 IST)."""
    now = now or time.time()
    dt = datetime.datetime.fromtimestamp(now, IST)
    try:
        hh, mm = (int(x) for x in env("CREATORS_RESET_AT", "00:00").split(":"))
    except ValueError:
        hh, mm = 0, 0
    start = dt.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if start > dt:
        start -= datetime.timedelta(days=1)
    return start.strftime("%Y-%m-%d"), (dt - start).total_seconds(), (start + datetime.timedelta(days=1)).timestamp()


def _placeholder(v: str) -> bool:
    v = (v or "").strip().lower()
    return v in ("", "...", "xxx", "yourtag-21", "your_id", "your_secret", "changeme") or set(v) <= set(".x*-_ ")


def load_accounts() -> List[Account]:
    out: List[Account] = []
    default_ver = env("CREATORS_VERSION", "3.2")
    default_mp = env("CREATORS_MARKETPLACE", "www.amazon.in")
    for n in range(1, MAX_ACCOUNTS + 1):
        clean = lambda v: (v or "").strip().strip("\"'").strip()      # noqa: E731  (a value pasted with quotes or a trailing space still works)
        cid, sec, tag = clean(env(f"CREATORS_{n}_ID")), clean(env(f"CREATORS_{n}_SECRET")), clean(env(f"CREATORS_{n}_TAG"))
        if n == 1:       # old single-account names
            old = lambda k: clean(env(k))      # noqa: E731
            cid = cid if cid and not _placeholder(cid) else old("CREATORS_CREDENTIAL_ID")       # a "..." in the new name must not hide the real value in the old one
            sec = sec if sec and not _placeholder(sec) else old("CREATORS_CREDENTIAL_SECRET")
            tag = tag if tag and not _placeholder(tag) else old("CREATORS_PARTNER_TAG")
        if not (cid and sec and tag) or any(_placeholder(x) for x in (cid, sec, tag)):
            if cid or sec or tag:
                bad = [k for k, v in (("ID", cid), ("SECRET", sec), ("TAG", tag)) if _placeholder(v)]
                log(f"[creators] account {n} skipped: CREATORS_{n}_{' / _'.join(bad)} is empty or a placeholder (such as ...) - the other fields of it are filled")
            continue
        ver = (env(f"CREATORS_{n}_VERSION") or default_ver or "3.2").strip()
        if not ver[:1].isdigit():
            ver = "3.2"
        url = env(f"CREATORS_{n}_TOKEN_URL") or env("CREATORS_TOKEN_URL") or DEFAULT_TOKEN_URL.get(ver, "")
        acc = Account(n, cid, sec, tag, ver, url, env(f"CREATORS_{n}_MARKETPLACE", default_mp))
        acc.paused = env(f"CREATORS_{n}_PAUSED").strip().lower() in ("on", "1", "yes", "true")
        out.append(acc)
    return out


def link_tag() -> str:
    """The ONE affiliate tag used in every link."""
    accs = load_accounts()
    return env("AMAZON_TAG") or env("CREATORS_LINK_TAG") or (accs[0].tag if accs else "")


def product_link(asin: str) -> str:
    t = link_tag()
    return f"{BASE}/dp/{asin}" + (f"?tag={t}" if t else "")


class CreatorsClient:
    def __init__(self, transport: Optional[httpx.AsyncBaseTransport] = None):
        self.http = httpx.AsyncClient(timeout=30, transport=transport)
        self.accounts = load_accounts()
        self.min_gap = env_f("CREATORS_MIN_GAP", 1.2)
        self.last_account: Optional[Account] = None
        self._rr = 0
        self._lock = asyncio.Lock()
        self._recent: "collections.deque[float]" = collections.deque(maxlen=5000)

    def reload(self) -> int:
        """Re-read CREATORS_1..10_* from the environment (after the dashboard changed .env). Unchanged accounts keep their token and counters."""
        old = {a.n: a for a in self.accounts}
        merged = []
        for a in load_accounts():
            o = old.get(a.n)
            same = o is not None and (o.cid, o.secret, o.tag, o.version, o.token_url, o.marketplace) == (a.cid, a.secret, a.tag, a.version, a.token_url, a.marketplace)
            if same:
                o.paused = a.paused
            merged.append(o if same else a)
        self.accounts = merged
        return len(merged)

    def _count(self, a: Account, code: int) -> None:
        a.calls += 1
        today = day_info()[0]
        if a.day != today:
            a.day, a.calls_today, a.r429_today = today, 0, 0
        a.calls_today += 1
        if code == 200:
            a.ok += 1
        elif code == 429:
            a.r429 += 1
            a.r429_today += 1
        self._recent.append(time.time())

    def ready(self) -> bool:
        """At least one account that is not paused and not resting right now."""
        now = time.time()
        return any(a.rest_until <= now for a in self.active())

    def next_ready_at(self) -> float:
        act = self.active()
        return min((a.rest_until for a in act), default=0.0)

    def active(self) -> List[Account]:
        return [a for a in self.accounts if not a.paused]

    def daily_cap(self) -> float:
        """Calls per day we allow ourselves (Amazon: 8,640 a day per account at the start; raise CREATORS_DAILY_CAP when Amazon raised yours). 95% of it."""
        live = len(self.active())
        return live * env_f("CREATORS_DAILY_CAP", 8640) * 0.95

    def used_today(self) -> int:
        today = day_info()[0]
        return sum(a.calls_today for a in self.accounts if a.day == today)

    def quota(self) -> Dict[str, Any]:
        """Today's quota in numbers: used / left / percent, and when it would be used up at the pace of the last 15 minutes."""
        now = time.time()
        cap = int(len(self.active()) * env_f("CREATORS_DAILY_CAP", 8640))
        used = self.used_today()
        day_end = day_info(now)[2]
        recent = sum(1 for t in self._recent if t >= now - 900)
        per_s = recent / 900.0
        left = max(0, cap - used)
        exhaust = now + left / per_s if per_s > 0 and left > 0 else None
        proj = used + per_s * max(0.0, day_end - now)
        return {"cap_each": int(env_f("CREATORS_DAILY_CAP", 8640)), "gap": self.min_gap, "projected": int(proj), "projected_pct": round(proj / cap * 100, 1) if cap else 0.0, "exhaust_any": exhaust,"cap": cap, "used": used, "left": left, "pct": round(used / cap * 100, 1) if cap else 0.0, "per_min": round(per_s * 60, 1),
                "exhaust_at": exhaust if exhaust and exhaust < day_end else None, "day_end": day_end, "exhausted": bool(cap and left == 0)}

    def budget_wait(self) -> float:
        """0 if we are within today's budget, else the seconds until the day has 'caught up' with what was used. The budget is spread over the
        whole day (plus a small reserve for bursts) so the quota is not gone by noon."""
        cap = self.daily_cap()
        if cap <= 0 or env("CREATORS_PACING", "off").lower() not in ("on", "1", "yes", "true"):
            return 0.0              # default: no self-imposed daily brake - only repeated 429s stop an account (get_items)
        elapsed = day_info()[1]
        allowed = cap * elapsed / 86400 + min(500.0, cap * 0.05)
        used = self.used_today()
        return 0.0 if used < allowed else (used - allowed) / cap * 86400 + 1

    def save_state(self) -> Dict[str, Any]:
        today = day_info()[0]
        return {"day": today, "calls": {str(a.n): a.calls_today for a in self.accounts if a.day == today}}

    def load_state(self, st: Dict[str, Any]) -> None:
        """After a restart the day's counters continue instead of starting from 0."""
        today = day_info()[0]
        if not st or st.get("day") != today:
            return
        for a in self.accounts:
            n = int((st.get("calls") or {}).get(str(a.n), 0))
            if n > a.calls_today or a.day != today:
                a.day, a.calls_today = today, n

    def rate60(self) -> float:
        """API calls per second over the last minute (what this program really used)."""
        now = time.time()
        return round(sum(1 for t in self._recent if t >= now - 60) / 60.0, 2)

    def stats(self) -> List[Dict[str, Any]]:
        now = time.time()
        return [{"n": a.n, "tag": a.tag, "id_tail": a.cid[-4:], "paused": a.paused, "marketplace": a.marketplace, "version": a.version, "calls": a.calls, "ok": a.ok, "r429": a.r429, "cap": int(env_f("CREATORS_DAILY_CAP", 8640)), "calls_today": a.calls_today if a.day == day_info()[0] else 0,
                 "r429_today": a.r429_today if a.day == day_info()[0] else 0, "resting_s": max(0, int(a.rest_until - now)), "stopped": bool(a.probation and a.rest_until > now), "retry_at": a.rest_until if a.rest_until > now else 0, "fails": a.fails} for a in self.accounts]

    async def probe(self, a: Account, asin: str, max_tps: int = 10, seconds: int = 2) -> Dict[str, Any]:
        """Measure what this account may send per second RIGHT NOW: for r = 1, 2, 3 ... send r requests every second for `seconds` seconds.
        The highest r that gets no 429 is the sustained limit (the daily quota is 8,640 x that). Stops at the first 429 to save calls."""
        out: Dict[str, Any] = {"at": time.time(), "tps": 0, "tpd_est": 0, "calls": 0, "steps": [], "capped": False}
        try:
            tok = await self._token(a)
        except PermissionError as e:
            out["error"] = str(e)[:300]
            return out
        auth = f"Bearer {tok}" + ("" if a.version.startswith("3") else f", Version {a.version}")
        payload = {"itemIds": [asin], "itemIdType": "ASIN", "resources": ["itemInfo.title"], "partnerTag": a.tag, "marketplace": a.marketplace}
        headers = {"Authorization": auth, "Content-Type": "application/json", "x-marketplace": a.marketplace}

        async def one(delay: float) -> int:
            await asyncio.sleep(delay)
            try:
                r = await self.http.post(API_HOST + "/catalog/v1/getItems", json=payload, headers=headers)
            except Exception:  # noqa: BLE001
                return 0
            self._count(a, r.status_code)
            return r.status_code

        await asyncio.sleep(max(0.0, a.last_call + self.min_gap - time.time()))
        for rate in range(1, max_tps + 1):
            codes = await asyncio.gather(*(one(i / rate) for i in range(rate * seconds)))
            out["calls"] += len(codes)
            a.last_call = time.time()
            tally = dict(collections.Counter(codes))
            out["steps"].append({"per_second": rate, "codes": tally})
            if all(c == 200 for c in codes):
                out["tps"] = rate
                await asyncio.sleep(1.2)
                continue
            if 429 not in tally:
                out["error"] = f"HTTP {sorted(tally)} at {rate}/s - not a rate limit (check the credentials or access)"
            break
        out["capped"] = out["tps"] >= max_tps
        out["tpd_est"] = out["tps"] * 8640
        return out

    def configured(self) -> List[str]:
        if not self.accounts:
            return ["CREATORS_1_ID", "CREATORS_1_SECRET", "CREATORS_1_TAG"]
        return [f"CREATORS_TOKEN_URL (needed for credential version {a.version}, account {a.n})" for a in self.accounts if not a.token_url]

    async def _token(self, a: Account) -> str:
        if a.token and time.time() < a.token_until - 60:
            return a.token          # tokens last 1 hour - never ask for one per request (the token endpoint is rate-limited)
        v3 = a.version.startswith("3")
        body = {"grant_type": "client_credentials", "client_id": a.cid, "client_secret": a.secret,
                "scope": "creatorsapi::default" if v3 else "creatorsapi/default"}
        v2body = dict(body, scope="creatorsapi/default")
        # the credential version decides the order; the other style is still tried, so a wrong version number in .env cannot lock the account out
        attempts = [("json", dict(json=body)), ("form", dict(data=v2body))] if v3 else [("form", dict(data=v2body)), ("json", dict(json=body))]
        custom = bool(env(f"CREATORS_{a.n}_TOKEN_URL") or env("CREATORS_TOKEN_URL"))
        urls = [a.token_url] if custom else [a.token_url] + [u for u in DEFAULT_TOKEN_URL.values() if u != a.token_url]
        last = []
        for ui, url in enumerate(urls):
            if not url:
                continue
            host = url.split("/")[2]
            for name, kw in (attempts if ui == 0 else [("json", dict(json=body))]):
                try:
                    r = await self.http.post(url, **kw)
                except httpx.HTTPError as e:
                    last.append(f"{host} {name}: {type(e).__name__}")
                    continue
                if r.status_code == 200 and "access_token" in r.text:
                    j = r.json()
                    if url != a.token_url:      # the credential belongs to another region than CREATORS_n_VERSION said - remember it
                        ver = next((v for v, u in DEFAULT_TOKEN_URL.items() if u == url), a.version)
                        log(f"[creators] {a.label()}: the token worked on {host} (version {ver}), not on {a.token_url.split('/')[2] if a.token_url else '-'} - using that from now on")
                        a.token_url, a.version = url, ver
                    a.token, a.token_until = j["access_token"], time.time() + float(j.get("expires_in", 3600))
                    return a.token
                try:
                    err = (r.json().get("error") or "")[:40]
                except Exception:  # noqa: BLE001
                    err = r.text[:60]
                last.append(f"{host} {name}: HTTP {r.status_code} {err}")
        raise PermissionError(f"could not get an access token (id {a.cid[:14]}..{a.cid[-4:]} length {len(a.cid)}, secret length {len(a.secret)}). Tried: " + "; ".join(last)
                              + ". 'invalid_client' on every region = the ID/secret pair is wrong or was regenerated; copy both again from Associates Central -> Creators API")

    async def _pick(self) -> Optional[Account]:
        """Next account that is not resting; waits until its 1-request-per-gap slot is free."""
        async with self._lock:
            now = time.time()
            live = [a for a in self.accounts if a.rest_until <= now and not a.paused]
            if not live:
                return None
            live.sort(key=lambda a: (a.last_call, a.n))      # the account that has waited longest goes first
            a = live[0]
            wait = a.last_call + self.min_gap - now
            a.last_call = max(now, a.last_call + self.min_gap)
            self._rr += 1
        if wait > 0:
            await asyncio.sleep(wait)
        return a

    async def get_items(self, asins: List[str], resources: Optional[List[str]] = None, used: Optional[List[int]] = None) -> Dict[str, Any]:
        return await self._request("getItems", {"itemIds": asins[:10], "itemIdType": "ASIN", "resources": resources or RESOURCES}, used)

    async def search_items(self, keywords: str, page: int = 1, min_price: Optional[int] = None, max_price: Optional[int] = None,
                           sort_by: Optional[str] = None, search_index: Optional[str] = None, browse_node: Optional[str] = None,
                           used: Optional[List[int]] = None) -> Dict[str, Any]:
        """SearchItems: 10 products per call, ItemPage 1..10. Prices are in the smallest unit (paise), like the docs say.
        Raises NoResults when Amazon has nothing more for this search (HTTP 404 ResourceNotFound)."""
        body: Dict[str, Any] = {"keywords": keywords, "itemCount": 10, "itemPage": max(1, min(10, int(page))), "resources": SEARCH_RESOURCES}
        if min_price:
            body["minPrice"] = int(min_price)
        if max_price:
            body["maxPrice"] = int(max_price)
        if sort_by:
            body["sortBy"] = sort_by
        if search_index:
            body["searchIndex"] = search_index
        if browse_node:
            body["browseNodeId"] = str(browse_node)
        return await self._request("searchItems", body, used)

    async def _request(self, op: str, body: Dict[str, Any], used: Optional[List[int]] = None) -> Dict[str, Any]:
        errors: List[str] = []
        for _ in range(len(self.accounts) + 1):
            a = await self._pick()
            if a is None:
                raise RuntimeError("every Creators API account is resting: " + ("; ".join(errors) or "no account configured"))
            try:
                tok = await self._token(a)
            except PermissionError as e:
                a.rest_until, a.fails = time.time() + 1800, a.fails + 1
                errors.append(f"{a.label()}: {e}")
                log(f"[creators] {a.label()} resting 30 min: {e}")
                continue
            auth = f"Bearer {tok}" + ("" if a.version.startswith("3") else f", Version {a.version}")
            payload = dict(body, partnerTag=a.tag, marketplace=a.marketplace)
            r = await self.http.post(API_HOST + "/catalog/v1/" + op, json=payload,
                                     headers={"Authorization": auth, "Content-Type": "application/json", "x-marketplace": a.marketplace})
            self._count(a, r.status_code)
            if r.status_code == 200:
                a.consec429, a.probation = 0, False
                self.last_account = a
                if used is not None:
                    used.append(a.n)
                return r.json()
            msg = f"{a.label()}: HTTP {r.status_code}: {r.text[:300]}"
            if r.status_code == 429:
                a.consec429 += 1
                errors.append(msg)
                if a.probation or a.consec429 >= int(env_f("CREATORS_429_STOP", 3)):
                    a.rest_until, a.probation, a.consec429 = time.time() + 1800, True, 0
                    at = datetime.datetime.fromtimestamp(a.rest_until, IST).strftime("%H:%M")
                    log(f"[creators] {a.label()} keeps getting 429 (limit reached) - STOPPED for 30 min, tries again at {at} IST")
                else:
                    a.rest_until = time.time() + 60
                    log(f"[creators] {a.label()} got 429 ({a.consec429} in a row) - resting 1 min, next account takes over")
                continue
            if r.status_code in (401, 403):
                a.rest_until, a.fails = time.time() + 1800, a.fails + 1
                errors.append(msg)
                log(f"[creators] {a.label()} refused ({r.status_code}) - resting 30 min")
                continue
            if op == "searchItems" and r.status_code == 404:
                a.consec429, a.probation = 0, False
                raise NoResults(r.text[:120])
            raise RuntimeError(op + " " + msg)       # 400 etc.: the request itself is wrong, another account would say the same
        raise RuntimeError("no account could answer: " + "; ".join(errors))

    async def close(self) -> None:
        await self.http.aclose()


def parse_items(resp: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """-> {asin: {title, price, mrp, seller, av_type, av_max, in_stock, deal}}  (None where the API did not send a field).
    Works for getItems (itemsResult) and searchItems (searchResult) answers."""
    items = ci_get(resp, "itemsResult", "items") or ci_get(resp, "searchResult", "items")
    out: Dict[str, Dict[str, Any]] = {}
    for it in items if isinstance(items, list) else []:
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
        # no offer listing at all = nobody sells it right now; otherwise trust the availability type the API sends
        in_stock = bool(best) and price is not None and not any(w in str(av_type or "").upper() for w in ("OUT", "UNAVAIL"))
        out[asin] = {"title": title, "price": price, "mrp": mrp, "seller": ci_get(best, "merchantInfo", "name") if best else None,
                     "av_type": av_type, "av_max": ci_get(best, "availability", "maxOrderQuantity") if best else None,
                     "in_stock": in_stock, "deal": bool(ci_get(best, "dealDetails")) if best else False}
    return out
