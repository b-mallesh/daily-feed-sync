import os
import re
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

def send_chunked(lines):
    chunk = ""
    for line in lines:
        if len(chunk) + len(line) + 1 > 3800:
            post_tg(chunk.strip())
            chunk = line + "\n"
        else:
            chunk += line + "\n"
    if chunk.strip():
        post_tg(chunk.strip())

def get_quick_stats(sess, sym):
    out = {"cap": "N/A", "pe": "N/A", "ebitda": "N/A", "roce": "N/A"}
    try:
        html = sess.get(f"https://{H_PROF}/company/{sym}/", timeout=10).text
        m_cap = re.search(r"Market Cap.*?<span class=\"number\">([\d,.]+)</span>", html, re.S)
        m_pe = re.search(r"Stock P/E.*?<span class=\"number\">([\d,.]+)</span>", html, re.S)
        m_roce = re.search(r"ROCE.*?<span class=\"number\">([\d,.-]+)</span>", html, re.S)
        if m_cap:
            out["cap"] = f"₹{m_cap.group(1)}Cr"
        if m_pe:
            out["pe"] = m_pe.group(1)
        if m_roce:
            out["roce"] = f"{m_roce.group(1)}%"
        q_sec = re.search(r"id=\"quarters\".*?</table>", html, re.S)
        if q_sec:
            op_row = re.search(r"(?:Operating Profit|Financing Profit).*?</tr>", q_sec.group(0), re.S)
            if op_row:
                nums = re.findall(r"<td[^>]*>\s*([-+]?[\d,.]+)\s*</td>", op_row.group(0))
                if nums:
                    out["ebitda"] = f"₹{nums[-1].strip()}Cr"
    except Exception:
        pass
    return f"MCap: {out['cap']} | P/E: {out['pe']} | EBITDA(Q): {out['ebitda']} | ROCE: {out['roce']}"

def run_preopen(sess, headers, now):
    try:
        data = sess.get(f"https://{ALT_WEB}/api/market-data-pre-open?key=ALL", headers=headers, timeout=15).json().get("data", list())
    except Exception as e:
        print("Preopen fetch error:", e)
        return

    picks = list()
    for item in data:
        meta = item.get("metadata", dict())
        detail = item.get("detail", dict()).get("preOpenMarket", dict())
        sym = str(meta.get("symbol", "")).strip()
        try:
            pchg = float(meta.get("pChange", 0))
            px = float(meta.get("lastPrice", 0))
            buy_q = float(detail.get("totalBuyQuantity", 0))
            sell_q = float(detail.get("totalSellQuantity", 0))
            turnover = float(meta.get("totalTurnover", 0)) / 10_000_000.0
        except (ValueError, TypeError):
            continue

        if 2.0 <= pchg <= 6.5 and buy_q > (sell_q * 1.5) and turnover >= 1.0:
            ratio = (buy_q / sell_q) if sell_q > 0 else 99.0
            picks.append({"sym": sym, "pchg": pchg, "px": px, "ratio": ratio, "to": turnover})

    picks.sort(key=lambda x: x["to"], reverse=True)
    if not picks:
        post_tg(f"🌅 <b>Pre-Open Scanner ({now.strftime('%d-%b-%Y')})</b>\n\nNo clean 2%–6.5% gap-up setups today.")
        return

    lines = [f"🌅 <b>Pre-Open Gap-Up Watchlist ({now.strftime('%d-%b-%Y')})</b>\n"]
    for i, p in enumerate(picks[:15], 1):
        f_line = get_quick_stats(sess, p["sym"])
        lines.append(
            f"<b>{i}. {esc(p['sym'])}</b> (<b>+{p['pchg']:.2f}%</b> @ ₹{p['px']:,.2f})\n"
            f"   📊 {esc(f_line)}\n"
            f"   ⚡ Buy/Sell: {p['ratio']:.1f}x | Turnover: ₹{p['to']:.1f} Cr | 🔍 <a href='https://{H_PROF}/company/{p['sym']}/'>Screener</a>\n"
        )
    send_chunked(lines)
    print(f"Preopen done | Matches={len(picks)}")

def run_eod_flow(sess, headers, now, cache):
    today_tag = now.strftime("%Y%m%d")
    large_buys = list()
    try:
        ld = sess.get(f"https://{ALT_WEB}/api/snapshot-capital-market-largedeal", headers=headers, timeout=15).json()
        for dtype, key in [("Bulk", "BULK_DEALS_DATA"), ("Block", "BLOCK_DEALS_DATA")]:
            for row in ld.get(key, list()):
                if str(row.get("buySell", "")).upper().strip() != "BUY":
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
                large_buys.append({"type": dtype, "sym": sym, "client": client, "px": px, "cr": val_cr})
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
            insider_buys.append({"sym": sym, "acq": acq, "shares": shares, "val": val})
            cache.add(uid)
    except Exception as e:
        print("Insider flow fetch error:", e)

    if large_buys or insider_buys:
        lines = [f"🏦 <b>Evening Big Money Summary ({now.strftime('%d-%b-%Y')})</b>\n"]
        if large_buys:
            grouped = dict()
            for d in large_buys:
                grouped.setdefault(d["sym"], list()).append(d)

            sorted_syms = sorted(
                grouped.keys(),
                key=lambda s: sum(x["cr"] for x in grouped[s]),
                reverse=True,
            )

            lines.append(f"<b>💰 Big Buyer Deals (≥₹{MIN_DEAL_CR:.0f} Cr, Grouped by Stock):</b>")
            for i, sym in enumerate(sorted_syms, 1):
                deals = sorted(grouped[sym], key=lambda x: x["cr"], reverse=True)
                total_cr = sum(x["cr"] for x in deals)
                header_tag = f"Total: ₹{total_cr:,.1f} Cr ({len(deals)} deals)" if len(deals) > 1 else f"₹{total_cr:,.1f} Cr"
                f_line = get_quick_stats(sess, sym)
                lines.append(
                    f"<b>{i}. {esc(sym)}</b> — <b>{header_tag}</b> | 🔍 <a href='https://{H_PROF}/company/{sym}/'>Screener</a>\n"
                    f"   📊 {esc(f_line)}"
                )
                for d in deals:
                    lines.append(
                        f"   • [{d['type']}] ₹{d['cr']:,.1f} Cr (@ ₹{d['px']:,.2f}) — {esc(d['client'])}"
                    )
                lines.append("")

        if insider_buys:
            grouped_pit = dict()
            for b in insider_buys:
                grouped_pit.setdefault(b["sym"], list()).append(b)

            lines.append("<b>🤝 Promoter Market Buying (Grouped by Stock):</b>")
            for i, sym in enumerate(sorted(grouped_pit.keys()), 1):
                f_line = get_quick_stats(sess, sym)
                lines.append(
                    f"<b>{i}. {esc(sym)}</b> | 🔍 <a href='https://{H_PROF}/company/{sym}/'>Screener</a>\n"
                    f"   📊 {esc(f_line)}"
                )
                for b in grouped_pit[sym]:
                    lines.append(f"   • {esc(b['shares'])} shares (₹{esc(b['val'])}) — {esc(b['acq'])}")
                lines.append("")

        send_chunked(lines)

    save_cache(cache)
    print(f"Flow scan done | LargeBuys={len(large_buys)} | InsiderBuys={len(insider_buys)}")

def run():
    now = get_ist_now()
    task = os.environ.get("RUN_TASK", "flow").strip().lower()
    cache = load_cache()

    sess = requests.Session(impersonate="chrome")
    headers = {
        "Referer": f"https://{ALT_WEB}/",
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "en-US,en;q=0.9",
    }
    sess.get(f"https://{ALT_WEB}/", headers=headers, timeout=15)

    if task == "preopen":
        run_preopen(sess, headers, now)
    else:
        run_eod_flow(sess, headers, now, cache)

if __name__ == "__main__":
    run()
    
