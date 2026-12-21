"""
admin_bot.py - Telegram admin bot for the Amazon tracker. It runs as its OWN service (amzn-admin), next to the tracker, so it can still
answer when the tracker is stopped and can stop / start / restart it.

  * a report every REPORT_EVERY_MINUTES (check limit left, API errors, Amazon errors, new-offer products / unchanged / all)
  * commands and buttons: /report /quota /logs /errors /pause /resume /proxycheck /restart /stop /startservice /status
  * only the chat ids in ADMIN_CHAT_ID may use it; everybody else is ignored.

Settings (.env, also editable in the dashboard: Control room -> Admin bot; they are re-read every 30 s, no restart needed):
  ADMIN_BOT_TOKEN=123456:AAH...      the bot made with @BotFather (a different bot from the alert bot is fine)
  ADMIN_CHAT_ID=123456789            your Telegram user id (several: 111,222)
  REPORT_EVERY_MINUTES=60            0 = no automatic report
  SERVICE_NAME=amzn-drop             the systemd name of the tracker
  DASHBOARD_URL=http://127.0.0.1:8794
Run:  python3 admin_bot.py
"""
import asyncio
import datetime
import html
import json
import os
import re
import sys
import time
from typing import Any, Dict, List, Optional

import httpx

HERE = os.path.dirname(os.path.abspath(__file__))
IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
STATE_FILE = os.path.join(HERE, "admin_bot_state.json")


def cfg() -> Dict[str, str]:
    """.env read fresh every time (the last line of a key wins); the real environment wins over the file."""
    vals: Dict[str, str] = {}
    try:
        for line in open(os.path.join(HERE, ".env"), encoding="utf-8"):
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                vals[k.strip()] = v.strip().strip('"').strip("'")
    except OSError:
        pass
    for k in list(vals) + ["ADMIN_BOT_TOKEN", "ADMIN_CHAT_ID"]:
        if k in os.environ and k.startswith(("ADMIN_", "REPORT_", "SERVICE_", "DASHBOARD_")):
            vals[k] = os.environ[k]
    return vals


def audit(chat: str, action: str, detail: str = "") -> None:
    """Writes 'who did what' into the tracker database so it shows in the dashboard (Logs -> Admin activity)."""
    import sqlite3
    try:
        path = cfg().get("DB_PATH") or os.path.join(HERE, "amazon.db")
        db = sqlite3.connect(path, timeout=5)
        db.execute("CREATE TABLE IF NOT EXISTS admin_log(id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, actor TEXT, action TEXT, detail TEXT)")
        db.execute("INSERT INTO admin_log(ts,actor,action,detail) VALUES(?,?,?,?)", (time.time(), "telegram:" + chat, action[:60], detail[:400]))
        db.commit()
        db.close()
    except Exception:  # noqa: BLE001
        pass


def now_s() -> str:
    return datetime.datetime.now(IST).strftime("%d %b %H:%M")


def mask(text: str) -> str:
    text = re.sub(r"(://)[^\s/@]+@", r"\1***@", text)                       # proxy user:password
    text = re.sub(r"\b\d{6,}:[A-Za-z0-9_-]{25,}\b", "***", text)             # bot tokens
    text = re.sub(r"amzn1\.[A-Za-z0-9._-]{20,}", "amzn1.***", text)          # Amazon credentials
    return text


def n(x: Any) -> str:
    try:
        return f"{int(x):,}"
    except (TypeError, ValueError):
        return "0"


def dur(sec: float) -> str:
    sec = int(sec)
    d, r = divmod(sec, 86400)
    h, r = divmod(r, 3600)
    m = r // 60
    return (f"{d}d " if d else "") + (f"{h}h " if h or d else "") + f"{m}m"


class Bot:
    def __init__(self) -> None:
        self.http = httpx.AsyncClient(timeout=45)
        self.offset = 0
        self.last_report = 0.0
        self.prev: Dict[str, Any] = {}
        try:
            self.prev = json.load(open(STATE_FILE))
        except Exception:  # noqa: BLE001
            self.prev = {}

    # ------------------------------------------------------------------ telegram
    def api(self, method: str) -> str:
        return f"https://api.telegram.org/bot{cfg().get('ADMIN_BOT_TOKEN', '')}/{method}"

    def allowed(self) -> List[str]:
        return [x.strip() for x in cfg().get("ADMIN_CHAT_ID", "").split(",") if x.strip()]

    async def send(self, chat: str, text: str, buttons: Optional[List[List[Any]]] = None) -> None:
        body: Dict[str, Any] = {"chat_id": chat, "text": text[:4000], "parse_mode": "HTML", "disable_web_page_preview": True}
        if buttons:
            body["reply_markup"] = {"inline_keyboard": [[{"text": t, "callback_data": d} for t, d in row] for row in buttons]}
        try:
            r = await self.http.post(self.api("sendMessage"), json=body)
            if r.status_code != 200:
                print(f"[admin-bot] send failed: HTTP {r.status_code} {mask(r.text[:120])}", flush=True)
        except httpx.HTTPError as e:
            print(f"[admin-bot] send failed: {type(e).__name__}", flush=True)

    async def broadcast(self, text: str, buttons: Optional[List[List[Any]]] = None) -> None:
        for chat in self.allowed():
            await self.send(chat, text, buttons)

    # ------------------------------------------------------------------ the tracker
    def dash(self) -> str:
        return cfg().get("DASHBOARD_URL", "http://127.0.0.1:8794").rstrip("/")

    async def get_report(self) -> Optional[Dict[str, Any]]:
        try:
            r = await self.http.get(self.dash() + "/api/report", timeout=20)
            return r.json() if r.status_code == 200 else None
        except Exception:  # noqa: BLE001
            return None

    async def dash_post(self, path: str, body: Optional[Dict[str, Any]] = None, timeout: float = 60) -> Dict[str, Any]:
        try:
            r = await self.http.post(self.dash() + path, json=body or {}, headers={"X-Radar": "1"}, timeout=timeout)
            return r.json()
        except Exception as e:  # noqa: BLE001
            return {"error": f"{type(e).__name__} - is the tracker running?"}

    async def sh(self, *cmd: str, timeout: float = 40) -> str:
        try:
            p = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
            out, _ = await asyncio.wait_for(p.communicate(), timeout)
            return out.decode("utf-8", "replace").strip()
        except Exception as e:  # noqa: BLE001
            return f"{type(e).__name__}: {e}"

    def service(self) -> str:
        return cfg().get("SERVICE_NAME", "amzn-drop")

    async def is_active(self) -> str:
        out = (await self.sh("systemctl", "is-active", self.service(), timeout=10)).splitlines()
        return out[-1] if out else "unknown"

    # ------------------------------------------------------------------ texts
    def report_text(self, d: Optional[Dict[str, Any]], state: str, title: str = "Report") -> str:
        if d is None:
            return (f"📊 <b>Amazon Radar · {title}</b> · {now_s()} IST\n\n🔴 Tracker service is <b>{html.escape(state)}</b>. The dashboard does not answer, "
                    f"so there are no numbers.\nUse the buttons below to look at the logs or start it.")
        up = d["uptime"]
        p = self.prev
        reset = p.get("uptime", 0) > up                                   # the tracker restarted since the last report: show totals, not changes
        def delta(cur: int, key: str) -> int:
            return cur if reset or key not in p else max(0, cur - p[key])
        a, am = d["api"], d["amazon"]
        c = a.get("counters", {})
        q = a.get("quota") or {}
        lines = [f"📊 <b>Amazon Radar · {title}</b> · {now_s()} IST",
                 f"{'⏸ Scheduler PAUSED' if d['paused'] else '✅ Running'} · up {dur(up)} · mode: " + ("API only (no pages)" if a["hybrid"] and not a["offers"] else ("API + offers" if a["hybrid"] else "pages only")), ""]
        lines.append("<b>⏳ Check limit (Creators API)</b>")
        if q:
            end = datetime.datetime.fromtimestamp(q["exhaust_any"], IST).strftime("%d %b %H:%M") if q.get("exhaust_any") else "—"
            lines.append(f"Used today <b>{n(q['used'])}</b> of {n(q['cap'])} ({q['pct']}%) · <b>left {n(q['left'])}</b>")
            lines.append(f"Expected by day end {n(q.get('projected'))} ({q.get('projected_pct', 0)}%) · runs out: <b>{('today ' + end[-5:]) if q.get('exhaust_at') else 'not today'}</b>")
        else:
            lines.append("API not in use")
        for x in a.get("accounts", []):
            st = "⏸ paused" if x.get("paused") else ("🛑 stopped (429)" if x.get("stopped") else ("😴 resting" if x.get("resting_s") else "✅ ready"))
            lines.append(f"  #{x['n']} {html.escape(x['tag'])}: {n(x['calls_today'])} today · 429 {n(x['r429_today'])} · {st}")
        lines += ["", "<b>⚠️ Errors</b>"]
        api_err = delta(c.get("api_err", 0), "api_err")
        lines.append(f"API: <b>{api_err}</b> new error(s) · total since start {n(c.get('api_err', 0))}" + (f"\n  last: {html.escape(mask(a['last_error'])[:160])}" if a.get("last_error") else ""))
        bl, er = delta(am["blocked"], "blocked"), delta(am["errors"], "errors")
        lines.append(f"Opening Amazon: blocked <b>{bl}</b> · errors <b>{er}</b> (new) · refusal rate {am['refusal_pct']}%")
        for k, v in am.get("reasons", [])[:3]:
            lines.append(f"  · {html.escape(str(k))[:70]} ×{v}")
        for k, v in am.get("err_kinds", [])[:2]:
            lines.append(f"  · {html.escape(mask(str(k)))[:90]} ×{v}")
        px = d.get("proxy", {})
        lines.append(f"Proxy: {'ON' if px.get('on') else 'OFF'}")
        t = d["total"]
        h1 = d["alerts_1h"]
        h24 = d["alerts_24h"]
        cy = d.get("cycle") or {}
        cyc = [f"{n(cy.get('per_hour'))} product checks per hour"]
        if cy.get("cycle_s"):
            cyc.insert(0, f"1 full cycle (all {n(t)} products once) takes ≈ <b>{dur(cy['cycle_s'])}</b>")
        cyc.append(f"cycles done in the last {dur(cy.get('window_s', 3600)) if cy.get('window_s', 3600) < 3600 else 'hour'}: <b>{cy.get('cycles_1h', 0)}</b>")
        if cy.get("oldest_age_s") is not None:
            cyc.append(f"oldest product was checked {dur(cy['oldest_age_s'])} ago")
        if cy.get("gap_until") and cy["gap_until"] > time.time():
            cyc.append("😴 resting until " + datetime.datetime.fromtimestamp(cy["gap_until"], IST).strftime("%H:%M") + " (gap after a complete cycle)")
        lines += ["", "<b>🔁 Cycle</b>", " · ".join(cyc[:2]), " · ".join(cyc[2:])]
        lines += ["", "<b>📦 Products</b>",
                  f"ALL <b>{n(t)}</b> · checked last hour {n(d['checked_1h'])} · last 24 h {n(d['checked_24h'])} · waiting now <b>{n(d['waiting'])}</b> · never checked {n(d['never'])} · out of stock {n(d['out_of_stock'])}",
                  f"🆕 New offer / price drop: last hour <b>{n(h1[1])}</b> products ({n(h1[0])} alerts) · last 24 h <b>{n(h24[1])}</b> products ({n(h24[0])} alerts)",
                  f"Old / unchanged in 24 h: <b>{n(max(0, t - h24[1]))}</b> of ALL {n(t)}",
                  "Tiers: " + " · ".join(f"{k} {n(v['total'])} ({n(v['waiting'])} waiting)" for k, v in d["tiers"].items())]
        self.snapshot = {"uptime": up, "api_err": c.get("api_err", 0), "blocked": am["blocked"], "errors": am["errors"]}
        return "\n".join(lines)

    MENU = [[("📊 Report", "report"), ("⏳ Quota", "quota")],
            [("📜 Logs", "logs"), ("⚠️ Errors only", "errs")],
            [("⏸ Pause", "pause"), ("▶️ Resume", "resume")],
            [("🌐 Proxy check", "pxchk"), ("🧭 Status", "status")],
            [("🔄 Restart", "ask:restart"), ("⏹ Stop", "ask:stop"), ("🟢 Start", "start")]]

    async def do_report(self, chat: str, title: str = "Report", save: bool = False) -> None:
        d = await self.get_report()
        state = await self.is_active() if d is None else "active"
        self.snapshot: Dict[str, Any] = {}
        txt = self.report_text(d, state, title)
        await self.send(chat, txt, self.MENU)
        if save and self.snapshot:
            self.prev = self.snapshot
            try:
                json.dump(self.prev, open(STATE_FILE, "w"))
            except OSError:
                pass

    async def logs(self, chat: str, errors_only: bool) -> None:
        out = await self.sh("journalctl", "-u", self.service(), "-n", "600" if errors_only else "40", "--no-pager", "-o", "cat")
        if not out or "No journal files" in out or "command not found" in out:
            out = await self.sh("tail", "-n", "600" if errors_only else "40", os.path.join(HERE, "tracker.log"))
        lines = out.splitlines()
        if errors_only:
            lines = [ln for ln in lines if re.search(r"error|blocked|429|failed|stopped|refus|exception|traceback|warning", ln, re.I)][-25:]
        text = mask("\n".join(lines)) or "(nothing)"
        text = text[-3400:]
        await self.send(chat, f"📜 <b>{'Errors' if errors_only else 'Last log lines'}</b>\n<pre>{html.escape(text)}</pre>", [[("🔁 Again", "errs" if errors_only else "logs"), ("🏠 Menu", "menu")]])

    async def systemctl(self, chat: str, action: str) -> None:
        svc = self.service()
        audit(chat, f"Service {action}", svc)
        await self.send(chat, f"⏳ {action} {svc} ...")
        out = await self.sh("systemctl", action, svc, timeout=60)
        await asyncio.sleep(4)
        st = await self.is_active()
        await self.send(chat, f"{'✅' if st == 'active' and action != 'stop' else ('⏹' if action == 'stop' and st != 'active' else '⚠️')} {action}: service is now <b>{html.escape(st)}</b>"
                        + (f"\n<pre>{html.escape(mask(out)[:600])}</pre>" if out else ""), self.MENU)

    # ------------------------------------------------------------------ updates
    async def on_command(self, chat: str, cmd: str) -> None:
        c = cmd.split("@")[0].lower()
        if c in ("/start", "/menu", "/help"):
            await self.send(chat, "🤖 <b>Amazon Radar admin</b>\nChoose:\n/report · /quota · /logs · /errors · /pause · /resume · /proxycheck · /status · /restart · /stop · /startservice", self.MENU)
        elif c == "/report":
            await self.do_report(chat)
        elif c == "/quota":
            await self.do_report(chat, "Quota")
        elif c == "/status":
            await self.send(chat, f"🧭 Service <b>{html.escape(self.service())}</b>: <b>{html.escape(await self.is_active())}</b>", self.MENU)
        elif c == "/logs":
            await self.logs(chat, False)
        elif c in ("/errors", "/errs"):
            await self.logs(chat, True)
        elif c in ("/pause", "/resume"):
            await self.callback(chat, c[1:])
        elif c in ("/proxycheck", "/pxchk"):
            await self.callback(chat, "pxchk")
        elif c == "/restart":
            await self.confirm(chat, "restart")
        elif c == "/stop":
            await self.confirm(chat, "stop")
        elif c in ("/startservice", "/run"):
            await self.systemctl(chat, "start")

    async def confirm(self, chat: str, what: str) -> None:
        await self.send(chat, f"❓ Really <b>{what}</b> the tracker service?", [[(f"✅ Yes, {what}", f"yes:{what}"), ("❌ No", "menu")]])

    async def callback(self, chat: str, data: str) -> None:
        if data in ("report", "quota"):
            await self.do_report(chat, "Quota" if data == "quota" else "Report")
        elif data == "menu":
            await self.on_command(chat, "/menu")
        elif data == "logs":
            await self.logs(chat, False)
        elif data == "errs":
            await self.logs(chat, True)
        elif data == "status":
            await self.on_command(chat, "/status")
        elif data in ("pause", "resume"):
            audit(chat, "Scheduler " + data)
            r = await self.dash_post("/api/" + data)
            await self.send(chat, "⏸ Scheduler paused - nothing is checked until you resume." if r.get("paused") else ("▶️ Scheduler running." if "paused" in r else f"⚠️ {html.escape(str(r.get('error')))}"), self.MENU)
        elif data == "pxchk":
            audit(chat, "Proxy check")
            await self.send(chat, "🌐 Checking the proxy (about 15 s) ...")
            r = await self.dash_post("/api/proxy_check", {"n": 6}, timeout=120)
            if "error" in r:
                await self.send(chat, f"⚠️ {html.escape(str(r['error']))}", self.MENU)
            else:
                ex = r.get("exit", {})
                await self.send(chat, f"🌐 <b>Proxy {'ON' if r.get('proxy_on') else 'OFF'}</b>\nExit IP: {html.escape(str(ex.get('ip', '?')))} · {html.escape(str(ex.get('org', '')))}\n"
                                      f"Amazon answered normally {r.get('ok', 0)} of {len(r.get('tests', []))} · blocked {r.get('blocked', 0)} · errors {r.get('errors', 0)} · {r.get('avg_ms', 0)} ms", self.MENU)
        elif data.startswith("ask:"):
            await self.confirm(chat, data[4:])
        elif data.startswith("yes:"):
            await self.systemctl(chat, data[4:])
        elif data == "start":
            await self.systemctl(chat, "start")

    async def handle(self, upd: Dict[str, Any]) -> None:
        msg = upd.get("message") or {}
        cb = upd.get("callback_query") or {}
        src = cb.get("message") or msg
        chat = str((src.get("chat") or {}).get("id", ""))
        user = str(((cb or msg).get("from") or {}).get("id", ""))
        ok = self.allowed()
        if not ok or (chat not in ok and user not in ok):
            return                                              # strangers are ignored completely
        if cb:
            try:
                await self.http.post(self.api("answerCallbackQuery"), json={"callback_query_id": cb["id"]})
            except httpx.HTTPError:
                pass
            await self.callback(chat, cb.get("data", ""))
        elif (msg.get("text") or "").startswith("/"):
            await self.on_command(chat, msg["text"].split()[0])

    # ------------------------------------------------------------------ loops
    async def poll(self) -> None:
        while True:
            c = cfg()
            if not c.get("ADMIN_BOT_TOKEN") or not c.get("ADMIN_CHAT_ID"):
                print("[admin-bot] waiting for ADMIN_BOT_TOKEN and ADMIN_CHAT_ID in .env (or the dashboard: Control room -> Admin bot)", flush=True)
                await asyncio.sleep(30)
                continue
            try:
                r = await self.http.get(self.api("getUpdates"), params={"timeout": 25, "offset": self.offset, "allowed_updates": json.dumps(["message", "callback_query"])}, timeout=40)
                if r.status_code != 200:
                    print(f"[admin-bot] getUpdates HTTP {r.status_code}: {mask(r.text[:100])}", flush=True)
                    await asyncio.sleep(15)
                    continue
                for upd in r.json().get("result", []):
                    self.offset = upd["update_id"] + 1
                    try:
                        await self.handle(upd)
                    except Exception as e:  # noqa: BLE001
                        print(f"[admin-bot] error while handling an update: {type(e).__name__}: {mask(str(e))[:150]}", flush=True)
            except httpx.HTTPError as e:
                print(f"[admin-bot] network: {type(e).__name__}", flush=True)
                await asyncio.sleep(10)

    async def reports(self) -> None:
        await asyncio.sleep(5)
        c = cfg()
        if c.get("ADMIN_BOT_TOKEN") and self.allowed():
            await self.broadcast("🤖 Admin bot online. Send /start for the menu.")
        self.last_report = time.time()
        while True:
            await asyncio.sleep(30)
            every = int(float(cfg().get("REPORT_EVERY_MINUTES", "60") or 0))
            if every > 0 and time.time() - self.last_report >= every * 60 and self.allowed() and cfg().get("ADMIN_BOT_TOKEN"):
                self.last_report = time.time()
                for chat in self.allowed():
                    await self.do_report(chat, f"last {every} min" if every < 120 else "Report", save=(chat == self.allowed()[0]))


async def main() -> None:
    b = Bot()
    print("[admin-bot] started", flush=True)
    await asyncio.gather(b.poll(), b.reports())


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        sys.exit(0)
