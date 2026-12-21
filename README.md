# Amazon Drop Tracker

Watches products on **amazon.in** and sends you a **Telegram message** when something good happens:

- the price drops
- a bank-card offer gets better
- a **No Cost EMI** plan appears or improves
- the price falls to your own **target price**

It also has a small private web dashboard to add products, set target prices and switch alerts on or off.

---

## How it works (in simple words)

1. You add products (by ASIN or Amazon link), or let it find them by itself with `discover`.
2. The tracker keeps checking them in small batches and saves every price in a local database file (`amazon.db`).
3. When something changes enough (you control how much in `.env`), it sends a message to your Telegram chat.
4. To avoid being blocked by Amazon it is polite: it limits requests per second, can use a list of proxies, and retries when Amazon refuses a request.

---

## What you need

- Python 3.10 or newer
- A Telegram bot token and your chat id (create a bot with `@BotFather` on Telegram)
- Optional: a proxy list (`proxies.txt`) if you check many products

---

## Setup

```bash
# 1. get the code
git clone https://github.com/amitverma7403-sketch/amzn_drop.git
cd amzn_drop

# 2. install the libraries
pip install -r requirements.txt

# 3. create your settings file
cp .env.example .env        # on Windows: copy .env.example .env
```

Open `.env` in any text editor and fill in at least:

```
TELEGRAM_BOT_TOKEN=your bot token
TELEGRAM_CHAT_ID=your chat id
```

> **Your `.env` is private.** It is listed in `.gitignore`, so Git will never upload it. Do not paste its contents anywhere public.

---

## Run it

```bash
python tracker.py run
```

This starts the tracker and the dashboard together. The dashboard opens at **http://127.0.0.1:8788** on the same computer. On a server, reach it through an SSH tunnel (it is not public on purpose).

---

## Handy commands

| What you want | Command |
|---|---|
| Add products | `python tracker.py add B0XXXXXXXX https://www.amazon.in/dp/B0YYYYYYYY` |
| Add many from a file | `python tracker.py import products.txt` |
| Set a target price (alert only near it) | `python tracker.py target B0XXXXXXXX 15000` |
| Make a product checked more often | `python tracker.py priority B0XXXXXXXX P0` |
| See what is being tracked | `python tracker.py list` |
| Test one product once | `python tracker.py test B0XXXXXXXX` |
| Find new products in a category | `python tracker.py discover --category mobiles` |
| Find the request speed Amazon accepts | `python tracker.py ratetest B0XXXXXXXX` |
| Check your proxies | `python tracker.py proxycheck B0XXXXXXXX` |
| Try the fast group-pricing call | `python tracker.py screentest B0AAAAAAAA B0BBBBBBBB` |

Run `python tracker.py --help` to see everything.

---

## Using proxies (optional)

Put one proxy per line in a file called `proxies.txt` next to `tracker.py`:

```
ip:port:username:password
```

(A full URL like `http://user:pass@host:port` also works.) This file is private too and is never uploaded.

**Per-IP sessions (optional):** with `SESSION_MODE=on` each proxy IP opens one normal browser-like session (one home-page visit), keeps Amazon's own cookies and re-uses them for a while, instead of sending every request with no cookies. It does not solve or fake any check: if Amazon answers the visit with a challenge, that IP just carries on without a session. **Pool mode:** add `SESSION_POOL_SIZE=10` and the tracker keeps exactly 10 live sessions, each on a different proxy IP, and spreads the requests over them (set `CONCURRENCY=50` and raise `MAX_REQUESTS_PER_SECOND`). When a session fails `SESSION_REMINT_AFTER` times in a row it is thrown away and a fresh session is opened on another IP that is not already in use. `SESSION_STRICT=on` means no request is ever sent without a session.

**Reference prices (optional):** if you keep a rate list in Excel, set `REF_XLSX` in `.env` to that file. The tracker then alerts only when the price is at or below your reference price. The Excel file is not part of this repository.

---

## Main settings in `.env`

| Setting | Meaning |
|---|---|
| `MAX_REQUESTS_PER_SECOND` | Hard speed limit for all Amazon requests. Lower is safer. |
| `CONCURRENCY` | How many requests run at the same time. About 20 works well. |
| `SIMPLE_BATCH` | Products checked per round in simple mode. |
| `MIN_DROP_INR` / `MIN_DROP_PCT` | Smallest price drop that is worth an alert. |
| `TARGET_ONLY_MODE` | `true` = only products that have a target price can alert. |
| `ALERT_COOLDOWN_MINUTES` | The same alert is not repeated for this long. |
| `DASH_HOST` / `DASH_PORT` | Where the dashboard listens. |

Every setting is explained in `.env.example`.

---

## Files

| File | What it does |
|---|---|
| `tracker.py` | The engine and all commands |
| `dashboard.py` | The private web dashboard |
| `categories.py` | Product categories and search phrases |
| `refprice.py` | Reads your optional reference price Excel file |
| `common.py` | Settings and log helpers |
| `creators.py` | Amazon Creators API client (price, title, stock; up to 5 accounts used in turn) and the one-tag product link |
| `asin_check.py` | Look at one product in full: `python3 asin_check.py B0XXXXXXXX` (reads only, saves raw answers in `raw/`) |

**Dashboard control room.** *Control room* tab: proxy on/off (no restart), a proxy check (exit IP and who owns it, 6 live product calls, how many Amazon refused), and one affiliate tag for every link (alerts, Copy, Open). *API & limit* tab: hybrid on/off, calls today per account, 429 errors, and **Measure limit** (sends 1, 2, 3 … requests/s for 2 s each until the first 429; run it again later and the table shows *Increased* / *Dropped*). Amazon has no API that reports your limit; the sales that raise it are shown in Associates Central -> Reports -> Link Type Performance. Changes that write to `.env` need the header `X-Radar: 1`, which the page sends itself.
| `.env.example` | Template for your private `.env` |

---

## Please note

- This reads public product pages for personal price tracking. Keep the request speed low and follow Amazon's terms.
- Never share your `.env`, your Amazon cookie, or `proxies.txt`.

## Telegram admin bot (report + restart / stop / start / logs)

`admin_bot.py` runs as its own service so it can still answer when the tracker is stopped.

1. Make a bot with @BotFather, send it `/start` once, and get your numeric id from @userinfobot.
2. Put the token and id in the dashboard (Control room -> Telegram admin bot) or in `.env`: `ADMIN_BOT_TOKEN`, `ADMIN_CHAT_ID`, `REPORT_EVERY_MINUTES` (0 = off).
3. Install: `cp deploy/amzn-admin.service /etc/systemd/system/ && systemctl daemon-reload && systemctl enable --now amzn-admin`

Commands (also buttons): `/report /quota /logs /errors /pause /resume /proxycheck /status /restart /stop /startservice`.
Restart and stop ask for a confirmation tap. Only the ids in `ADMIN_CHAT_ID` are answered; log lines are masked (proxy passwords, tokens).
The report shows the check limit left, API errors, errors opening Amazon, and new-offer / unchanged / ALL product counts.

## Finding all mobiles with the API search

Dashboard -> Watchlist -> Crawl -> type `mobiles` (or `all`). With a Creators API account set, the crawl uses `SearchItems`
(10 products per call, ItemPage 1-10) over the price bands and brands in `categories.py`, so it does not touch Amazon search pages.
Each search call uses the same daily limit as price checks, so it stops when `DISCOVER_API_RESERVE` (30%) of the day's limit is left.

## Manual category filter, terminal and admin activity

- **Watchlist -> click a category chip -> Filter category:** your own rule (keep words, remove words, lowest / highest price). Preview shows what would go; "Filter - remove the rest" deletes it and saves the rule so future crawls follow it too. Products you added yourself are kept unless you tick the box.
- **Terminal & activity -> Terminal:** the live tracker log in the browser (filter, pause, copy). **Admin activity:** who did what (dashboard and Telegram admin bot), with time. Passwords, tokens and proxy credentials are never written to it.

## Rest after a cycle, and the midnight recheck

- When every due product has been checked (a complete cycle) the tracker rests `CYCLE_GAP_SECONDS` (5 min) before the next round, so the daily API limit is used evenly. The rest ends early for a forced recheck or Pause. The Telegram report shows "resting until HH:MM".
- Every night at `FORCE_RECHECK_AT` (00:00 Indian time) every product (`FORCE_RECHECK_TIERS=ALL`) is rechecked in full, whatever its priority.

## Coupons

A new clip-coupon on a product ("Apply ₹2,000 coupon", "Save ₹2,000 with coupon", "5% coupon") is sent as an alert with a 🎟 Coupon line, and a bigger coupon on the same product alerts again.
They are read from the product's offers page. In API-only mode the tiers in `COUPON_TIERS` (P0,P1) get one page look every `COUPON_EVERY_MINUTES` (30) just for this.
Test whether the official API shows a coupon: `python3 creators_check.py 1 B0DGJH8RYG`.
