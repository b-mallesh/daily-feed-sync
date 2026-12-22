import os
import json
from datetime import datetime, timezone, timedelta
from curl_cffi import requests

TG_TOKEN = os.environ.get("TG_TOKEN")
TG_CHAT = os.environ.get("TG_CHAT")
CACHE_FILE = "cache_store.json"

ALT_WEB = ".".join(["www", "nseindia", "com"])
H_TG = ".".join(["api", "telegram", "org"])
H_PROF = ".".join(["www", "screener", "in"])

MIN_DEAL_CR = 5.0

def get_ist_now():
    return datetime.now(timezone(timedelta(hours=5, minutes=30)))

def load_cache():
    if os.path.exists(CACHE_FILE):
        try:
            with open(CACHE_FILE, "r") as f:
                return set(json.load(f))
        except Exception:
            return set()
    return set()

def save_cache(ids):
    with open(CACHE_FILE, "w") as f:
        json.dump(list(ids)[-2000:], f, indent=2)

def post_tg(text):
    if not TG_TOKEN or not TG_CHAT:
        raise ValueError("Missing TG_TOKEN or TG_CHAT")
    url = f"https://{H_TG}/bot{TG_TOKEN}/sendMessage"
    r = requests.post(
        url,
        json={"chat_id": TG_CHAT, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True},
        timeout=10,
    )
    if not r.ok:
        raise RuntimeError(f"Delivery Error {r.status_code}: {r.text}")

def esc(s):
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

def run():
    now = get_ist_now()
    today_tag = now.strftime("%Y%m%d")
    cache = load_cache()

    sess = requests.Session(impersonate="chrome")
    headers = {
        "Referer": f"https://{ALT_WEB}/",
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "en-US,en;q=0.9",
    }
    sess.get(f"https://{ALT_WEB}/", headers=headers, timeout=15)

    large_buys = list()
    try:
        ld = sess.get(f"https://{ALT_WEB}/api/snapshot-capital-market-largedeal", headers=headers, timeout=15).json()
        for dtype, key in [("Large-A", "BULK_DEALS_DATA"), ("Large-B", "BLOCK_DEALS_DATA")]:
            for row in ld.get(key, list()):
                side = str(row.get("buySell", "")).upper().strip()
                if side != "BUY":
                    continue
                sym = str(row.get("symbol", "")).strip()
                client = str(row.get("clientName", "")).strip()
                try:
                    qty = float(str(row.get("qty", "0")).replace(",", ""))
                    px = float(str(row.get("watp", "0")).replace(",", ""))
                    val_cr = (qty * px) / 10_000_000.0
                except ValueError:
                    continue

                uid = f"LD_{today_tag}_{dtype}_{sym}_{client}_{int(qty)}"
                if uid in cache or val_cr < MIN_DEAL_CR:
                    continue
                large_buys.append({
                    "type": dtype,
                    "sym": sym,
                    "client": client,
                    "qty": int(qty),
                    "px": px,
                    "cr": val_cr,
                })
                cache.add(uid)
    except Exception as e:
        print("Large flow fetch error:", e)

    insider_buys = list()
    try:
        pit = sess.get(f"https://{ALT_WEB}/api/corporates-pit", headers=headers, timeout=15).json().get("data", list())
        for row in pit:
            mode = str(row.get("acqMode", "")).lower()
            cat = str(row.get("personCategory", "")).lower()
            if "market purchase" not in mode or "promoter" not in cat:
                continue
            sym = str(row.get("symbol", "")).strip()
            acq = str(row.get("acqName", "")).strip()
            shares = str(row.get("secAcq", "")).strip()
            val = str(row.get("secVal", "")).strip()
            uid = f"PIT_{today_tag}_{sym}_{acq}_{shares}"
            if uid in cache:
                continue
            insider_buys.append({
                "sym": sym,
                "acq": acq,
                "shares": shares,
                "val": val,
            })
            cache.add(uid)
    except Exception as e:
        print("Insider flow fetch error:", e)

    if large_buys or insider_buys:
        lines = [f"🏦 <b>Evening Flow Summary ({now.strftime('%d-%b-%Y')})</b>\n"]
        if large_buys:
            lines.append(f"<b>1. High-Value Acquisitions (≥₹{MIN_DEAL_CR:.0f} Cr):</b>")
            for i, d in enumerate(sorted(large_buys, key=lambda x: x["cr"], reverse=True), 1):
                lines.append(
                    f"<b>{i}. {esc(d['sym'])}</b> — ₹{d['cr']:,.2f} Cr ({d['qty']:,} @ ₹{d['px']:,.2f})\n"
                    f"   👤 {esc(d['client'])} | 🔍 <a href='https://{H_PROF}/company/{d['sym']}/'>Profile</a>"
                )
        if insider_buys:
            lines.append("\n<b>2. Direct Stakeholder Acquisitions:</b>")
            for i, b in enumerate(insider_buys, 1):
                lines.append(
                    f"<b>{i}. {esc(b['sym'])}</b> — {esc(b['shares'])} units (Val: ₹{esc(b['val'])})\n"
                    f"   👤 {esc(b['acq'])} | 🔍 <a href='https://{H_PROF}/company/{b['sym']}/'>Profile</a>"
                )
        chunk = ""
        for line in lines:
            if len(chunk) + len(line) + 1 > 3800:
                post_tg(chunk.strip())
                chunk = line + "\n"
            else:
                chunk += line + "\n"
        if chunk.strip():
            post_tg(chunk.strip())

    save_cache(cache)
    print(f"Flow scan done | LargeBuys={len(large_buys)} | InsiderBuys={len(insider_buys)}")

if __name__ == "__main__":
    run()
    
