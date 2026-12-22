import html
import io
import os
import re
import smtplib
import subprocess
import tempfile
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from email.mime.image import MIMEImage
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path
from urllib.parse import quote, unquote, urljoin, urlparse
import xml.etree.ElementTree as ET

import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter

try:
    from PIL import Image, ImageDraw, ImageFont

    HAS_PIL = True
except ImportError:
    HAS_PIL = False

# ================== ตั้งค่าหลัก ==================
TARGET_ROOT_URL = "https://www.anamai.moph.go.th/th/"
ALLOWED_MAIN_HOSTS = ("www.anamai.moph.go.th", "anamai.moph.go.th")
ORG_FULL_NAME = "กรมอนามัย กระทรวงสาธารณสุข"

SEND_EMAIL_ONLY_WHEN_FOUND = False
SEND_LINE_ONLY_WHEN_FOUND = False
MAX_ISSUES_IN_LINE = 10

MAX_CRAWL_DEPTH = 6
MAX_PAGES_TO_SCAN = 3000
MAX_CLOAKING_CHECK_PAGES = 25
MAX_ISSUES_IN_EMAIL = 60

MAX_WORKERS = 10
POLITE_DELAY_SEC = 0.05
REQUEST_TIMEOUT = (6, 12)

CUSTOM_LOGO_URL = "https://i.postimg.cc/TYP8zfNv/i.jpg"
LOGO_SIZE_PX = 84
ENABLE_ANIMATED_HUD_GIF = True
HOST_GIFS_ON_GITHUB_BRANCH = True
GITHUB_ASSETS_BRANCH = "hud-assets"

LOCAL_LOGO_CANDIDATE_PATHS = (
    "assets/logo.png",
    "assets/logo.jpg",
    "assets/logo.jpeg",
    "assets/logo.webp",
    "logo.png",
    "logo.jpg",
    "logo.jpeg",
)
# =================================================

TH_TZ = timezone(timedelta(hours=7))
THAI_MONTHS = [
    "", "ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.",
    "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค.",
]

HIGH_CONFIDENCE_GAMBLING_TERMS = (
    "พนันออนไลน์", "สล็อต", "สล็อตเว็บตรง", "ปั่นสล็อต", "สูตรสล็อต",
    "บาคาร่า", "บาคาร่าออนไลน์", "แทงบอล", "แทงบอลออนไลน์", "คาสิโนสด",
    "คาสิโนออนไลน์", "เว็บตรงไม่ผ่านเอเย่นต์", "ฝากถอนไม่มีขั้นต่ำ", "เครดิตฟรี",
    "เว็บพนัน", "หวยออนไลน์", "แทงหวยออนไลน์", "เว็บหวยออนไลน์", "ป๊อกเด้งออนไลน์",
    "ไฮโลออนไลน์", "ยิงปลาออนไลน์", "ufabet", "ยูฟ่าเบท", "pgslot", "pg slot",
    "joker123", "sa gaming", "sexy baccarat", "gclub", "1xbet", "fun88",
    "w88", "sbobet", "slotxo", "ambbet", "lottovip", "huay",
)

CONTEXTUAL_GAMBLING_TERMS = (
    "เว็บตรง", "ไม่ผ่านเอเย่นต์", "ฝาก-ถอน", "ฝากถอนออโต้", "แจกเครดิต",
    "คืนยอดเสีย", "บอลสเต็ป", "ทีเด็ดบอล", "คาสิโน", "แจ็คพอตแตก",
)

HIGH_RISK_TLDS = (
    ".bet", ".casino", ".poker", ".vip", ".win", ".xyz", ".top", ".club",
    ".cc", ".icu", ".buzz", ".click", ".loan", ".monster", ".surf", ".xxx", ".porn",
)

SHORTENER_DOMAINS = (
    "shorturl.asia", "shorturl.at", "bit.ly", "tinyurl.com", "rb.gy", "t.ly",
    "cutt.ly", "s.id", "rebrand.ly", "ow.ly", "tiny.cc", "goo.su", "is.gd", "v.gd",
)

SAFE_EXTERNAL_DOMAINS = (
    "facebook.com", "www.facebook.com", "fb.com", "m.facebook.com",
    "youtube.com", "www.youtube.com", "youtu.be", "line.me", "lin.ee", "page.line.me",
    "twitter.com", "x.com", "instagram.com", "tiktok.com",
    "google.com", "www.google.com", "maps.google.com", "goo.gl", "forms.gle", "docs.google.com", "drive.google.com",
    "googleapis.com", "gstatic.com", "googletagmanager.com", "google-analytics.com",
    "cloudflare.com", "cdnjs.cloudflare.com", "jsdelivr.net", "cdn.jsdelivr.net", "unpkg.com",
    "bootstrapcdn.com", "maxcdn.bootstrapcdn.com", "fontawesome.com", "use.fontawesome.com",
    "jquery.com", "code.jquery.com", "w3.org", "schema.org",
    "apple.com", "apps.apple.com", "play.google.com", "microsoft.com", "who.int", "unicef.org",
)

SAFE_DOMAIN_SUFFIXES = (
    ".go.th", ".or.th", ".ac.th", ".mi.th", ".net.th", ".in.th",
    ".googleapis.com", ".gstatic.com", ".cloudflare.com", ".jsdelivr.net",
    ".facebook.com", ".fbcdn.net", ".youtube.com", ".ytimg.com",
)

BINARY_SKIP_EXTENSIONS = (
    ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
    ".zip", ".rar", ".7z", ".png", ".jpg", ".jpeg", ".gif", ".webp",
    ".svg", ".ico", ".mp4", ".mp3", ".avi",
)

DESKTOP_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/125.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "th-TH,th;q=0.9,en-US;q=0.8,en;q=0.7",
}

MOBILE_GOOGLE_REF_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (iPhone; CPU iPhone OS 17_4 like Mac OS X) "
        "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.4 Mobile/15E148 Safari/604.1"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "th-TH,th;q=0.9,en-US;q=0.8",
    "Referer": "https://www.google.com/",
}

INLINE_HIDDEN_CSS_REGEX = re.compile(
    r"(display\s*:\s*none|visibility\s*:\s*hidden|opacity\s*:\s*0(?:\.[0-2]\d*)?\b|"
    r"font-size\s*:\s*(?:0|[01](?:\.\d+)?)px\b|"
    r"(?:left|top|text-indent)\s*:\s*-\d{3,}px|"
    r"(?:height|width)\s*:\s*(?:0|1)px\b)",
    re.I,
)

CAMOUFLAGE_COLOR_CSS_REGEX = re.compile(
    r"(?:^|;)\s*color\s*:\s*(?:#fff(?:fff)?\b|white\b|transparent\b|"
    r"rgb\(\s*25[0-5]\s*,\s*25[0-5]\s*,\s*25[0-5]\s*\)|"
    r"rgba\(\s*\d+\s*,\s*\d+\s*,\s*\d+\s*,\s*0(?:\.[0-2]\d*)?\s*\))",
    re.I,
)

EXTERNAL_DEST_CACHE = {}
EXTERNAL_CACHE_LOCK = threading.Lock()


def create_session():
    session = requests.Session()
    adapter = HTTPAdapter(pool_connections=MAX_WORKERS * 2, pool_maxsize=MAX_WORKERS * 2)
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    session.headers.update(DESKTOP_HEADERS)
    return session


def format_thai_datetime(dt: datetime):
    thai_year = dt.year + 543
    return f"{dt.day} {THAI_MONTHS[dt.month]} {thai_year}", dt.strftime("%H:%M น.")


def is_anamai_main_url(url: str):
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    return parsed.scheme in ("http", "https") and host in ALLOWED_MAIN_HOSTS


def is_safe_domain(hostname: str):
    host = (hostname or "").lower().strip(".")
    if not host or host in ALLOWED_MAIN_HOSTS or host in SAFE_EXTERNAL_DOMAINS:
        return True
    return any(host.endswith(suf) for suf in SAFE_DOMAIN_SUFFIXES)


def is_shortener_domain(hostname: str):
    host = (hostname or "").lower().strip(".")
    return any(host == d or host.endswith("." + d) for d in SHORTENER_DOMAINS)


def has_high_risk_tld(hostname: str):
    host = (hostname or "").lower().strip(".")
    return any(host.endswith(tld) for tld in HIGH_RISK_TLDS)


def normalize_url(url: str):
    clean = url.split("#")[0].strip()
    parsed = urlparse(clean)
    if parsed.scheme in ("http", "https") and parsed.hostname:
        host = parsed.hostname.lower()
        if host == "anamai.moph.go.th":
            netloc = "www.anamai.moph.go.th" + (f":{parsed.port}" if parsed.port else "")
            clean = parsed._replace(netloc=netloc).geturl()
    if clean.endswith("/") and len(urlparse(clean).path) > 1:
        clean = clean.rstrip("/")
    return clean


def is_binary_asset_url(url: str):
    path_lower = urlparse(url).path.lower()
    return any(path_lower.endswith(ext) for ext in BINARY_SKIP_EXTENSIONS)


def find_gambling_terms(text: str):
    if not text:
        return [], []
    lowered = re.sub(r"\s+", " ", text).lower()
    strong_hits = []
    for term in HIGH_CONFIDENCE_GAMBLING_TERMS:
        t_low = term.lower()
        if re.fullmatch(r"[a-z0-9 ]+", t_low):
            if re.search(rf"(?<![a-z0-9]){re.escape(t_low)}(?![a-z0-9])", lowered):
                strong_hits.append(term)
        elif t_low in lowered:
            strong_hits.append(term)
    context_hits = [t for t in CONTEXTUAL_GAMBLING_TERMS if t.lower() in lowered]
    return strong_hits, context_hits


def extract_page_title(soup: BeautifulSoup, fallback: str):
    if soup.title and soup.title.string:
        t = re.sub(r"\s+", " ", soup.title.string).strip()
        if t:
            return t[:160]
    h1 = soup.find("h1")
    if h1:
        t = re.sub(r"\s+", " ", h1.get_text(" ", strip=True))
        if t:
            return t[:160]
    return fallback[:160]


def inspect_external_destination(session, ext_url: str):
    with EXTERNAL_CACHE_LOCK:
        if ext_url in EXTERNAL_DEST_CACHE:
            return EXTERNAL_DEST_CACHE[ext_url]
    result = {"is_gambling": False, "final_url": ext_url, "reason": ""}
    try:
        with session.get(ext_url, timeout=(4, 8), allow_redirects=True, stream=True) as resp:
            final_url = normalize_url(resp.url)
            final_host = (urlparse(final_url).hostname or "").lower()
            result["final_url"] = final_url
            url_strong, _ = find_gambling_terms(unquote(final_url))
            if has_high_risk_tld(final_host) or url_strong:
                result["is_gambling"] = True
                result["reason"] = f"ปลายทางชี้ไปโดเมนเสี่ยง/เว็บพนัน ({final_url})"
            elif not is_safe_domain(final_host):
                ctype = (resp.headers.get("Content-Type") or "").lower()
                if "text/html" in ctype or "xhtml" in ctype or not ctype:
                    chunks, total = [], 0
                    for ch in resp.iter_content(chunk_size=16384):
                        if not ch:
                            continue
                        chunks.append(ch)
                        total += len(ch)
                        if total >= 160 * 1024:
                            break
                    raw = b"".join(chunks).decode(resp.encoding or "utf-8", errors="ignore")
                    soup = BeautifulSoup(raw, "html.parser")
                    title_txt = soup.title.string.strip() if soup.title and soup.title.string else ""
                    body_txt = soup.get_text(" ", strip=True)[:4000]
                    t_strong, _ = find_gambling_terms(title_txt)
                    b_strong, b_ctx = find_gambling_terms(body_txt)
                    if t_strong or len(set(b_strong)) >= 2 or (b_strong and b_ctx):
                        terms = list(dict.fromkeys(t_strong + b_strong + b_ctx))
                        result["is_gambling"] = True
                        result["reason"] = f"ปลายทางเปิดไปหน้าเว็บพนัน ({final_url}) พบคำ: {', '.join(terms[:5])}"
    except Exception:
        pass
    with EXTERNAL_CACHE_LOCK:
        EXTERNAL_DEST_CACHE[ext_url] = result
    return result


def classify_button_or_link(el):
    cls_str = " ".join(el.get("class") or []).lower()
    role_str = (el.get("role") or "").lower()
    has_img = el.find("img") is not None
    txt = re.sub(r"\s+", " ", el.get_text(" ", strip=True))
    img_alt = ""
    if has_img:
        img_el = el.find("img")
        img_alt = re.sub(r"\s+", " ", (img_el.get("alt") or img_el.get("title") or "").strip())
    label = txt or img_alt or "(ปุ่ม/แบนเนอร์ไม่มีข้อความ)"
    is_btn = ("btn" in cls_str) or ("button" in cls_str) or (role_str == "button") or (el.name == "button")
    if has_img and is_btn:
        kind = "ปุ่มแบนเนอร์กดย้ายหน้า"
    elif has_img:
        kind = "แบนเนอร์/รูปภาพกดย้ายหน้า"
    elif is_btn:
        kind = "ปุ่มกดย้ายหน้า"
    else:
        kind = "ลิงก์กดย้ายหน้า"
    return kind, label


def _is_tag_hidden_or_camouflaged(el):
    if not getattr(el, "name", None):
        return False
    if el.name in ("head", "script", "style", "noscript", "template", "meta"):
        return True
    if el.has_attr("hidden") or (el.get("aria-hidden") or "").lower() == "true":
        return True
    style_val = el.get("style") or ""
    if INLINE_HIDDEN_CSS_REGEX.search(style_val) or CAMOUFLAGE_COLOR_CSS_REGEX.search(style_val):
        return True
    cls_list = [c.lower() for c in (el.get("class") or [])]
    return any(k in cls_list for k in ("d-none", "hidden", "sr-only", "visually-hidden"))


def find_nearest_visible_landmark(tag):
    if tag is None:
        return "ไม่พบจุดอ้างอิงบนหน้าเว็บ"
    for anc in tag.parents:
        if getattr(anc, "name", "") in ("p", "li", "td", "div", "section", "article"):
            if _is_tag_hidden_or_camouflaged(anc):
                continue
            full_t = re.sub(r"\s+", " ", anc.get_text(" ", strip=True))
            tag_t = re.sub(r"\s+", " ", tag.get_text(" ", strip=True))
            if tag_t and tag_t in full_t and len(full_t) > len(tag_t) + 15:
                prefix = full_t.split(tag_t)[0].strip()
                s_hit, _ = find_gambling_terms(prefix[-80:])
                if len(prefix) >= 10 and not s_hit:
                    return f'ในย่อหน้าเดียวกับข้อความ "{prefix[-65:]}"'
            break
    checked = 0
    fallback_text = ""
    for prev in tag.previous_elements:
        if checked > 120:
            break
        if not getattr(prev, "name", None):
            continue
        checked += 1
        if prev in tag.parents or prev.name in ("html", "body", "head", "script", "style", "meta", "link", "noscript", "br", "hr", "img"):
            continue
        if any(_is_tag_hidden_or_camouflaged(p) for p in [prev] + list(prev.parents)):
            continue
        txt = re.sub(r"\s+", " ", prev.get_text(" ", strip=True))
        if len(txt) < 6:
            continue
        s_hit, _ = find_gambling_terms(txt)
        if s_hit:
            continue
        if prev.name in ("h1", "h2", "h3", "h4", "h5"):
            return f'อยู่ใต้หัวข้อ "{txt[:75]}"'
        if not fallback_text and prev.name in ("p", "li", "strong", "b", "td", "th", "a", "span", "div") and 12 <= len(txt) <= 130:
            fallback_text = f'อยู่ถัดจากข้อความปกติ "{txt[:75]}"'
    return fallback_text or "อยู่ช่วงต้นของโซนเนื้อหานี้ (ยังไม่พบหัวข้อคั่นด้านบน)"


def extract_hidden_block_context(tag):
    if tag is None:
        return "", ""
    container = tag
    for anc in tag.parents:
        if getattr(anc, "name", "") in ("span", "p", "div", "font", "strong", "em"):
            txt_len = len(re.sub(r"\s+", " ", anc.get_text(" ", strip=True)))
            if txt_len <= 420:
                container = anc
                if _is_tag_hidden_or_camouflaged(anc):
                    break
            else:
                break
        else:
            break
    return re.sub(r"\s+", " ", container.get_text(" ", strip=True))[:260], re.sub(r"\s+", " ", str(container))[:360]


def analyze_element_visibility(tag, html_text: str, raw_needle: str = ""):
    if tag is None:
        return {
            "alert_tier": "BACKEND_ONLY",
            "tier_label": "พบเว็บพนัน-ไม่อันตราย (มีเฉพาะหลังบ้าน/ในโค้ด)",
            "zone": "โค้ดหลังบ้าน / <head>",
            "visibility": "อยู่ในโค้ดหลังบ้านเท่านั้น หน้าเว็บปกติไม่แสดง",
            "dom_path": "html > head",
            "line_no": None,
            "scroll_pos": "ส่วนบนของโค้ด (<head>)",
            "landmark": "ไม่แสดงบนหน้าเว็บ",
            "hidden_sentence": "",
            "raw_snippet": "",
            "ctrl_f_hint": "กด Ctrl+U (ดูโค้ด) แล้วกด Ctrl+F ค้นหาคำที่พบ",
        }
    zone = "เนื้อหากลางหน้าเว็บ (Main Content)"
    is_backend_hidden = False
    hidden_reason = ""
    reveal_method = ""
    is_in_nav_dropdown = False
    ancestors = [tag] + list(tag.parents)
    for anc in ancestors:
        name = getattr(anc, "name", "") or ""
        if name in ("[document]", "html", "body"):
            continue
        cls_str = " ".join(anc.get("class") or []).lower()
        id_str = (anc.get("id") or "").lower()
        ident = f"{cls_str} {id_str}"
        style_val = anc.get("style") or ""
        if name in ("head", "script", "style", "noscript", "template", "meta"):
            is_backend_hidden = True
            hidden_reason = f"อยู่ในแท็กโค้ดหลังบ้าน (<{name}>)"
            reveal_method = "เปิดดูโค้ดหน้าเว็บ (Ctrl+U) เท่านั้น"
        elif anc.has_attr("hidden") or (anc.get("aria-hidden") or "").lower() == "true":
            is_backend_hidden = True
            hidden_reason = "ถูกสั่งซ่อนด้วยแอตทริบิวต์ hidden ในโค้ด"
            reveal_method = "เปิดดูโค้ดหน้าเว็บ (Ctrl+U) เท่านั้น"
        elif CAMOUFLAGE_COLOR_CSS_REGEX.search(style_val):
            is_backend_hidden = True
            hidden_reason = "พรางตัวอักษรเป็นสีขาว/โปร่งใสกลืนพื้นหลัง (ตาเปล่ามองไม่เห็น)"
            reveal_method = "เลื่อนไปตรงจุดอ้างอิงแล้วกด Ctrl+A (คลุมดำทั้งหน้า) ตัวหนังสือจะโผล่ขึ้นมา"
        elif INLINE_HIDDEN_CSS_REGEX.search(style_val):
            is_backend_hidden = True
            hidden_reason = "ถูกซ่อนด้วย CSS ในโค้ด (display:none / ย่อขนาด 0px)"
            reveal_method = "เปิดดูโค้ดหน้าเว็บ (Ctrl+U) เท่านั้น"
        elif any(k in cls_str.split() for k in ("d-none", "hidden", "sr-only", "visually-hidden")):
            is_backend_hidden = True
            hidden_reason = f"ถูกซ่อนด้วยคลาส CSS ({cls_str[:35]})"
            reveal_method = "เปิดดูโค้ดหน้าเว็บ (Ctrl+U) เท่านั้น"
        if any(k in cls_str for k in ("dropdown-menu", "sub-menu", "submenu")):
            is_in_nav_dropdown = True
        if name in ("header", "nav") or any(k in ident for k in ("header", "navbar", "main-menu", "top-menu", "navigation", "topbar", "menubar")):
            zone = "ส่วนหัวเว็บ / แถบเมนูนำทาง"
        elif name == "footer" or any(k in ident for k in ("footer", "copyright", "bottom-bar")):
            zone = "ส่วนท้ายเว็บไซต์ (Footer)"
        elif name == "aside" or any(k in ident for k in ("sidebar", "side-menu", "widget")):
            zone = "แถบด้านข้าง (Sidebar)"
    path_parts = []
    for anc in reversed(ancestors[:5]):
        name = getattr(anc, "name", "") or ""
        if not name or name in ("[document]", "html", "body"):
            continue
        el_id = anc.get("id")
        el_cls = [c for c in (anc.get("class") or []) if c and len(c) < 28][:2]
        part = name + (f"#{el_id}" if el_id else ("." + ".".join(el_cls) if el_cls else ""))
        path_parts.append(part)
    dom_path = " > ".join(path_parts)
    line_no = None
    scroll_pos = "ไม่ระบุช่วงความสูง"
    total_len = max(1, len(html_text))
    for needle in [raw_needle, tag.get("href") if hasattr(tag, "get") else ""]:
        if not needle:
            continue
        pos = html_text.find(needle)
        if pos == -1:
            pos = html_text.lower().find(needle.lower())
        if pos != -1:
            line_no = html_text[:pos].count("\n") + 1
            pct = int(round((pos / total_len) * 100))
            band = "ช่วงบนของหน้า" if pct <= 30 else ("ช่วงกลางหน้า" if pct <= 70 else "ช่วงล่างของหน้า")
            scroll_pos = f"{band} (~{pct}% ของหน้าเว็บ)"
            break
    landmark = find_nearest_visible_landmark(tag)
    hidden_sentence, raw_snippet = extract_hidden_block_context(tag)
    tag_text = re.sub(r"\s+", " ", tag.get_text(" ", strip=True))
    if is_backend_hidden:
        target_kw = (raw_needle[:45] if raw_needle else "") or tag_text[:40]
        return {
            "alert_tier": "BACKEND_ONLY",
            "tier_label": "พบเว็บพนัน-ไม่อันตราย (ซ่อน/พรางตาในโค้ด)",
            "zone": zone,
            "visibility": f"ซ่อน/พรางตา ({hidden_reason})",
            "dom_path": dom_path,
            "line_no": line_no,
            "scroll_pos": scroll_pos,
            "landmark": landmark,
            "hidden_sentence": hidden_sentence,
            "raw_snippet": raw_snippet,
            "ctrl_f_hint": f'{reveal_method} หรือกด Ctrl+U แล้ว Ctrl+F ค้นหา "{target_kw}"',
        }
    vis_desc = "อยู่ในเมนูย่อยด้านบน (คนเข้าเว็บเอาเมาส์ชี้เมนูก็เห็นและกดได้)" if is_in_nav_dropdown else "แสดงอยู่บนหน้าเว็บปกติ (คนเข้าเว็บเห็นและกดเข้าไปได้ทันที)"
    hint = f'เปิดหน้าเว็บแล้วกด Ctrl+F ค้นหา "{tag_text[:45]}"' if tag_text else f'เปิดหน้าเว็บแล้วกด Ctrl+U ค้นหา "{raw_needle[:45]}" เพื่อดูตำแหน่งแบนเนอร์/ปุ่ม'
    return {
        "alert_tier": "CRITICAL",
        "tier_label": "อันตรายร้ายแรง (เข้าถึงได้ / คนดูเว็บเจอ)",
        "zone": zone,
        "visibility": vis_desc,
        "dom_path": dom_path,
        "line_no": line_no,
        "scroll_pos": scroll_pos,
        "landmark": landmark,
        "hidden_sentence": hidden_sentence if hidden_sentence != tag_text else "",
        "raw_snippet": raw_snippet,
        "ctrl_f_hint": hint,
    }


def make_finding(
    category, page_url, page_title, parent_url, parent_title, matched_detail,
    action_tip, loc, link_kind="", anchor_text="", target_link="", dedup_signature=""
):
    is_critical = loc.get("alert_tier") == "CRITICAL"
    clean_page_url = normalize_url(page_url)
    return {
        "alert_tier": loc.get("alert_tier", "CRITICAL"),
        "tier_label": loc.get("tier_label", "อันตรายร้ายแรง (เข้าถึงได้ / คนดูเว็บเจอ)"),
        "priority": 1 if is_critical else 2,
        "category": category,
        "page_url": clean_page_url,
        "page_title": page_title,
        "parent_url": normalize_url(parent_url) if parent_url else "",
        "parent_title": parent_title,
        "matched_detail": matched_detail,
        "action_tip": action_tip,
        "zone": loc.get("zone", "ไม่ระบุโซน"),
        "visibility": loc.get("visibility", "ไม่ระบุ"),
        "dom_path": loc.get("dom_path", ""),
        "line_no": loc.get("line_no"),
        "scroll_pos": loc.get("scroll_pos", ""),
        "landmark": loc.get("landmark", ""),
        "hidden_sentence": loc.get("hidden_sentence", ""),
        "raw_snippet": loc.get("raw_snippet", ""),
        "ctrl_f_hint": loc.get("ctrl_f_hint", ""),
        "link_kind": link_kind,
        "anchor_text": anchor_text,
        "target_link": normalize_url(target_link) if target_link else "",
        "dedup_signature": dedup_signature or f"{loc.get('alert_tier')}|{category}|{target_link}|{anchor_text}",
        "repeat_count": 1,
        "sample_pages": [clean_page_url],
        "_all_pages": {clean_page_url},
    }


def inspect_single_page(session, page_info: dict):
    url = normalize_url(page_info["url"])
    depth = page_info.get("depth", 0)
    parent_url = normalize_url(page_info.get("parent_url", "")) if page_info.get("parent_url") else ""
    parent_title = page_info.get("parent_title", "")
    req_headers = {"Referer": parent_url} if parent_url else {}

    for attempt in range(2):
        try:
            with session.get(url, headers=req_headers, timeout=REQUEST_TIMEOUT, allow_redirects=True, stream=True) as resp:
                status = resp.status_code
                final_url = normalize_url(resp.url)
                content_type = (resp.headers.get("Content-Type") or "").lower()
                if not is_anamai_main_url(final_url):
                    final_host = (urlparse(final_url).hostname or "").lower()
                    u_strong, _ = find_gambling_terms(unquote(final_url))
                    if has_high_risk_tld(final_host) or u_strong:
                        loc = {
                            "alert_tier": "CRITICAL",
                            "tier_label": "อันตรายร้ายแรง (เข้าถึงได้ / คนดูเว็บเจอ)",
                            "zone": "การเปลี่ยนเส้นทางเมื่อกดลิงก์ (Redirect)",
                            "visibility": "กดเข้าหน้านี้แล้วเด้งพาคนดูไปเว็บพนันทันที",
                            "dom_path": f"HTTP {status} -> {final_host}",
                            "line_no": None,
                            "scroll_pos": "เด้งทันทีเมื่อเปิดลิงก์",
                            "landmark": "เกิดทันทีเมื่อกดเข้าลิงก์นี้",
                            "hidden_sentence": "",
                            "raw_snippet": "",
                            "ctrl_f_hint": "กดเปิดลิงก์ URL ที่พบปัญหา จะเห็นหน้าเว็บเด้งออกไปเว็บพนันทันที",
                        }
                        return {
                            "ok": False, "status": status, "title": url, "final_url": final_url,
                            "discovered_links": [],
                            "findings": [make_finding(
                                category="ปุ่ม/ลิงก์ย้ายหน้าเด้งไปเว็บพนันโดยตรง",
                                page_url=url, page_title=f"ลิงก์ต้นทาง: {url}",
                                parent_url=parent_url, parent_title=parent_title,
                                matched_detail=f"ปลายทางเด้งไปที่: {final_url}",
                                action_tip="อันตรายร้ายแรง! คนกดลิงก์นี้จะถูกพาไปเว็บพนันทันที แจ้งไอทีแก้ไขด่วน",
                                loc=loc, link_kind="ลิงก์เปลี่ยนเส้นทางอัตโนมัติ", anchor_text=url, target_link=final_url,
                            )],
                        }
                    return {"ok": True, "status": status, "title": url, "final_url": final_url, "discovered_links": [], "findings": []}
                if status >= 400 or (content_type and "text/html" not in content_type and "xhtml" not in content_type):
                    return {"ok": True, "status": status, "title": url, "final_url": final_url, "discovered_links": [], "findings": []}
                chunks, total_read = [], 0
                for ch in resp.iter_content(chunk_size=32768):
                    if not ch:
                        continue
                    chunks.append(ch)
                    total_read += len(ch)
                    if total_read >= 2 * 1024 * 1024:
                        break
                html_text = b"".join(chunks).decode(resp.encoding or resp.apparent_encoding or "utf-8", errors="replace")

            soup = BeautifulSoup(html_text, "html.parser")
            page_title = extract_page_title(soup, url)
            findings, discovered_links, seen_hrefs = [], [], set()
            clickable_elements = soup.find_all("a", href=True) + soup.find_all("button") + soup.find_all("area", href=True)

            for el in clickable_elements:
                if el.name in ("a", "area"):
                    raw_href = (el.get("href") or "").strip()
                else:
                    raw_href = (el.get("data-href") or el.get("data-url") or el.get("onclick") or "").strip()
                    m_url = re.search(r"https?://[^\s<>()]+", raw_href)
                    raw_href = m_url.group(0) if m_url else ""
                if not raw_href or raw_href.startswith(("#", "javascript:", "mailto:", "tel:")):
                    continue
                full_href = normalize_url(urljoin(final_url, raw_href))
                parsed = urlparse(full_href)
                if parsed.scheme not in ("http", "https") or not parsed.hostname:
                    continue
                host = parsed.hostname.lower()
                if is_anamai_main_url(full_href):
                    if depth < MAX_CRAWL_DEPTH and full_href not in seen_hrefs and not is_binary_asset_url(full_href):
                        seen_hrefs.add(full_href)
                        discovered_links.append({"url": full_href, "depth": depth + 1, "parent_url": final_url, "parent_title": page_title})
                link_kind, link_label = classify_button_or_link(el)
                img_el = el.find("img")
                img_src = urljoin(final_url, (img_el.get("src") or "").strip()) if img_el else ""
                a_strong, a_ctx = find_gambling_terms(f"{link_label} {unquote(full_href)} {unquote(img_src)}")
                ext_dest_reason, resolved_dest = "", full_href
                if not is_anamai_main_url(full_href) and not is_binary_asset_url(full_href):
                    if is_shortener_domain(host) or (not is_safe_domain(host) and not has_high_risk_tld(host) and not a_strong):
                        chk = inspect_external_destination(session, full_href)
                        resolved_dest = normalize_url(chk["final_url"])
                        if chk["is_gambling"]:
                            ext_dest_reason = chk["reason"]
                if bool(a_strong) or len(a_ctx) >= 2 or has_high_risk_tld(host) or bool(ext_dest_reason):
                    loc = analyze_element_visibility(el, html_text, raw_needle=raw_href)
                    reasons = []
                    if a_strong or a_ctx:
                        reasons.append(f"คำค้นบนปุ่ม/ลิงก์: {', '.join(list(dict.fromkeys(a_strong + a_ctx))[:5])}")
                    if has_high_risk_tld(host):
                        reasons.append(f"โดเมนความเสี่ยงสูง ({host})")
                    if ext_dest_reason:
                        reasons.append(ext_dest_reason)
                    is_crit = loc["alert_tier"] == "CRITICAL"
                    action_msg = (
                        "อันตรายร้ายแรง! ปุ่ม/ลิงก์นี้แสดงบนหน้าเว็บและกดไปเว็บพนันได้ ให้ลบออกทันที"
                        if is_crit
                        else "ซ่อน/พรางตาอยู่ในเนื้อหาหลังบ้าน (ตาเปล่าไม่เห็น) แจ้งไอทีเปิดโหมดโค้ด (Source) ลบตามพิกัดด้านบน"
                    )
                    findings.append(make_finding(
                        category="ปุ่ม/ลิงก์ย้ายหน้าชี้ไปยังเว็บพนัน",
                        page_url=final_url, page_title=page_title, parent_url=parent_url, parent_title=parent_title,
                        matched_detail=" | ".join(reasons), action_tip=action_msg, loc=loc,
                        link_kind=link_kind, anchor_text=link_label, target_link=resolved_dest,
                        dedup_signature=f"{loc['alert_tier']}|link|{loc['zone']}|{resolved_dest}|{link_label}",
                    ))

            for el in soup.find_all(["iframe", "embed", "object"]):
                src = (el.get("src") or el.get("data") or "").strip()
                if src:
                    full_src = normalize_url(urljoin(final_url, src))
                    src_host = (urlparse(full_src).hostname or "").lower()
                    s_strong, _ = find_gambling_terms(unquote(full_src))
                    if has_high_risk_tld(src_host) or s_strong:
                        loc = analyze_element_visibility(el, html_text, raw_needle=src)
                        findings.append(make_finding(
                            category=f"กล่องฝัง ({el.name.upper()}) เชื่อมไปเว็บพนัน",
                            page_url=final_url, page_title=page_title, parent_url=parent_url, parent_title=parent_title,
                            matched_detail=f"ปลายทางที่ฝัง: {full_src}", action_tip="ตรวจสอบและลบโค้ดกล่องฝังที่เชื่อมไปเว็บพนันออก",
                            loc=loc, link_kind=f"กล่องฝังหน้าเว็บ (<{el.name}>)", anchor_text=el.name.upper(), target_link=full_src,
                            dedup_signature=f"{loc['alert_tier']}|embed|{full_src}",
                        ))
                        break

            return {"ok": True, "status": status, "title": page_title, "final_url": final_url, "discovered_links": discovered_links, "findings": findings}
        except Exception:
            if attempt == 0:
                time.sleep(1.0)
                continue
            return {"ok": False, "status": "ERROR", "title": url, "final_url": url, "discovered_links": [], "findings": []}


def check_cloaking_and_redirect(url: str):
    findings = []
    clean_u = normalize_url(url)
    try:
        with requests.get(clean_u, headers=MOBILE_GOOGLE_REF_HEADERS, timeout=REQUEST_TIMEOUT, allow_redirects=True, stream=True) as resp:
            final_url = normalize_url(resp.url)
            if not is_anamai_main_url(final_url):
                final_host = (urlparse(final_url).hostname or "").lower()
                u_strong, _ = find_gambling_terms(unquote(final_url))
                if has_high_risk_tld(final_host) or u_strong or not is_safe_domain(final_host):
                    loc = {
                        "alert_tier": "CRITICAL",
                        "tier_label": "อันตรายร้ายแรง (เข้าถึงได้ / คนดูเว็บเจอ)",
                        "zone": "การย้ายหน้าอัตโนมัติเมื่อเข้าจาก Google (มือถือ)",
                        "visibility": "คนค้นหาจาก Google บนมือถือแล้วกดเข้ามาจะถูกเด้งไปเว็บอื่นทันที",
                        "dom_path": "Mobile Google Redirect", "line_no": None,
                        "scroll_pos": "เด้งทันทีเมื่อเปิดหน้า", "landmark": "เกิดทันทีเมื่อกดลิงก์จาก Google บนมือถือ",
                        "hidden_sentence": "", "raw_snippet": "",
                        "ctrl_f_hint": "ลองค้นหาชื่อหน้านี้ใน Google ผ่านมือถือแล้วกดเข้า จะเห็นการเด้งออกไปเว็บอื่น",
                    }
                    findings.append(make_finding(
                        category="หน้าเว็บเด้งไปเว็บอื่นเมื่อเข้าจาก Google",
                        page_url=clean_u, page_title=f"ทดสอบเข้าจาก Google: {clean_u}",
                        parent_url=TARGET_ROOT_URL, parent_title="ตรวจการเด้งไปเว็บอื่น",
                        matched_detail=f"ดีดปลายทางไปยัง: {final_url}",
                        action_tip="อันตรายร้ายแรง! คนทั่วไปที่กดมาจาก Google ถูกพาไปเว็บอื่น แจ้งไอทีแก้ไขด่วน",
                        loc=loc, link_kind="ลิงก์เด้งอัตโนมัติ (Mobile/Google)", target_link=final_url,
                        dedup_signature=f"CRITICAL|cloak_redir|{clean_u}|{final_url}",
                    ))
    except Exception:
        pass
    return findings


def check_sitemap_backend(session):
    findings = []
    target = "https://www.anamai.moph.go.th/sitemap.xml"
    try:
        resp = session.get(target, timeout=REQUEST_TIMEOUT, allow_redirects=True)
        if resp.status_code == 200 and "<loc>" in resp.text.lower():
            root_xml = ET.fromstring(resp.text[: 1024 * 1024].encode("utf-8", errors="ignore"))
            bad_locs = []
            for loc_el in root_xml.iter():
                if loc_el.tag.lower().endswith("loc") and loc_el.text:
                    loc_url = normalize_url(loc_el.text.strip())
                    if not is_anamai_main_url(loc_url):
                        u_host = (urlparse(loc_url).hostname or "").lower()
                        u_strong, _ = find_gambling_terms(unquote(loc_url))
                        if has_high_risk_tld(u_host) or u_strong:
                            bad_locs.append(loc_url)
            if bad_locs:
                loc = {
                    "alert_tier": "BACKEND_ONLY",
                    "tier_label": "พบเว็บพนัน-ไม่อันตราย (มีเฉพาะหลังบ้าน/ในโค้ด)",
                    "zone": "ไฟล์ระบบหลังบ้าน (/sitemap.xml)",
                    "visibility": "อยู่ในไฟล์ sitemap.xml เท่านั้น คนเข้าหน้าเว็บปกติไม่เห็น",
                    "dom_path": "sitemap.xml > url > loc", "line_no": None,
                    "scroll_pos": "ไฟล์ระบบหลังบ้าน", "landmark": "อยู่ในไฟล์แผนผังเว็บไซต์ /sitemap.xml",
                    "hidden_sentence": "", "raw_snippet": f"<loc>{bad_locs[0]}</loc>",
                    "ctrl_f_hint": f'เปิด {target} แล้วกด Ctrl+F ค้นหา "{bad_locs[0][:40]}"',
                }
                findings.append(make_finding(
                    category="พบลิงก์เว็บพนันแทรกในไฟล์ sitemap.xml",
                    page_url=target, page_title="ไฟล์แผนผังเว็บไซต์ (sitemap.xml)",
                    parent_url=TARGET_ROOT_URL, parent_title="ตรวจไฟล์หลังบ้าน",
                    matched_detail=f"พบลิงก์ต้องสงสัย {len(bad_locs)} รายการ",
                    action_tip="ไม่อันตรายต่อคนเปิดหน้าเว็บปกติ แจ้งฝ่ายไอทีอัปเดตไฟล์ sitemap.xml ตามรอบงาน",
                    loc=loc, link_kind="ลิงก์ในไฟล์ sitemap.xml", target_link=bad_locs[0],
                    dedup_signature=f"BACKEND_ONLY|sitemap|{bad_locs[0]}",
                ))
    except Exception:
        pass
    return findings


def group_and_deduplicate_findings(raw_findings: list):
    grouped, order = {}, []
    for f in raw_findings:
        sig = f.get("dedup_signature") or f"{f['alert_tier']}|{f['category']}|{f['page_url']}"
        clean_p = normalize_url(f["page_url"])
        f["page_url"] = clean_p
        if sig not in grouped:
            f["sample_pages"] = [clean_p]
            f["_all_pages"] = {clean_p}
            grouped[sig] = f
            order.append(sig)
        else:
            existing = grouped[sig]
            existing.setdefault("_all_pages", set(existing.get("sample_pages", []))).add(clean_p)
            existing["repeat_count"] = len(existing["_all_pages"])
            if clean_p not in existing["sample_pages"] and len(existing["sample_pages"]) < 6:
                existing["sample_pages"].append(clean_p)
    result = [grouped[k] for k in order]
    result.sort(key=lambda x: (x.get("priority", 2), -x.get("repeat_count", 1)))
    return result


def compute_integrity_stats(total_scanned: int, affected_page_count: int):
    clean_pages = max(0, total_scanned - affected_page_count)
    if total_scanned <= 0:
        return 0, 100.0
    if affected_page_count == 0:
        return clean_pages, 100.0
    return clean_pages, min(99.9, round((clean_pages / total_scanned) * 100.0, 1))


def detect_image_subtype(data: bytes):
    if not data:
        return None
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def _safe_line_uri(url: str) -> str:
    raw = (url or "").strip()
    parsed = urlparse(raw)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return TARGET_ROOT_URL
    safe_path = quote(parsed.path, safe="/:@!$&'()*+,;=-._~%")
    safe_query = quote(parsed.query, safe="=&/:@!$&'()*+,;=-._~%")
    rebuilt = parsed._replace(path=safe_path, query=safe_query, fragment="").geturl()
    return rebuilt if len(rebuilt) <= 1000 else TARGET_ROOT_URL


def load_local_logo_bytes():
    for rel in LOCAL_LOGO_CANDIDATE_PATHS:
        p = Path(rel)
        if p.is_file():
            try:
                data = p.read_bytes()
                if detect_image_subtype(data):
                    return data
            except Exception:
                pass
    return None


def generate_security_hud_gif(clean_pct: float, critical_count: int, backend_count: int, clean_pages: int, total_scanned: int):
    if not (HAS_PIL and ENABLE_ANIMATED_HUD_GIF):
        return None
    try:
        W, H, S = 590, 170, 2
        OUT_W, OUT_H = int(round(W * 1.28)), int(round(H * 1.28))
        all_good = (critical_count == 0 and backend_count == 0)
        accent = (0, 143, 90) if all_good else ((225, 29, 72) if critical_count > 0 else (217, 119, 6))
        bg = (247, 252, 249) if all_good else ((255, 248, 249) if critical_count > 0 else (255, 251, 245))
        border = (198, 231, 215) if all_good else ((254, 205, 211) if critical_count > 0 else (253, 230, 138))
        label = "CLEAN & SECURE" if all_good else (f"{critical_count} CRITICAL FOUND" if critical_count > 0 else f"{backend_count} HIDDEN / BACKEND")
        frames = []
        for idx in range(10):
            img = Image.new("RGB", (W * S, H * S), (255, 255, 255))
            d = ImageDraw.Draw(img)
            d.rounded_rectangle([4, 4, W * S - 4, H * S - 4], radius=36, fill=bg, outline=border, width=3)
            cx, cy = 88 * S, 85 * S
            ring_pad = 120 + (idx % 3) * 2
            d.ellipse([cx - ring_pad, cy - ring_pad, cx + ring_pad, cy + ring_pad], fill=(255, 255, 255), outline=accent, width=12)
            pct_txt = "100%" if (all_good and clean_pct >= 99.95) else f"{clean_pct:.1f}%"
            d.text((cx, cy - 12), pct_txt, fill=accent, anchor="mm")
            d.text((cx, cy + 28), "INTEGRITY", fill=(92, 108, 128), anchor="mm")
            d.text((170 * S, 42 * S), f"ANAMAI MAIN LINK SCAN ({clean_pages:,}/{total_scanned:,})", fill=(15, 23, 42), anchor="lm")
            d.rounded_rectangle([170 * S, 112 * S, 560 * S, 144 * S], radius=20, fill=accent)
            d.text((555 * S, 128 * S), label, fill=(255, 255, 255), anchor="rm")
            frames.append(img.resize((OUT_W, OUT_H)).quantize(colors=128))
        buf = io.BytesIO()
        frames[0].save(buf, format="GIF", save_all=True, append_images=frames[1:], duration=120, loop=0, optimize=True)
        return buf.getvalue()
    except Exception:
        return None


def publish_assets_to_github_branch(assets_dict: dict, branch: str = GITHUB_ASSETS_BRANCH):
    if not (HOST_GIFS_ON_GITHUB_BRANCH and assets_dict):
        return {}
    token = (os.environ.get("GITHUB_TOKEN") or "").strip()
    repo = (os.environ.get("GITHUB_REPOSITORY") or "").strip()
    if not token or not repo:
        return {}
    remote_url = f"https://x-access-token:{token}@github.com/{repo}.git"
    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            wd = os.path.join(tmpdir, "assets_repo")
            r = subprocess.run(["git", "clone", "--depth", "1", "--branch", branch, "--single-branch", remote_url, wd], capture_output=True, text=True)
            if r.returncode != 0:
                os.makedirs(wd, exist_ok=True)
                subprocess.run(["git", "init"], cwd=wd, check=True)
                subprocess.run(["git", "checkout", "--orphan", branch], cwd=wd, check=True)
                subprocess.run(["git", "remote", "add", "origin", remote_url], cwd=wd, check=True)
            subprocess.run(["git", "config", "user.name", "Watchdog Bot"], cwd=wd, check=True)
            subprocess.run(["git", "config", "user.email", "bot@example.com"], cwd=wd, check=True)
            for fn, payload in assets_dict.items():
                if payload:
                    Path(wd, fn).write_bytes(payload)
            subprocess.run(["git", "add", "-A"], cwd=wd, check=True)
            subprocess.run(["git", "commit", "-m", "Update HUD assets"], cwd=wd, check=True)
            subprocess.run(["git", "push", "origin", f"HEAD:refs/heads/{branch}"], cwd=wd, check=True)
            sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=wd, check=True, capture_output=True, text=True).stdout.strip()
        return {fn: f"https://raw.githubusercontent.com/{repo}/{sha}/{fn}" for fn, p in assets_dict.items() if p}
    except Exception:
        return {}


def build_line_message(date_th: str, time_th: str, total_scanned: int, findings: list, logo_url: str = "", hud_gif_url: str = "") -> dict:
    crit_items = [f for f in findings if f["alert_tier"] == "CRITICAL"]
    back_items = [f for f in findings if f["alert_tier"] != "CRITICAL"]
    crit_count, back_count = len(crit_items), len(back_items)
    all_good = (crit_count == 0 and back_count == 0)
    header_bg, body_bg, footer_bg = "#006B42", "#F2FBF7", "#E6F7EF"
    if crit_count > 0:
        status_bg, status_border, status_fg = "#FEF2F2", "#FCA5A5", "#991B1B"
        status_title = f"สถานะ: พบความเสี่ยงระดับสูง ({crit_count} รายการ)"
        alt_text = f"[แจ้งเตือนด่วน] พบความเสี่ยงระดับสูง {crit_count} รายการ | กรมอนามัย ({date_th} {time_th})"
    elif back_count > 0:
        status_bg, status_border, status_fg = "#FFFBEB", "#FCD34D", "#92400E"
        status_title = f"สถานะ: พบรายการเฝ้าระวังในโค้ด/หลังบ้าน ({back_count} รายการ)"
        alt_text = f"[รายงานเฝ้าระวัง] พบรายการซ่อนในโค้ด {back_count} รายการ | กรมอนามัย ({date_th} {time_th})"
    else:
        status_bg, status_border, status_fg = "#DCFCE7", "#86EFAC", "#065F46"
        status_title = "สถานะ: ปกติ (ไม่พบความผิดปกติ)"
        alt_text = f"[รายงานปกติ] ตรวจสอบเว็บไซต์กรมอนามัย {total_scanned:,} หน้า ไม่พบความผิดปกติ ({date_th} {time_th})"

    plain_lines = [
        "รายงานผลการตรวจสอบความปลอดภัยเว็บไซต์",
        f"หน่วยงาน: {ORG_FULL_NAME}",
        "เว็บไซต์เป้าหมาย: www.anamai.moph.go.th",
        f"วันและเวลาตรวจสอบ: {date_th} เวลา {time_th}",
        f"จำนวนหน้าที่ตรวจสอบ: {total_scanned:,} / {MAX_PAGES_TO_SCAN:,} หน้า",
        "",
        status_title,
    ]
    for idx, item in enumerate(findings[:MAX_ISSUES_IN_LINE], start=1):
        plain_lines.append(f"{idx}. [{item['alert_tier']}] {item['page_url']} -> {item.get('target_link', '-')} | {item.get('landmark', '-')}")

    header_contents = []
    line_logo_uri = _safe_line_uri((logo_url or CUSTOM_LOGO_URL or "").strip())
    if line_logo_uri and line_logo_uri != TARGET_ROOT_URL:
        header_contents.append({
            "type": "box", "layout": "vertical", "width": "52px", "height": "52px",
            "cornerRadius": "26px", "backgroundColor": "#FFFFFF", "flex": 0,
            "contents": [{"type": "image", "url": line_logo_uri, "size": "full", "aspectMode": "cover", "aspectRatio": "1:1"}],
        })
    header_contents.append({
        "type": "box", "layout": "vertical", "flex": 1,
        "contents": [
            {"type": "text", "text": ORG_FULL_NAME, "color": "#A7F3D0", "size": "xs", "weight": "bold", "wrap": True},
            {"type": "text", "text": "รายงานผลการตรวจสอบความปลอดภัยเว็บไซต์", "color": "#FFFFFF", "size": "sm", "weight": "bold", "wrap": True},
        ],
    })
    summary_body = [
        {"type": "box", "layout": "vertical", "backgroundColor": status_bg, "borderColor": status_border, "borderWidth": "1px", "cornerRadius": "10px", "paddingAll": "11px", "contents": [{"type": "text", "text": status_title, "color": status_fg, "size": "sm", "weight": "bold", "wrap": True}]},
    ]
    hud_uri = _safe_line_uri(hud_gif_url) if (hud_gif_url or "").strip() else ""
    if hud_uri and hud_uri != TARGET_ROOT_URL:
        summary_body.append({"type": "box", "layout": "vertical", "margin": "md", "contents": [{"type": "image", "url": hud_uri, "size": "full", "aspectMode": "fit", "aspectRatio": "590:170"}]})

    if all_good:
        flex_contents = {
            "type": "bubble", "size": "mega",
            "header": {"type": "box", "layout": "horizontal", "backgroundColor": header_bg, "paddingAll": "16px", "contents": header_contents},
            "body": {"type": "box", "layout": "vertical", "backgroundColor": body_bg, "paddingAll": "14px", "contents": summary_body},
            "footer": {"type": "box", "layout": "vertical", "paddingAll": "12px", "backgroundColor": footer_bg, "contents": [{"type": "button", "style": "primary", "color": "#006B42", "height": "sm", "action": {"type": "uri", "label": "เปิดเว็บไซต์กรมอนามัย", "uri": TARGET_ROOT_URL}}]},
        }
    else:
        bubbles = [{
            "type": "bubble", "size": "mega",
            "header": {"type": "box", "layout": "horizontal", "backgroundColor": header_bg, "paddingAll": "16px", "contents": header_contents},
            "body": {"type": "box", "layout": "vertical", "backgroundColor": body_bg, "paddingAll": "14px", "contents": summary_body},
        }]
        for idx, item in enumerate(findings[:MAX_ISSUES_IN_LINE], start=1):
            is_crit = item["alert_tier"] == "CRITICAL"
            rows = [
                {"type": "text", "text": f"{idx}. {item.get('page_title') or item['page_url']}", "size": "xs", "weight": "bold", "wrap": True},
                {"type": "text", "text": f"ปลายทาง: {item.get('target_link', '-')}", "size": "xxs", "wrap": True},
                {"type": "text", "text": f"จุดอ้างอิง: {item.get('landmark', '-')} ({item.get('scroll_pos', '')})", "size": "xxs", "wrap": True},
                {"type": "text", "text": f"โซน/สถานะ: {item.get('zone', '-')} • {item.get('visibility', '-')}", "size": "xxs", "wrap": True},
                {"type": "text", "text": f"DOM/บรรทัด: {item.get('dom_path', '-')} • ~{item.get('line_no', '-')}", "size": "xxs", "wrap": True},
                {"type": "text", "text": f"ซ้ำ: {item.get('repeat_count', 1)} หน้า | {item.get('action_tip', '')}", "size": "xxs", "wrap": True},
            ]
            bubbles.append({
                "type": "bubble", "size": "mega",
                "header": {"type": "box", "layout": "horizontal", "backgroundColor": "#B91C1C" if is_crit else "#B45309", "paddingAll": "12px", "contents": [{"type": "text", "text": f"จุดที่ #{idx}", "color": "#FFFFFF", "size": "xs", "weight": "bold"}]},
                "body": {"type": "box", "layout": "vertical", "paddingAll": "12px", "contents": rows},
                "footer": {"type": "box", "layout": "vertical", "paddingAll": "10px", "backgroundColor": footer_bg, "contents": [{"type": "button", "style": "primary", "color": "#007A4D", "height": "sm", "action": {"type": "uri", "label": "เปิดหน้าเว็บ", "uri": _safe_line_uri(item["page_url"])}}]},
            })
        flex_contents = {"type": "carousel", "contents": bubbles[:12]}
    return {"flex": {"type": "flex", "altText": alt_text[:390], "contents": flex_contents}, "plain": "\n".join(plain_lines)[:4900]}


def send_line_alert(message) -> bool:
    token = (os.environ.get("LINE_CHANNEL_ACCESS_TOKEN") or "").strip()
    target_id = (os.environ.get("LINE_TARGET_ID") or "").strip()
    if not token or not target_id:
        return False
    headers = {"Content-Type": "application/json", "Authorization": f"Bearer {token}"}
    payload = [message["flex"]] if (isinstance(message, dict) and "flex" in message) else [{"type": "text", "text": str(message)[:4900]}]
    fb = message.get("plain", "") if isinstance(message, dict) else ""
    try:
        r = requests.post("https://api.line.me/v2/bot/message/push", headers=headers, json={"to": target_id, "messages": payload}, timeout=15)
        if r.status_code == 200:
            return True
        if fb:
            r2 = requests.post("https://api.line.me/v2/bot/message/push", headers=headers, json={"to": target_id, "messages": [{"type": "text", "text": fb[:4900]}]}, timeout=15)
            return r2.status_code == 200
        return False
    except Exception:
        return False


def build_email_report(
    date_th: str,
    time_th: str,
    total_scanned: int,
    clean_pages: int,
    clean_pct: float,
    findings: list,
    logo_src: str,
    hud_src: str,
):
    crit_items = [f for f in findings if f["alert_tier"] == "CRITICAL"]
    back_items = [f for f in findings if f["alert_tier"] != "CRITICAL"]
    crit_count, back_count = len(crit_items), len(back_items)

    if crit_count > 0:
        status_text = f"พบความเสี่ยงระดับสูง {crit_count} รายการ"
        badge_bg, badge_fg = "#FEE2E2", "#991B1B"
    elif back_count > 0:
        status_text = f"พบรายการเฝ้าระวังในโค้ด/หลังบ้าน {back_count} รายการ"
        badge_bg, badge_fg = "#FEF3C7", "#92400E"
    else:
        status_text = "ปกติ ไม่พบความผิดปกติ"
        badge_bg, badge_fg = "#DCFCE7", "#065F46"

    subject = f"[ตรวจปุ่มและลิงก์] {ORG_FULL_NAME} {total_scanned:,} หน้า ({date_th} {time_th})"

    plain_lines = [
        f"รายงานผลการตรวจสอบความปลอดภัยเว็บไซต์ - {ORG_FULL_NAME}",
        f"เป้าหมาย: {TARGET_ROOT_URL}",
        f"วันและเวลาตรวจสอบ: {date_th} {time_th}",
        f"จำนวนหน้าที่สแกน: {total_scanned:,} หน้า (ปกติ {clean_pages:,} หน้า | Integrity {clean_pct:.1f}%)",
        f"สถานะ: {status_text} | CRITICAL: {crit_count} | BACKEND/HIDDEN: {back_count}",
        "",
    ]
    rows_html = []
    for idx, item in enumerate(findings[:MAX_ISSUES_IN_EMAIL], start=1):
        tier_badge = (
            '<span style="background:#FEE2E2;color:#991B1B;padding:2px 8px;border-radius:999px;font-weight:700;">CRITICAL</span>'
            if item["alert_tier"] == "CRITICAL"
            else '<span style="background:#FEF3C7;color:#92400E;padding:2px 8px;border-radius:999px;font-weight:700;">BACKEND/HIDDEN</span>'
        )
        p_url = html.escape(item["page_url"])
        t_url = html.escape(item.get("target_link") or "-")
        rows_html.append(
            f"<tr>"
            f"<td style='padding:8px;border-bottom:1px solid #E5E7EB;'>{idx}</td>"
            f"<td style='padding:8px;border-bottom:1px solid #E5E7EB;'>{tier_badge}<br><b>{html.escape(item['category'])}</b></td>"
            f"<td style='padding:8px;border-bottom:1px solid #E5E7EB;'><a href='{p_url}'>{p_url}</a><br><small>ปลายทาง: {t_url}</small></td>"
            f"<td style='padding:8px;border-bottom:1px solid #E5E7EB;'>{html.escape(item.get('landmark', '-'))}<br><small>{html.escape(item.get('zone', '-'))} • ซ้ำ {item.get('repeat_count', 1)} หน้า</small></td>"
            f"<td style='padding:8px;border-bottom:1px solid #E5E7EB;'>{html.escape(item.get('action_tip', ''))}</td>"
            f"</tr>"
        )
        plain_lines.append(
            f"{idx}. [{item['alert_tier']}] {item['category']} | หน้า: {item['page_url']} | ปลายทาง: {item.get('target_link', '-')} | ซ้ำ {item.get('repeat_count', 1)} หน้า"
        )

    if not rows_html:
        rows_html.append(
            "<tr><td colspan='5' style='padding:16px;text-align:center;color:#065F46;'>ไม่พบลิงก์/ปุ่ม/กล่องฝัง หรือการเปลี่ยนเส้นทางที่เข้าข่ายเว็บพนัน</td></tr>"
        )

    logo_img_html = (
        f"<img src='{html.escape(logo_src)}' width='{LOGO_SIZE_PX}' height='{LOGO_SIZE_PX}' "
        f"style='border-radius:50%;background:#fff;object-fit:cover;display:block;' alt='logo'>"
        if logo_src else ""
    )
    hud_img_html = (
        f"<div style='margin:14px 0;text-align:center;'>"
        f"<img src='{html.escape(hud_src)}' style='max-width:100%;height:auto;border-radius:10px;border:1px solid #E5E7EB;' alt='HUD'>"
        f"</div>"
        if hud_src else ""
    )

    html_body = f"""<!doctype html>
<html>
<body style="margin:0;padding:16px;background:#F3F4F6;font-family:Tahoma,Arial,sans-serif;color:#111827;">
  <div style="max-width:960px;margin:0 auto;background:#FFFFFF;border-radius:12px;overflow:hidden;border:1px solid #E5E7EB;">
    <div style="background:#006B42;color:#FFFFFF;padding:18px 22px;display:flex;align-items:center;gap:14px;">
      {logo_img_html}
      <div>
        <div style="font-size:13px;color:#A7F3D0;font-weight:700;">{html.escape(ORG_FULL_NAME)}</div>
        <div style="font-size:19px;font-weight:700;">รายงานผลการตรวจสอบความปลอดภัยเว็บไซต์</div>
        <div style="font-size:12px;color:#E5E7EB;">วันที่ {html.escape(date_th)} เวลา {html.escape(time_th)}</div>
      </div>
    </div>
    <div style="padding:18px 22px;">
      <div style="background:{badge_bg};color:{badge_fg};padding:10px 14px;border-radius:8px;font-weight:700;margin-bottom:12px;">
        สถานะ: {html.escape(status_text)}
      </div>
      <table style="width:100%;border-collapse:collapse;margin-bottom:12px;font-size:13px;">
        <tr>
          <td style="padding:6px 0;"><b>จำนวนหน้าที่สแกน:</b> {total_scanned:,} / {MAX_PAGES_TO_SCAN:,} หน้า</td>
          <td style="padding:6px 0;"><b>หน้าปกติ:</b> {clean_pages:,} หน้า ({clean_pct:.1f}%)</td>
          <td style="padding:6px 0;"><b>CRITICAL:</b> {crit_count} | <b>BACKEND:</b> {back_count}</td>
        </tr>
      </table>
      {hud_img_html}
      <table style="width:100%;border-collapse:collapse;font-size:12px;">
        <thead>
          <tr style="background:#F9FAFB;text-align:left;">
            <th style="padding:8px;border-bottom:2px solid #D1D5DB;">#</th>
            <th style="padding:8px;border-bottom:2px solid #D1D5DB;">ระดับ/ประเภท</th>
            <th style="padding:8px;border-bottom:2px solid #D1D5DB;">หน้าเว็บ &amp; ปลายทาง</th>
            <th style="padding:8px;border-bottom:2px solid #D1D5DB;">จุดอ้างอิง</th>
            <th style="padding:8px;border-bottom:2px solid #D1D5DB;">คำแนะนำ</th>
          </tr>
        </thead>
        <tbody>{''.join(rows_html)}</tbody>
      </table>
    </div>
  </div>
</body>
</html>"""
    return subject, "\n".join(plain_lines), html_body


def send_alert_email(subject: str, plain_body: str, html_body: str, inline_assets: dict = None):
    sender = (os.environ.get("GMAIL_SENDER") or "").strip()
    pwd = (os.environ.get("GMAIL_APP_PASSWORD") or "").strip()
    receiver = (os.environ.get("GMAIL_RECEIVER") or "").strip()
    if not sender or not pwd or not receiver:
        return False
    inline_assets = {k: v for k, v in (inline_assets or {}).items() if v}
    msg = MIMEMultipart("related" if inline_assets else "alternative")
    msg["Subject"], msg["From"], msg["To"] = subject, sender, receiver
    msg_alt = MIMEMultipart("alternative") if inline_assets else msg
    msg_alt.attach(MIMEText(plain_body, "plain", "utf-8"))
    msg_alt.attach(MIMEText(html_body, "html", "utf-8"))
    if inline_assets:
        msg.attach(msg_alt)
    for fn, b in inline_assets.items():
        cid = fn.rsplit(".", 1)[0]
        part = MIMEImage(b, _subtype=detect_image_subtype(b) or "png")
        part.add_header("Content-ID", f"<{cid}>")
        part.add_header("Content-Disposition", "inline", filename=fn)
        msg.attach(part)
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=20) as srv:
        srv.login(sender, pwd)
        srv.send_message(msg)
    return True


def main():
    session = create_session()
    all_raw_findings = check_sitemap_backend(session)
    root_norm = normalize_url(TARGET_ROOT_URL)
    queue = deque([{"url": root_norm, "depth": 0, "parent_url": "", "parent_title": "หน้าแรก"}])
    visited, scanned_urls = {root_norm}, []

    while queue and len(scanned_urls) < MAX_PAGES_TO_SCAN:
        batch = []
        while queue and len(batch) < MAX_WORKERS and (len(scanned_urls) + len(batch)) < MAX_PAGES_TO_SCAN:
            batch.append(queue.popleft())
        with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
            fut_map = {executor.submit(inspect_single_page, session, item): item for item in batch}
            for fut in as_completed(fut_map):
                item = fut_map[fut]
                res = fut.result()
                done_url = normalize_url(res.get("final_url") or item["url"])
                visited.add(done_url)
                if done_url not in scanned_urls:
                    scanned_urls.append(done_url)
                if res["findings"]:
                    all_raw_findings.extend(res["findings"])
                for nxt in res["discovered_links"]:
                    n_url = normalize_url(nxt["url"])
                    if n_url not in visited and len(visited) < MAX_PAGES_TO_SCAN * 2:
                        visited.add(n_url)
                        nxt["url"] = n_url
                        queue.append(nxt)
        if POLITE_DELAY_SEC > 0:
            time.sleep(POLITE_DELAY_SEC)

    cloaking_targets = scanned_urls[:MAX_CLOAKING_CHECK_PAGES]
    with ThreadPoolExecutor(max_workers=4) as executor:
        fut_cloak = {executor.submit(check_cloaking_and_redirect, u): u for u in cloaking_targets}
        for fut in as_completed(fut_cloak):
            c_findings = fut.result()
            if c_findings:
                all_raw_findings.extend(c_findings)

    grouped_findings = group_and_deduplicate_findings(all_raw_findings)
    affected_urls = {normalize_url(u) for f in grouped_findings for u in (f.get("_all_pages") or [f["page_url"]])}
    crit_count = sum(1 for f in grouped_findings if f["alert_tier"] == "CRITICAL")
    back_count = sum(1 for f in grouped_findings if f["alert_tier"] != "CRITICAL")
    total_alerts = len(grouped_findings)

    should_send_email = (not SEND_EMAIL_ONLY_WHEN_FOUND) or (total_alerts > 0)
    should_send_line = (not SEND_LINE_ONLY_WHEN_FOUND) or (total_alerts > 0)
    if not should_send_email and not should_send_line:
        return

    now_th = datetime.now(TH_TZ)
    date_th, time_th = format_thai_datetime(now_th)
    clean_pages, clean_pct = compute_integrity_stats(len(scanned_urls), len(affected_urls))

    assets_to_publish = {}
    hud_bytes = generate_security_hud_gif(clean_pct, crit_count, back_count, clean_pages, len(scanned_urls))
    if hud_bytes:
        assets_to_publish["security_hud.gif"] = hud_bytes

    local_logo = load_local_logo_bytes()
    inline_assets = {}
    if local_logo:
        inline_assets["logo.png"] = local_logo

    hosted_urls = publish_assets_to_github_branch(assets_to_publish)
    hud_gif_url = hosted_urls.get("security_hud.gif", "")
    if not hud_gif_url and hud_bytes:
        inline_assets["security_hud.gif"] = hud_bytes

    if should_send_line:
        send_line_alert(
            build_line_message(
                date_th, time_th, len(scanned_urls), grouped_findings,
                logo_url=CUSTOM_LOGO_URL, hud_gif_url=hud_gif_url,
            )
        )

    if should_send_email:
        logo_src = "cid:logo" if "logo.png" in inline_assets else CUSTOM_LOGO_URL
        hud_src = hud_gif_url or ("cid:security_hud" if "security_hud.gif" in inline_assets else "")
        subject, plain_body, html_body = build_email_report(
            date_th, time_th, len(scanned_urls), clean_pages, clean_pct,
            grouped_findings, logo_src=logo_src, hud_src=hud_src,
        )
        send_alert_email(subject, plain_body, html_body, inline_assets=inline_assets)


if __name__ == "__main__":
    main()
