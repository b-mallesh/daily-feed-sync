import os
import io
import re
import json
from datetime import datetime, timezone, timedelta
from curl_cffi import requests
from pypdf import PdfReader

TG_TOKEN = os.environ.get("TG_TOKEN")
TG_CHAT = os.environ.get("TG_CHAT")
CACHE_FILE = "cache_store.json"

H_API = ".".join(["api", "bseindia", "com"])
H_WEB = ".".join(["www", "bseindia", "com"])
H_TG = ".".join(["api", "telegram", "org"])
H_PROF = ".".join(["www", "screener", "in"])

FEED_URL = f"https://{H_API}/BseIndiaAPI/api/AnnSubCategoryGetData/w"
DOC_BASE = f"https://{H_WEB}/xml-data/corpfiling/AttachLive/"
REF_URL = f"https://{H_WEB}/corporates/ann"

CHANNELS = [
    {"cat": "Company Update", "sub": "Award of Order / Receipt of Order", "label": "Primary Mandate", "parse_doc": True},
    {"cat": "Result", "sub": "Financial Results", "label": "Periodic Report", "parse_doc": False},
    {"cat": "Corp. Action", "sub": "Buyback", "label": "Capital Action: Buyback", "parse_doc": False},
    {"cat": "Corp. Action", "sub": "Bonus", "label": "Capital Action: Bonus", "parse_doc": False},
    {"cat": "Corp. Action", "sub": "Stock Split", "label": "Capital Action: Split", "parse_doc": False},
    {"cat": "Company Update", "sub": "Press Release / Media Release", "label": "Press Release", "parse_doc": True},
]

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

def parse_doc_metrics(sess, doc_name):
    if not doc_name:
        return None, "No Doc", "Check Doc", list()
    try:
        r = sess.get(f"{DOC_BASE}{doc_name}", timeout=15)
        reader = PdfReader(io.BytesIO(r.content))
        txt = re.sub(r"\s+", " ", " ".join((p.extract_text() or "") for p in reader.pages[:4]))

        extracted = list()
        raw_cr = list()
        for amt, unit in re.findall(r"(?:Rs\.?|INR|₹)\s*([\d,]+(?:\.\d+)?)\s*(Crores?|Cr\.?|Lakhs?|Lacs?|Million)?", txt, re.I):
            try:
                val = float(amt.replace(",", ""))
            except ValueError:
                continue
            u = unit.lower()
            if "cr" in u:
                lbl, cr_eq = f"₹{val:,.2f} Cr", val
            elif "lakh" in u or "lac" in u:
                lbl, cr_eq = f"₹{val:,.2f} Lakh", val / 100.0
            elif "million" in u:
                lbl, cr_eq = f"₹{val:,.2f} Million", val / 10.0
            elif val >= 100000:
                cr_eq = val / 10_000_000.0
                lbl = f"₹{cr_eq:,.2f} Cr"
            else:
                continue
            if lbl not in extracted:
                extracted.append(lbl)
                raw_cr.append(cr_eq)

        for cur, amt, unit in re.findall(r"(\$|USD|EUR|€)\s*([\d,]+(?:\.\d+)?)\s*(Million|Mn|Billion|Bn)?", txt, re.I):
            try:
                val = float(amt.replace(",", ""))
            except ValueError:
                continue
            u = unit.lower()
            if "bn" in u or "billion" in u:
                cr_eq = val * 8400.0
            elif "mn" in u or "million" in u:
                cr_eq = val * 8.4
            elif val >= 10000:
                cr_eq = (val * 84.0) / 10_000_000.0
            else:
                continue
            lbl = f"{cur}{val:,.2f} {unit}".strip()
            if lbl not in extracted:
                extracted.append(lbl)
                raw_cr.append(cr_eq)

        tm = re.search(r"(?:within|period of|duration of|executed in)\s+(\d+\s*(?:months?|years?|days?|weeks?))", txt, re.I)
        span = tm.group(1) if tm else "Check Doc"

        tags = list()
        if re.search(r"\b(?:government|ministry|railways|nhai|ntpc|bhel|ongc|defence|psu|thdc)\b", txt, re.I):
            tags.append("Public Sector")
        if re.search(r"\b(?:international|export|overseas|foreign|switzerland|usa|europe)\b", txt, re.I):
            tags.append("Global")
        if re.search(r"\b(?:related party|promoter group|subsidiary)\b", txt, re.I):
            tags.append("Internal Group")
        if re.search(r"\b(?:gst|income tax|cit \(appeal\)|demand order|penalty|show cause|tribunal)\b", txt, re.I):
            tags.append("Compliance Notice")

        top_cr = max(raw_cr) if raw_cr else None
        return top_cr, (", ".join(extracted[:2]) if extracted else "Check Doc"), span, tags
    except Exception:
        return None, "Check Doc", "Check Doc", list()

def fetch_entity_stats(sess, code):
    h = {"Referer": f"https://{H_WEB}/", "Origin": f"https://{H_WEB}", "Accept": "application/json, text/plain, */*"}
    try:
        r1 = sess.get(f"https://{H_API}/BseIndiaAPI/api/StockTrading/w?flag=&quotetype=EQ&scripcode={code}", headers=h, timeout=10).json()
        r2 = sess.get(f"https://{H_API}/BseIndiaAPI/api/getScripHeaderData/w?Debtflag=&scripcode={code}&seriesid=", headers=h, timeout=10).json()
        cap = float(str(r1.get("MktCapFull", "")).replace(",", "").strip() or 0) or None
        curr = r2.get("CurrRate", {})
        px = str(curr.get("LTP", "")).replace(",", "").strip()
        delta = str(curr.get("PcChg", "")).replace(",", "").strip()
        return {"cap": cap, "px": float(px) if px else None, "delta": float(delta) if delta else None}
    except Exception:
        return None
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

def send_live_item(item):
    doc_url = f"{DOC_BASE}{item['doc']}" if item["doc"] else REF_URL
    prof_url = f"https://{H_PROF}/company/{item['code']}/"

    if item["ratio"] is not None and item["ratio"] >= 15.0:
        header = f"🔥 <b>HIGH IMPACT SIGNAL ({item['ratio']:.1f}% Ratio)</b>"
    elif item["ratio"] is not None and item["ratio"] >= 5.0:
        header = f"⚡ <b>MODERATE SIGNAL ({item['ratio']:.1f}% Ratio)</b>"
    else:
        header = f"📡 <b>{esc(item['channel'])} Signal</b>"

    cap_str = f"₹{item['cap']:,.0f} Cr" if item["cap"] else "N/A"
    ratio_str = f" (<b>{item['ratio']:.2f}% Ratio</b>)" if item["ratio"] is not None else ""
    base_line = f"📊 <b>Base Size:</b> {cap_str}{ratio_str}\n" if item["cap"] else ""
    px_line = f"📈 <b>Current:</b> ₹{item['px']:,.2f} ({item['delta']:+.2f}%)\n" if (item["px"] is not None and item["delta"] is not None) else ""
    fig_line = f"💰 <b>Figure:</b> {esc(item['val'])}\n" if item["val"] not in ("No Doc", "N/A") else ""
    span_line = f"⏳ <b>Span:</b> {esc(item['span'])}\n" if item["span"] not in ("Check Doc", "N/A") else ""
    tag_line = f"🏷️ <b>Tags:</b> {esc(' | '.join(item['tags']))}\n" if item["tags"] else ""

    msg = (
        f"{header}\n\n"
        f"📌 <b>Entity:</b> {esc(item['name'])} (<code>{esc(item['code'])}</code>)\n"
        f"📂 <b>Channel:</b> {esc(item['channel'])}\n"
        f"{fig_line}{base_line}{px_line}{span_line}{tag_line}"
        f"🕒 <b>Logged:</b> {esc(item['dt'])}\n"
        f"📝 <b>Note:</b> {esc(item['head'])}\n\n"
        f"📄 <a href='{doc_url}'>Source Doc</a> | 🔍 <a href='{prof_url}'>Profile</a>"
    )
    post_tg(msg)

def send_digest(items, title):
    if not items:
        post_tg(f"📅 <b>{esc(title)}</b>\n\nNo new items recorded in this window.")
        return
    header = f"📅 <b>{esc(title)}</b> ({len(items)} items)\n\n"
    chunk = header
    for i, it in enumerate(items, 1):
        if it["ratio"] is not None and it["ratio"] >= 15.0:
            ratio_tag = f" | 🔥 {it['ratio']:.1f}%"
        elif it["ratio"] is not None and it["ratio"] >= 5.0:
            ratio_tag = f" | ⚡ {it['ratio']:.1f}%"
        else:
            ratio_tag = ""
        fig_tag = f" — {esc(it['val'])}" if it["val"] not in ("No Doc", "Check Doc", "N/A") else ""
        doc_url = f"{DOC_BASE}{it['doc']}" if it["doc"] else REF_URL
        entry = (
            f"<b>{i}. [{esc(it['channel'])}] {esc(it['name'])}</b> (<code>{esc(it['code'])}</code>){fig_tag}{ratio_tag}\n"
            f"   🕒 {esc(it['dt'])} | 📝 {esc(it['head'][:95])}\n"
            f"   📄 <a href='{doc_url}'>Doc</a> | 🔍 <a href='https://{H_PROF}/company/{it['code']}/'>Profile</a>\n"
        )
        if len(chunk) + len(entry) > 3800:
            post_tg(chunk.strip())
            chunk = entry
        else:
            chunk += entry
    if chunk.strip():
        post_tg(chunk.strip())

def get_run_mode(now):
    m = os.environ.get("RUN_MODE", "").strip().lower()
    if m in ("live", "morning_digest", "night_digest"):
        return m
    mins = now.hour * 60 + now.minute
    if now.weekday() < 5 and (8 * 60 + 20) <= mins <= (8 * 60 + 50):
        return "morning_digest"
    if mins >= (23 * 60):
        return "night_digest"
    return "live"

def run():
    now = get_ist_now()
    today_str = now.strftime("%Y%m%d")
    mode = get_run_mode(now)
    cache = load_cache()

    sess = requests.Session(impersonate="chrome")
    sess.get(REF_URL, timeout=15)
    headers = {"Referer": REF_URL, "Origin": f"https://{H_WEB}", "Accept": "application/json, text/plain, */*"}

    collected = list()
    for ch in CHANNELS:
        params = {
            "pageno": 1,
            "strCat": ch["cat"],
            "strPrevDate": today_str,
            "strScrip": "",
            "strSearch": "P",
            "strToDate": today_str,
            "strType": "C",
            "subcategory": ch["sub"],
        }
        try:
            rows = sess.get(FEED_URL, headers=headers, params=params, timeout=15).json().get("Table", list())
        except Exception:
            continue

        for row in reversed(rows):
            nid = str(row.get("NEWSID", "")).strip()
            if not nid or nid in cache:
                continue

            code = str(row.get("SCRIP_CD", "")).strip()
            doc = row.get("ATTACHMENTNAME", "")

            if ch["parse_doc"]:
                top_cr, val_str, span, tags = parse_doc_metrics(sess, doc)
            else:
                top_cr, val_str, span, tags = None, "N/A", "N/A", list()

            stats = fetch_entity_stats(sess, code)
            cap = stats["cap"] if stats else None
            ratio = (top_cr / cap * 100.0) if (top_cr and cap and cap > 0) else None

            collected.append({
                "channel": ch["label"],
                "name": row.get("SLONGNAME", "").strip(),
                "code": code,
                "head": row.get("HEADLINE", "").strip(),
                "dt": row.get("NEWS_DT", "").strip(),
                "doc": doc,
                "val": val_str,
                "span": span,
                "tags": tags,
                "cap": cap,
                "px": stats["px"] if stats else None,
                "delta": stats["delta"] if stats else None,
                "ratio": ratio,
            })
            cache.add(nid)

    if mode == "morning_digest":
        send_digest(collected, f"Morning Feed Summary (12:00 AM - 8:30 AM | {now.strftime('%d-%b-%Y')})")
    elif mode == "night_digest":
        send_digest(collected, f"End-of-Day Feed Summary ({now.strftime('%d-%b-%Y %I:%M %p')})")
    else:
        for item in collected:
            send_live_item(item)

    save_cache(cache)
    print(f"Mode={mode} | Processed={len(collected)}")

if __name__ == "__main__":
    run()
    
    
