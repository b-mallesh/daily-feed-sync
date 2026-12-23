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
    {"cat": "Company Update", "sub": "Award of Order / Receipt of Order", "label": "Order Win", "is_order": True, "parse_doc": True},
    {"cat": "Result", "sub": "Financial Results", "label": "Quarterly Results", "is_order": False, "parse_doc": False},
    {"cat": "Corp. Action", "sub": "Buyback", "label": "Buyback", "is_order": False, "parse_doc": False},
    {"cat": "Corp. Action", "sub": "Bonus", "label": "Bonus", "is_order": False, "parse_doc": False},
    {"cat": "Corp. Action", "sub": "Stock Split", "label": "Stock Split", "is_order": False, "parse_doc": False},
    {"cat": "Company Update", "sub": "Press Release / Media Release", "label": "Press Release", "is_order": False, "parse_doc": True},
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
        return None, "Not mentioned", "N/A", list()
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
        span = tm.group(1) if tm else "N/A"

        tags = list()
        if re.search(r"\b(?:government|ministry|railways|nhai|ntpc|bhel|ongc|defence|psu|thdc)\b", txt, re.I):
            tags.append("Govt/PSU")
        if re.search(r"\b(?:international|export|overseas|foreign|switzerland|usa|europe)\b", txt, re.I):
            tags.append("Export")
        if re.search(r"\b(?:related party|promoter group|subsidiary)\b", txt, re.I):
            tags.append("Subsidiary/Group")
        if re.search(r"\b(?:valuation|valued at)\b", txt, re.I):
            tags.append("Valuation Only")
        if re.search(r"\b(?:gst|income tax|cit \(appeal\)|demand order|penalty|show cause|tribunal)\b", txt, re.I):
            tags.append("Tax/Legal")

        top_cr = max(raw_cr) if raw_cr else None
        return top_cr, (", ".join(extracted[:2]) if extracted else "Check PDF"), span, tags
    except Exception:
        return None, "Check PDF", "N/A", list()

def fetch_fundamentals(sess, code):
    stats = {"cap": None, "px": None, "delta": None, "pe": None, "roe": None, "roce": None, "de": None, "ebitda": None, "opm": None}
    h = {"Referer": f"https://{H_WEB}/", "Origin": f"https://{H_WEB}", "Accept": "application/json, text/plain, */*"}
    try:
        r1 = sess.get(f"https://{H_API}/BseIndiaAPI/api/StockTrading/w?flag=&quotetype=EQ&scripcode={code}", headers=h, timeout=10).json()
        r2 = sess.get(f"https://{H_API}/BseIndiaAPI/api/getScripHeaderData/w?Debtflag=&scripcode={code}&seriesid=", headers=h, timeout=10).json()
        stats["cap"] = float(str(r1.get("MktCapFull", "")).replace(",", "").strip() or 0) or None
        curr = r2.get("CurrRate", {})
        px = str(curr.get("LTP", "")).replace(",", "").strip()
        delta = str(curr.get("PcChg", "")).replace(",", "").strip()
        stats["px"] = float(px) if px else None
        stats["delta"] = float(delta) if delta else None
    except Exception:
        pass

    try:
        html = sess.get(f"https://{H_PROF}/company/{code}/", timeout=10).text
        if not stats["cap"]:
            m_cap = re.search(r"Market Cap.*?<span class=\"number\">([\d,.]+)</span>", html, re.S)
            if m_cap:
                stats["cap"] = float(m_cap.group(1).replace(",", ""))
        m_pe = re.search(r"Stock P/E.*?<span class=\"number\">([\d,.]+)</span>", html, re.S)
        m_roe = re.search(r"ROE.*?<span class=\"number\">([\d,.-]+)</span>", html, re.S)
        m_roce = re.search(r"ROCE.*?<span class=\"number\">([\d,.-]+)</span>", html, re.S)
        m_de = re.search(r"Debt to equity.*?<span class=\"number\">([\d,.-]+)</span>", html, re.S)
        if m_pe:
            stats["pe"] = float(m_pe.group(1).replace(",", ""))
        if m_roe:
            stats["roe"] = float(m_roe.group(1).replace(",", ""))
        if m_roce:
            stats["roce"] = float(m_roce.group(1).replace(",", ""))
        if m_de:
            stats["de"] = float(m_de.group(1).replace(",", ""))

        # Extract latest quarterly Operating Profit (EBITDA proxy) and OPM %
        q_sec = re.search(r"id=\"quarters\".*?</table>", html, re.S)
        if q_sec:
            q_html = q_sec.group(0)
            op_row = re.search(r"(?:Operating Profit|Financing Profit).*?</tr>", q_html, re.S)
            if op_row:
                nums = re.findall(r"<td[^>]*>\s*([-+]?[\d,.]+)\s*</td>", op_row.group(0))
                if nums:
                    stats["ebitda"] = nums[-1].strip()
            opm_row = re.search(r"(?:OPM %|Financing Margin %).*?</tr>", q_html, re.S)
            if opm_row:
                nums = re.findall(r"<td[^>]*>\s*([-+]?[\d,.]+%?)\s*</td>", opm_row.group(0))
                if nums:
                    stats["opm"] = nums[-1].strip()
    except Exception:
        pass
    return stats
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

def format_fund_block(st):
    cap_txt = f"₹{st['cap']:,.0f} Cr" if st.get("cap") else "N/A"
    pe_txt = f"{st['pe']:.1f}" if st.get("pe") is not None else "N/A"
    eb_txt = f"₹{st['ebitda']} Cr" if st.get("ebitda") else "N/A"
    if st.get("opm"):
        eb_txt += f" ({st['opm']})"
    roce_txt = f"{st['roce']:.1f}%" if st.get("roce") is not None else "N/A"
    roe_txt = f"{st['roe']:.1f}%" if st.get("roe") is not None else "N/A"
    de_txt = f"{st['de']:.2f}" if st.get("de") is not None else "N/A"
    return (
        f"🏢 <b>MCap:</b> {cap_txt} | <b>P/E:</b> {pe_txt} | <b>EBITDA(Q):</b> {eb_txt}\n"
        f"📐 <b>ROCE:</b> {roce_txt} | <b>ROE:</b> {roe_txt} | <b>Debt/Eq:</b> {de_txt}"
    )

def get_verdict(item):
    why = list()
    risk = list()
    st = item["stats"]

    if item["is_order"]:
        if item["ratio"] is not None and item["ratio"] >= 15.0:
            why.append(f"Big order ({item['ratio']:.1f}% of MCap)")
        elif item["ratio"] is not None and item["ratio"] >= 5.0:
            why.append(f"Good order ({item['ratio']:.1f}% of MCap)")
        elif item["ratio"] is not None:
            risk.append(f"Small order ({item['ratio']:.1f}% of MCap)")
        else:
            risk.append("Order value unclear")
    elif item["channel"] == "Quarterly Results":
        why.append("Earnings out — check YoY profit")
    elif item["channel"] in ("Buyback", "Bonus", "Stock Split"):
        why.append(f"{item['channel']} announced")
    else:
        risk.append("Press release — confirm revenue")

    if "Govt/PSU" in item["tags"] or "Export" in item["tags"]:
        why.append("Strong client")
    if "Subsidiary/Group" in item["tags"] or "Valuation Only" in item["tags"] or "Tax/Legal" in item["tags"]:
        risk.append("Group/valuation/tax flag")

    if st.get("pe") is not None:
        if 5.0 <= st["pe"] <= 30.0:
            why.append(f"Fair P/E ({st['pe']:.0f})")
        elif st["pe"] > 55.0:
            risk.append(f"Expensive P/E ({st['pe']:.0f})")

    if st.get("roce") is not None and st["roce"] >= 15.0:
        why.append(f"High ROCE ({st['roce']:.0f}%)")
    if st.get("de") is not None and st["de"] > 1.5:
        risk.append(f"High Debt ({st['de']:.1f})")
    if st.get("delta") is not None and st["delta"] >= 6.0:
        risk.append(f"Already up {st['delta']:+.1f}%")

    if len(why) >= 2 and not risk:
        status = "🟢 STRONG SETUP"
    elif why and len(risk) <= 1:
        status = "🟡 WATCHLIST"
    else:
        status = "🔴 CAUTION / SKIP"

    return status, (", ".join(why) if why else "Standard filing"), (", ".join(risk) if risk else "None major")

def send_live_item(item):
    doc_url = f"{DOC_BASE}{item['doc']}" if item["doc"] else REF_URL
    prof_url = f"https://{H_PROF}/company/{item['code']}/"
    st = item["stats"]
    status, why_str, risk_str = get_verdict(item)

    if item["is_order"] and item["ratio"] is not None and item["ratio"] >= 15.0:
        top = f"🔥 <b>BIG ORDER ({item['ratio']:.1f}% of MCap)</b>"
    elif item["is_order"] and item["ratio"] is not None and item["ratio"] >= 5.0:
        top = f"⚡ <b>GOOD ORDER ({item['ratio']:.1f}% of MCap)</b>"
    else:
        top = f"📌 <b>{esc(item['channel'].upper())}</b>"

    px_txt = f"₹{st['px']:,.2f} ({st['delta']:+.2f}%)" if (st.get("px") is not None and st.get("delta") is not None) else "N/A"
    val_line = f"💰 <b>Value:</b> {esc(item['val'])}\n" if item["val"] not in ("Not mentioned", "N/A") else ""
    tag_line = f"🏷️ <b>Tags:</b> {esc(', '.join(item['tags']))}\n" if item["tags"] else ""

    msg = (
        f"{top}\n"
        f"<b>{esc(item['name'])}</b> (<code>{esc(item['code'])}</code>)\n\n"
        f"{val_line}"
        f"📈 <b>Price:</b> {px_txt}\n"
        f"{format_fund_block(st)}\n"
        f"{tag_line}\n"
        f"🧭 <b>Setup:</b> <b>{status}</b>\n"
        f"✅ <b>Why:</b> {esc(why_str)}\n"
        f"⚠️ <b>Risk:</b> {esc(risk_str)}\n\n"
        f"📝 {esc(item['head'])}\n"
        f"📄 <a href='{doc_url}'>PDF</a> | 🔍 <a href='{prof_url}'>Screener</a>"
    )
    post_tg(msg)

def send_digest(items, title):
    if not items:
        post_tg(f"📅 <b>{esc(title)}</b>\n\nNo new updates.")
        return
    chunk = f"📅 <b>{esc(title)}</b> ({len(items)})\n\n"
    for i, it in enumerate(items, 1):
        st = it["stats"]
        status, _, _ = get_verdict(it)
        val_txt = f" | {esc(it['val'])}" if it["val"] not in ("Not mentioned", "Check PDF", "N/A") else ""
        doc_url = f"{DOC_BASE}{it['doc']}" if it["doc"] else REF_URL
        cap_s = f"₹{st['cap']:,.0f}Cr" if st.get("cap") else "N/A"
        pe_s = f"{st['pe']:.1f}" if st.get("pe") is not None else "N/A"
        eb_s = f"₹{st['ebitda']}Cr" if st.get("ebitda") else "N/A"
        roce_s = f"{st['roce']:.0f}%" if st.get("roce") is not None else "N/A"

        entry = (
            f"<b>{i}. {esc(it['name'])}</b> — {status}\n"
            f"   📂 {esc(it['channel'])}{val_txt}\n"
            f"   📊 MCap: {cap_s} | P/E: {pe_s} | EBITDA(Q): {eb_s} | ROCE: {roce_s}\n"
            f"   📝 {esc(it['head'][:85])}\n"
            f"   📄 <a href='{doc_url}'>PDF</a> | 🔍 <a href='https://{H_PROF}/company/{it['code']}/'>Screener</a>\n\n"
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

            st = fetch_fundamentals(sess, code)
            cap = st.get("cap")
            ratio = (top_cr / cap * 100.0) if (top_cr and cap and cap > 0) else None

            collected.append({
                "channel": ch["label"],
                "is_order": ch["is_order"],
                "name": row.get("SLONGNAME", "").strip(),
                "code": code,
                "head": row.get("HEADLINE", "").strip(),
                "dt": row.get("NEWS_DT", "").strip(),
                "doc": doc,
                "val": val_str,
                "span": span,
                "tags": tags,
                "stats": st,
                "ratio": ratio,
            })
            cache.add(nid)

    if mode == "morning_digest":
        send_digest(collected, f"Morning Summary ({now.strftime('%d-%b-%Y')})")
    elif mode == "night_digest":
        send_digest(collected, f"Night Summary ({now.strftime('%d-%b-%Y %I:%M %p')})")
    else:
        for item in collected:
            send_live_item(item)

    save_cache(cache)
    print(f"Mode={mode} | Processed={len(collected)}")

if __name__ == "__main__":
    run()
    
