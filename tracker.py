#!/usr/bin/env python3
"""Amazon.in price / offer / No Cost EMI tracker with Telegram alerts (tracker.py = engine + CLI, categories.py = all categories/prompts, dashboard.py = web UI, common.py = settings + logs).

Commands:
  python tracker.py run                 # tracker + private dashboard (use this in the service)
  python tracker.py add ASIN_OR_URL ... # add products   (also: import products.txt)
  python tracker.py target ASIN 15000   # alert only when upfront price is at/near 15000 (0 clears)
  python tracker.py priority ASIN P0     # P0 hottest (default for products with a target) .. P3 slowest; 'auto' resets
  python tracker.py list
  python tracker.py ratetest ASIN [ASIN ...] [--rates 0.5,1,2,4] [--n 20]   # find the request rate Amazon accepts from your IP/proxy
  python tracker.py discover --category mobiles --from-file page1.har page2.html   # import search pages saved from your browser
  python tracker.py discover --category mobiles [--fresh] [--dry-run] [--limit 5] [--save-html]   # crawl Amazon search & auto-add
  python tracker.py test ASIN [--save-html]   # fetch once and print what was parsed
All settings come from .env (see .env.example).
"""
import argparse, asyncio, hashlib, html as htmllib, json, os, random, re, sqlite3, sys, threading, time, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import collections
from typing import Any, Deque, Dict, List, Optional, Tuple

import httpx

if __name__ == "__main__":      # lets dashboard.py do `import tracker` and get THIS running module, not a second copy
    sys.modules.setdefault("tracker", sys.modules["__main__"])

# --------------------------------------------------------------------------- config
from common import (_load_env, env, env_f, env_set, log, log_exception, log_tail, IST, HERE, LOG_FILE)
from categories import (CAT_DEFS, CATEGORIES, CATEGORY_NAMES, BANDS, BRANDS, GENERIC_BANDS, GROUPS, JUNK, FOR_DEVICE, guess_category, prompts_for)

BASE = "https://www.amazon.in"
DB_PATH = env("DB_PATH", os.path.join(os.path.dirname(os.path.abspath(__file__)), "amazon.db"))
BOT_TOKEN = env("TELEGRAM_BOT_TOKEN")
CHAT_ID = env("TELEGRAM_CHAT_ID")
HANDLE = env("TELEGRAM_HANDLE", "@Amit_tracker")
PROXY_SAVED = env("PROXY_URL") or None
PROXY_ON = env("PROXY_ENABLED", "on").lower() not in ("off", "0", "no", "false")      # dashboard switch: off = every request goes out directly, no proxy
PROXY = PROXY_SAVED if PROXY_ON else None
PROXY_FILE = env("PROXY_FILE", os.path.join(os.path.dirname(os.path.abspath(__file__)), "proxies.txt"))   # one proxy per line: ip:port:user:pass (Webshare "Direct Connection" list) or a full URL
IP_GAP = env_f("IP_GAP_SECONDS", 1.5)                            # minimum time between two requests on the SAME proxy IP
IP_FAIL_LIMIT = int(env_f("IP_FAIL_LIMIT", 3))                   # this many refusals in a row -> that IP rests
IP_COOLDOWN = env_f("IP_COOLDOWN_SECONDS", 600)                  # how long a refused IP rests
COOKIE_JAR = env("COOKIE_JAR", "off" if PROXY else "on").lower() not in ("off", "0", "no", "false")   # off = do not keep Amazon's Set-Cookie between requests (use with rotating proxies)
COOKIE = env("AMAZON_COOKIE")              # optional: paste your browser's Cookie header to keep your delivery pincode
AFFILIATE_TAG = env("AMAZON_TAG")          # optional: ?tag=yourtag-21
CONCURRENCY = int(env_f("CONCURRENCY", 12))
MAX_RPS = env_f("MAX_REQUESTS_PER_SECOND", 2.0)             # hard cap on ALL Amazon requests (product + EMI + offers)
PASS_SLEEP = env_f("PASS_SLEEP_SECONDS", 60)
# OFFER_CHECK=off (needs HYBRID_MODE=on): API-only - price, stock and title come from the Creators API and NO product page is opened (no EMI / bank-offer reading).
OFFER_CHECK = env("OFFER_CHECK", "on").lower() not in ("off", "0", "no", "false")
# COUPON WATCH (only matters in API-only mode, where no product page is opened): the API cannot see clip-coupons ("Apply Rs 2,000 coupon"), so products
# of these tiers still get ONE page look every COUPON_EVERY_MINUTES to read the coupon. COUPON_TIERS=off turns it off, ALL = every product.
COUPON_TIERS = tuple(x.strip().upper() for x in env("COUPON_TIERS", "P0,P1").split(",") if x.strip() and x.strip().lower() not in ("off", "no", "0"))
COUPON_EVERY = env_f("COUPON_EVERY_MINUTES", 30) * 60
PRIORITY_MODE = env("PRIORITY_MODE", "on").lower() in ("on", "1", "yes", "true")   # on: P0 first, each tier on its own interval; off: all products in turn
FORCE_RECHECK_AT = env("FORCE_RECHECK_AT", "00:00")        # every night at 12 (Indian time): a forced full recheck (HH:MM; off = never)
FORCE_TIERS = tuple(x.strip().upper() for x in env("FORCE_RECHECK_TIERS", "ALL").split(",") if x.strip())   # ALL = every product; or e.g. P0,P1
CYCLE_GAP = env_f("CYCLE_GAP_SECONDS", 300)               # rest this long after a complete cycle (every due product checked) to spread the API limit; 0 = no rest
PASS_GAP = env_f("PASS_GAP_SECONDS", 0.2)      # pause between one finished pass and the next
HYBRID = env("HYBRID_MODE", "off").lower() in ("on", "1", "yes", "true")   # on: Creators API (10 products per call) checks price + stock first; the page is opened only when something changed
EMI_INTERVAL = env_f("EMI_INTERVAL_MINUTES", 180) * 60              # EMI + offers popups are re-read at most this often when the price is unchanged
MIN_OFFER_UP_INR = env_f("MIN_OFFER_UP_INR", 500)         # an existing offer must grow by at least this to alert
MIN_FINAL_DROP_INR = env_f("MIN_FINAL_DROP_INR", 200)      # offer-only alerts must lower the final amount by this much vs the best seen
MIN_DROP_INR = env_f("MIN_DROP_INR", 100)
MIN_DROP_PCT = env_f("MIN_DROP_PCT", 1.0)
REF_FILE = env("REF_XLSX", "")                                  # rate-list workbook; alert only when price <= its "+1000" reference
REF_COMPARE = env("REF_COMPARE", "final").lower()               # final = OTP/final amount after instant offers (default) | price = listed price
REF_UNMATCHED = env("REF_UNMATCHED", "allow").lower()           # product not in the sheet: allow (normal alerts) | skip (no alert)
try:
    from refprice import RefPrices
    REFS = RefPrices(REF_FILE) if REF_FILE else None
except Exception as _e:  # noqa: BLE001
    REFS = None
    print(f"[ref] could not load REF_XLSX: {_e}")
BLOCK_RETRIES = int(env_f("BLOCK_RETRIES", 5))                 # a refused request is retried this many times (fresh session, new exit IP on rotating proxies) before it counts as blocked
RAMP_REQUESTS = int(env_f("RAMP_REQUESTS", 25))                 # the first N requests after start are spaced out a little so 50 workers do not hit Amazon in one burst
RAMP_GAP = env_f("RAMP_GAP_SECONDS", 0.12)
THROTTLE_PAUSE = env_f("THROTTLE_PAUSE_SECONDS", 20)             # when Amazon starts refusing, ALL requests stop for this long so the exit IPs can cool down (a trickle keeps the penalty alive)
WARMUP = env("WARMUP", "on").lower() not in ("off", "0", "no", "false")
COOLDOWN = env_f("ALERT_COOLDOWN_MINUTES", 120) * 60   # the SAME offer/price alert is not repeated for this long (default 2 h)
TARGET_TOL = env_f("TARGET_TOLERANCE_PCT", 2.0)
TARGET_ONLY = env("TARGET_ONLY_MODE", "false").lower() in ("1", "true", "yes")
ALERTS_ON = env("TELEGRAM_ALERT_ENABLED", "true").lower() in ("1", "true", "yes")
DISCOVER_ON = False   # crawling is manual only (dashboard buttons / CLI)
DISCOVER_CATS = [c.strip().lower() for c in env("DISCOVER_CATEGORIES", "mobiles,laptops,tvs").split(",") if c.strip()]
DISCOVER_PAGES = int(env_f("DISCOVER_MAX_PAGES", 7))           # Amazon stops at ~7 pages per search
DISCOVER_DELAY = env_f("DISCOVER_DELAY_SECONDS", 2.5)
DISCOVER_VIA_API = (os.environ.get("DISCOVER_VIA_API") or env("DISCOVER_VIA_API") or "auto").lower()   # auto = use the Creators API search when an account is set; off = old page crawl
DISCOVER_API_RESERVE = env_f("DISCOVER_API_RESERVE", 0.3)     # the search stops when only this share of today's API limit is left (the rest is for price checks)
DISCOVER_NOTIFY = env("DISCOVER_NOTIFY_NEW", "false").lower() in ("1", "true", "yes")
AUTO_CHECK_MIN = env_f("AUTO_CHECK_MINUTES", 20)               # (legacy, unused: priorities below decide how often a product is checked)
# Priority tiers (same idea as the Flipkart engine): each product is checked once per its tier's interval, most important first.
#   P0 = products with a target price (hot)   P1 = products you added by hand   P2 = crawled products   P3 = slow lane (out of stock, or set by you)
PRIO_SECONDS = {"P0": env_f("P0_INTERVAL_SECONDS", 60), "P1": env_f("P1_INTERVAL_SECONDS", 300),
                "P2": env_f("P2_INTERVAL_SECONDS", 900), "P3": env_f("P3_INTERVAL_SECONDS", 3600)}
BATCH_SIZE = int(env_f("BATCH_SIZE", 200))                       # products taken per pass, highest priority first (keeps P0 from waiting behind a huge pass)
AUTO_SLOWDOWN = env("AUTO_SLOWDOWN", "off").lower() in ("on", "1", "yes", "true")   # off: refusals are retried on a fresh connection, the request rate is NOT cut (your log showed ~50% refused even at 0.8 req/s, so they are not caused by speed)
FRESH_CONN = env("FRESH_CONNECTION_ON_RETRY", "on").lower() not in ("off", "0", "no", "false")   # a retry opens a NEW connection to the proxy (= a new exit IP on rotating proxies) instead of re-using the refused one
NEW_CONN_ALWAYS = env("NEW_CONNECTION_PER_REQUEST", "off").lower() in ("on", "1", "yes", "true")  # every request on its own connection: spreads the load over all exit IPs
REF_SKIP_PCT = env_f("REF_SKIP_EXTRA_PCT", 25)                   # product priced this % above its sheet reference: skip the EMI/offers calls (no card offer can bring it down to the reference). 0 = never skip
SESSION_MODE = env("SESSION_MODE", "off").lower() in ("on", "1", "yes", "true")      # on (needs proxies.txt): every proxy IP opens ONE normal browser-like session (a home-page visit), keeps its cookies and re-uses them, instead of every request arriving with no cookies at all
SESSION_MAX_REQUESTS = int(env_f("SESSION_MAX_REQUESTS", 100))         # a session is renewed after this many requests ...
SESSION_MAX_AGE = env_f("SESSION_MAX_AGE_MINUTES", 60) * 60            # ... or this many minutes
SESSION_RETRY_AFTER = env_f("SESSION_RETRY_AFTER_SECONDS", 120)        # an IP whose session could not be opened is not asked again for this long
SESSION_STRICT = env("SESSION_STRICT", "on").lower() in ("on", "1", "yes", "true")   # with SESSION_MODE=on: a request is ONLY sent through an IP that holds a session (IPs without one are skipped); 100% of requests carry a session
SESSION_PREMINT_CONC = int(env_f("SESSION_PREMINT_CONCURRENCY", 10))   # at start every IP opens its session in the background, this many at a time
SESSION_POOL_SIZE = int(env_f("SESSION_POOL_SIZE", 0))                  # >0: ONLY this many sessions are used at once, each on its own proxy IP; all requests are spread over them (0 = use every IP in proxies.txt)
SESSION_POOL_MAX_REQUESTS = int(env_f("SESSION_MAX_REQUESTS", 5000))      # pool mode: a session is only retired for age/volume after this many requests (default far higher than the non-pool 100)
SESSION_POOL_IP_GAP = env_f("SESSION_POOL_IP_GAP_SECONDS", 0.3)        # pool mode: minimum time between two requests on the same session/IP (replaces IP_GAP_SECONDS)
SESSION_REMINT_AFTER = int(env_f("SESSION_REMINT_AFTER", 3))           # pool mode: a session is replaced (new session on a new IP) after this many refusals in a row
SESSION_URL = env("SESSION_URL", BASE + "/")                           # the page visited to open a session
SIMPLE = env("SIMPLE_MODE", "on").lower() in ("on", "1", "yes", "true")   # on: no priorities - products are taken 10 at a time, oldest-checked first, and every batch prints its time / ok / blocked
SIMPLE_BATCH = max(1, int(env_f("SIMPLE_BATCH", 10)))
SCREEN_ON = env("SCREEN", "off").lower() in ("on", "1", "yes", "true")     # batch price screening: one request prices SCREEN_BATCH products; only products near their reference get the full check
SCREEN_BATCH = max(1, int(env_f("SCREEN_BATCH", 5)))
THROTTLE_BURST = int(env_f("THROTTLE_BURST", 8))                 # this many refusals within 15 s = real throttling (single 503s from a rotating proxy are normal)
DASH_HOST = env("DASH_HOST", "127.0.0.1")
DASH_PORT = int(env_f("DASH_PORT", 8788))

UA = env("USER_AGENT", "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/139.0.0.0 Safari/537.36")


STATE: Dict[str, Any] = {"started": time.time(), "checks": 0, "ok": 0, "blocked": 0, "errors": 0, "lat_ms": 0.0, "paused": False,
                         "reasons": {}, "by_ep": {}, "samples": {}, "recent": [], "discover_now": None, "discover": {"running": False, "last": "not run yet", "last_at": None, "new_total": 0}}


ENGINE: Optional["Engine"] = None          # the running engine (the dashboard talks to it)


def set_tag(tag: str) -> str:
    """ONE affiliate tag for every link (alerts + dashboard). Saved in .env as AMAZON_TAG. Returns the tag in use."""
    global AFFILIATE_TAG
    tag = (tag or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{3,40}", tag):
        raise ValueError("a tag looks like teamamit-21 (letters, digits, - and _ only)")
    AFFILIATE_TAG = tag
    env_set("AMAZON_TAG", tag)
    return tag


# --------------------------------------------------------------------------- parsing
def _text(fragment: str) -> str:
    fragment = re.sub(r"<style.*?</style>|<script.*?</script>", " ", fragment, flags=re.S)
    return re.sub(r"\s+", " ", htmllib.unescape(re.sub(r"<[^>]+>", " ", fragment))).strip()


def _inr(s: str) -> Optional[float]:
    m = re.search(r"([\d,]+(?:\.\d+)?)", s or "")
    return float(m.group(1).replace(",", "")) if m else None


def fmt_inr(n: float) -> str:
    n = int(round(n))
    s = str(abs(n))
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        s = ",".join(parts) + "," + tail
    return ("-" if n < 0 else "") + "₹" + s


def is_blocked(status: int, body: str) -> bool:
    if status == 404:          # Amazon's 404 page carries the same footer text as the robot page - it is a missing product, not a block
        return False
    if status in (429, 503):
        return True
    low = body[:6000].lower()
    return ("enter the characters you see below" in low or "api-services-support@amazon" in low
            or "automated access" in low or "/errors/validatecaptcha" in low)


def block_reason(status: int, body: str) -> Optional[str]:
    """Why Amazon refused this request (None = fine). Used for diagnostics only."""
    if status == 404:
        return None
    if status == 503:
        return "HTTP 503 (service unavailable / throttled)"
    if status == 429:
        return "HTTP 429 (too many requests)"
    if status == 403:
        return "HTTP 403 (forbidden)"
    low = body[:6000].lower()
    if "enter the characters you see below" in low or "/errors/validatecaptcha" in low:
        return "robot-check page (captcha)"
    if "api-services-support@amazon" in low or "automated access" in low:
        return "robot-check page (automated access notice)"
    if status == 200 and len(body.strip()) < 300:
        return "empty 200 response"
    return None


_COUPON_RE = re.compile(
    r"(?:apply|save|get|extra)\s*(?:up\s*to\s*)?(?P<a>(?:\u20b9|rs\.?|inr)\s*[\d,]+(?:\.\d+)?|\d+(?:\.\d+)?\s*%)\s*(?:off\s*)?(?:with\s*|using\s*|on\s*)?(?:a\s*)?coupon"
    r"|(?P<b>(?:\u20b9|rs\.?|inr)\s*[\d,]+(?:\.\d+)?|\d+(?:\.\d+)?\s*%)\s*(?:off\s*)?(?:with\s*|using\s*)?(?:a\s*)?coupon",
    re.I)


def parse_coupons(html: str) -> List[str]:
    """Clip-coupons on a product / all-offers page ("Apply \u20b92,000 coupon", "Save \u20b92,000 with coupon", "5% off coupon").
    Returned as 'Coupon: \u20b92000 coupon' so they travel like every other offer (new coupon -> alert, bigger coupon -> alert).
    The coupon is only available after one click on the product page - the alert says so; nothing is clicked for you."""
    if "oupon" not in html:
        return []
    text = htmllib.unescape(re.sub(r"<[^>]+>", " ", html))
    out: List[str] = []
    for m in _COUPON_RE.finditer(text):
        amt = (m.group("a") or m.group("b") or "").lower().replace("rs.", "\u20b9").replace("rs", "\u20b9").replace("inr", "\u20b9")
        amt = re.sub(r"\s+", "", amt).replace("\u20b9", "\u20b9")
        if re.fullmatch(r"\u20b90+(?:\.0+)?|0+%?", amt):
            continue
        digits = re.sub(r"[^\d.]", "", amt)
        t = f"Coupon: {amt} coupon"
        if digits and t not in out:
            out.append(t)
    return out


def parse_aod(html: str) -> Dict[str, Any]:
    """Parse /gp/product/ajax/aodAjaxMain (all-offers) -> price, MRP, stock, seller, bank-offer badges."""
    out: Dict[str, Any] = {"title": None, "price": None, "mrp": None, "in_stock": False,
                           "seller": None, "seller_id": None, "offers": [], "delivery": None}
    m = re.search(r'id="aod-asin-title-text"[^>]*>(.*?)</h5>', html, re.S)
    if m:
        out["title"] = _text(m.group(1))
    # pinned offer = the buy-box offer
    pin = html.find('id="aod-pinned-offer"')
    block = html[pin:] if pin >= 0 else html
    seg = block[block.find('id="aod-price-0"'):] if 'id="aod-price-0"' in block else block
    price_txt = None
    for pat in (r'apex-pricetopay-accessibility-label"[^>]*>\s*(\u20b9[^<]+?)\s*(?:with|<)',
                r'class="a-price(?: [^"]*)?"[^>]*>\s*<span class="a-offscreen">\s*(\u20b9[^<]+)<',
                r'class="a-price-symbol">\u20b9</span><span class="a-price-whole">([\d,]+)'):
        m = re.search(pat, seg, re.S)
        if m and _inr(m.group(1)):
            price_txt = m.group(1)
            break
    if price_txt:
        out["price"] = _inr(price_txt)
    m = re.search(r'apex-basisprice-value[^>]*>\s*<span class="a-offscreen">\s*([^<]+)<', block, re.S)
    if m:
        out["mrp"] = _inr(m.group(1))
    out["in_stock"] = bool(out["price"]) and bool(re.search(r'name="submit\.addToCart|Add to Cart|id="aod-pinned-offer-add-to-cart', block))
    m = re.search(r'href="[^"]*[?&;]seller=([A-Z0-9]+)[^"]*"[^>]*>\s*([^<]+?)\s*</a>', block)
    if m:
        out["seller_id"], out["seller"] = m.group(1), _text(m.group(2))
    elif (m := re.search(r"redirectMerchantId=([A-Z0-9]+)", block)):
        out["seller_id"] = m.group(1)
    m = re.search(r'data-csa-c-delivery-time="([^"]+)"', block)
    if m:
        out["delivery"] = htmllib.unescape(m.group(1))
    m = re.search(r'name="items\[0\.base\]\[offerListingId\]"\s+value="([^"]+)"', html)
    out["listing_id"] = m.group(1) if m else None   # already percent-encoded, use as-is in the URL
    im = re.search(r'id="aod-asin-image-id"', html) and re.search(r'<img[^>]*src="([^"]+)"[^>]*id="aod-asin-image-id"', html)
    out["image"] = im.group(1) if im else None
    seen = []
    for mm in re.finditer(r'id="promoMessage[^"]*"[^>]*>(.*?)<span class="instrumentationElement', block, re.S):
        t = _text(mm.group(1))
        if t and t not in seen:
            seen.append(t)
    for t in parse_coupons(html):
        if t not in seen:
            seen.append(t)
    out["offers"] = seen
    return out


def parse_emi(html: str) -> List[Dict[str, Any]]:
    """Parse /gp/product/ajax/emiMenueSVAjaxExperience -> [{bank, fee, nocost:[...], standard:[...]}]."""
    banks = []
    parts = re.split(r'id="inemi-bank-name"', html)[1:]
    for part in parts:
        m = re.match(r'[^>]*>\s*(.*?)<br', part, re.S)
        name = _text(m.group(1)) if m else "Card"
        fee = re.search(r"Processing Fee of\s*(?:&#8377;|₹)\s*([\d,]+)", htmllib.unescape(part))
        nocost, standard = [], []
        # tables: each starts with a title (No Cost EMI Plans / Standard Plans)
        for tbl in re.split(r'inemi-installment-plan-table-title', part)[1:]:
            title = _text(tbl.split('>', 1)[1][:200]).lower() if '>' in tbl else ''
            target = nocost if title.startswith("no cost") else standard
            for row in re.findall(r'<tr class="inemi-installment-plan-row">(.*?)</tr>', tbl, re.S):
                cells = [_text(c) for c in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)]
                if not cells:
                    continue
                mm = re.match(r"₹\s*([\d,]+)\s*x\s*(\d+)\s*m", cells[0])
                if not mm:
                    continue
                monthly, tenure = float(mm.group(1).replace(",", "")), int(mm.group(2))
                total = _inr(cells[-1]) or monthly * tenure
                disc = _inr(cells[2]) if len(cells) >= 4 else None
                target.append({"tenure": tenure, "monthly": monthly, "total": total, "discount": disc})
        banks.append({"bank": name, "fee": float(fee.group(1).replace(",", "")) if fee else None,
                      "nocost": nocost, "standard": standard})
    return banks


def parse_offer_page(html: str) -> Dict[str, Any]:
    """Parse /hz/smx/offerApplication/secondaryView (the 'Payment offers' popup).
    full = card offers on full payment (instant discount / cashback); emi = No Cost EMI per bank, with the
    bank's own instant saving and the total that actually gets blocked on the card."""
    full: List[Dict[str, Any]] = []
    emi: List[Dict[str, Any]] = []
    for part in re.split(r'(?=<div id="aop-saving-banner-aop-)', html)[1:]:
        kind_m = re.match(r'<div id="aop-saving-banner-aop-([a-z]+)-', part)
        txt = _text(part)
        if kind_m and kind_m.group(1) == "fullpayment":
            m = re.match(r"Save\s*\u20b9\s*([\d,.]+)(\s+(?:as|including)\s+cashback)?\s+(.*?)\s+Details\s+(.*?)(?:\s+T&Cs apply|\s+Select card at checkout|$)", txt)
            if not m:
                continue
            saving = float(m.group(1).replace(",", ""))
            terms = m.group(4).strip()
            banner_cb = (m.group(2) or "").lower()
            low = banner_cb + " " + terms.lower()
            if "including cashback" in banner_cb:
                kind = "mixed"      # part instant, part cashback: never subtracted from the upfront amount
            elif "cashback" in banner_cb or "% back" in low or ("cashback" in low and "instant discount" not in low):
                kind = "cashback"
            else:
                kind = "instant"
            full.append({"bank": m.group(3).strip(), "saving": saving, "kind": kind, "terms": terms[:160]})
        elif kind_m and kind_m.group(1) == "installments":
            heads = list(re.finditer(r"([A-Z][A-Za-z&.' -]{2,50}?(?:Credit|Debit) Card)\s+\u20b9[\d,.]+\s*x\s*\d+m\s*\|\s*No Cost EMI", txt))
            for i, hm in enumerate(heads):
                seg = txt[hm.end(): heads[i + 1].start() if i + 1 < len(heads) else len(txt)]
                terms = re.search(r"(\d+(?:\.\d+)?%[^.]*?Instant Discount[^.]*?(?:Trxn|Transaction|Trnxs)[^.]*?\.?(?: Minimum purchase value \u20b9[\d,]+)?)", seg)
                for rm in re.finditer(r"\u20b9([\d,.]+)\s*x\s*(\d+)m\s+No Cost\s+\u20b9([\d,.]+)\s+\u20b9([\d,.]+)", seg):
                    emi.append({"bank": re.sub(r"^T&C\s+", "", hm.group(1).strip()), "tenure": int(rm.group(2)),
                                "monthly": float(rm.group(1).replace(",", "")),
                                "saving": float(rm.group(3).replace(",", "")),
                                "total": float(rm.group(4).replace(",", "")),
                                "terms": terms.group(1).strip()[:160] if terms else ""})
    return {"full": full, "emi": emi}


def parse_twister(text: str) -> Dict[str, Dict[str, Any]]:
    """Parse /gp/product/ajax/twisterDimensionSlotsDefault: several JSON objects separated by '&&&', one per ASIN, each with
    twisterSlotJson {isAvailable, price}. Returns {asin: {"price": float|None, "available": bool}}. Unreadable parts are skipped."""
    out: Dict[str, Dict[str, Any]] = {}
    for part in (text or "").split("&&&"):
        part = part.strip()
        if not part.startswith("{"):
            continue
        try:
            j = json.loads(part)
            slot = j["Value"]["content"]["twisterSlotJson"]
            asin = j["ASIN"]
        except Exception:  # noqa: BLE001
            continue
        price = slot.get("price")
        try:
            price = float(price) if price not in (None, "") else None
        except (TypeError, ValueError):
            price = None
        out[asin] = {"price": price, "available": bool(slot.get("isAvailable"))}
    return out


def offer_strings(cards: Dict[str, Any]) -> List[str]:
    """Stable one-line texts used for change detection (and shown in the dashboard)."""
    out = []
    for c in cards.get("full", []):
        out.append(f"{c['bank']}: Save \u20b9{c['saving']:,.0f} " + ({"cashback": "as cashback", "mixed": "(instant + cashback)"}.get(c["kind"], "instant discount")))
    seen = set()
    for e in cards.get("emi", []):
        if e["saving"] > 0 and e["bank"] not in seen:
            seen.add(e["bank"])
            out.append(f"{e['bank']}: Save \u20b9{e['saving']:,.0f} on No Cost EMI")
    return out


def _bank_key(name: str) -> str:
    n = re.sub(r"(?i)\b(credit|debit|card|bank|ltd|limited|small|finance|no swipe|emi)\b", " ", name or "")
    return re.sub(r"[^a-z0-9]+", " ", n.lower()).strip()


def _same_bank(a: str, b: str) -> bool:
    x, y = _bank_key(a), _bank_key(b)
    return bool(x and y and (x == y or x in y or y in x))


def emi_blocked(bank: str, tenure: int, price: float, cards: Optional[Dict[str, Any]], plan_total: Optional[float] = None,
                nc_disc: Optional[float] = None) -> float:
    """Amount the bank OTP is sent for on a No Cost EMI: price - card instant discount - No Cost EMI discount (the waived interest).
    Matches the checkout 'Order Total' (the lender then charges that interest back, but the OTP/blocked amount excludes it)."""
    cards = cards or {}
    instant = 0.0
    for e in cards.get("emi", []):
        if e["tenure"] == tenure and _same_bank(e["bank"], bank):
            instant = max(instant, e.get("saving") or 0.0)
    if not instant:
        for c in cards.get("full", []):
            if c["kind"] == "instant" and _same_bank(c["bank"], bank):
                instant = max(instant, c["saving"])
    base = price if price else (plan_total or 0.0)
    return max(0.0, base - instant - (nc_disc or 0.0))


def nc_discount(emi_pop: Optional[List[Dict[str, Any]]], bank: str, tenure: int) -> Optional[float]:
    for b in emi_pop or []:
        if _same_bank(b["bank"], bank):
            for p in b["nocost"]:
                if p["tenure"] == tenure and p.get("discount"):
                    return p["discount"]
    return None


def best_upfront(price: float, cards: Dict[str, Any], emi_pop: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Lowest amount that actually leaves the card today (cashback is NOT deducted - it comes back later).
    For No Cost EMI the No Cost EMI discount IS deducted: that is the amount the bank OTP is sent for."""
    best = {"amount": price, "how": "", "bank": ""}
    for c in cards.get("full", []):
        if c["kind"] == "instant" and price - c["saving"] < best["amount"]:
            best = {"amount": price - c["saving"], "how": f"{c['bank']} instant discount {fmt_inr(c['saving'])}", "bank": c["bank"]}
    for e in cards.get("emi", []):
        amt = price - (e.get("saving") or 0.0) - (nc_discount(emi_pop, e["bank"], e["tenure"]) or 0.0)
        if amt < best["amount"]:
            best = {"amount": amt, "how": f"{e['bank']} No Cost EMI {e['tenure']}M x {fmt_inr(e['monthly'])}/m", "bank": e["bank"]}
    return best


# Priority rules by model: one rule per line  "P0: regex"  - the regex is matched (ignoring case) against the product title,
# the FIRST matching line wins. Edited in the dashboard (Priority tab), saved in the database.
DEFAULT_RULES = """# TIER: regex on the product title (ignore case). First matching line wins. Lines starting with # are notes.
P0: \\biphone\\b
P0: oneplus.*\\b(nord\\s*(ce\\s*)?6|ce\\s*6|n6)\\b
P1: oppo.*\\bf\\s?\\d+
P1: \\bvivo\\b.*\\bt\\s?\\d+
P1: moto(rola)?.*\\bedge\\b
P1: iqoo.*\\bz\\s?\\d+
"""
PRIO_RULES: List[Tuple[str, "re.Pattern[str]", str]] = []


def parse_rules(text: str) -> Tuple[List[Tuple[str, "re.Pattern[str]", str]], List[str]]:
    rules, errors = [], []
    for i, ln in enumerate((text or "").splitlines(), 1):
        ln = ln.strip()
        if not ln or ln.startswith("#"):
            continue
        tier, _, pat = ln.partition(":")
        tier, pat = tier.strip().upper(), pat.strip()
        if tier not in PRIO_SECONDS or not pat:
            errors.append(f"line {i}: start with P0, P1, P2 or P3, then a colon and the model pattern")
            continue
        try:
            rules.append((tier, re.compile(pat, re.I), pat))
        except re.error as e:
            errors.append(f"line {i}: bad pattern ({e})")
    return rules, errors


def set_rules(text: str) -> List[str]:
    """Replace the live rule list. Returns the list of problems (a bad line is skipped, the rest still works)."""
    global PRIO_RULES
    rules, errors = parse_rules(text)
    PRIO_RULES = rules
    return errors


def rule_tier(title: Optional[str]) -> Optional[str]:
    if not title:
        return None
    for tier, rx, _ in PRIO_RULES:
        if rx.search(title):
            return tier
    return None


def eff_priority(r: sqlite3.Row) -> str:
    """Priority tier of a product: the one you set (P0-P3), else automatic: target price -> P0, added by hand -> P1, crawled -> P2.
    A product that is out of stock moves one tier down (it is checked less often until it is back)."""
    p = (r["priority"] or "").upper()
    if p not in PRIO_SECONDS:
        rt = rule_tier(r["title"])
        if rt:
            return rt       # a model you listed keeps its tier even while out of stock (you want the restock alert fast)
        p = "P0" if r["target_price"] else ("P1" if (r["source"] or "manual") == "manual" else "P2")
        if r["last_checked"] and not r["in_stock"]:
            p = "P" + str(min(3, int(p[1]) + 1))
    return p


def report_data(store: "Store") -> Dict[str, Any]:
    """Everything the admin bot's report shows, as numbers (the bot formats it). Counters are since the program started; the bot works out the change."""
    now = time.time()
    eng = ENGINE
    ps = store.prio_summary()
    with store.lock:
        total = store.db.execute("SELECT COUNT(*) FROM products").fetchone()[0]
        never = store.db.execute("SELECT COUNT(*) FROM products WHERE last_checked IS NULL OR last_checked=0").fetchone()[0]
        h1 = store.db.execute("SELECT COUNT(*) FROM products WHERE last_checked>=?", (now - 3600,)).fetchone()[0]
        h24 = store.db.execute("SELECT COUNT(*) FROM products WHERE last_checked>=?", (now - 86400,)).fetchone()[0]
        oos = store.db.execute("SELECT COUNT(*) FROM products WHERE in_stock=0 AND last_checked>0").fetchone()[0]
    ci = eng.creators_info() if eng is not None else {}
    reasons = sorted(STATE.get("reasons", {}).items(), key=lambda kv: -kv[1])[:5]
    ft = STATE.get("first_try", 0)
    return {"now": now, "uptime": int(now - STATE["started"]), "paused": bool(STATE["paused"]), "total": total, "never": never, "checked_1h": h1, "checked_24h": h24, "out_of_stock": oos,
            "tiers": {k: v for k, v in ps.items()}, "waiting": sum(v["waiting"] for v in ps.values()),
            "cycle": dict(store.walk_info(total, now - STATE["started"]), gap_until=int(STATE.get("gap_until") or 0)), "alerts_total": store.alert_count(), "alerts_1h": store.alerts_since(now - 3600), "alerts_24h": store.alerts_since(now - 86400),
            "api": {"hybrid": HYBRID, "offers": OFFER_CHECK, "quota": ci.get("quota"), "accounts": ci.get("accounts", []), "counters": ci.get("counters", {}),
                    "last_error": ci.get("last_error", ""), "paced": ci.get("paced", 0)},
            "amazon": {"blocked": STATE.get("blocked", 0), "errors": STATE.get("errors", 0), "checks": STATE.get("checks", 0), "ok": STATE.get("ok", 0),
                       "reasons": reasons, "err_kinds": sorted(STATE.get("err_kinds", {}).items(), key=lambda kv: -kv[1])[:3],
                       "refusal_pct": round(STATE.get("first_refused", 0) / ft * 100, 1) if ft else 0.0},
            "proxy": {"on": bool(PROXY or (eng and eng.pool)), "check": STATE.get("proxy_check")}}


# --------------------------------------------------------------------------- storage
class Store:
    def __init__(self, path: str):
        self.lock = threading.RLock()
        self.checklog: Deque[float] = collections.deque(maxlen=300000)
        self.force_epoch = 0.0
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        with self.lock:
            self.db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS products(
              asin TEXT PRIMARY KEY, title TEXT, seller_id TEXT, seller TEXT, target_price REAL,
              price REAL, mrp REAL, in_stock INTEGER DEFAULT 0, offers TEXT DEFAULT '[]', emi TEXT DEFAULT '[]',
              baselined INTEGER DEFAULT 0, last_checked REAL, emi_checked REAL, fails INTEGER DEFAULT 0,
              next_check REAL DEFAULT 0, lowest REAL, added_at REAL);
            CREATE TABLE IF NOT EXISTS history(asin TEXT, at REAL, price REAL, in_stock INTEGER);
            CREATE TABLE IF NOT EXISTS sent(key TEXT PRIMARY KEY, at REAL);
            CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY, v TEXT);
            CREATE TABLE IF NOT EXISTS admin_log(id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, actor TEXT, action TEXT, detail TEXT);
            CREATE TABLE IF NOT EXISTS cat_settings(category TEXT PRIMARY KEY, track INTEGER DEFAULT 1, alerts INTEGER DEFAULT 1, chat_id TEXT DEFAULT '');
            CREATE TABLE IF NOT EXISTS alerts(id INTEGER PRIMARY KEY AUTOINCREMENT, asin TEXT, title TEXT, category TEXT, at REAL,
              kinds TEXT, price REAL, previous REAL, final REAL, mrp REAL, saving REAL, pct REAL, score INTEGER, reason TEXT, bank TEXT, emi TEXT);
            """)
            if "bot_token" not in {r["name"] for r in self.db.execute("PRAGMA table_info(cat_settings)")}:
                self.db.execute("ALTER TABLE cat_settings ADD COLUMN bot_token TEXT DEFAULT ''")
            cols = {r["name"] for r in self.db.execute("PRAGMA table_info(products)")}
            for col, ddl in (("cards", "TEXT DEFAULT '{}'"), ("card_offers", "TEXT DEFAULT '[]'"), ("cards_checked", "REAL"),
                             ("category", "TEXT"), ("image", "TEXT"), ("offer_max", "TEXT DEFAULT '{}'"), ("emi_seen", "TEXT DEFAULT '[]'"), ("best_final", "REAL"), ("best_final_at", "REAL"), ("source", "TEXT DEFAULT 'manual'"), ("list_price", "REAL"), ("list_mrp", "REAL"), ("priority", "TEXT"), ("prev_price", "REAL")):
                if col not in cols:
                    self.db.execute(f"ALTER TABLE products ADD COLUMN {col} {ddl}")
            self.db.execute("CREATE INDEX IF NOT EXISTS idx_products_cat ON products(category)")
            self.db.execute("CREATE INDEX IF NOT EXISTS idx_products_next ON products(next_check)")
            self.db.commit()

    def add(self, asin: str, target: Optional[float] = None, priority: Optional[str] = None) -> bool:
        p = (priority or "").upper()
        p = p if p in PRIO_SECONDS else None
        with self.lock:
            cur = self.db.execute("INSERT OR IGNORE INTO products(asin,target_price,priority,added_at) VALUES(?,?,?,?)", (asin, target, p, time.time()))
            if target is not None:
                self.db.execute("UPDATE products SET target_price=? WHERE asin=?", (target, asin))
            if p:
                self.db.execute("UPDATE products SET priority=? WHERE asin=?", (p, asin))
            self.db.commit()
            return cur.rowcount > 0

    def add_discovered(self, asin: str, category: str, title: str, price: Optional[float], mrp: Optional[float]) -> bool:
        """Insert a product found by the crawler. Returns True when it is new."""
        with self.lock:
            cur = self.db.execute("INSERT OR IGNORE INTO products(asin,title,category,source,list_price,list_mrp,added_at) VALUES(?,?,?,?,?,?,?)",
                                  (asin, title, category, "auto", price, mrp, time.time()))
            if cur.rowcount == 0:
                self.db.execute("UPDATE products SET list_price=COALESCE(?,list_price), list_mrp=COALESCE(?,list_mrp), "
                                "category=COALESCE(category,?), title=COALESCE(NULLIF(title,''),?) WHERE asin=?",
                                (price, mrp, category, title, asin))
            self.db.commit()
            return cur.rowcount > 0

    def kv_get(self, k: str) -> Optional[str]:
        with self.lock:
            r = self.db.execute("SELECT v FROM kv WHERE k=?", (k,)).fetchone()
            return r["v"] if r else None

    def kv_set(self, k: str, v: str) -> None:
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO kv(k,v) VALUES(?,?)", (k, v))
            self.db.commit()

    def add_alert(self, **a: Any) -> None:
        with self.lock:
            self.db.execute("INSERT INTO alerts(asin,title,category,at,kinds,price,previous,final,mrp,saving,pct,score,reason,bank,emi) "
                            "VALUES(:asin,:title,:category,:at,:kinds,:price,:previous,:final,:mrp,:saving,:pct,:score,:reason,:bank,:emi)", a)
            self.db.commit()

    def recent_alerts(self, limit: int = 60) -> List[sqlite3.Row]:
        with self.lock:
            return self.db.execute("SELECT * FROM alerts ORDER BY id DESC LIMIT ?", (limit,)).fetchall()

    def alerts_since(self, ts: float) -> Tuple[int, int]:
        """(alerts, distinct products) sent since ts."""
        with self.lock:
            r = self.db.execute("SELECT COUNT(*), COUNT(DISTINCT asin) FROM alerts WHERE at>=?", (ts,)).fetchone()
        return r[0], r[1]

    def bulk(self, asins: List[str], action: str, value: Any = None) -> int:
        """One action for many products: priority (P0-P3, or '' = automatic), target (price, 0 = none), remove, check (re-check now)."""
        asins = [a for a in dict.fromkeys(str(x).upper() for x in asins) if re.fullmatch(r"[A-Z0-9]{10}", a)][:2000]
        if not asins:
            return 0
        with self.lock:
            if action == "priority":
                p = (str(value or "")).upper()
                p = p if p in PRIO_SECONDS else None
                self.db.executemany("UPDATE products SET priority=? WHERE asin=?", [(p, a) for a in asins])
            elif action == "target":
                t = float(value or 0)
                self.db.executemany("UPDATE products SET target_price=? WHERE asin=?", [(t if t > 0 else None, a) for a in asins])
            elif action == "remove":
                self.db.executemany("DELETE FROM products WHERE asin=?", [(a,) for a in asins])
            elif action == "check":
                self.db.executemany("UPDATE products SET next_check=0, last_checked=0 WHERE asin=?", [(a,) for a in asins])
            else:
                raise ValueError("unknown action")
            self.db.commit()
        return len(asins)

    def alert_count(self) -> int:
        with self.lock:
            return self.db.execute("SELECT COUNT(*) FROM alerts").fetchone()[0]

    def price_history(self, asin: str, limit: int = 200) -> List[sqlite3.Row]:
        with self.lock:
            return self.db.execute("SELECT at,price,in_stock FROM history WHERE asin=? ORDER BY at DESC LIMIT ?", (asin, limit)).fetchall()[::-1]

    def remove(self, asin: str) -> None:
        with self.lock:
            self.db.execute("DELETE FROM products WHERE asin=?", (asin,))
            self.db.commit()

    def set_target(self, asin: str, target: Optional[float]) -> None:
        with self.lock:
            self.db.execute("UPDATE products SET target_price=? WHERE asin=?", (target if target and target > 0 else None, asin))
            self.db.commit()

    def all(self) -> List[sqlite3.Row]:
        with self.lock:
            return self.db.execute("SELECT * FROM products ORDER BY added_at DESC").fetchall()

    def due(self) -> List[sqlite3.Row]:
        """Products whose turn has come: not before next_check AND last checked longer ago than their tier's interval.
        Highest priority first, then the longest-waiting. Each product is therefore checked exactly once per interval."""
        now = time.time()
        with self.lock:
            rows = self.db.execute("SELECT p.* FROM products p LEFT JOIN cat_settings c ON c.category=COALESCE(NULLIF(p.category,''),'other') "
                                   "WHERE p.next_check <= ? AND COALESCE(c.track,1)=1", (now,)).fetchall()
        out = []
        for r in rows:
            p = eff_priority(r)
            if not r["last_checked"] or now - r["last_checked"] >= PRIO_SECONDS[p]:
                out.append((p, r["last_checked"] or 0, r))
        out.sort(key=lambda x: (x[0], x[1]))
        return [x[2] for x in out]

    def due_simple(self, n: int) -> List[sqlite3.Row]:
        """No priorities: the n products that have waited longest (never-checked first), skipping ones paused after a refusal."""
        with self.lock:
            return self.db.execute("SELECT p.* FROM products p LEFT JOIN cat_settings c ON c.category=COALESCE(NULLIF(p.category,''),'other') "
                                   "WHERE p.next_check <= ? AND COALESCE(c.track,1)=1 ORDER BY COALESCE(p.last_checked,0) ASC LIMIT ?",
                                   (time.time(), n)).fetchall()

    def force_recheck(self, tiers: Tuple[str, ...] = ("P0", "P1")) -> int:
        """Make every product of these tiers due right now AND force its page check (EMI / offers), whatever the API says."""
        with self.lock:
            rows = self.db.execute("SELECT * FROM products").fetchall()
            ids = [r["asin"] for r in rows if "ALL" in tiers or eff_priority(r) in tiers]
            self.db.executemany("UPDATE products SET last_checked=0, next_check=0, emi_checked=0 WHERE asin=?", [(a,) for a in ids])
            self.db.commit()
        self.force_epoch = time.time()                 # wakes the rest period after a cycle
        return len(ids)

    def prio_summary(self) -> Dict[str, Any]:
        """Per tier: how many products, how many are waiting for their turn right now."""
        now = time.time()
        res = {p: {"total": 0, "waiting": 0} for p in PRIO_SECONDS}
        with self.lock:
            rows = self.db.execute("SELECT p.* FROM products p LEFT JOIN cat_settings c ON c.category=COALESCE(NULLIF(p.category,''),'other') "
                                   "WHERE COALESCE(c.track,1)=1").fetchall()
        for r in rows:
            p = eff_priority(r)
            res[p]["total"] += 1
            if r["next_check"] <= now and (not r["last_checked"] or now - r["last_checked"] >= PRIO_SECONDS[p]):
                res[p]["waiting"] += 1
        return res

    def cycle_info(self) -> Dict[str, Any]:
        """total = tracked products, done = products that are up to date for their tier (not waiting for a check)."""
        s = self.prio_summary()
        total = sum(v["total"] for v in s.values())
        return {"start": float(self.kv_get("cycle_start") or 0), "total": total, "done": total - sum(v["waiting"] for v in s.values())}

    def cycle_roll(self) -> None:
        self.kv_set("cycle_start", str(time.time()))

    def set_priority(self, asin: str, prio: Optional[str]) -> None:
        p = (prio or "").upper()
        with self.lock:
            self.db.execute("UPDATE products SET priority=? WHERE asin=?", (p if p in PRIO_SECONDS else None, asin))
            self.db.commit()

    def cat_get(self, cat: Optional[str]) -> Dict[str, Any]:
        with self.lock:
            r = self.db.execute("SELECT * FROM cat_settings WHERE category=?", (cat or "",)).fetchone()
        if not r:
            return {"track": True, "alerts": True, "chat_id": "", "bot_token": ""}
        return {"track": bool(r["track"]), "alerts": bool(r["alerts"]), "chat_id": r["chat_id"] or "", "bot_token": r["bot_token"] or ""}

    def cat_set(self, cat: str, **kw: Any) -> None:
        with self.lock:
            self.db.execute("INSERT OR IGNORE INTO cat_settings(category) VALUES(?)", (cat,))
            for k in ("track", "alerts"):
                if k in kw and kw[k] is not None:
                    self.db.execute(f"UPDATE cat_settings SET {k}=? WHERE category=?", (1 if kw[k] else 0, cat))
            if kw.get("chat_id") is not None:
                self.db.execute("UPDATE cat_settings SET chat_id=? WHERE category=?", (str(kw["chat_id"]).strip(), cat))
            if kw.get("bot_token") is not None:
                self.db.execute("UPDATE cat_settings SET bot_token=? WHERE category=?", (str(kw["bot_token"]).strip(), cat))
            self.db.commit()

    # ---- admin activity log ("who did what") ----
    def audit(self, action: str, detail: str = "", actor: str = "dashboard") -> None:
        try:
            with self.lock:
                self.db.execute("INSERT INTO admin_log(ts,actor,action,detail) VALUES(?,?,?,?)", (time.time(), actor, action[:60], str(detail)[:400]))
                self.db.execute("DELETE FROM admin_log WHERE id < (SELECT MAX(id) FROM admin_log) - 5000")
                self.db.commit()
        except sqlite3.Error:
            pass

    def audit_list(self, limit: int = 200, q: str = "") -> List[Dict[str, Any]]:
        with self.lock:
            if q:
                like = f"%{q}%"
                rows = self.db.execute("SELECT * FROM admin_log WHERE action LIKE ? OR detail LIKE ? OR actor LIKE ? ORDER BY id DESC LIMIT ?", (like, like, like, limit)).fetchall()
            else:
                rows = self.db.execute("SELECT * FROM admin_log ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [{"id": r["id"], "ts": r["ts"], "actor": r["actor"], "action": r["action"], "detail": r["detail"]} for r in rows]

    def price_cleanup(self) -> int:
        """Mobiles and laptops: remove what the crawler added that is cheaper than the category minimum (accessories, spares).
        Products you added yourself and products whose price is not known yet are never removed."""
        n = 0
        for cat in ("mobiles", "laptops"):
            lo = CAT_DEFS[cat]["min_price"]
            with self.lock:
                ids = [r[0] for r in self.db.execute("SELECT asin FROM products WHERE source='auto' AND category=? AND COALESCE(price,list_price) IS NOT NULL AND COALESCE(price,list_price)<?", (cat, lo))]
            n += self.bulk(ids, "remove") if ids else 0
        if n:
            self.audit("Auto cleanup", f"{n} cheap mobiles/laptops removed (minimum price rule)", "system")
        return n

    # ---- manual category filters (your own rules, saved per category) ----
    def filters_load(self) -> None:
        try:
            CAT_FILTERS.clear()
            CAT_FILTERS.update(json.loads(self.kv_get("cat_filters") or "{}"))
        except Exception:  # noqa: BLE001
            pass

    def filter_set(self, cat: str, spec: Optional[Dict[str, Any]]) -> None:
        if spec and any(spec.get(k) for k in ("keep", "drop", "min", "max")):
            CAT_FILTERS[cat] = spec
        else:
            CAT_FILTERS.pop(cat, None)
        self.kv_set("cat_filters", json.dumps(CAT_FILTERS))

    def filter_rows(self, cat: str, spec: Dict[str, Any], mine: bool = False) -> List[sqlite3.Row]:
        """Products of this category that fail the filter. mine=False: only products the crawler added (source 'auto')."""
        with self.lock:
            rows = self.db.execute("SELECT asin,title,source,COALESCE(price,list_price) AS p FROM products WHERE category=?" + ("" if mine else " AND source='auto'"), (cat,)).fetchall()
        return [r for r in rows if not filter_ok(spec, r["title"] or "", r["p"])]

    def junk_rows(self, cat: str = "ALL") -> List[sqlite3.Row]:
        """Products the crawler added on its own (source 'auto') that the current filters would not accept (accessories, spares, too cheap).
        Products you added yourself are never touched."""
        with self.lock:
            rows = self.db.execute("SELECT asin,title,category,COALESCE(price,list_price) AS p FROM products WHERE source='auto'" +
                                   ("" if cat == "ALL" else " AND category=?"), () if cat == "ALL" else (cat,)).fetchall()
        return [r for r in rows if r["category"] in CAT_DEFS and not keep_item(r["category"], {"asin": r["asin"], "title": r["title"] or "", "price": r["p"], "mrp": None})]

    def cat_counts(self) -> Dict[str, int]:
        out: Dict[str, int] = {}
        with self.lock:
            for r in self.db.execute("SELECT category, COUNT(*) FROM products GROUP BY category"):
                k = r[0] or "other"
                out[k] = out.get(k, 0) + r[1]
        return out

    def list_page(self, cat: str, q: str, limit: int, offset: int, tier: str = "") -> tuple:
        """One page of products (filtered in SQL) - the dashboard never loads the whole table."""
        where, args = [], []
        if cat and cat != "ALL":
            if cat == "other":
                where.append("(category IS NULL OR category='' OR category='other')")
            else:
                where.append("category=?")
                args.append(cat)
        if q:
            where.append("(title LIKE ? OR asin LIKE ?)")
            args += [f"%{q}%", f"%{q.upper()}%"]
        w = (" WHERE " + " AND ".join(where)) if where else ""
        if tier in PRIO_SECONDS:            # the tier is worked out in Python (manual / model rule / automatic), so filter after loading
            with self.lock:
                allr = self.db.execute(f"SELECT * FROM products{w} ORDER BY COALESCE(added_at,0) DESC, asin", args).fetchall()
            hit = [r for r in allr if eff_priority(r) == tier]
            return len(hit), hit[offset:offset + limit]
        with self.lock:
            total = self.db.execute(f"SELECT COUNT(*) FROM products{w}", args).fetchone()[0]
            rows = self.db.execute(f"SELECT * FROM products{w} ORDER BY COALESCE(added_at,0) DESC, asin LIMIT ? OFFSET ?", (*args, limit, offset)).fetchall()
        return total, rows

    def get(self, asin: str) -> Optional[sqlite3.Row]:
        with self.lock:
            return self.db.execute("SELECT * FROM products WHERE asin=?", (asin,)).fetchone()

    def update(self, asin: str, **fields: Any) -> None:
        if not fields:
            return
        with self.lock:
            sets = ",".join(f"{k}=?" for k in fields)
            self.db.execute(f"UPDATE products SET {sets} WHERE asin=?", (*fields.values(), asin))
            self.db.commit()
            if fields.get("last_checked"):
                self.checklog.append(time.time())     # one entry per product check: used for 'cycles per hour' in the report

    def walk_info(self, total: int, uptime: float) -> Dict[str, Any]:
        """How fast the whole list is being walked: checks in the last hour, full cycles (= every product once) and how long one takes."""
        now = time.time()
        win = max(60.0, min(3600.0, float(uptime)))
        n = sum(1 for t in list(self.checklog) if t >= now - win)
        with self.lock:
            r = self.db.execute("SELECT MIN(last_checked), SUM(CASE WHEN last_checked IS NULL OR last_checked=0 THEN 1 ELSE 0 END) FROM products WHERE last_checked>0 OR last_checked IS NULL OR last_checked=0").fetchone()
        oldest = (now - r[0]) if (r and r[0] and not (r[1] or 0)) else None      # every product has been checked at least once
        per_hour = n * 3600.0 / win
        return {"checks": n, "window_s": int(win), "per_hour": round(per_hour), "cycles_1h": round(per_hour / total, 2) if total else 0.0,
                "cycle_s": int(total * win / n) if n and total else None, "oldest_age_s": int(oldest) if oldest is not None else None}

    def history(self, asin: str, price: Optional[float], in_stock: bool) -> None:
        with self.lock:
            self.db.execute("INSERT INTO history VALUES(?,?,?,?)", (asin, time.time(), price, int(in_stock)))
            self.db.commit()

    def was_sent(self, key: str) -> bool:
        with self.lock:
            r = self.db.execute("SELECT at FROM sent WHERE key=?", (key,)).fetchone()
            return bool(r and time.time() - r["at"] < COOLDOWN)

    def mark_sent(self, key: str) -> None:
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO sent VALUES(?,?)", (key, time.time()))
            self.db.commit()


# --------------------------------------------------------------------------- diff / scoring
def deal_score(price: float, mrp: Optional[float], prev: Optional[float]) -> int:
    disc = max(0.0, (mrp - price) / mrp * 100) if mrp and mrp > price else 0.0
    drop = max(0.0, (prev - price) / prev * 100) if prev and prev > price else 0.0
    return int(max(0, min(100, round(disc * 1.2 + drop * 5))))


def score_label(s: int) -> str:
    return ("Loot Deal" if s >= 85 else "Great Deal" if s >= 70 else "Good Deal" if s >= 50
            else "Fair Deal" if s >= 25 else "Normal Deal")


def offer_value(text: str) -> float:
    sv = re.search(r"Save\s*\u20b9\s*([\d,.]+)", text)
    if sv:
        return float(sv.group(1).replace(",", ""))
    m = re.search(r"(\d+(?:\.\d+)?)\s*%", text)
    if m:
        return float(m.group(1))
    r = re.search(r"₹\s*([\d,]+)", text)
    return float(r.group(1).replace(",", "")) if r else 0.0


def _offer_kind(text: str) -> str:
    return re.sub(r"[\d.,%₹]+", "#", text.lower()).strip()


def _offer_events(old_offers: List[str], new_offers: List[str], maxes: Optional[Dict[str, float]] = None) -> List[Dict[str, Any]]:
    """NEW = a kind of offer this product has never shown before. UP = an existing offer grew past the best ever seen
    (by at least MIN_OFFER_UP_INR for rupee offers, 1 point for % offers). Offers that flicker on/off never re-alert."""
    maxes = maxes or {}
    events = []
    for o in new_offers:
        k, v = _offer_kind(o), offer_value(o)
        if k not in maxes and not any(_offer_kind(x) == k for x in old_offers):
            events.append({"kind": "OFFER_NEW", "reason": f"New offer: {o}"})
        elif k in maxes:
            need = 1.0 if "%" in o and "\u20b9" not in o.split("%")[0][-12:] and "save" not in o.lower() else MIN_OFFER_UP_INR
            if v >= maxes[k] + need:
                same = [x for x in old_offers if _offer_kind(x) == k]
                events.append({"kind": "OFFER_UP", "reason": f"Offer increased: {o}" + (f" (was {same[0]})" if same else "")})
    return events


def update_offer_max(maxes: Dict[str, float], *offer_lists: Optional[List[str]]) -> Dict[str, float]:
    out = dict(maxes)
    out["_init"] = 1
    for lst in offer_lists:
        for o in lst or []:
            k = _offer_kind(o)
            out[k] = max(out.get(k, 0.0), offer_value(o))
    return out


def diff(prev: sqlite3.Row, cur: Dict[str, Any], emi: Optional[List[Dict[str, Any]]],
         card_strings: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    """Events worth an alert (only called for in-stock products that already have a baseline)."""
    events = []
    price, old = cur["price"], prev["price"]
    if price and old and price < old:
        drop = old - price
        if drop >= MIN_DROP_INR or drop / old * 100 >= MIN_DROP_PCT:
            events.append({"kind": "PRICE_DROP", "reason": f"Selling price dropped by {fmt_inr(drop)} ({drop / old * 100:.1f}%)", "old": old})
    maxes = json.loads(prev["offer_max"] or "{}")
    if "_init" in maxes:       # offer memory exists (otherwise this check only builds it, so an upgrade never floods alerts)
        events += [{**e, "src": "badge"} for e in _offer_events(json.loads(prev["offers"] or "[]"), cur["offers"], maxes)]
        if card_strings is not None and prev["cards_checked"]:  # first popup read is a baseline
            events += [{**e, "src": "card"} for e in _offer_events(json.loads(prev["card_offers"] or "[]"), card_strings, maxes)]
    if emi is not None:
        old_emi = json.loads(prev["emi"] or "[]")
        had = {(b["bank"], p["tenure"]) for b in old_emi for p in b["nocost"]} | {tuple(x) for x in json.loads(prev["emi_seen"] or "[]")}
        fresh = [(b, p) for b in emi for p in b["nocost"] if (b["bank"], p["tenure"]) not in had]
        if fresh and old_emi:  # old_emi empty = first EMI read, treat as baseline
            fresh.sort(key=lambda bp: -bp[1]["tenure"])
            b, p = fresh[0]
            events.append({"kind": "EMI_NEW", "reason": f"No Cost EMI added: {b['bank']} {p['tenure']}M", "emi": (b, p)})
    return events


def best_emi_lines(emi: List[Dict[str, Any]], limit: int = 3, cards: Optional[Dict[str, Any]] = None, price: Optional[float] = None) -> List[str]:
    rows = [(b, p) for b in emi for p in b["nocost"]]
    rows.sort(key=lambda bp: (-bp[1]["tenure"], bp[0]["bank"]))
    seen, lines = set(), []
    for b, p in rows:
        if (b["bank"], p["tenure"]) in seen:
            continue
        seen.add((b["bank"], p["tenure"]))
        blocked = emi_blocked(b["bank"], p["tenure"], price or p["total"], cards, p["total"], p.get("discount"))
        lines.append(f"\U0001F4C5No Cost EMI: {b['bank']} {p['tenure']}M × {fmt_inr(p['monthly'])}/m → Blocked on card (OTP): {fmt_inr(blocked)}")
        if len(lines) >= limit:
            break
    return lines


def target_allows(target: Optional[float], final_amount: float) -> bool:
    if target:
        return final_amount <= target * (1 + TARGET_TOL / 100.0)
    return not TARGET_ONLY


def link_for(asin: str) -> str:
    return f"{BASE}/dp/{asin}" + (f"?tag={AFFILIATE_TAG}" if AFFILIATE_TAG else "")


def short_bank(name: str) -> str:
    n = re.sub(r"(?i)\b(credit|debit|card|bank|emi|instaemi|limited|ltd|small finance|mastercard|no swipe)\b", " ", name or "")
    n = re.sub(r"\s+", " ", n).strip() or (name or "").strip()
    return n + (" Debit" if re.search(r"(?i)debit", name or "") else "")


def banks_from(cards: Optional[Dict[str, Any]], emi: Optional[List[Dict[str, Any]]]) -> List[str]:
    """Every bank that has an offer on the product (payment-offers popup first, then the EMI popup), short names, no repeats."""
    out: List[str] = []
    seen: set = set()
    names = [c["bank"] for c in (cards or {}).get("full", [])] + [c["bank"] for c in (cards or {}).get("emi", [])] + [b["bank"] for b in (emi or [])]
    for nm in names:
        sb = short_bank(nm)
        if sb and sb.lower() not in seen:
            seen.add(sb.lower())
            out.append(sb)
    return out


def lowest_emi(price: float, emi: Optional[List[Dict[str, Any]]], cards: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    """Lowest amount blocked on the card over every bank's No Cost EMI plan (EMI popup) -> {blocked, bank, tenure, monthly, tied:[banks]}"""
    best: Optional[Dict[str, Any]] = None
    for b in emi or []:
        for p in b["nocost"]:
            blocked = emi_blocked(b["bank"], p["tenure"], price or p["total"], cards, p["total"], p.get("discount"))
            if best is None or blocked < best["blocked"] - 0.5:
                best = {"blocked": blocked, "bank": b["bank"], "tenure": p["tenure"], "monthly": p["monthly"], "tied": [short_bank(b["bank"])]}
            elif abs(blocked - best["blocked"]) <= 0.5 and short_bank(b["bank"]) not in best["tied"]:
                best["tied"].append(short_bank(b["bank"]))
    return best


def build_message(asin: str, cur: Dict[str, Any], prev_price: Optional[float], events: List[Dict[str, Any]], emi: List[Dict[str, Any]],
                  best: Optional[Dict[str, Any]] = None, cards: Optional[Dict[str, Any]] = None, old_banks: Optional[List[str]] = None) -> str:
    price = cur["price"]
    final = best["amount"] if best and best.get("how") else price
    price_line = f"\U0001F4B0Selling Price: {fmt_inr(price)}"
    if prev_price and prev_price > price:
        price_line += f"------Previous Price: {fmt_inr(prev_price)} (Drop: {fmt_inr(prev_price - price)})"
    score = deal_score(final, cur.get("mrp"), prev_price)
    now = datetime.datetime.now(IST).strftime("%d %b %Y, %I:%M %p IST")
    title = "\U0001F6A8Amazon Flash Deal" + (f" {HANDLE}" if HANDLE else "")
    lines = [title, "",
             f"\U0001F4E6Product: {htmllib.escape(cur.get('title') or asin)}",
             price_line,
             f"⚡️Final Amount (Blocked on Card): {fmt_inr(final)}",
             f"\U0001F3AFDeal Score: {score}/100 ({score_label(score)})",
             f"⏳Detected At: {now}", ""]
    if best and best.get("how"):
        lines += ["\U0001F3E6Bank Offer: " + htmllib.escape(best["how"]), ""]
    if cur.get("seller") or cur.get("in_stock") is not None:
        lines += ["\U0001F3EASeller: " + htmllib.escape(cur.get("seller") or "-") + (" | \u2705In stock" if cur.get("in_stock", True) else " | \u274cOut of stock")]
    low = lowest_emi(price, emi, cards)
    if low:
        extra = [b for b in low["tied"] if short_bank(low["bank"]) != b][:4]
        lines += [f"\U0001F4C5Lowest No Cost EMI: {htmllib.escape(low['bank'])} {low['tenure']}M × {fmt_inr(low['monthly'])}/m → Blocked on card (OTP): {fmt_inr(low['blocked'])}"
                  + (f" (same with {htmllib.escape(', '.join(extra))}{' ...' if len(low['tied']) > 5 else ''})" if extra else "")]
    banks = banks_from(cards, emi)
    if banks:
        old = {x.lower() for x in (old_banks or [])}
        lines += ["\U0001F4B3Offers on card: " + htmllib.escape(", ".join((("\U0001F195" if (old and b.lower() not in old) else "") + b) for b in banks[:14]) + (" ..." if len(banks) > 14 else ""))]
    if lines[-1] != "":
        lines.append("")
    if any(e["kind"] == "EMI_NEW" for e in events) or not any(e["kind"] == "PRICE_DROP" for e in events):
        lines += [htmllib.escape(x) for x in best_emi_lines(emi, 3, cards, price)] or []
        if lines[-1] != "":
            lines.append("")
    reasons = [e["reason"] for e in events if e["kind"] != "OFFER_NEW"]
    new_offers = [e["reason"].replace("New offer: ", "") for e in events if e["kind"] == "OFFER_NEW"]
    if len(new_offers) > 3:
        reasons.append(f"{len(new_offers)} new offers: " + ", ".join(o.split(":")[0] for o in new_offers[:3]) + " ...")
    else:
        reasons += [f"New offer: {o}" for o in new_offers]
    coupons = [o for o in (cur.get("offers") or []) if str(o).startswith("Coupon:")]
    if coupons or any("Coupon:" in e.get("reason", "") for e in events):
        cs = coupons or [e["reason"].split("Coupon:", 1)[1].strip() for e in events if "Coupon:" in e.get("reason", "")]
        lines += ["\U0001F39F Coupon: " + htmllib.escape(", ".join(str(c).replace("Coupon: ", "") for c in cs)) + " - tick 'Apply coupon' on the product page before you buy", ""]
    lines += [f"\U0001F4A1Reason: {htmllib.escape('; '.join(reasons))}", "",
              f"\U0001F517{htmllib.escape(link_for(asin))}"]
    return "\n".join(lines)


# --------------------------------------------------------------------------- engine
def tg_route(store: "Store", category: Optional[str]) -> tuple:
    """Which Telegram bot + chat gets this category's alerts -> (bot_token, chat_id, reason_if_none).
    Order: dashboard setting > .env TELEGRAM_BOT_TOKEN_<CATEGORY> / TELEGRAM_CHAT_ID_<CATEGORY> > the default bot/chat."""
    key = (category or "other").upper()
    st = store.cat_get(category or "other")
    if not st["alerts"]:
        return None, None, f"alerts for '{category}' are switched off"
    token = st["bot_token"] or env(f"TELEGRAM_BOT_TOKEN_{key}") or BOT_TOKEN
    chat = st["chat_id"] or env(f"TELEGRAM_CHAT_ID_{key}") or CHAT_ID
    if not token:
        return None, None, f"no bot token for '{category}' (set one in the dashboard or TELEGRAM_BOT_TOKEN_{key}, or TELEGRAM_BOT_TOKEN)"
    if not chat:
        return None, None, f"no chat id for '{category}' (set one in the dashboard or TELEGRAM_CHAT_ID_{key}, or TELEGRAM_CHAT_ID)"
    return token, chat, ""


def parse_proxy_line(line: str) -> Optional[str]:
    """ip:port:user:pass | ip:port | user:pass@ip:port | full URL  ->  http://user:pass@ip:port"""
    from urllib.parse import quote
    s = (line or "").strip()
    if not s or s.startswith("#"):
        return None
    if "://" in s:
        return s
    p = s.split(":")
    if len(p) == 4:
        return f"http://{quote(p[2], safe='')}:{quote(p[3], safe='')}@{p[0]}:{p[1]}"
    if "@" in s:
        return "http://" + s
    if len(p) == 2:
        return f"http://{p[0]}:{p[1]}"
    return None


class ProxyEntry:
    def __init__(self, url: str, headers: Dict[str, str], transport: Optional[httpx.AsyncBaseTransport] = None):
        self.url = url
        self.label = url.rsplit("@", 1)[-1].split("://")[-1]          # ip:port, never the password
        kw: Dict[str, Any] = dict(headers=headers, timeout=20, follow_redirects=True)
        if transport is not None:
            kw["transport"] = transport
        else:
            kw["proxy"] = url
            kw["limits"] = httpx.Limits(max_connections=12, max_keepalive_connections=6)
        self.client = httpx.AsyncClient(**kw)          # its own cookie jar: cookies always come back from the IP that received them
        self.next_free = 0.0
        self.cool_until = 0.0
        self.fails = 0
        self.ok = 0
        self.refused = 0
        self.sess_ok = False                 # this IP holds a valid session (cookies in self.client)
        self.sess_born = 0.0
        self.sess_n = 0                      # requests made with this session
        self.sess_retry_at = 0.0             # session could not be opened: do not try again before this time
        self.sess_lock = asyncio.Lock()


class ProxyPool:
    """A fixed list of proxy IPs used in turn. Each IP is paced (IP_GAP between its requests); an IP that is refused IP_FAIL_LIMIT times in a row
    rests IP_COOLDOWN seconds. A retry therefore always goes out on a different IP."""
    def __init__(self, urls: List[str], headers: Dict[str, str], transport: Optional[httpx.AsyncBaseTransport] = None):
        self.entries = [ProxyEntry(u, headers, transport) for u in urls]
        self.lock = asyncio.Lock()
        self._start = 0
        self._warned = 0.0

    @classmethod
    def from_file(cls, path: str, headers: Dict[str, str]) -> Optional["ProxyPool"]:
        if not path or not os.path.exists(path):
            return None
        urls = []
        for ln in open(path, encoding="utf-8", errors="replace"):
            u = parse_proxy_line(ln)
            if u and u not in urls:
                urls.append(u)
        return cls(urls, headers) if urls else None

    async def acquire(self, only: Optional[List[ProxyEntry]] = None, gap: Optional[float] = None) -> ProxyEntry:
        async with self.lock:
            now = time.time()
            ents = only if only else self.entries
            g = IP_GAP if gap is None else gap
            n = len(ents)
            self._start = (self._start + 1) % n
            best, best_t = None, 0.0
            for i in range(n):
                e = ents[(self._start + i) % n]
                avail = max(e.next_free, e.cool_until, now)
                if best is None or avail < best_t:
                    best, best_t = e, avail
            if best_t - now > 5 and time.time() - self._warned > 60:
                self._warned = time.time()
                log(f"[proxies] all {n} proxy IPs are busy or resting - next request waits {best_t - now:.0f}s (add more IPs or raise IP_GAP_SECONDS only if you have few)")
            best.next_free = best_t + g + random.random() * g * 0.3
            wait = best_t - now
        if wait > 0:
            await asyncio.sleep(wait)
        return best

    def report(self, e: ProxyEntry, refused: bool) -> None:
        if refused:
            e.refused += 1
            e.fails += 1
            if SESSION_POOL_SIZE <= 0 or e.fails >= SESSION_REMINT_AFTER:
                e.sess_ok = False            # a refused session is dropped; (pool mode: only after SESSION_REMINT_AFTER refusals in a row)
            if e.fails >= IP_FAIL_LIMIT:
                e.fails = 0
                e.cool_until = time.time() + IP_COOLDOWN
                log(f"[proxies] {e.label} refused {IP_FAIL_LIMIT}x in a row - resting {IP_COOLDOWN / 60:.0f} min")
        else:
            e.ok += 1
            e.fails = 0

    def summary(self) -> str:
        now = time.time()
        resting = sum(1 for e in self.entries if e.cool_until > now)
        worst = sorted((e for e in self.entries if e.ok + e.refused >= 10), key=lambda e: -(e.refused / (e.ok + e.refused)))[:3]
        w = ", ".join(f"{e.label.split(':')[0]} {e.refused / (e.ok + e.refused) * 100:.0f}%" for e in worst)
        return f"{len(self.entries) - resting} of {len(self.entries)} IPs usable, {resting} resting" + (f" | most refused: {w}" if w else "")


class Engine:
    def __init__(self, store: Store, transport: Optional[httpx.AsyncBaseTransport] = None):
        global ENGINE
        ENGINE = self
        self.store = store
        self._base_headers: Dict[str, str] = {}
        self._mock = transport
        self.creators: Any = None            # creators.CreatorsClient, created on first use (HYBRID_MODE)
        self.loop: Optional[asyncio.AbstractEventLoop] = None
        self._api_off_until = 0.0
        self._coupon_seen: Dict[str, float] = {}      # asin -> when its page was last opened for a coupon look (API-only mode)
        self._fill_since = 0.0
        self._pace_log = 0.0
        self._quota_log = 0.0
        self._api_fail = 0
        self._screen_fail = 0
        self._screen_off_until = 0.0
        headers = {"User-Agent": UA, "Accept-Language": "en-IN,en;q=0.9", "Accept-Encoding": "gzip, deflate",
                   "X-Requested-With": "XMLHttpRequest", "Accept": "*/*"}
        if COOKIE:
            headers["Cookie"] = COOKIE
        kw = dict(headers=headers, timeout=20, follow_redirects=True)
        if transport is None:
            kw["proxy"] = PROXY
            kw["limits"] = httpx.Limits(max_connections=max(20, CONCURRENCY * 2))
        else:
            kw["transport"] = transport
        self.http = httpx.AsyncClient(**kw)
        self._base_headers = headers
        self._pool_saved = ProxyPool.from_file(PROXY_FILE, headers) if transport is None else None
        self.pool = self._pool_saved if PROXY_ON else None
        self._active: List[ProxyEntry] = []             # SESSION_POOL_SIZE mode: the sessions in use right now
        self._pool_lock = asyncio.Lock()
        if not COOKIE_JAR:
            async def _drop_cookies(resp):  # noqa: ANN001
                self.http.cookies.clear()
            self.http.event_hooks["response"] = [_drop_cookies]
        self.tg = httpx.AsyncClient(timeout=15, transport=transport) if transport else httpx.AsyncClient(timeout=15)
        self.rps = MAX_RPS
        self._next = 0.0
        self._cut_at = 0.0
        self._gate_lock = asyncio.Lock()
        self._sent = 0
        self._pause_until = 0.0
        self._prio_log = 0.0
        self._recent_blocks: List[float] = []
        self._retry_logged = 0
        self.conc = CONCURRENCY
        self.sem = asyncio.Semaphore(CONCURRENCY)
        self.blocked_streak = 0
        self.stats = {"checked": 0, "alerts": 0, "blocked": 0, "errors": 0}

    async def gate(self) -> None:
        """Global rate limiter: spaces every Amazon request at least 1/self.rps seconds apart."""
        async with self._gate_lock:
            now = time.time()
            if self._pause_until > now:
                self._next = max(self._next, self._pause_until)
            wait = max(0.0, self._next - now)
            gap = 1.0 / max(0.1, self.rps)
            if self._sent < RAMP_REQUESTS:
                gap = max(gap, RAMP_GAP)
            self._sent += 1
            self._next = max(now, self._next) + gap
        if wait:
            await asyncio.sleep(wait)

    def slow_down(self) -> None:
        if not AUTO_SLOWDOWN:
            return
        now = time.time()
        self._recent_blocks = [x for x in self._recent_blocks if now - x < 15] + [now]
        if len(self._recent_blocks) < THROTTLE_BURST:
            return
        if time.time() - self._cut_at > 20:     # cut at most once per 20 s
            self._cut_at = time.time()
            self.rps = max(0.4, MAX_RPS * 0.25, self.rps * 0.85)
            self._pause_until = time.time() + THROTTLE_PAUSE
            log(f"[rate] Amazon throttled us - request rate lowered to {self.rps:.2f}/s and all requests paused {THROTTLE_PAUSE:.0f}s to let the IPs cool down")

    def note(self, ep: str, r: "httpx.Response", asin: str = "", quiet: bool = False) -> Optional[str]:
        """Record every Amazon response by endpoint; returns the block reason or None. Saves one sample page per reason."""
        reason = block_reason(r.status_code, r.text)
        e = STATE["by_ep"].setdefault(ep, {"ok": 0, "blocked": 0})
        STATE["rps"] = round(self.rps, 2)
        if reason and r.status_code in (429, 503) and not quiet:
            self.slow_down()
        STATE["recent"].append((time.time(), 1 if reason else 0))
        if len(STATE["recent"]) > 3000:
            del STATE["recent"][:1000]
        if not reason:
            e["ok"] += 1
            return None
        e["blocked"] += 1
        STATE["reasons"][reason] = STATE["reasons"].get(reason, 0) + 1
        if reason not in STATE["samples"]:
            fn = "blocked_" + re.sub(r"[^a-z0-9]+", "_", reason.lower()).strip("_") + ".txt"
            hdr = {k: v for k, v in r.headers.items() if k.lower() in ("retry-after", "server", "x-amz-cf-id", "x-cache", "x-amzn-requestid", "content-type", "via")}
            try:
                open(fn, "w", encoding="utf-8").write(f"endpoint={ep} asin={asin} status={r.status_code}\nheaders={hdr}\n\n{r.text[:3000]}")
            except Exception:  # noqa: BLE001
                pass
            STATE["samples"][reason] = fn
            log(f"[blocked] first '{reason}' on {ep} ({asin}) - sample saved to {fn} | headers={hdr}")
        return reason

    async def _send(self, url: str, headers: Optional[Dict[str, str]] = None, timeout: float = 20):
        """One GET, on the shared client or (with a proxy list) on the next free proxy IP. Returns (response, pool_entry_or_None)."""
        await self.gate()
        if self.pool is None:
            return await self.http.get(url, headers=headers, timeout=timeout), None
        if SESSION_MODE and SESSION_POOL_SIZE > 0:
            e = await self._pool_pick()
        else:
            e = await self.pool.acquire()
        if SESSION_MODE and SESSION_POOL_SIZE <= 0:
            await self._ensure_session(e)
            if SESSION_STRICT and not e.sess_ok:
                for _ in range(40):          # this IP has no session: take the next free IP (opening its session if it has none yet)
                    e = await self.pool.acquire()
                    await self._ensure_session(e)
                    if e.sess_ok:
                        break
                else:
                    STATE["sess_none"] = STATE.get("sess_none", 0) + 1
                    raise RuntimeError("no proxy IP holds a session (SESSION_STRICT=on) - Amazon is not giving sessions to these IPs")
        try:
            r = await e.client.get(url, headers=headers, timeout=timeout)
        except Exception:
            self.pool.report(e, True)
            raise
        if not SESSION_MODE and env("COOKIE_JAR", "on").lower() in ("off", "0", "no", "false"):
            e.client.cookies.clear()
        return r, e

    def _pool_valid(self, e: "ProxyEntry", now: float) -> bool:
        return e.sess_ok and e.cool_until <= now and e.sess_n < SESSION_POOL_MAX_REQUESTS and now - e.sess_born < SESSION_MAX_AGE

    async def _pool_refill(self) -> None:
        """Keep exactly SESSION_POOL_SIZE live sessions, every one on a DIFFERENT proxy IP. A session that stopped working (refused
        SESSION_REMINT_AFTER times in a row, or too old) is dropped and replaced by a new session on a fresh IP."""
        now = time.time()
        keep = [e for e in self._active if self._pool_valid(e, now)]
        dropped = [e for e in self._active if e not in keep]
        for e in dropped:
            e.sess_ok = False
            e.client.cookies.clear()
        self._active = keep
        opened = 0
        for _ in range(6):
            need = SESSION_POOL_SIZE - len(self._active)
            if need <= 0:
                break
            now = time.time()
            cands = [e for e in self.pool.entries if e not in self._active and e.cool_until <= now and now >= e.sess_retry_at]
            if not cands:
                break
            pick = random.sample(cands, min(len(cands), need))
            await asyncio.gather(*(self._ensure_session(e) for e in pick))
            for e in pick:
                if e.sess_ok:
                    self._active.append(e)
                    opened += 1
        if dropped:
            STATE["sess_replaced"] = STATE.get("sess_replaced", 0) + len(dropped)
            if STATE["sess_replaced"] <= 20 or STATE["sess_replaced"] % 25 == 0:
                log(f"[session] replaced {len(dropped)} failed/old session(s) ({', '.join(e.label.split(':')[0] for e in dropped)}) with {opened} new one(s) on other IPs | {len(self._active)} of {SESSION_POOL_SIZE} live | replaced so far: {STATE['sess_replaced']}")

    async def _pool_pick(self) -> "ProxyEntry":
        now = time.time()
        if len(self._active) < SESSION_POOL_SIZE or not all(self._pool_valid(e, now) for e in self._active):
            async with self._pool_lock:
                now = time.time()
                if len(self._active) < SESSION_POOL_SIZE or not all(self._pool_valid(e, now) for e in self._active):
                    await self._pool_refill()
        if not self._active:
            STATE["sess_none"] = STATE.get("sess_none", 0) + 1
            raise RuntimeError("no proxy IP could open a session (SESSION_POOL_SIZE mode) - Amazon is not giving sessions to these IPs")
        e = await self.pool.acquire(only=list(self._active), gap=SESSION_POOL_IP_GAP)
        e.sess_n += 1
        STATE["sess_reused"] = STATE.get("sess_reused", 0) + 1
        return e

    def sessions_live(self) -> int:
        return (sum(1 for e in self._active if e.sess_ok) if SESSION_POOL_SIZE > 0 else sum(1 for e in self.pool.entries if e.sess_ok)) if self.pool else 0

    async def premint_sessions(self) -> None:
        """At start: every proxy IP opens its session (a few at a time, in the background) so the workers find them ready."""
        if not (SESSION_MODE and self.pool):
            return
        if SESSION_POOL_SIZE > 0:
            t0 = time.time()
            async with self._pool_lock:
                await self._pool_refill()
            log(f"[session] pool ready in {time.time() - t0:.0f}s: {len(self._active)} of {SESSION_POOL_SIZE} sessions open, each on its own IP ({', '.join(e.label.split(':')[0] for e in self._active)}) | failed to open: {STATE.get('sess_failed', 0)}")
            return
        ents = self.pool.entries
        sem = asyncio.Semaphore(SESSION_PREMINT_CONC)
        t0, done = time.time(), 0
        b0 = STATE.get("sess_bytes", 0)

        async def one(e: "ProxyEntry") -> None:
            nonlocal done
            async with sem:
                await self._ensure_session(e)
            done += 1
            if done % 100 == 0:
                log(f"[session] opening sessions: {done} of {len(ents)} IPs tried | {self.sessions_live()} live, {STATE.get('sess_failed', 0)} failed")
        await asyncio.gather(*(one(e) for e in ents))
        mb = (STATE.get("sess_bytes", 0) - b0) / 1024 / 1024
        kinds = ", ".join(f"{k} x{v}" for k, v in sorted(STATE.get("sess_fail_kinds", {}).items(), key=lambda x: -x[1])[:3]) or "none"
        log(f"[session] done in {time.time() - t0:.0f}s: {self.sessions_live()} of {len(ents)} IPs hold a session | failed: {STATE.get('sess_failed', 0)} ({kinds}) | home-page visits used {mb:.0f} MB of proxy data")

    async def _ensure_session(self, e: "ProxyEntry") -> None:
        """SESSION_MODE: make sure this proxy IP holds a normal browser-like session. One visit to the home page gives it Amazon's own
        session cookies; they are then re-used for SESSION_MAX_REQUESTS requests / SESSION_MAX_AGE minutes. Nothing is faked or solved: if Amazon
        answers the visit with a challenge page instead of a session, that IP simply goes on without one and is asked again later."""
        now = time.time()
        if e.sess_ok and e.sess_n < SESSION_MAX_REQUESTS and now - e.sess_born < SESSION_MAX_AGE:
            e.sess_n += 1
            STATE["sess_reused"] = STATE.get("sess_reused", 0) + 1
            return
        if now < e.sess_retry_at:
            return
        async with e.sess_lock:
            now = time.time()
            if e.sess_ok and e.sess_n < SESSION_MAX_REQUESTS and now - e.sess_born < SESSION_MAX_AGE:
                return                       # another request on this IP opened it while we waited
            e.client.cookies.clear()
            e.sess_ok = False
            try:
                r = await e.client.get(SESSION_URL, timeout=20)
                why = block_reason(r.status_code, r.text)
                STATE["sess_bytes"] = STATE.get("sess_bytes", 0) + len(r.content)
                have = any(c.name == "session-id" for c in e.client.cookies.jar)
                if r.status_code == 200 and not why and have:
                    e.sess_ok, e.sess_born, e.sess_n = True, time.time(), 0
                    STATE["sess_minted"] = STATE.get("sess_minted", 0) + 1
                else:
                    e.client.cookies.clear()
                    e.sess_retry_at = time.time() + SESSION_RETRY_AFTER
                    STATE["sess_failed"] = STATE.get("sess_failed", 0) + 1
                    k = f"HTTP {r.status_code}" + (f" {why}" if why else " no session cookie")
                    kinds = STATE.setdefault("sess_fail_kinds", {})
                    kinds[k] = kinds.get(k, 0) + 1
                    if kinds[k] == 1:
                        log(f"[session] could not open a session on {e.label}: {k} (this kind is counted, not logged again)")
            except Exception as ex:  # noqa: BLE001
                e.client.cookies.clear()
                e.sess_retry_at = time.time() + SESSION_RETRY_AFTER
                STATE["sess_failed"] = STATE.get("sess_failed", 0) + 1
                kinds = STATE.setdefault("sess_fail_kinds", {})
                k = type(ex).__name__
                kinds[k] = kinds.get(k, 0) + 1
            await asyncio.sleep(IP_GAP * (0.7 + random.random() * 0.5))      # the visit counted as a request on this IP: keep its pace

    async def raw_get(self, url: str, headers: Optional[Dict[str, str]] = None, timeout: float = 20):
        r, e = await self._send(url, headers, timeout)
        if e is not None:
            self.pool.report(e, bool(block_reason(r.status_code, r.text)))
        return r

    async def _get(self, url: str, headers: Dict[str, str], asin: str = "", retry_empty: bool = True):
        """GET with retry: a refused answer (503/robot page/empty 200) is tried again with a clean session and a short pause.
        Only the last answer is returned, so one-off refusals (cold session right after start) never count as 'blocked'."""
        r = None
        for attempt in range(1, BLOCK_RETRIES + 2):
            h = headers
            if self.pool is None and (NEW_CONN_ALWAYS or (attempt > 1 and FRESH_CONN)):
                h = {**headers, "Connection": "close"}          # closes the tunnel after this answer -> the next request gets a new connection / exit IP
            r, entry = await self._send(url, h)
            why = block_reason(r.status_code, r.text)
            if entry is not None:
                self.pool.report(entry, bool(why) and why != "empty 200 response")
                if why:
                    if not SESSION_MODE:
                        entry.client.cookies.clear()           # a refused session is not reused (session modes drop it via report() and clear it only when it is replaced, so requests already on their way never go out cookie-less)
            if why == "empty 200 response" and not retry_empty:
                return r            # EMI / offers popups can legitimately be (almost) empty - not worth 5 retries
            if attempt == 1:
                STATE["first_try"] = STATE.get("first_try", 0) + 1
                if why:
                    STATE["first_refused"] = STATE.get("first_refused", 0) + 1
            if not why or attempt > BLOCK_RETRIES:
                if why is None and attempt > 1:
                    STATE["retried_ok"] = STATE.get("retried_ok", 0) + 1
                return r
            STATE["retried"] = STATE.get("retried", 0) + 1
            self.note("retried request", r, asin, quiet=True)      # keeps the reason counts + first sample page, without cutting the rate
            if self._retry_logged < 5 and not SIMPLE:
                self._retry_logged += 1
                log(f"[retry] {asin}: {why} - trying again ({attempt}/{BLOCK_RETRIES}) with a clean session")
            if self.pool is None:
                self.http.cookies.clear()      # a half-built session cookie from the first refused answer can poison the next request
            await asyncio.sleep(0.2 * attempt + random.random() * 0.3)   # short pause: the retry goes out on a different connection, so waiting long gains nothing
        return r

    async def fetch_twister(self, asins: List[str]):
        """One request, several products: price + availability only (no seller, offers or EMI)."""
        url = (f"{BASE}/gp/product/ajax/twisterDimensionSlotsDefault?isDimensionSlotsAjax=1&asinList={','.join(asins)}&vs=1&asin={asins[0]}"
               f"&showFancyPrice=false&twisterFlavor=twisterPlusInlineTwister1D&deviceType=mobile")
        return await self._get(url, {"Referer": f"{BASE}/dp/{asins[0]}", "Accept": "text/html,*/*"}, asins[0], retry_empty=False)

    async def screen(self, rows: List[sqlite3.Row]) -> List[sqlite3.Row]:
        """Price-screen due products in batches. A product that is in stock and priced far above its sheet reference needs no full check
        (no offer can bring it down to the reference): its price is saved and it is done for this interval. Everything else is returned
        for the normal full check. Any problem (refused, unreadable, off for now) simply returns the rows untouched."""
        if not SCREEN_ON or REFS is None or not rows or time.time() < self._screen_off_until:
            return rows
        cand = []
        for r in rows:
            if r["target_price"] or not r["title"] or not r["price"]:
                continue                       # products with your own target, or never fully checked yet, always get the full check
            m = REFS.match(r["title"])
            if m:
                cand.append((r, m[0]))
        if not cand:
            return rows
        done: set = set()

        async def one(group):
            async with self.sem:
                try:
                    resp = await self.fetch_twister([g[0]["asin"] for g in group])
                except Exception:  # noqa: BLE001
                    self._screen_fail += 1
                    return
            if resp.status_code != 200 or block_reason(resp.status_code, resp.text):
                self._screen_fail += 1
                self.note("screening", resp, group[0][0]["asin"], quiet=True)
                return
            got = parse_twister(resp.text)
            if not got:
                self._screen_fail += 1
                return
            self._screen_fail = 0
            STATE["screen_req"] = STATE.get("screen_req", 0) + 1
            for r, ref in group:
                g = got.get(r["asin"])
                if not g or not g["available"] or not g["price"]:
                    continue
                p = g["price"]
                if 0.4 * p <= ref < p / (1 + REF_SKIP_PCT / 100.0):
                    fields: Dict[str, Any] = {"price": p, "in_stock": 1, "last_checked": time.time(), "fails": 0}
                    self.store.update(r["asin"], **fields)
                    if r["price"] != p or not r["in_stock"]:
                        self.store.history(r["asin"], p, True)
                    done.add(r["asin"])
                    STATE["screened"] = STATE.get("screened", 0) + 1

        groups = [cand[i:i + SCREEN_BATCH] for i in range(0, len(cand), SCREEN_BATCH)]
        await asyncio.gather(*(one(g) for g in groups))
        if self._screen_fail >= 3:
            self._screen_off_until = time.time() + 1800
            self._screen_fail = 0
            log("[screen] 3 screening requests in a row failed - screening paused for 30 min, full checks continue as normal")
        return [r for r in rows if r["asin"] not in done]

    async def fetch_aod(self, asin: str):
        url = f"{BASE}/gp/product/ajax/aodAjaxMain/ref=dp_aod_NEW_mbc?asin={asin}&m=&qid=&smid=&sourcecustomerorglistid=&sourcecustomerorglistitemid=&sr=&pc=dp"
        return await self._get(url, {"Referer": f"{BASE}/dp/{asin}"}, asin)

    async def fetch_emi(self, asin: str, seller_id: Optional[str]):
        url = f"{BASE}/gp/product/ajax/emiMenueSVAjaxExperience?asin={asin}&showFeatures=inEmiPopOver-fetch%2Cinemi&deviceType=desktop"
        if seller_id:
            url += f"&merchantId={seller_id}"
        return await self._get(url, {"Referer": f"{BASE}/dp/{asin}", "Accept": "text/html; charset=utf-8"}, asin, retry_empty=False)

    async def fetch_offers(self, asin: str, listing_id: str):
        url = (f"{BASE}/hz/smx/offerApplication/secondaryView?_encoding=UTF8&buyingOptionType=NEW&buyingOptionIndex=0"
               f"&isSmxSecondaryCall=true&asin={asin}&offerListingId={listing_id}")
        return await self._get(url, {"Referer": f"{BASE}/dp/{asin}", "Accept": "text/html, */*"}, asin, retry_empty=False)

    # ------------------------------------------------------------------ dashboard controls
    def proxy_info(self) -> Dict[str, Any]:
        masked = re.sub(r"//[^@/]*@", "//***@", PROXY_SAVED) if PROXY_SAVED else ""
        return {"configured": bool(PROXY_SAVED or self._pool_saved), "on": bool(PROXY or self.pool), "url": masked,
                "list": len(self._pool_saved.entries) if self._pool_saved else 0}

    async def set_proxy_url(self, url: str) -> Dict[str, Any]:
        """New proxy address from the dashboard (empty = remove it). Saved in .env as PROXY_URL and used from the next request, no restart."""
        global PROXY_SAVED
        url = (url or "").strip().strip("\"'")
        if url:
            try:
                u = httpx.URL(url)
            except Exception:  # noqa: BLE001
                raise ValueError("that is not a proxy address - write it like http://user:password@host:port")
            if u.scheme not in ("http", "https", "socks5", "socks5h") or not u.host or not u.port:
                raise ValueError("write it like http://user:password@host:port (the scheme, host and port are needed)")
        PROXY_SAVED = url or None
        env_set("PROXY_URL", url)
        log(f"[control] proxy address {'changed' if url else 'removed'} from the dashboard" + (f" (host {httpx.URL(url).host}:{httpx.URL(url).port})" if url else ""))
        return await self.set_proxy(bool(url))          # saving an address also switches the proxy on

    async def set_proxy(self, on: bool) -> Dict[str, Any]:
        """Proxy ON/OFF without a restart: a fresh client is swapped in (requests already on their way finish on the old one)."""
        global PROXY, PROXY_ON
        PROXY_ON = bool(on)
        PROXY = PROXY_SAVED if on else None
        kw: Dict[str, Any] = dict(headers=self._base_headers, timeout=20, follow_redirects=True)
        if self._mock is None:
            kw["proxy"] = PROXY
            kw["limits"] = httpx.Limits(max_connections=max(20, CONCURRENCY * 2))
        else:
            kw["transport"] = self._mock
        old = self.http
        self.http = httpx.AsyncClient(**kw)
        if not COOKIE_JAR:
            async def _drop_cookies(resp):  # noqa: ANN001
                self.http.cookies.clear()
            self.http.event_hooks["response"] = [_drop_cookies]
        self.pool = self._pool_saved if on else None
        env_set("PROXY_ENABLED", "on" if on else "off")
        log(f"[control] proxy switched {'ON' if on else 'OFF'} from the dashboard" + ("" if on else " - requests now leave directly from this server's own IP"))
        asyncio.get_running_loop().call_later(60, lambda: asyncio.ensure_future(old.aclose()))
        return self.proxy_info()

    async def proxy_check(self, n: int = 6) -> Dict[str, Any]:
        """Is the proxy working and is Amazon blocking it? Shows the exit IP (and who owns it) and sends n normal product calls, no retries."""
        async def ipinfo(client: httpx.AsyncClient) -> Dict[str, Any]:
            try:
                j = (await client.get("https://ipinfo.io/json", timeout=15)).json()
                return {"ip": j.get("ip"), "org": j.get("org"), "city": j.get("city")}
            except Exception as e:  # noqa: BLE001
                return {"error": type(e).__name__}
        out: Dict[str, Any] = {"at": time.time(), "proxy_on": bool(PROXY or self.pool), "tests": []}
        out["exit"] = await ipinfo(self.http)
        if PROXY or self.pool:
            async with httpx.AsyncClient(timeout=15) as direct:
                out["direct"] = await ipinfo(direct)
        with self.store.lock:
            asins = [r[0] for r in self.store.db.execute("SELECT asin FROM products ORDER BY RANDOM() LIMIT ?", (max(1, min(20, n)),))]
        for a in asins:
            t0 = time.time()
            url = f"{BASE}/gp/product/ajax/aodAjaxMain/ref=dp_aod_NEW_mbc?asin={a}&m=&qid=&smid=&sourcecustomerorglistid=&sourcecustomerorglistitemid=&sr=&pc=dp"
            try:
                r = await self.raw_get(url, {"Referer": f"{BASE}/dp/{a}"})
                out["tests"].append({"asin": a, "status": r.status_code, "blocked": block_reason(r.status_code, r.text), "ms": int((time.time() - t0) * 1000)})
            except Exception as e:  # noqa: BLE001
                out["tests"].append({"asin": a, "error": type(e).__name__, "ms": int((time.time() - t0) * 1000)})
            await asyncio.sleep(0.6)
        t = out["tests"]
        out["ok"] = sum(1 for x in t if not x.get("blocked") and not x.get("error") and x.get("status") == 200)
        out["blocked"] = sum(1 for x in t if x.get("blocked"))
        out["errors"] = sum(1 for x in t if x.get("error"))
        out["avg_ms"] = int(sum(x["ms"] for x in t) / len(t)) if t else 0
        STATE["proxy_check"] = out
        return out

    def creators_pause(self, n: int, paused: bool) -> Dict[str, Any]:
        """Pause / resume one Creators API account (kept in .env as CREATORS_n_PAUSED, so it survives a restart)."""
        cli = self._creators()
        if not any(a.n == n for a in cli.accounts):
            raise ValueError(f"account {n} is not set up")
        env_set(f"CREATORS_{n}_PAUSED", "on" if paused else "")
        cli.reload()
        k = len(cli.active())
        log(f"[control] Creators API account {n} {'PAUSED' if paused else 'resumed'} from the dashboard - {k} account(s) active")
        return {"ok": True, "active": k}

    def creators_limits(self, daily: float, gap: float) -> Dict[str, Any]:
        """The limits Amazon gave you (after they raised them): calls per day per account, and the pause between two calls of one account."""
        if not 100 <= daily <= 100_000_000:
            raise ValueError("daily limit per account: a number between 100 and 100,000,000")
        if not 0.05 <= gap <= 30:
            raise ValueError("gap between calls: seconds, between 0.05 and 30")
        env_set("CREATORS_DAILY_CAP", str(int(daily)))
        env_set("CREATORS_MIN_GAP", f"{gap:g}")
        cli = self._creators()
        cli.min_gap = gap
        log(f"[control] Creators API limits set from the dashboard: {int(daily):,} calls/day per account, one call every {gap:g} s per account")
        return {"ok": True}

    def offers_set(self, on: bool) -> bool:
        """Offer / EMI page checks on or off. Off = API-only, which needs hybrid mode and at least one working account."""
        global OFFER_CHECK
        if not on:
            if not HYBRID:
                raise ValueError("turn hybrid mode on first - API-only needs the Creators API")
            if not self._creators().accounts:
                raise ValueError("no Creators API account is configured")
        OFFER_CHECK = bool(on)
        env_set("OFFER_CHECK", "on" if on else "off")
        log(f"[control] offer / EMI page checks switched {'ON' if on else 'OFF (API-only: no product page is opened)'} from the dashboard")
        return OFFER_CHECK

    def hybrid_set(self, on: bool) -> bool:
        global HYBRID
        HYBRID = bool(on)
        env_set("HYBRID_MODE", "on" if on else "off")
        self._api_off_until = 0.0
        log(f"[control] hybrid mode (Creators API first) switched {'ON' if on else 'OFF'} from the dashboard")
        return HYBRID

    # ------------------------------------------------------------------ Creators API (hybrid)
    def creators_account_set(self, n: int, cid: str, secret: str, tag: str, version: str = "") -> Dict[str, Any]:
        """Add / change / remove (all three empty) Creators API account n from the dashboard. Saved in .env, used from the next call."""
        import creators as CR
        if not 1 <= n <= CR.MAX_ACCOUNTS:
            raise ValueError(f"account number must be 1 to {CR.MAX_ACCOUNTS}")
        cid, secret, tag, version = cid.strip(), secret.strip(), tag.strip(), version.strip()
        if cid or secret or tag:
            if not (cid and secret and tag):
                raise ValueError("fill Credential ID, Secret and Tag (or leave all three empty to remove the account)")
            if any(CR._placeholder(x) for x in (cid, secret, tag)) or re.search(r"\s", cid + secret + tag):
                raise ValueError("these look like placeholders or contain spaces - paste the real values")
            if not re.fullmatch(r"[A-Za-z0-9_-]{3,40}", tag):
                raise ValueError("a tag looks like teamamit-21")
            if version and not re.fullmatch(r"\d+(\.\d+)?", version):
                raise ValueError("version looks like 3.2")
        env_set(f"CREATORS_{n}_ID", cid)
        env_set(f"CREATORS_{n}_SECRET", secret)
        env_set(f"CREATORS_{n}_TAG", tag)
        if cid and version:
            env_set(f"CREATORS_{n}_VERSION", version)
        k = self._creators().reload()
        self._api_off_until = 0.0
        self._api_fail = 0
        log(f"[control] Creators API account {n} {'saved (' + tag + ')' if cid else 'removed'} from the dashboard - {k} account(s) in use, about {k} call(s)/s")
        return {"ok": True, "accounts": k}

    def load_rules(self) -> None:
        self.store.filters_load()
        n = self.store.price_cleanup()
        if n:
            log(f"[cleanup] removed {n} crawler-added mobiles/laptops cheaper than the minimum price (MIN_PRICE_MOBILES / MIN_PRICE_LAPTOPS)")
        text = self.store.kv_get("prio_rules")
        if text is None:
            text = DEFAULT_RULES
            self.store.kv_set("prio_rules", text)
        errs = set_rules(text)
        log(f"[priority] {len(PRIO_RULES)} model rule(s) loaded" + (f" | problems: {'; '.join(errs)}" if errs else ""))

    async def _cycle_rest(self) -> None:
        """A complete cycle is done (nothing is due any more): rest CYCLE_GAP seconds so the API limit is spread over the day.
        The rest ends early for a forced recheck (nightly 12 o'clock, or the dashboard / Telegram 'recheck now') and when you pause."""
        until = time.time() + CYCLE_GAP
        epoch = self.store.force_epoch
        STATE["gap_until"] = until
        log(f"[cycle] complete - every due product is checked. Resting {CYCLE_GAP / 60:g} min to spread the API limit (a forced recheck or Pause ends the rest)")
        while time.time() < until and not STATE["paused"] and self.store.force_epoch == epoch:
            await asyncio.sleep(2)
            self._nightly_force()
        STATE["gap_until"] = 0
        if self.store.force_epoch != epoch:
            log("[cycle] rest ended early: forced recheck")

    def _nightly_force(self) -> None:
        """Once a day at FORCE_RECHECK_AT: P0 + P1 products are re-checked in full. The first start only notes today's date."""
        if FORCE_RECHECK_AT.lower() in ("off", "no", "0", ""):
            return
        now = datetime.datetime.now(IST)          # Indian time, whatever time zone the server is set to
        today = now.strftime("%Y-%m-%d")
        try:
            hh, mm = (int(x) for x in FORCE_RECHECK_AT.split(":"))
        except ValueError:
            return
        last = self.store.kv_get("force_last")
        if last == today:
            return
        if last is None:
            self.store.kv_set("force_last", today)
            return
        if (now.hour, now.minute) >= (hh, mm):
            n = self.store.force_recheck(FORCE_TIERS)
            self.store.kv_set("force_last", today)
            log(f"[force] {FORCE_RECHECK_AT} recheck: {n} products ({'every product' if 'ALL' in FORCE_TIERS else '+'.join(FORCE_TIERS)}) are being checked in full now")

    def _api_accounts(self) -> int:
        try:
            return len(self._creators().active())
        except Exception:  # noqa: BLE001
            return 1

    def _creators(self) -> Any:
        if self.creators is None:
            import creators as CR
            self.creators = CR.CreatorsClient(self._mock)
            log("[creators] accounts loaded: " + (", ".join(f"{a.n} ({a.tag})" for a in self.creators.accounts) or "NONE - fill CREATORS_1_ID / _SECRET / _TAG in .env or the dashboard"))
            try:
                self.creators.load_state(json.loads(self.store.kv_get("creators_day") or "{}"))
            except Exception:  # noqa: BLE001
                pass
        return self.creators

    async def api_screen(self, rows: List[sqlite3.Row]) -> List[sqlite3.Row]:
        """Price + stock of the due products from the Creators API (10 per call). A product whose price is unchanged, that the page also
        showed in stock (or out of stock in both) and whose EMI/offers are still fresh needs no page request. Everything else goes on
        to the normal page check. Any API problem just returns the rows untouched (the old way keeps working)."""
        if not HYBRID or not rows:
            return rows
        if time.time() < self._api_off_until:
            if not OFFER_CHECK:         # API-only: nothing may open a page, so wait for the pause to end
                await asyncio.sleep(2)
                return []
            return rows
        import creators as CR
        cli = self._creators()
        if cli.active() and not cli.ready():       # every account is stopped (repeated 429s) or resting: nothing to send now
            if time.time() - self._pace_log >= 300:
                self._pace_log = time.time()
                at = datetime.datetime.fromtimestamp(cli.next_ready_at(), IST).strftime("%H:%M")
                log(f"[api] all Creators API accounts are stopped or resting - next try at {at} IST " + ("(page checks continue)" if OFFER_CHECK else "(API-only mode waits)"))
            if not OFFER_CHECK:
                await asyncio.sleep(5)
                return []
            return rows
        w = cli.budget_wait() if cli.active() else 0.0
        if w > 0:       # today's API quota is being used faster than the day passes: wait, the products stay due and are taken later (P0 first)
            STATE["api_paced"] = int(w)
            if time.time() - self._pace_log >= 300:
                self._pace_log = time.time()
                log(f"[api] daily budget: {cli.used_today()} of ~{int(cli.daily_cap())} calls used today - pacing, next calls in ~{int(w)} s. "
                    f"Longer check intervals or more accounts give more room (Priority tab shows the need)")
            await asyncio.sleep(min(w, 5.0))
            return []
        STATE["api_paced"] = 0
        api_only = not OFFER_CHECK

        def coupon_due(r: sqlite3.Row) -> bool:
            return bool(COUPON_TIERS) and ("ALL" in COUPON_TIERS or eff_priority(r) in COUPON_TIERS) and now - self._coupon_seen.get(r["asin"], 0) >= COUPON_EVERY
        if not cli.active():
            if cli.accounts:
                if time.time() - self._pace_log >= 300:
                    self._pace_log = time.time()
                    log("[api] every Creators API account is paused (dashboard) - " + ("page checks only" if OFFER_CHECK else "API-only mode waits"))
                if not OFFER_CHECK:
                    await asyncio.sleep(3)
                    return []
                return rows
            log("[api] HYBRID_MODE=on but no CREATORS_1_ID / _SECRET / _TAG in .env - " + ("API-only mode has nothing to work with, add an account" if not OFFER_CHECK else "using page checks only"))
            self._api_off_until = time.time() + 3600
            return rows if OFFER_CHECK else []
        while STATE.get("api_probe"):
            await asyncio.sleep(0.5)
        now = time.time()
        done: set = set()
        c0 = {k: STATE.get(k, 0) for k in ("api_same", "api_oos", "api_full", "api_calls")}
        ap0 = STATE.get("api_applied", 0)
        acc_used: List[int] = []

        async def one(group: List[sqlite3.Row]) -> None:
            try:
                raw = await cli.get_items([r["asin"] for r in group], used=acc_used)
            except Exception as e:  # noqa: BLE001
                if api_only:
                    done.update(r["asin"] for r in group)       # API-only: never fall back to the pages - the products stay due and are retried
                    await asyncio.sleep(3)
                self._api_fail += 1
                STATE["api_err"] = STATE.get("api_err", 0) + 1
                STATE["api_last_error"] = f"{type(e).__name__}: {_redact(str(e))[:200]}"
                if self._api_fail in (1, 5, 20):
                    log(f"[api] Creators API call failed ({self._api_fail} in a row): {STATE['api_last_error']} - " + ("they stay due and are retried (API-only mode)" if api_only else "these products get a normal page check"))
                if self._api_fail >= 20:
                    self._api_off_until = time.time() + 900
                    log("[api] 20 failures in a row - API screening paused for 15 min, page checks continue")
                return
            self._api_fail = 0
            STATE["api_calls"] = STATE.get("api_calls", 0) + 1
            got = CR.parse_items(raw)
            for r in group:
                g = got.get(r["asin"])
                if g is None:
                    STATE["api_unknown"] = STATE.get("api_unknown", 0) + 1
                    if api_only:       # Amazon sent nothing for it (not sold on amazon.in / no listing): look again in 30 min
                        self.store.update(r["asin"], last_checked=now, next_check=now + 1800)
                        done.add(r["asin"])
                    continue
                if api_only:
                    cur = {"title": g["title"] or r["title"], "price": g["price"] if g["in_stock"] else r["price"], "mrp": g["mrp"] or r["mrp"],
                           "in_stock": g["in_stock"], "seller": g["seller"] or r["seller"], "seller_id": r["seller_id"], "image": r["image"],
                           "offers": json.loads(r["offers"] or "[]"), "listing_id": None}
                    if coupon_due(r):
                        self._coupon_seen[r["asin"]] = now           # the API cannot show clip-coupons: this product gets ONE page look (price and coupon) - not marked done
                        continue
                    try:
                        await self._apply(r, cur, None, None)
                        STATE["api_applied"] = STATE.get("api_applied", 0) + 1
                        STATE["ok"] += 1
                        STATE["checks"] += 1
                    except Exception as e:  # noqa: BLE001
                        log(f"[api] could not process {r['asin']}: {type(e).__name__}: {_redact(str(e))[:120]}")
                        self.store.update(r["asin"], last_checked=now, next_check=now + 300)
                    done.add(r["asin"])
                    continue
                fields: Dict[str, Any] = {}
                if g["title"] and not r["title"]:
                    fields["title"] = g["title"]
                skip = False
                if not g["in_stock"]:
                    if not r["in_stock"] and r["last_checked"]:       # the API and the last page check both say: not available
                        skip = True
                        STATE["api_oos"] = STATE.get("api_oos", 0) + 1
                else:
                    same = bool(r["price"]) and abs(r["price"] - g["price"]) < 0.5 and bool(r["in_stock"])
                    fresh = bool(r["emi_checked"]) and now - r["emi_checked"] < EMI_INTERVAL
                    if same and fresh and r["baselined"]:
                        skip = True
                        STATE["api_same"] = STATE.get("api_same", 0) + 1
                if skip:
                    fields.update(last_checked=now, fails=0, next_check=0)
                    done.add(r["asin"])
                else:
                    STATE["api_full"] = STATE.get("api_full", 0) + 1
                if fields:
                    self.store.update(r["asin"], **fields)

        groups = [rows[i:i + 10] for i in range(0, len(rows), 10)]
        await asyncio.gather(*(one(g) for g in groups))
        d = {k: STATE.get(k, 0) - c0[k] for k in c0}
        if time.time() - self._quota_log >= 600:
            self._quota_log = time.time()
            q = cli.quota()
            when = ("at the pace of the last 15 min the quota is used up around " + datetime.datetime.fromtimestamp(q["exhaust_at"], IST).strftime("%H:%M")) if q["exhaust_at"] else "at this pace it lasts until the day ends"
            log(f"[api] quota today: {q['used']:,} of {q['cap']:,} calls used ({q['pct']}%), {q['left']:,} left | {q['per_min']} calls/min | {when}")
        try:
            self.store.kv_set("creators_day", json.dumps(cli.save_state()))
        except Exception:  # noqa: BLE001
            pass
        who = ", ".join(f"account {n} x{acc_used.count(n)}" for n in sorted(set(acc_used))) or "none"
        if api_only:
            pages = [r for r in rows if r["asin"] not in done and r["asin"] in self._coupon_seen and self._coupon_seen[r["asin"]] == now]
            log(f"[api-only] {len(rows)} products in {d['api_calls']} API call(s) [{who}]: {STATE.get('api_applied', 0) - ap0} updated, "
                + (f"{len(pages)} get a page look for coupons" if pages else "no product page opened"))
            return pages
        log(f"[api] {len(rows)} products in {d['api_calls']} API call(s) [{who}]: {len(done)} need no page request "
            f"({d['api_same']} price unchanged, {d['api_oos']} out of stock) | {len(rows) - len(done)} go on to the page check")
        return [r for r in rows if r["asin"] not in done]

    async def api_probe(self, account_n: int) -> Dict[str, Any]:
        """Measure the per-second limit of one account right now (see creators.CreatorsClient.probe) and remember the result."""
        cli = self._creators()
        a = next((x for x in cli.accounts if x.n == account_n), None)
        if a is None:
            return {"error": f"no account {account_n}"}
        with self.store.lock:
            row = self.store.db.execute("SELECT asin FROM products ORDER BY RANDOM() LIMIT 1").fetchone()
        STATE["api_probe"] = True
        try:
            res = await cli.probe(a, row[0] if row else "B0DSKMV3ZC")
        finally:
            STATE["api_probe"] = False
        hist = json.loads(self.store.kv_get("creators_probe") or "[]")
        hist.append({**res, "account": a.n, "tag": a.tag})
        self.store.kv_set("creators_probe", json.dumps(hist[-30:]))
        log(f"[api] limit probe account {a.n} ({a.tag}): {res.get('tps', 0)} requests/second sustained ({res.get('calls', 0)} calls used)")
        return res

    def creators_info(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {"hybrid": HYBRID, "offers": OFFER_CHECK, "accounts": [], "probes": json.loads(self.store.kv_get("creators_probe") or "[]"),
                               "counters": {k: STATE.get(k, 0) for k in ("api_calls", "api_same", "api_oos", "api_full", "api_err", "api_unknown")},
                               "last_error": STATE.get("api_last_error", ""), "rate60": 0.0, "paced": STATE.get("api_paced", 0), "used": 0, "cap_day": 0}
        try:
            cli = self._creators()
            out["accounts"] = cli.stats()
            out["rate60"] = cli.rate60()
            out["used"], out["cap_day"] = cli.used_today(), int(cli.daily_cap())
            out["quota"] = cli.quota()
        except Exception as e:  # noqa: BLE001
            out["last_error"] = f"{type(e).__name__}: {e}"
        return out

    async def warmup(self, rows: List[sqlite3.Row]) -> None:

        """Before the 50 workers start: open the site like a browser and make 2 normal product calls one after another,
        so the first real requests do not arrive with an empty session (the cause of 'first ~13 requests blocked')."""
        if not WARMUP:
            return
        try:
            r = await self.raw_get(BASE + "/", {"Accept": "text/html,application/xhtml+xml,*/*;q=0.8", "X-Requested-With": ""})
            log(f"[warmup] amazon.in home page: HTTP {r.status_code}{' (' + (block_reason(r.status_code, r.text) or 'ok') + ')'}")
        except Exception as e:  # noqa: BLE001
            log(f"[warmup] home page: {type(e).__name__}")
        live = [r for r in rows if r["price"] and not r["fails"]] or rows
        for row in live[:2]:
            try:
                r = await self.fetch_aod(row["asin"])
                log(f"[warmup] product call {row['asin']}: HTTP {r.status_code} {block_reason(r.status_code, r.text) or 'ok'}")
            except Exception as e:  # noqa: BLE001
                log(f"[warmup] product call: {type(e).__name__}")

    async def send(self, text: str, category: Optional[str] = None) -> bool:
        token, chat, why = tg_route(self.store, category)
        if not (token and chat):
            log(f"[telegram] not sent ({why})")
            return False
        if not ALERTS_ON:
            log("[telegram] not sent (TELEGRAM_ALERT_ENABLED is false)")
            return False
        for attempt in (1, 2, 3):
            try:
                r = await self.tg.post(f"https://api.telegram.org/bot{token}/sendMessage",
                                       json={"chat_id": chat, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True})
                if r.status_code == 200:
                    return True
                if r.status_code in (429, 500, 502, 503, 504):
                    await asyncio.sleep(attempt * 2)
                    continue
                log(f"[telegram] HTTP {r.status_code}: {r.text[:120]}")
                return False
            except Exception as e:  # noqa: BLE001
                log(f"[telegram] {type(e).__name__}: {e}")
                await asyncio.sleep(attempt * 2)
        return False

    async def check(self, row: sqlite3.Row) -> None:
        asin = row["asin"]
        if not self.store.cat_get(row["category"] or "other")["track"]:      # switched off after this pass started -> skip right away
            return
        async with self.sem:
            t_req = time.time()
            try:
                r = await self.fetch_aod(asin)
                STATE["checks"] += 1
                STATE["lat_ms"] += (time.time() - t_req) * 1000
                if STATE["checks"] % 100 == 0 and not SIMPLE:
                    ci = self.store.cycle_info()
                    log(f"[progress] {STATE['checks']} checks since start | this cycle: {ci['done']}/{ci['total']} products checked")
            except Exception as e:  # noqa: BLE001
                STATE["errors"] += 1
                self.stats["errors"] += 1
                self.store.update(asin, fails=row["fails"] + 1, next_check=time.time() + 60)
                _why = f"{type(e).__name__}: {_redact(str(e))[:140]}"
                STATE["err_kinds"] = STATE.get("err_kinds", {})
                STATE["err_kinds"][_why] = STATE["err_kinds"].get(_why, 0) + 1
                if STATE["err_kinds"][_why] in (1, 10, 100, 1000):      # the exact reason (e.g. 407 / 403 / 429 from the proxy) is shown, not every repeat
                    log(f"[fetch error] {asin}: {_why}  (seen {STATE['err_kinds'][_why]}x)")
                return
            if self.note("product page", r, asin):
                self.blocked_streak += 1
                self.stats["blocked"] += 1
                STATE["blocked"] += 1
                self.store.update(asin, next_check=time.time() + 180)   # don't hammer a blocked product every pass
                return
            self.blocked_streak = 0
            if r.status_code == 404:        # product removed / no offer page: not a block. Check again later instead of every pass.
                fails = row["fails"] + 1
                self.store.update(asin, fails=fails, last_checked=time.time(), next_check=time.time() + (86400 if fails >= 3 else 6 * 3600))
                if fails in (1, 3):
                    log(f"[gone] {asin} HTTP 404 (product page removed or not sold) - re-checking in {'24 h' if fails >= 3 else '6 h'}")
                return
            cur = parse_aod(r.text) if r.status_code == 200 else None
            if not cur or (not cur["price"] and not cur["title"]):
                fails = row["fails"] + 1
                self.stats["errors"] += 1
                self.store.update(asin, fails=fails, last_checked=time.time(),
                                  next_check=time.time() + (3600 if fails >= 5 else 120))
                return
            self.stats["checked"] += 1
            STATE["ok"] += 1
            in_stock = bool(cur["in_stock"])
            seller_id = cur["seller_id"] or row["seller_id"]
            emi = None
            need_extra = True      # EMI + offers popups: 2 extra requests, only worth it when the product could still reach its reference price
            if in_stock and cur["price"] and REFS is not None and REF_SKIP_PCT > 0:
                _m0 = REFS.match(cur["title"] or row["title"] or "")
                if _m0 and 0.4 * cur["price"] <= _m0[0] < cur["price"] / (1 + REF_SKIP_PCT / 100.0):
                    need_extra = False
                    STATE["skipped_extra"] = STATE.get("skipped_extra", 0) + 1
            if in_stock and need_extra and (not row["emi_checked"] or time.time() - row["emi_checked"] >= EMI_INTERVAL
                             or (row["price"] and cur["price"] and cur["price"] != row["price"])):
                try:
                    er = await self.fetch_emi(asin, seller_id)
                    if er.status_code == 200 and not self.note("EMI popup", er, asin):
                        emi = parse_emi(er.text)
                except Exception:  # noqa: BLE001
                    pass
            cards = None
            if in_stock and need_extra and cur.get("listing_id") and (emi is not None or not row["cards_checked"]):
                try:
                    orr = await self.fetch_offers(asin, cur["listing_id"])
                    if orr.status_code == 200 and not self.note("offers popup", orr, asin):
                        parsed = parse_offer_page(orr.text)
                        if parsed["full"] or parsed["emi"]:
                            cards = parsed
                except Exception:  # noqa: BLE001
                    pass
            await self._apply(row, cur, emi, cards)

    async def _apply(self, row: sqlite3.Row, cur: Dict[str, Any], emi: Optional[list], cards: Optional[dict]) -> None:
        """Everything that follows a successful read of a product: save it, find what changed, gate it (reference / target / cool-down), alert.
        `cur` comes from the product page (check) or from the Creators API (api_screen in API-only mode); emi / cards are None when not read now."""
        asin = row["asin"]
        in_stock = bool(cur["in_stock"])
        seller_id = cur["seller_id"] or row["seller_id"]
        card_strings = offer_strings(cards) if cards is not None else None
        events = []
        prev_price = row["price"]
        if in_stock and row["baselined"]:
            events = diff(row, cur, emi, card_strings)
        fields: Dict[str, Any] = dict(
            title=cur["title"] or row["title"], image=cur.get("image") or row["image"], seller_id=seller_id, seller=cur["seller"],
            price=cur["price"] if in_stock else row["price"], mrp=cur["mrp"] or row["mrp"],
            in_stock=int(in_stock), offers=json.dumps(cur["offers"]), last_checked=time.time(), fails=0,
            next_check=0,
            baselined=1 if (in_stock or row["baselined"]) else 0)
        if in_stock and cur["price"] and (row["lowest"] is None or cur["price"] < row["lowest"]):
            fields["lowest"] = cur["price"]
        if in_stock and cur["price"] and row["price"] and abs(cur["price"] - row["price"]) >= 0.5:
            fields["prev_price"] = row["price"]          # the last 2 prices are always kept: price (now) + prev_price (before the last change)
        if cards is not None:
            fields.update(cards=json.dumps(cards), card_offers=json.dumps(card_strings), cards_checked=time.time())
        if emi is not None:
            fields["emi"] = json.dumps(emi)
            fields["emi_checked"] = time.time()
            seen = {tuple(x) for x in json.loads(row["emi_seen"] or "[]")} | {(b["bank"], p["tenure"]) for b in emi for p in b["nocost"]}
            fields["emi_seen"] = json.dumps(sorted(seen))
        if not row["category"]:
            _g = guess_category(cur["title"] or "")
            if _g:
                fields["category"] = _g
        if in_stock and cur["price"]:
            _c = cards if cards is not None else json.loads(row["cards"] or "{}")
            _f = best_upfront(cur["price"], _c)["amount"]
            _fresh = row["best_final"] is not None and row["best_final_at"] and time.time() - row["best_final_at"] < 86400
            if not _fresh or _f < row["best_final"]:     # reference = lowest final amount seen in the last 24h
                fields["best_final"], fields["best_final_at"] = _f, time.time()
        if in_stock:
            fields["offer_max"] = json.dumps(update_offer_max(json.loads(row["offer_max"] or "{}"), cur["offers"], card_strings))
        self.store.update(asin, **fields)
        if not row["price"] or row["price"] != cur["price"] or row["in_stock"] != int(in_stock):
            self.store.history(asin, cur["price"], in_stock)
        if not in_stock or not events:
            return
        # --- gating: target price, then cool-down
        cards_now = cards if cards is not None else json.loads(row["cards"] or "{}")
        emi_for_best = emi if emi is not None else json.loads(row["emi"] or "[]")
        best = best_upfront(cur["price"], cards_now, emi_for_best)
        final_amount = best["amount"]
        # offer-only changes alert only when they push the final amount below the best ever seen (kills flicker spam)
        never = row["best_final"] is None
        expired = (not never) and not (row["best_final_at"] and time.time() - row["best_final_at"] < 86400)
        prev_best = row["best_final"]
        improved = (not never) and (expired or final_amount <= prev_best - MIN_FINAL_DROP_INR)
        kept = [e for e in events if e.get("src") != "card" or improved]
        if len(kept) < len(events):
            log(f"[quiet] {asin} card-offer change ignored: final {fmt_inr(final_amount)} not below best {fmt_inr(prev_best) if prev_best else 'n/a'}")
        events = kept
        if not events:
            return
        if REFS is not None:
            _m = REFS.match(fields["title"] or "")
            if _m:
                _ref, _nm = _m
                _val = cur["price"] if REF_COMPARE == "price" else final_amount
                if _ref < 0.4 * cur["price"]:
                    log(f"[ref] {asin}: reference {fmt_inr(_ref)} ({_nm}) is under 40% of the price {fmt_inr(cur['price'])} - looks like a typo in the sheet, reference ignored")
                elif _val > _ref:
                    log(f"[ref] {asin} no alert: {fmt_inr(_val)} > reference {fmt_inr(_ref)} ({_nm})")
                    return
            elif REF_UNMATCHED == "skip":
                log(f"[ref] {asin} no alert: no reference price for '{(fields['title'] or '')[:50]}'")
                return
        if not target_allows(row["target_price"], final_amount):
            t = row["target_price"]
            log(f"[target] {asin} no alert: {fmt_inr(final_amount)} vs target {fmt_inr(t) if t else 'none (target-only mode)'}")
            return
        # remember the last offer alert per product: the same offer/price change is sent again only after COOLDOWN (2 h)
        sig = hashlib.md5("|".join(sorted(f"{e['kind']}:{e.get('reason', '')}" for e in events)).encode()).hexdigest()[:12]
        key = f"{asin}|{sig}"
        if self.store.was_sent(key):
            log(f"[repeat] {asin} same offer already alerted in the last {COOLDOWN / 3600:g} h - not sent again")
            return
        emi_now = emi if emi is not None else json.loads(row["emi"] or "[]")
        _old_banks = banks_from(json.loads(row["cards"] or "{}"), json.loads(row["emi"] or "[]"))
        if await self.send(build_message(asin, {**cur, "title": fields["title"]}, prev_price, events, emi_now, best, cards_now, _old_banks), row["category"]):
            self.store.mark_sent(key)
            _base = prev_price if (prev_price and prev_price > cur["price"]) else (cur.get("mrp") or cur["price"])
            _sc = deal_score(final_amount, cur.get("mrp"), prev_price)
            self.store.add_alert(asin=asin, title=fields["title"], category=row["category"], at=time.time(),
                                 kinds=",".join(sorted({e["kind"] for e in events})), price=cur["price"], previous=prev_price,
                                 final=final_amount, mrp=cur.get("mrp"), saving=max(0.0, _base - final_amount),
                                 pct=round(max(0.0, _base - final_amount) / _base * 100, 1) if _base else 0, score=_sc,
                                 reason="; ".join(e["reason"] for e in events)[:400], bank=best.get("how") or "",
                                 emi=" | ".join(best_emi_lines(emi_now, 2)))
            self.stats["alerts"] += 1
            log(f"ALERT sent {asin} {[e['kind'] for e in events]} {fmt_inr(final_amount)}")

    async def run_forever(self) -> None:
        self.loop = asyncio.get_running_loop()
        self.load_rules()
        if CONCURRENCY > 12 and not PROXY:
            log(f"[config] CONCURRENCY={CONCURRENCY} is high: with a {MAX_RPS:g} req/s cap extra workers only wait, hold proxy connections open and cause ConnectTimeout. 6-10 is enough.")
        log(f"[config] retries={BLOCK_RETRIES} fresh-connection-on-retry={'on' if FRESH_CONN else 'off'} new-connection-per-request={'on' if NEW_CONN_ALWAYS else 'off'} "
            f"auto-slowdown={'on' if AUTO_SLOWDOWN else 'off'} cookie-jar={'ON (shared by all exit IPs)' if COOKIE_JAR else 'off'} proxy-list={(str(len(self.pool.entries)) + ' IPs, ' + format(IP_GAP, 'g') + 's per IP') if self.pool else 'none'} batch={BATCH_SIZE} | check every P0/P1/P2/P3 = " + "/".join(f"{PRIO_SECONDS[p] / 60:g}m" for p in ("P0", "P1", "P2", "P3")))
        if SESSION_MODE and self.pool is not None:
            STATE["pool"] = self.pool
            asyncio.create_task(self.premint_sessions())
        if SESSION_MODE and self.pool is None:
            log("[session] SESSION_MODE=on needs a proxy list (proxies.txt) - it is ignored without one")
        elif SESSION_MODE:
            log((f"[session] POOL mode: {SESSION_POOL_SIZE} sessions at a time, each on a different IP, {SESSION_POOL_IP_GAP:g}s per IP; a session is replaced after {SESSION_REMINT_AFTER} refusals in a row" if SESSION_POOL_SIZE > 0 else f"[session] per-IP sessions ON: each of the {len(self.pool.entries)} IPs opens one session") + f" | re-used for {SESSION_MAX_REQUESTS} requests / {SESSION_MAX_AGE / 60:g} min")
        log(f"tracker started | max {MAX_RPS:g} req/s | concurrency={CONCURRENCY} pass-sleep={PASS_SLEEP:.0f}s proxy={'yes' if PROXY else 'no'} "
            f"alerts={'on' if ALERTS_ON and BOT_TOKEN and CHAT_ID else 'OFF (set token + chat id)'}")
        ci = self.store.cycle_info()
        if SIMPLE:
            log(f"[simple mode] no priorities: checking {SIMPLE_BATCH} products at a time, oldest first. Each line = one batch: time, OK, BLOCKED.")
        else:
          log(f"[resume] {ci['done']} of {ci['total']} products are up to date for their priority, {max(0, ci['total'] - ci['done'])} waiting - continuing with the most important first")
        backoff = 30.0
        self._worked = False
        await self.warmup(self.store.due())
        while True:
            if STATE["paused"]:
                await asyncio.sleep(2)
                continue
            await asyncio.sleep(PASS_GAP)
            window = SIMPLE_BATCH
            if SIMPLE and HYBRID and time.time() >= self._api_off_until:
                # the API prices 10 products per call and every account may make ~1 call a second, so one pass looks at
                # 10 x accounts x API_WINDOW_SECONDS products; adding an account makes the pass bigger (= faster) by itself
                window = max(SIMPLE_BATCH, int(10 * max(1, self._api_accounts()) * env_f("API_WINDOW_SECONDS", 10)))
            self._nightly_force()
            if SIMPLE and not PRIORITY_MODE:
                rows = self.store.due_simple(window)
            else:
                rows = self.store.due()[:(window if SIMPLE else BATCH_SIZE)]
            n_due = len(rows)
            if n_due:
                self._worked = True
            elif self._worked and CYCLE_GAP > 0:
                self._worked = False
                await self._cycle_rest()
                continue
            if HYBRID and rows and time.time() >= self._api_off_until and self._api_accounts() > 0:
                # an API call carries 10 products: send full calls only (the lowest-priority rest waits for the next pass); fewer than 10
                # due products wait up to API_FILL_WAIT seconds for company so no quota is spent on a call with 1-2 products
                if len(rows) >= 10:
                    rows = rows[:len(rows) - len(rows) % 10]
                    self._fill_since = 0.0
                else:
                    self._fill_since = self._fill_since or time.time()
                    if time.time() - self._fill_since < env_f("API_FILL_WAIT_SECONDS", 20):
                        await asyncio.sleep(1)
                        continue
                    self._fill_since = 0.0
            rows = await self.api_screen(rows)
            if SIMPLE and len(rows) > SIMPLE_BATCH:
                rows = rows[:SIMPLE_BATCH]          # the rest stays due and is picked up by the next pass
            rows = await self.screen(rows)
            t0 = time.time()
            self.stats.update(checked=0, alerts=0, blocked=0, errors=0)
            if SIMPLE:
                if not rows:
                    if not n_due:
                        await asyncio.sleep(2)
                    continue
                STATE["batch_no"] = STATE.get("batch_no", 0) + 1
                r0, f0 = STATE.get("retried", 0), STATE.get("first_refused", 0)
                t0 = time.time()
                self.stats.update(checked=0, alerts=0, blocked=0, errors=0)
                await asyncio.gather(*(self.check(r) for r in rows))
                ms = (time.time() - t0) * 1000
                s_ = self.stats
                other = len(rows) - s_["checked"] - s_["blocked"]
                if s_["errors"] >= max(5, int(len(rows) * 0.8)):
                    STATE["err_batches"] = STATE.get("err_batches", 0) + 1
                    if STATE["err_batches"] >= 3:      # every request fails before reaching Amazon: pausing beats hammering a dead proxy
                        pause = min(120, 15 * STATE["err_batches"])
                        log(f"[connection problem] {s_['errors']} of {len(rows)} requests failed before reaching Amazon, {STATE['err_batches']} batches in a row "
                            f"- usually the proxy (login/IP not allowed, plan or bandwidth used up, too many connections). Pausing {pause}s. Run: python tracker.py proxycheck B0DSKMV3ZC --n 3")
                        await asyncio.sleep(pause)
                else:
                    STATE["err_batches"] = 0
                ft = STATE.get("first_try", 0)
                log(f"[batch {STATE['batch_no']}] {len(rows)} products | {ms:,.0f} ms | OK {s_['checked']} | BLOCKED {s_['blocked']} | other {max(0, other)} (removed/errors)"
                    f" | refused-on-first-try {STATE.get('first_refused', 0) - f0}, retries {STATE.get('retried', 0) - r0} | alerts {s_['alerts']}"
                    f" | total refusal rate {STATE.get('first_refused', 0) / ft * 100 if ft else 0:.0f}%"
                    + (f" | sessions: {self.sessions_live()} of {SESSION_POOL_SIZE if SESSION_POOL_SIZE > 0 else len(self.pool.entries)} live, {STATE.get('sess_replaced', 0)} replaced, {STATE.get('sess_minted', 0)} opened, {STATE.get('sess_failed', 0)} failed, {STATE.get('sess_reused', 0)} re-used" if SESSION_MODE and self.pool else ""))
                if STATE["batch_no"] % 20 == 0:
                    ci = self.store.cycle_info()
                    log(f"[cycle] {STATE['checks']} checks so far | {len(self.store.all())} products in total")
                continue
            if n_due and not rows:
                log(f"[screen] all {n_due} due products are far above their reference - priced in batches, no full checks needed")
            if rows:
                await asyncio.gather(*(self.check(r) for r in rows))
                s = self.stats
                dur = max(1.0, time.time() - t0)
                recent = [x for x in STATE["recent"] if x[0] >= t0]
                ft = STATE.get("first_try", 0)
                log(f"[retries] refused-then-retried so far: {STATE.get('retried', 0)} (recovered: {STATE.get('retried_ok', 0)}) | first-try refusal rate: "
                    f"{STATE.get('first_refused', 0) / ft * 100 if ft else 0:.0f}% of {ft} | EMI/offers calls skipped (far above reference): {STATE.get('skipped_extra', 0)}"
                    + (f" | screening: {STATE.get('screened', 0)} products priced in {STATE.get('screen_req', 0)} requests" if SCREEN_ON else ""))
                log(f"pass done: {len(rows)} products in {dur:.1f}s | ok={s['checked']} alerts={s['alerts']} "
                    f"blocked={s['blocked']} errors={s['errors']} | requests={len(recent)} ({len(recent) / dur:.1f}/s, {sum(x[1] for x in recent)} refused) | cap now {self.rps:.2f}/s")
                if STATE["reasons"]:
                    log("   refusals so far: " + ", ".join(f"{k} x{v}" for k, v in sorted(STATE["reasons"].items(), key=lambda kv: -kv[1])))
            if time.time() - self._prio_log >= 60:
                self._prio_log = time.time()
                ps = self.store.prio_summary()
                if self.pool is not None:
                    log("[proxies] " + self.pool.summary())
                log("[priority] " + " | ".join(f"{p}: {v['total']} products, {v['waiting']} waiting (every {PRIO_SECONDS[p] / 60:g} min)" for p, v in ps.items()))
            total = max(1, len(rows))
            if rows and AUTO_SLOWDOWN and self.stats["blocked"] / total > 0.15:
                self.conc = max(2, self.conc - 2)
                self.sem = asyncio.Semaphore(self.conc)
                log(f"Amazon blocked {self.stats['blocked']}/{total} requests. Slowing down: concurrency now {self.conc}, pausing {backoff:.0f}s "
                    f"(a proxy with rotating IPs helps most).")
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 600)
            else:
                if rows and self.rps < MAX_RPS and self.stats["blocked"] / total < 0.03:
                    self.rps = min(MAX_RPS, self.rps * 1.15)
                if rows and self.conc < CONCURRENCY:
                    self.conc += 1
                    self.sem = asyncio.Semaphore(self.conc)
                backoff = 30.0
                await asyncio.sleep(PASS_SLEEP)



# --------------------------------------------------------------------------- discovery (crawl categories, auto-add products)
def parse_search(html: str) -> Dict[str, Any]:
    """Parse an amazon.in search results page. Returns {"items": [...], "has_next": bool}."""
    items = []
    tags = list(re.finditer(r'<div\b[^>]*data-component-type="s-search-result"[^>]*>', html))
    for i, m in enumerate(tags):
        am = re.search(r'data-asin="([A-Z0-9]{10})"', m.group(0))
        if not am:
            continue
        end = tags[i + 1].start() if i + 1 < len(tags) else len(html)
        chunk = html[m.end():end]
        tm = re.search(r"<h2\b[^>]*>(.*?)</h2>", chunk, re.S)
        title = _text(tm.group(1)) if tm else ""
        price = None
        pm = re.search(r'<span class="a-price"[^>]*>.*?<span class="a-offscreen">\s*[^<\d]*([\d,]+(?:\.\d+)?)', chunk, re.S)
        if pm:
            price = float(pm.group(1).replace(",", ""))
        else:
            pm = re.search(r'<span class="a-price-whole">\s*([\d,]+)', chunk)
            price = float(pm.group(1).replace(",", "")) if pm else None
        mm = re.search(r'a-price a-text-price"[^>]*>.*?<span class="a-offscreen">\s*[^<\d]*([\d,]+(?:\.\d+)?)', chunk, re.S)
        mrp = float(mm.group(1).replace(",", "")) if mm else None
        items.append({"asin": am.group(1), "title": title, "price": price, "mrp": mrp,
                      "sponsored": ("puis-sponsored-label" in chunk) or ("AdHolder" in m.group(0))})
    has_next = bool(re.search(r'class="[^"]*s-pagination-next[^"]*"', html)) and not re.search(r'class="[^"]*s-pagination-next[^"]*s-pagination-disabled', html)
    return {"items": items, "has_next": has_next}


CAT_FILTERS: Dict[str, Dict[str, Any]] = {}          # your manual per-category rules: {"mobiles": {"keep": "5g, gb", "drop": "case, panel", "min": 3000, "max": 0}}


def _words(s: Any) -> List[str]:
    return [w.strip().lower() for w in re.split(r"[,\n]", str(s or "")) if w.strip()]


def filter_ok(spec: Dict[str, Any], title: str, price: Optional[float]) -> bool:
    """keep = title must contain at least one of these words; drop = title must contain none; min / max = price range (price unknown = not judged)."""
    t = (title or "").lower()
    keep, drop = _words(spec.get("keep")), _words(spec.get("drop"))
    if keep and not any(w in t for w in keep):
        return False
    if any(w in t for w in drop):
        return False
    lo, hi = float(spec.get("min") or 0), float(spec.get("max") or 0)
    if price is not None and ((lo and price < lo) or (hi and price > hi)):
        return False
    return True


def keep_item(cat: Optional[str], it: Dict[str, Any]) -> bool:
    """cat=None means a free-keyword crawl: keep any real product."""
    t = it["title"]
    if not t or not it["asin"]:
        return False
    if cat and cat in CAT_FILTERS and not filter_ok(CAT_FILTERS[cat], t, it["price"]):
        return False                                   # your own manual rule for this category
    if not cat or cat not in CAT_DEFS:
        return True
    d = CAT_DEFS[cat]
    if it["price"] is not None and it["price"] < d["min_price"]:
        return False
    if it["price"] is None and d["min_price"] >= 1000:
        return False                                  # an expensive device with no price is nearly always a spare part / listing noise
    if d["junk"] and FOR_DEVICE.search(t):
        return False
    if d["junk"] and JUNK.search(t) and not re.search(r"\bwith\b.*\b(case|cover|charger)\b", t, re.I):
        return False
    return bool(re.search(d["must"], t, re.I)) if d["must"] else True


def search_url(keyword: str, page: int, band: Optional[tuple] = None, newest: bool = False, dept: str = "electronics") -> str:
    from urllib.parse import quote_plus
    u = f"{BASE}/s?k={quote_plus(keyword)}" + (f"&i={dept}" if dept and dept != "aps" else "") + f"&page={page}"
    if band:
        lo, hi = band
        u += "&rh=" + quote_plus(f"p_36:{lo * 100 if lo else ''}-{hi * 100}")
    if newest:
        u += "&s=date-desc-rank"
    return u


def crawl_plan(cat: Optional[str], fresh: bool, kw: Optional[str] = None) -> List[Dict[str, Any]]:
    """The list of search pages to fetch. cat=None + kw='shoes' = free keyword over all of Amazon."""
    if not cat or cat not in CAT_DEFS:
        word = kw or ""
        if fresh:
            return [{"kw": word, "band": None, "newest": True, "pages": 3, "dept": "aps"}]
        return [{"kw": word, "band": b, "newest": False, "pages": DISCOVER_PAGES, "dept": "aps"} for b in GENERIC_BANDS]
    d = CAT_DEFS[cat]
    prompts, dept, bands = d["prompts"], d["dept"], d["bands"]
    first = prompts[0]
    plan: List[Dict[str, Any]] = []
    if fresh:
        plan += [{"kw": q, "band": None, "newest": True, "pages": 3, "dept": dept} for q in prompts]
        plan += [{"kw": f"{b} {first}" if b not in first else first, "band": None, "newest": True, "pages": 2, "dept": dept} for b in d["brands"]]
        return plan
    for q in prompts:
        plan += [{"kw": q, "band": b, "newest": False, "pages": DISCOVER_PAGES, "dept": dept} for b in bands]
    plan += [{"kw": first, "band": b, "newest": True, "pages": 3, "dept": dept} for b in bands]
    plan += [{"kw": f"{b} {first}", "band": None, "newest": False, "pages": DISCOVER_PAGES, "dept": dept} for b in d["brands"]]
    return plan


class Discoverer:
    def __init__(self, engine: "Engine"):
        self.eng = engine
        headers = {"User-Agent": UA, "Accept-Language": "en-IN,en;q=0.9", "Accept-Encoding": "gzip, deflate",
                   "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8", "Upgrade-Insecure-Requests": "1"}
        if COOKIE:
            headers["Cookie"] = COOKIE
        kw = dict(headers=headers, timeout=25, follow_redirects=True)
        if engine.http._transport.__class__.__name__ == "MockTransport":
            kw["transport"] = engine.http._transport
        else:
            kw["proxy"] = PROXY
        self.http = httpx.AsyncClient(**kw)
        self.blocked = 0

    async def fetch(self, url: str):
        if self.eng.pool is not None:
            return await self.eng.raw_get(url, {"Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8", "Upgrade-Insecure-Requests": "1"}, 25)
        r = await self.http.get(url)
        return r

    def api_ready(self) -> bool:
        if DISCOVER_VIA_API == "off":
            return False
        try:
            return bool(self.eng._creators().active())
        except Exception:  # noqa: BLE001
            return False

    async def crawl_api(self, cat: Optional[str], fresh: bool, dry: bool, max_requests: int, kw: Optional[str]) -> Dict[str, Any]:
        """Search through the Creators API (SearchItems): 10 products per call, up to 10 pages per search, no page scraping, no blocks.
        The same plan as the page crawl (keywords x price bands x brands) is used, so 'all mobiles' = every band and brand."""
        import creators as CR
        cl = self.eng._creators()
        label = cat or f"keyword '{kw}'"
        seen: Dict[str, Dict[str, Any]] = {}
        new_items: List[Dict[str, Any]] = []
        reqs = 0
        unit = 100                                    # prices to the API in paise; flipped to 1 if the answers show the unit is wrong
        d = CAT_DEFS.get(cat or "")
        index = "Electronics" if (d and d["dept"] == "electronics") else None

        def result() -> Dict[str, Any]:
            return {"requests": reqs, "found": len(seen), "new": new_items, "items": list(seen.values()), "via": "api"}
        for step in crawl_plan(cat, fresh, kw):
            band = step["band"]
            for page in range(1, min(step["pages"], 10) + 1):
                if reqs >= max_requests or STATE["discover"].get("stop"):
                    return result()
                if cl.daily_cap() and cl.used_today() >= cl.daily_cap() * (1 - DISCOVER_API_RESERVE):
                    log(f"[discover] search paused: {DISCOVER_API_RESERVE:.0%} of today's API limit is kept for price checks. Run it again after the day resets")
                    STATE["discover"]["last"] = "stopped to keep part of today's API limit for price checks"
                    return result()
                lo, hi = (band if band else (None, None))
                for attempt in (0, 1):
                    try:
                        resp = await cl.search_items(step["kw"], page, int(lo * unit) if lo else None, int(hi * unit) if hi else None,
                                                     "NewestArrivals" if step["newest"] else None, index)
                    except CR.NoResults:
                        resp = None
                    except Exception as e:  # noqa: BLE001
                        log(f"[discover] API search failed ({label}, page {page}): {str(e)[:160]}")
                        STATE["discover"]["last"] = f"API search error: {str(e)[:100]}"
                        await asyncio.sleep(5)
                        return result()
                    reqs += 1
                    items = CR.parse_items(resp) if resp else {}
                    prices = [v["price"] for v in items.values() if v["price"]]
                    if attempt == 0 and band and prices and len(prices) >= 3 and unit == 100 and all(pr > hi * 20 or pr < max(lo, 1) / 20 for pr in prices):
                        unit = 1
                        log("[discover] the API answered with prices far outside the price band - sending prices in rupees instead of paise and retrying")
                        continue
                    break
                if not items:
                    break
                for asin, v in items.items():
                    it = {"asin": asin, "title": v["title"] or "", "price": v["price"], "mrp": v["mrp"]}
                    if asin in seen or not keep_item(cat, it):
                        continue
                    seen[asin] = it
                    if not dry and self.eng.store.add_discovered(asin, cat or guess_category(it["title"]) or "other", it["title"], it["price"], it["mrp"]):
                        new_items.append(it)
                if len(items) < 10:
                    break
        return result()

    async def crawl(self, cat: Optional[str], fresh: bool = False, dry: bool = False, max_requests: int = 10_000,
                    save_first: Optional[str] = None, kw: Optional[str] = None) -> Dict[str, Any]:
        if not save_first and self.api_ready():
            return await self.crawl_api(cat, fresh, dry, max_requests, kw)
        label = cat or f"keyword '{kw}'"
        seen: Dict[str, Dict[str, Any]] = {}
        new_items: List[Dict[str, Any]] = []
        reqs = 0
        for step in crawl_plan(cat, fresh, kw):
            for page in range(1, step["pages"] + 1):
                if reqs >= max_requests:
                    break
                if STATE["discover"].get("stop"):
                    return {"requests": reqs, "found": len(seen), "new": new_items, "items": list(seen.values())}
                url = search_url(step["kw"], page, step["band"], step["newest"], step.get("dept", "electronics"))
                try:
                    r = await self.fetch(url)
                except Exception as e:  # noqa: BLE001
                    log(f"[discover] {label}: {type(e).__name__} on page {page}")
                    await asyncio.sleep(5)
                    break
                reqs += 1
                if save_first and reqs == 1:
                    open(save_first, "w", encoding="utf-8").write(r.text)
                why = block_reason(r.status_code, r.text)
                if why:
                    STATE["reasons"]["search: " + why] = STATE["reasons"].get("search: " + why, 0) + 1
                    log(f"[discover] search refused: {why}")
                if is_blocked(r.status_code, r.text) or why:
                    self.blocked += 1
                    wait = min(30 * self.blocked, 300)
                    log(f"[discover] Amazon blocked the search request (captcha/503). Pausing {wait}s")
                    await asyncio.sleep(wait)
                    break
                self.blocked = 0
                if r.status_code != 200:
                    break
                res = parse_search(r.text)
                got = 0
                for it in res["items"]:
                    if it["asin"] in seen or not keep_item(cat, it):
                        continue
                    seen[it["asin"]] = it
                    got += 1
                    if not dry and self.eng.store.add_discovered(it["asin"], cat or guess_category(it["title"]) or "other", it["title"], it["price"], it["mrp"]):
                        new_items.append(it)
                if not res["items"] or not res["has_next"]:
                    break
                await asyncio.sleep(DISCOVER_DELAY)
            await asyncio.sleep(DISCOVER_DELAY)
        return {"requests": reqs, "found": len(seen), "new": new_items, "items": list(seen.values())}

    async def run_forever(self) -> None:
        """Manual only: crawls run when you click Crawl in the dashboard (or use the CLI). Nothing runs automatically.
        Request forms: a category key ('mobiles'), 'all' (every category), or 'kw:<anything>' (free search over all of Amazon)."""
        log("[discover] manual mode - no automatic crawling. Use the dashboard 'Crawl' box or: python tracker.py discover --category all")
        while True:
            req = STATE.get("discover_now")
            if not req:
                await asyncio.sleep(2)
                continue
            STATE["discover_now"] = None
            STATE["discover"]["stop"] = False
            if req == "all":
                jobs: List[tuple] = [(c, None) for c in CAT_DEFS if self.eng.store.cat_get(c)["track"]]
            elif req.startswith("kw:"):
                jobs = [(None, req[3:].strip())]
            elif req in CAT_DEFS:
                jobs = [(req, None)]
            else:
                jobs = [(None, req)]          # anything else typed in the box is treated as a search phrase
            total_new = 0
            for n_job, (cat, kw) in enumerate(jobs, 1):
                if STATE["discover"].get("stop"):
                    log("[discover] stopped by you")
                    break
                label = cat or f"'{kw}'"
                STATE["discover"].update(running=True, last=f"crawling {label} ({n_job}/{len(jobs)})...")
                try:
                    res = await self.crawl(cat, fresh=False, kw=kw)
                except Exception as e:  # noqa: BLE001
                    STATE["discover"].update(last=f"{label} failed: {type(e).__name__}")
                    log_exception(f"[discover] {label}")
                    continue
                n = len(res["new"])
                total_new += n
                msg = f"{label} ({n_job}/{len(jobs)}): {res['requests']} {'API search calls' if res.get('via') == 'api' else 'requests'}, {res['found']} products seen, {n} new"
                if res["requests"] and not res["found"] and res.get("via") != "api":
                    msg += " - Amazon is blocking search pages; use 'discover --from-file' with pages saved from your browser"
                STATE["discover"].update(last=msg, last_at=time.time(), new_total=STATE["discover"]["new_total"] + n)
                log("[discover] " + msg)
                if n and DISCOVER_NOTIFY:
                    lines = [f"\U0001F195 <b>{n} new {htmllib.escape(label)} added to tracking</b> {HANDLE}"]
                    for it in res["new"][:8]:
                        lines.append(f"• {htmllib.escape(it['title'][:70])} — {fmt_inr(it['price']) if it['price'] else 'price n/a'}")
                    if n > 8:
                        lines.append(f"…and {n - 8} more")
                    await self.eng.send("\n".join(lines), cat or "other")
            STATE["discover"].update(running=False, last=f"finished: {len(jobs)} job(s), {total_new} new products added")
            log(f"[discover] finished {len(jobs)} job(s), {total_new} new products")


# --------------------------------------------------------------------------- dashboard (code lives in dashboard.py)
def make_handler(store: "Store"):
    from dashboard import make_handler as _make
    return _make(store)


ASIN_RE = re.compile(r"(?:/dp/|/gp/product/|/gp/aw/d/|/product/|asin=)([A-Z0-9]{10})|\b(B0[A-Z0-9]{8})\b")


def extract_asins(text: str) -> List[str]:
    out = []
    for m in ASIN_RE.finditer(text.upper() if "amazon" not in text.lower() else text):
        a = (m.group(1) or m.group(2) or "").upper()
        if a and a not in out:
            out.append(a)
    if not out:
        for tok in re.split(r"[\s,]+", text.upper()):
            if re.fullmatch(r"[A-Z0-9]{10}", tok) and tok not in out:
                out.append(tok)
    return out


async def cmd_screentest(asins: List[str]) -> None:
    """Try the batch price endpoint once with your proxy/network and print what comes back."""
    eng = Engine(Store(DB_PATH))
    r = await eng.fetch_twister(asins[:SCREEN_BATCH * 4])
    why = block_reason(r.status_code, r.text)
    print(f"HTTP {r.status_code}, {len(r.text)} bytes" + (f"  REFUSED: {why}" if why else ""))
    got = parse_twister(r.text)
    for a in asins[:SCREEN_BATCH * 4]:
        g = got.get(a)
        print(f"  {a}  " + (f"price {fmt_inr(g['price']) if g['price'] else '-'}  {'in stock' if g['available'] else 'unavailable'}" if g else "not in the answer"))
    print(f"{len(got)} of {len(asins[:SCREEN_BATCH * 4])} products priced with ONE request." if got else "Nothing readable - send me this output.")


async def cmd_test(asin: str, save: bool) -> None:
    eng = Engine(Store(":memory:"))
    r = await eng.fetch_aod(asin)
    if save:
        open(f"aod_{asin}.html", "w", encoding="utf-8").write(r.text)
    print("HTTP", r.status_code, "| blocked:", is_blocked(r.status_code, r.text))
    cur = parse_aod(r.text)
    print(json.dumps(cur, indent=2, ensure_ascii=False))
    emi: List[Dict[str, Any]] = []
    cards: Dict[str, Any] = {"full": [], "emi": []}
    if cur["in_stock"]:
        er = await eng.fetch_emi(asin, cur["seller_id"])
        if save:
            open(f"emi_{asin}.html", "w", encoding="utf-8").write(er.text)
        emi = parse_emi(er.text) if er.status_code == 200 else []
    if cur["in_stock"] and cur.get("listing_id"):
        orr = await eng.fetch_offers(asin, cur["listing_id"])
        cards = parse_offer_page(orr.text) if orr.status_code == 200 else {"full": [], "emi": []}
        print(f"Payment offers popup: HTTP {orr.status_code}, {len(cards['full'])} card offers, {len(cards['emi'])} no-cost EMI plans")
        for x in offer_strings(cards):
            print("  ", x)
        if save:
            open(f"offers_{asin}.html", "w", encoding="utf-8").write(orr.text)
    if cur["in_stock"]:
        b = best_upfront(cur["price"], cards, emi)
        print("   best upfront (amount the bank OTP is sent for):", fmt_inr(b["amount"]), b["how"])
        print(f"EMI banks: {len(emi)}")
        for line in best_emi_lines(emi, 6, cards, cur["price"]):
            print("  ", line)


def search_items_from_file(path: str) -> List[Dict[str, Any]]:
    """Read search results from a file saved in your own browser: a .har, a saved search page (.html/.txt),
    or a raw /s/query response. Returns parsed items (duplicates removed)."""
    if not os.path.exists(path):
        print(f"file not found: {path}  (give the real file name; use quotes if it has spaces)")
        return []
    raw = open(path, encoding="utf-8", errors="replace").read()
    blobs: List[str] = []
    def add_text(t: str) -> None:
        if not t:
            return
        if 's-search-result' in t:
            blobs.append(t)
        if t.lstrip().startswith("[") and "&&&" in t:      # streamed /s/query response
            parts = []
            for chunk in t.split("&&&"):
                try:
                    d = json.loads(chunk.strip())
                except Exception:  # noqa: BLE001
                    continue
                if isinstance(d, list) and len(d) > 2 and isinstance(d[2], dict) and d[2].get("html"):
                    parts.append(d[2]["html"])
            if parts:
                blobs.append("\n".join(parts))
    try:
        har = json.loads(raw)
        for e in har.get("log", {}).get("entries", []):
            add_text((e.get("response", {}).get("content", {}) or {}).get("text") or "")
    except Exception:  # noqa: BLE001
        add_text(raw)
    items: Dict[str, Dict[str, Any]] = {}
    for b in blobs:
        for it in parse_search(b)["items"]:
            items.setdefault(it["asin"], it)
    return list(items.values())


def cmd_discover_files(store: Store, cat: str, files: List[str], dry: bool) -> None:
    cat = cat.lower()
    if cat not in CATEGORIES:
        print("unknown category; valid:", ", ".join(CATEGORIES))
        return
    seen, new = {}, 0
    for f in files:
        for it in search_items_from_file(f):
            if it["asin"] in seen or not keep_item(cat, it):
                continue
            seen[it["asin"]] = it
            if not dry and store.add_discovered(it["asin"], cat, it["title"], it["price"], it["mrp"]):
                new += 1
    print(f"{cat}: {len(seen)} products read from {len(files)} file(s), {new} new" + (" (dry run, nothing saved)" if dry else ""))
    for it in list(seen.values())[:15]:
        print(f"  {it['asin']}  {fmt_inr(it['price']) if it['price'] else '-':>11}  {it['title'][:70]}")


async def cmd_discover(store: Store, cat: str, fresh: bool, dry: bool, limit: int, save: bool, query: Optional[str] = None) -> None:
    d = Discoverer(Engine(store))
    cat = (cat or "").lower()
    jobs: List[tuple] = []
    if query:
        jobs = [(None, query)]
    elif cat == "all":
        jobs = [(c, None) for c in CAT_DEFS if store.cat_get(c)["track"]]
    elif cat in CAT_DEFS:
        jobs = [(cat, None)]
    else:
        print("unknown category; valid:", ", ".join(CAT_DEFS), "| or use: --category all | --query \"any search phrase\"")
        return
    for cat_, kw in jobs:
        label = cat_ or f"'{kw}'"
        res = await d.crawl(cat_, fresh=fresh, dry=dry, max_requests=limit, save_first=f"search_{cat_ or 'query'}.html" if save else None, kw=kw)
        print(f"{label}: {res['requests']} search requests, {res['found']} products found, {len(res['new'])} new" + (" (dry run, nothing saved)" if dry else ""))
        if len(jobs) == 1:
            for it in res["items"][:15]:
                print(f"  {it['asin']}  {fmt_inr(it['price']) if it['price'] else '-':>11}  {it['title'][:70]}")


def _redact(text: str) -> str:
    text = re.sub(r"(?i)(https?|socks5h?)://[^/\s@]+@", r"\1://<proxy-login>@", text)
    text = re.sub(r"(?i)(session-id|session-token|ubid-acbin|x-acbin|at-acbin|sess-at-acbin|csrf|token)[\w-]*[=:]\s*[^;&\s\"'<]+", r"\1=<redacted>", text)
    return re.sub(r"[A-Za-z0-9+/_\-]{40,}", "<redacted>", text)


async def cmd_proxycheck(asin: str, n: int, gap: float) -> None:
    """Prints what a proxy provider asks for: exit IP per request, exact HTTP status, first 200 chars of a failed body (redacted), cookie jar use."""
    eng = Engine(Store(":memory:"))
    eng.rps = 1000.0
    print(f"proxy configured: {'yes' if PROXY else 'NO (direct connection)'} | cookie jar shared across requests: {'yes' if COOKIE_JAR else 'no'} | "
          f"fixed AMAZON_COOKIE header: {'yes' if COOKIE else 'no'} | new connection per request: {'yes' if NEW_CONN_ALWAYS else 'no'}")
    if eng.pool is not None:
        ents = eng.pool.entries[:n]
        print(f"proxy list: {len(eng.pool.entries)} IPs in {PROXY_FILE} - testing {len(ents)} of them, one product call each (use --n to test more)")
        good = 0
        for i, en in enumerate(ents, 1):
            try:
                ip = (await en.client.get("https://api.ipify.org", timeout=15)).text.strip()[:45]
            except Exception as e:  # noqa: BLE001
                ip = f"(lookup failed: {type(e).__name__})"
            try:
                url = f"{BASE}/gp/product/ajax/aodAjaxMain/ref=dp_aod_NEW_mbc?asin={asin}&m=&qid=&smid=&sourcecustomerorglistid=&sourcecustomerorglistitemid=&sr=&pc=dp"
                r = await en.client.get(url, headers={"Referer": f"{BASE}/dp/{asin}"})
                why = block_reason(r.status_code, r.text)
                good += 0 if why else 1
                print(f"{i:>3}. {en.label:<24} exit {ip:<16} HTTP {r.status_code}  {'BLOCKED: ' + why if why else 'ok'}")
            except Exception as e:  # noqa: BLE001
                print(f"{i:>3}. {en.label:<24} exit {ip:<16} NETWORK ERROR {type(e).__name__}")
            en.client.cookies.clear()
            await asyncio.sleep(gap)
        print(f"\n{good} of {len(ents)} IPs got a normal answer from Amazon. IPs that are refused here are the ones to drop from proxies.txt (or ask your provider to replace).")
        return
    ips, shown = [], False
    for i in range(n):
        try:
            ip = (await eng.http.get("https://api.ipify.org", timeout=15, headers={"Connection": "close"} if NEW_CONN_ALWAYS else None)).text.strip()[:45]
        except Exception as e:  # noqa: BLE001
            ip = f"(ip lookup failed: {type(e).__name__})"
        ips.append(ip)
        try:
            r = await eng.fetch_aod(asin)
        except Exception as e:  # noqa: BLE001
            print(f"{i + 1:>2}. exit IP {ip:<16} NETWORK ERROR {type(e).__name__}: {str(e)[:120]}")
            await asyncio.sleep(gap)
            continue
        why = block_reason(r.status_code, r.text)
        cookies = sorted({c.split("=")[0] for c in r.headers.get_list("set-cookie")})
        print(f"{i + 1:>2}. exit IP {ip:<16} HTTP {r.status_code}  {'BLOCKED: ' + why if why else 'ok'}  set-cookie names: {cookies or '-'}")
        if why and not shown:
            shown = True
            print("    first failed response ->", f"HTTP {r.status_code}", {k: v for k, v in r.headers.items() if k.lower() in ("server", "x-cache", "via", "content-type", "retry-after")})
            print("    first 200 chars:", _redact(re.sub(r"\s+", " ", r.text))[:200])
        await asyncio.sleep(gap)
    uniq = len({x for x in ips if not x.startswith("(")})
    kind = "STATIC IP (same IP every request)" if uniq == 1 else f"ROTATING ({uniq} different IPs in {n} requests)"
    print(f"\nexit IPs seen: {uniq} -> looks like {kind}. (A sticky session shows the same IP for a while, then changes.)")


async def cmd_ratetest(asins: List[str], steps: List[float], per_step: int, cool: float) -> None:
    """Finds the request rate at which Amazon starts refusing THIS connection (same product-page call the tracker uses)."""
    eng = Engine(Store(":memory:"))
    eng.rps = 1000.0                      # the test paces itself; bypass the normal cap
    eng.slow_down = lambda: None  # type: ignore
    print(f"proxy: {'yes' if PROXY else 'no'} | {per_step} requests per step, {cool:.0f}s cool-down between steps")
    print(f"{'rate':>8} {'ok':>5} {'refused':>8}  reasons")
    for rps in steps:
        STATE["reasons"].clear()
        ok = bad = 0
        sem = asyncio.Semaphore(max(1, int(rps) + 2))
        async def one(i):
            nonlocal ok, bad
            async with sem:
                try:
                    r = await eng.fetch_aod(asins[i % len(asins)])
                except Exception as e:  # noqa: BLE001
                    STATE["reasons"][f"network error {type(e).__name__}"] = STATE["reasons"].get(f"network error {type(e).__name__}", 0) + 1
                    bad += 1
                    return
                if eng.note("product page", r, asins[i % len(asins)]):
                    bad += 1
                else:
                    ok += 1
        tasks = []
        for i in range(per_step):
            tasks.append(asyncio.create_task(one(i)))
            await asyncio.sleep(1.0 / rps)
        await asyncio.gather(*tasks)
        print(f"{rps:>6.1f}/s {ok:>5} {bad:>8}  {dict(STATE['reasons']) or '-'}")
        if bad > per_step * 0.5:
            print("-> more than half refused at this rate; stopping here so your IP is not burned further.")
            break
        await asyncio.sleep(cool)
    print("Highest rate with (almost) no refusals is the safe overall request rate for this IP/proxy.")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("run")
    a = sub.add_parser("add"); a.add_argument("items", nargs="+"); a.add_argument("--target", type=float); a.add_argument("--priority", help="P0 (hottest) .. P3; default automatic")
    i = sub.add_parser("import"); i.add_argument("file")
    t = sub.add_parser("target"); t.add_argument("asin"); t.add_argument("price", type=float)
    sub.add_parser("list")
    pr = sub.add_parser("priority"); pr.add_argument("asin"); pr.add_argument("level", help="P0 (hottest) .. P3 (slowest), or auto")
    d = sub.add_parser("discover"); d.add_argument("--category", default="mobiles", help="a category key, or: all"); d.add_argument("--query", help="free search phrase over all of Amazon, e.g. --query shoes"); d.add_argument("--fresh", action="store_true")
    d.add_argument("--dry-run", action="store_true"); d.add_argument("--limit", type=int, default=10_000, help="max search requests")
    d.add_argument("--save-html", action="store_true")
    d.add_argument("--from-file", nargs="+", metavar="FILE", help="read search results saved from your browser (.har / .html) instead of fetching")
    rt = sub.add_parser("ratetest"); rt.add_argument("asins", nargs="+"); rt.add_argument("--rates", default="0.5,1,2,4,8")
    rt.add_argument("--n", type=int, default=20); rt.add_argument("--cool", type=float, default=45)
    pc = sub.add_parser("proxycheck"); pc.add_argument("asin"); pc.add_argument("--n", type=int, default=10); pc.add_argument("--gap", type=float, default=3)
    sc = sub.add_parser("screentest"); sc.add_argument("asins", nargs="+")
    x = sub.add_parser("test"); x.add_argument("asin"); x.add_argument("--save-html", action="store_true")
    args = ap.parse_args()
    store = Store(DB_PATH)
    if args.cmd == "add":
        asins = extract_asins(" ".join(args.items))
        print(f"added {sum(store.add(a, args.target, args.priority) for a in asins)} of {len(asins)}: {', '.join(asins)}")
    elif args.cmd == "import":
        asins = extract_asins(open(args.file, encoding="utf-8").read())
        print(f"added {sum(store.add(a) for a in asins)} new of {len(asins)} found")
    elif args.cmd == "target":
        store.set_target(args.asin.upper(), args.price)
        print("target set" if args.price > 0 else "target cleared")
    elif args.cmd == "priority":
        store.set_priority(args.asin.upper(), None if args.level.lower() == "auto" else args.level)
        print("priority set to", args.level.upper() if args.level.lower() != "auto" else "automatic")
    elif args.cmd == "list":
        rows = store.all()
        for r in rows:
            print(f"{r['asin']}  {fmt_inr(r['price'] or r['list_price']) if (r['price'] or r['list_price']) else '-':>11}  target={r['target_price'] or '-'}  "
                  f"{'IN ' if r['in_stock'] else ('OUT' if r['last_checked'] else '...')}  {(r['category'] or 'manual'):<10} {(r['title'] or '')[:55]}")
        by: Dict[str, int] = {}
        for r in rows:
            by[r["category"] or "manual"] = by.get(r["category"] or "manual", 0) + 1
        checked = sum(1 for r in rows if r["last_checked"])
        print(f"\nTOTAL {len(rows)} products  |  " + ", ".join(f"{k}: {v}" for k, v in sorted(by.items())) +
              f"  |  checked at least once: {checked}  |  in stock: {sum(1 for r in rows if r['in_stock'])}  |  with target: {sum(1 for r in rows if r['target_price'])}")
        print("(IN = in stock, OUT = out of stock, ... = not checked yet)   Start tracking with:  python tracker.py run")
    elif args.cmd == "discover" and args.from_file:
        cmd_discover_files(store, args.category, args.from_file, args.dry_run)
    elif args.cmd == "discover":
        asyncio.run(cmd_discover(store, args.category, args.fresh, args.dry_run, args.limit, args.save_html, args.query))
    elif args.cmd == "ratetest":
        asyncio.run(cmd_ratetest(extract_asins(" ".join(args.asins)), [float(x) for x in args.rates.split(",")], args.n, args.cool))
    elif args.cmd == "proxycheck":
        asyncio.run(cmd_proxycheck(args.asin.upper(), args.n, args.gap))
    elif args.cmd == "screentest":
        asyncio.run(cmd_screentest(extract_asins(" ".join(args.asins))))
    elif args.cmd == "test":
        asyncio.run(cmd_test(args.asin.upper(), args.save_html))
    elif args.cmd == "run":
        from dashboard import QuietServer
        srv = QuietServer((DASH_HOST, DASH_PORT), make_handler(store))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        log(f"dashboard on http://{DASH_HOST}:{DASH_PORT}  (use an SSH tunnel to open it)")
        async def _main():
            eng = Engine(store)
            await asyncio.gather(eng.run_forever(), Discoverer(eng).run_forever())
        try:
            asyncio.run(_main())
        except KeyboardInterrupt:
            log("stopped")


if __name__ == "__main__":
    main()