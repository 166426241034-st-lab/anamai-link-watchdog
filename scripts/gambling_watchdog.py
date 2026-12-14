import html
import io
import os
import re
import shutil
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
from urllib.parse import quote_plus, unquote, urljoin, urlparse
import xml.etree.ElementTree as ET

import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter

try:
    from PIL import Image, ImageDraw, ImageFont

    HAS_PIL = True
except ImportError:
    HAS_PIL = False

# ================== ตั้งค่าหลัก (ปรับแก้ได้ตามต้องการ) ==================
TARGET_ROOT_URL = "https://www.anamai.moph.go.th/th/"
ALLOWED_DOMAIN_SUFFIX = "anamai.moph.go.th"
ORG_FULL_NAME = "กรมอนามัย กระทรวงสาธารณสุข"

# True = ส่งอีเมลเฉพาะตอนพบลิงก์/แบนเนอร์ที่เชื่อมไปเว็บพนันจริง | False = ส่งรายงานสรุปทุก 08.00 และ 17.00 น.
SEND_EMAIL_ONLY_WHEN_FOUND = True

# ขอบเขตการกวาดตรวจหน้าเว็บสาธารณะ
MAX_CRAWL_DEPTH = 3
MAX_PAGES_TO_SCAN = 200
MAX_CLOAKING_CHECK_PAGES = 18
MAX_ISSUES_IN_EMAIL = 45

MAX_WORKERS = 4
POLITE_DELAY_SEC = 0.25
REQUEST_TIMEOUT = (7, 16)

# โลโก้และตั้งค่าภาพเคลื่อนไหว
CUSTOM_LOGO_URL = "https://i.postimg.cc/Njp510Cj/Gemini-Generated-Image-eu6fm9eu6fm9eu6f.jpg"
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
# =====================================================================

TH_TZ = timezone(timedelta(hours=7))

THAI_MONTHS = [
    "",
    "ม.ค.",
    "ก.พ.",
    "มี.ค.",
    "เม.ย.",
    "พ.ค.",
    "มิ.ย.",
    "ก.ค.",
    "ส.ค.",
    "ก.ย.",
    "ต.ค.",
    "พ.ย.",
    "ธ.ค.",
]

HIGH_CONFIDENCE_GAMBLING_TERMS = (
    "พนันออนไลน์",
    "สล็อต",
    "สล็อตเว็บตรง",
    "ปั่นสล็อต",
    "สูตรสล็อต",
    "บาคาร่า",
    "บาคาร่าออนไลน์",
    "แทงบอล",
    "แทงบอลออนไลน์",
    "คาสิโนสด",
    "คาสิโนออนไลน์",
    "เว็บตรงไม่ผ่านเอเย่นต์",
    "ฝากถอนไม่มีขั้นต่ำ",
    "เครดิตฟรี",
    "เว็บพนัน",
    "หวยออนไลน์",
    "แทงหวยออนไลน์",
    "เว็บหวยออนไลน์",
    "ป๊อกเด้งออนไลน์",
    "ไฮโลออนไลน์",
    "ยิงปลาออนไลน์",
    "ufabet",
    "ยูฟ่าเบท",
    "pgslot",
    "pg slot",
    "joker123",
    "sa gaming",
    "sexy baccarat",
    "gclub",
    "1xbet",
    "fun88",
    "w88",
    "sbobet",
    "slotxo",
    "ambbet",
    "lottovip",
    "huay",
)

CONTEXTUAL_GAMBLING_TERMS = (
    "เว็บตรง",
    "ไม่ผ่านเอเย่นต์",
    "ฝาก-ถอน",
    "ฝากถอนออโต้",
    "แจกเครดิต",
    "คืนยอดเสีย",
    "บอลสเต็ป",
    "ทีเด็ดบอล",
    "คาสิโน",
    "แจ็คพอตแตก",
)

SEARCH_DORK_QUERIES = (
    'site:anamai.moph.go.th "พนันออนไลน์"',
    'site:anamai.moph.go.th "สล็อต"',
    'site:anamai.moph.go.th "บาคาร่า"',
    'site:anamai.moph.go.th "แทงบอล"',
    'site:anamai.moph.go.th "คาสิโนสด"',
    'site:anamai.moph.go.th "เว็บตรง"',
    'site:anamai.moph.go.th "เครดิตฟรี"',
    'site:anamai.moph.go.th "ufabet"',
)

HIGH_RISK_TLDS = (
    ".bet",
    ".casino",
    ".poker",
    ".vip",
    ".win",
    ".xyz",
    ".top",
    ".club",
    ".cc",
    ".icu",
    ".buzz",
    ".click",
    ".loan",
    ".monster",
    ".surf",
    ".xxx",
    ".porn",
)

SHORTENER_DOMAINS = (
    "shorturl.asia",
    "shorturl.at",
    "bit.ly",
    "tinyurl.com",
    "rb.gy",
    "t.ly",
    "cutt.ly",
    "s.id",
    "rebrand.ly",
    "ow.ly",
    "tiny.cc",
    "goo.su",
    "is.gd",
    "v.gd",
)

SAFE_EXTERNAL_DOMAINS = (
    "facebook.com",
    "www.facebook.com",
    "fb.com",
    "m.facebook.com",
    "youtube.com",
    "www.youtube.com",
    "youtu.be",
    "line.me",
    "lin.ee",
    "page.line.me",
    "twitter.com",
    "x.com",
    "instagram.com",
    "tiktok.com",
    "google.com",
    "www.google.com",
    "maps.google.com",
    "goo.gl",
    "forms.gle",
    "docs.google.com",
    "drive.google.com",
    "googleapis.com",
    "gstatic.com",
    "googletagmanager.com",
    "google-analytics.com",
    "cloudflare.com",
    "cdnjs.cloudflare.com",
    "jsdelivr.net",
    "cdn.jsdelivr.net",
    "unpkg.com",
    "bootstrapcdn.com",
    "maxcdn.bootstrapcdn.com",
    "fontawesome.com",
    "use.fontawesome.com",
    "jquery.com",
    "code.jquery.com",
    "w3.org",
    "schema.org",
    "apple.com",
    "apps.apple.com",
    "play.google.com",
    "microsoft.com",
    "who.int",
    "unicef.org",
)

SAFE_DOMAIN_SUFFIXES = (
    ".go.th",
    ".or.th",
    ".ac.th",
    ".mi.th",
    ".net.th",
    ".in.th",
    ".googleapis.com",
    ".gstatic.com",
    ".cloudflare.com",
    ".jsdelivr.net",
    ".facebook.com",
    ".fbcdn.net",
    ".youtube.com",
    ".ytimg.com",
)

BINARY_SKIP_EXTENSIONS = (
    ".pdf",
    ".doc",
    ".docx",
    ".xls",
    ".xlsx",
    ".ppt",
    ".pptx",
    ".zip",
    ".rar",
    ".7z",
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".svg",
    ".ico",
    ".mp4",
    ".mp3",
    ".avi",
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
    "Accept-Language": "th-TH,th;q=0.9,en;q=0.8",
    "Referer": "https://www.google.com/",
}

GOOGLEBOT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "th-TH,th;q=0.9,en;q=0.8",
}

DECEPTIVE_HIDDEN_CSS_REGEX = re.compile(
    r"(font-size\s*:\s*0(?:px|em|rem|%)?\b|opacity\s*:\s*0(?:\.0+)?\b|"
    r"(?:left|top|text-indent)\s*:\s*-\d{3,}px|"
    r"(?:height|width)\s*:\s*(?:0|1)px\b)",
    re.I,
)

COLLAPSED_CSS_REGEX = re.compile(
    r"(display\s*:\s*none|visibility\s*:\s*hidden)",
    re.I,
)

SHORTLINK_CACHE = {}
SHORTLINK_LOCK = threading.Lock()


def create_session():
    session = requests.Session()
    adapter = HTTPAdapter(pool_connections=MAX_WORKERS * 2, pool_maxsize=MAX_WORKERS * 2)
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    session.headers.update(DESKTOP_HEADERS)
    return session


def format_thai_datetime(dt: datetime):
    thai_year = dt.year + 543
    date_th = f"{dt.day} {THAI_MONTHS[dt.month]} {thai_year}"
    time_th = dt.strftime("%H:%M น.")
    return date_th, time_th


def is_anamai_url(url: str):
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    return parsed.scheme in ("http", "https") and (
        host == ALLOWED_DOMAIN_SUFFIX or host.endswith("." + ALLOWED_DOMAIN_SUFFIX)
    )


def is_safe_domain(hostname: str):
    host = (hostname or "").lower().strip(".")
    if not host:
        return True
    if host == ALLOWED_DOMAIN_SUFFIX or host.endswith("." + ALLOWED_DOMAIN_SUFFIX):
        return True
    if host in SAFE_EXTERNAL_DOMAINS:
        return True
    if any(host.endswith(suf) for suf in SAFE_DOMAIN_SUFFIXES):
        return True
    return False


def is_shortener_domain(hostname: str):
    host = (hostname or "").lower().strip(".")
    return any(host == d or host.endswith("." + d) for d in SHORTENER_DOMAINS)


def has_high_risk_tld(hostname: str):
    host = (hostname or "").lower().strip(".")
    return any(host.endswith(tld) for tld in HIGH_RISK_TLDS)


def normalize_url(url: str):
    clean = url.split("#")[0].strip()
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
        else:
            if t_low in lowered:
                strong_hits.append(term)

    context_hits = []
    for term in CONTEXTUAL_GAMBLING_TERMS:
        if term.lower() in lowered:
            context_hits.append(term)

    return strong_hits, context_hits


def extract_context_snippet(text: str, keyword: str, radius: int = 65):
    if not text or not keyword:
        return ""
    clean = re.sub(r"\s+", " ", text).strip()
    idx = clean.lower().find(keyword.lower())
    if idx == -1:
        return clean[:140]
    start = max(0, idx - radius)
    end = min(len(clean), idx + len(keyword) + radius)
    prefix = "..." if start > 0 else ""
    suffix = "..." if end < len(clean) else ""
    return f"{prefix}{clean[start:end]}{suffix}"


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


def inspect_shortlink_destination(session, short_url: str):
    """ตามแกะปลายทางจริงของลิงก์ย่อเพื่อดูว่าเชื่อมไปเว็บพนันจริงหรือไม่"""
    with SHORTLINK_LOCK:
        if short_url in SHORTLINK_CACHE:
            return SHORTLINK_CACHE[short_url]

    result = {
        "is_suspicious": False,
        "final_url": short_url,
        "reason": "",
    }
    try:
        with session.get(
            short_url,
            timeout=(5, 10),
            allow_redirects=True,
            stream=True,
        ) as resp:
            final_url = resp.url
            final_host = (urlparse(final_url).hostname or "").lower()
            result["final_url"] = final_url

            url_strong, _ = find_gambling_terms(unquote(final_url))
            if has_high_risk_tld(final_host) or url_strong:
                result["is_suspicious"] = True
                result["reason"] = f"ปลายทางชี้ไปโดเมนเสี่ยง/พนัน ({final_url})"
            elif not is_safe_domain(final_host):
                ctype = (resp.headers.get("Content-Type") or "").lower()
                if "text/html" in ctype or "xhtml" in ctype or not ctype:
                    chunks = []
                    total = 0
                    for ch in resp.iter_content(chunk_size=16384):
                        if not ch:
                            continue
                        chunks.append(ch)
                        total += len(ch)
                        if total >= 200 * 1024:
                            break
                    raw = b"".join(chunks).decode(resp.encoding or "utf-8", errors="ignore")
                    soup = BeautifulSoup(raw, "html.parser")
                    title_txt = soup.title.string.strip() if soup.title and soup.title.string else ""
                    body_txt = soup.get_text(" ", strip=True)[:5000]
                    t_strong, t_ctx = find_gambling_terms(title_txt)
                    b_strong, b_ctx = find_gambling_terms(body_txt)
                    if t_strong or len(set(b_strong)) >= 2 or (b_strong and b_ctx):
                        terms = list(dict.fromkeys(t_strong + b_strong + t_ctx + b_ctx))
                        result["is_suspicious"] = True
                        result["reason"] = (
                            f"ปลายทางเป็นเว็บพนัน ({final_url}) พบคำ: {', '.join(terms[:5])}"
                        )
    except Exception:
        pass

    with SHORTLINK_LOCK:
        SHORTLINK_CACHE[short_url] = result
    return result


def classify_link_element(a_tag):
    """แยกแยะว่าลิงก์นี้เป็น แบนเนอร์/รูปภาพกดได้, ปุ่ม/ลิงก์ข้อความ หรือซ่อนอยู่"""
    has_img = a_tag.find("img") is not None
    txt = re.sub(r"\s+", " ", a_tag.get_text(" ", strip=True))
    img_alt = ""
    if has_img:
        img_el = a_tag.find("img")
        img_alt = re.sub(r"\s+", " ", (img_el.get("alt") or img_el.get("title") or "").strip())

    label = txt or img_alt or "(แบนเนอร์/รูปภาพไม่มีข้อความ)"
    if has_img and txt:
        link_type = "แบนเนอร์/รูปภาพพร้อมข้อความ (คลิกไปปลายทางได้)"
    elif has_img:
        link_type = "แบนเนอร์/รูปภาพลิงก์ (คลิกไปปลายทางได้)"
    else:
        link_type = "ลิงก์ข้อความ/ปุ่ม (คลิกไปปลายทางได้)"

    return link_type, label


def locate_tag_details(tag, html_text: str, raw_needle: str = ""):
    if tag is None:
        return {
            "zone": "ส่วนหัวโค้ดหน้าเว็บ (<head> / Meta)",
            "visibility": "อยู่ในโค้ดส่วนหัว (มองไม่เห็นบนหน้าเว็บ)",
            "visibility_level": "hidden",
            "dom_path": "html > head",
            "line_no": None,
            "html_snippet": "",
            "ctrl_f_hint": "กด Ctrl+U แล้วกด Ctrl+F ค้นหาคำที่พบ",
        }

    zone = "เนื้อหากลางหน้าเว็บ (Main Content)"
    visibility = "แสดงบนหน้าเว็บปกติ (มองเห็นด้วยตาเปล่า)"
    visibility_level = "visible"

    ancestors = [tag] + list(tag.parents)
    for anc in ancestors:
        name = getattr(anc, "name", "") or ""
        if name in ("[document]", "html", "body"):
            continue
        cls_str = " ".join(anc.get("class") or []).lower()
        id_str = (anc.get("id") or "").lower()
        ident = f"{cls_str} {id_str}"
        style_val = anc.get("style") or ""

        if DECEPTIVE_HIDDEN_CSS_REGEX.search(style_val):
            visibility = "แอบซ่อนตาเปล่าไม่เห็น (ใช้ CSS อำพราง)"
            visibility_level = "hidden"
        elif (
            COLLAPSED_CSS_REGEX.search(style_val)
            or anc.has_attr("hidden")
            or any(k in cls_str for k in ("d-none", "dropdown-menu", "sub-menu", "submenu", "collapse", "modal"))
        ):
            if visibility_level == "visible":
                visibility = "ซ่อนอยู่ในเมนูพับ/กล่องพับ (ต้องกางเมนูหรือเลื่อนดู)"
                visibility_level = "dropdown"

        if name in ("head", "title", "meta"):
            zone = "ส่วนหัวโค้ดหน้าเว็บ (<head> / Meta)"
            visibility = "อยู่ในโค้ดส่วนหัว (มองไม่เห็นบนหน้าเว็บ)"
            visibility_level = "hidden"
            break
        if name in ("header", "nav") or any(
            k in ident for k in ("header", "navbar", "main-menu", "top-menu", "navigation", "topbar", "menubar")
        ):
            zone = "ส่วนหัวเว็บ / แถบเมนูนำทาง (Header / Menu)"
        elif name == "footer" or any(k in ident for k in ("footer", "copyright", "bottom-bar")):
            zone = "ส่วนท้ายเว็บไซต์ (Footer)"
        elif name == "aside" or any(k in ident for k in ("sidebar", "side-menu", "widget")):
            zone = "แถบเมนูด้านข้าง (Sidebar)"

    path_parts = []
    for anc in reversed(ancestors[:5]):
        name = getattr(anc, "name", "") or ""
        if not name or name in ("[document]", "html", "body"):
            continue
        el_id = anc.get("id")
        el_cls = [c for c in (anc.get("class") or []) if c and len(c) < 28][:2]
        part = name
        if el_id:
            part += f"#{el_id}"
        elif el_cls:
            part += "." + ".".join(el_cls)
        path_parts.append(part)
    dom_path = " > ".join(path_parts) if path_parts else getattr(tag, "name", "html")

    line_no = None
    search_candidates = []
    if raw_needle:
        search_candidates.append(raw_needle)
    if getattr(tag, "get", None) and tag.get("href"):
        search_candidates.append(tag.get("href"))
    if getattr(tag, "get", None) and tag.get("src"):
        search_candidates.append(tag.get("src"))
    tag_text = re.sub(r"\s+", " ", tag.get_text(" ", strip=True))
    if len(tag_text) >= 4:
        search_candidates.append(tag_text[:45])

    for needle in search_candidates:
        if not needle:
            continue
        pos = html_text.find(needle)
        if pos == -1:
            pos = html_text.lower().find(needle.lower())
        if pos != -1:
            line_no = html_text[:pos].count("\n") + 1
            break

    raw_tag_str = re.sub(r"\s+", " ", str(tag)).strip()
    html_snippet = raw_tag_str[:220] + ("..." if len(raw_tag_str) > 220 else "")

    if visibility_level == "visible" and tag_text:
        ctrl_f_hint = f'เปิดหน้าเว็บแล้วกด Ctrl+F พิมพ์คำว่า "{tag_text[:45]}"'
    elif visibility_level == "dropdown":
        target_kw = tag_text[:40] or (raw_needle[:45] if raw_needle else "")
        ctrl_f_hint = f'เปิดเมนูย่อย หรือกด Ctrl+U แล้วกด Ctrl+F ค้นหา "{target_kw}"'
    else:
        target_kw = (raw_needle[:45] if raw_needle else "") or tag_text[:40]
        ctrl_f_hint = f'ตาเปล่าไม่เห็นบนหน้าเว็บ — กด Ctrl+U แล้วกด Ctrl+F ค้นหา "{target_kw}"'

    return {
        "zone": zone,
        "visibility": visibility,
        "visibility_level": visibility_level,
        "dom_path": dom_path,
        "line_no": line_no,
        "html_snippet": html_snippet,
        "ctrl_f_hint": ctrl_f_hint,
    }


def make_finding(
    severity: str,
    priority: int,
    category: str,
    page_url: str,
    page_title: str,
    parent_url: str,
    parent_title: str,
    matched_detail: str,
    evidence_snippet: str,
    action_tip: str,
    loc: dict,
    link_kind: str = "",
    anchor_text: str = "",
    target_link: str = "",
    dedup_signature: str = "",
):
    return {
        "severity": severity,
        "priority": priority,
        "category": category,
        "page_url": page_url,
        "page_title": page_title,
        "parent_url": parent_url,
        "parent_title": parent_title,
        "matched_detail": matched_detail,
        "evidence_snippet": evidence_snippet,
        "action_tip": action_tip,
        "zone": loc.get("zone", "ไม่ระบุโซน"),
        "visibility": loc.get("visibility", "ไม่ระบุ"),
        "visibility_level": loc.get("visibility_level", "visible"),
        "dom_path": loc.get("dom_path", ""),
        "line_no": loc.get("line_no"),
        "html_snippet": loc.get("html_snippet", ""),
        "ctrl_f_hint": loc.get("ctrl_f_hint", ""),
        "link_kind": link_kind,
        "anchor_text": anchor_text,
        "target_link": target_link,
        "dedup_signature": dedup_signature or f"{category}|{matched_detail}|{target_link}",
        "repeat_count": 1,
        "sample_pages": [page_url],
    }


def inspect_single_page(session, page_info: dict):
    url = page_info["url"]
    depth = page_info.get("depth", 0)
    parent_url = page_info.get("parent_url", "")
    parent_title = page_info.get("parent_title", "")

    req_headers = {}
    if parent_url:
        req_headers["Referer"] = parent_url

    for attempt in range(2):
        try:
            with session.get(
                url,
                headers=req_headers,
                timeout=REQUEST_TIMEOUT,
                allow_redirects=True,
                stream=True,
            ) as resp:
                status = resp.status_code
                final_url = resp.url
                content_type = (resp.headers.get("Content-Type") or "").lower()

                if not is_anamai_url(final_url):
                    loc = {
                        "zone": "การเปลี่ยนเส้นทางหน้าเว็บ (HTTP Redirect)",
                        "visibility": "เปิดหน้าเว็บนี้แล้วเด้งไปเว็บอื่นทันที",
                        "visibility_level": "visible",
                        "dom_path": f"HTTP {status} Redirect",
                        "line_no": None,
                        "html_snippet": f"{url} -> {final_url}",
                        "ctrl_f_hint": "เปิดลิงก์ URL ที่พบปัญหา จะเห็นแถบที่อยู่เปลี่ยนไปเว็บอื่นทันที",
                    }
                    return {
                        "ok": False,
                        "status": status,
                        "title": url,
                        "final_url": final_url,
                        "discovered_links": [],
                        "findings": [
                            make_finding(
                                severity="CRITICAL",
                                priority=1,
                                category="ลิงก์หน้าเว็บเด้งออกนอกเว็บกรมอนามัย (Redirect)",
                                page_url=url,
                                page_title=f"ลิงก์ต้นทาง: {url}",
                                parent_url=parent_url,
                                parent_title=parent_title,
                                matched_detail=f"ดีดปลายทางไปยัง: {final_url}",
                                evidence_snippet=f"HTTP {status} -> {final_url}",
                                action_tip="ลิงก์หน้านี้ถูกเปลี่ยนเส้นทางไปเว็บภายนอก แจ้งฝ่ายไอทีแก้ไขด่วน",
                                loc=loc,
                                link_kind="ลิงก์เปลี่ยนเส้นทางอัตโนมัติ",
                                target_link=final_url,
                            )
                        ],
                    }

                if status >= 400:
                    return {
                        "ok": True,
                        "status": status,
                        "title": url,
                        "final_url": final_url,
                        "discovered_links": [],
                        "findings": [],
                    }

                if content_type and ("text/html" not in content_type and "xhtml" not in content_type):
                    return {
                        "ok": True,
                        "status": status,
                        "title": url,
                        "final_url": final_url,
                        "discovered_links": [],
                        "findings": [],
                    }

                chunks = []
                total_read = 0
                for ch in resp.iter_content(chunk_size=32768):
                    if not ch:
                        continue
                    chunks.append(ch)
                    total_read += len(ch)
                    if total_read >= 2 * 1024 * 1024:
                        break
                raw_bytes = b"".join(chunks)
                encoding = resp.encoding or resp.apparent_encoding or "utf-8"
                html_text = raw_bytes.decode(encoding, errors="replace")

            soup = BeautifulSoup(html_text, "html.parser")
            page_title = extract_page_title(soup, url)
            findings = []

            # ตรวจลิงก์และแบนเนอร์ที่เชื่อมไปเว็บพนันในหน้านี้
            discovered_links = []
            seen_hrefs = set()

            for a in soup.find_all("a", href=True):
                raw_href = (a.get("href") or "").strip()
                if not raw_href or raw_href.startswith(("#", "javascript:", "mailto:", "tel:")):
                    continue
                full_href = normalize_url(urljoin(final_url, raw_href))
                parsed = urlparse(full_href)
                if parsed.scheme not in ("http", "https") or not parsed.hostname:
                    continue

                host = parsed.hostname.lower()

                if is_anamai_url(full_href):
                    if (
                        depth < MAX_CRAWL_DEPTH
                        and full_href not in seen_hrefs
                        and not is_binary_asset_url(full_href)
                    ):
                        seen_hrefs.add(full_href)
                        discovered_links.append(
                            {
                                "url": full_href,
                                "depth": depth + 1,
                                "parent_url": final_url,
                                "parent_title": page_title,
                            }
                        )

                link_kind, link_label = classify_link_element(a)
                img_el = a.find("img")
                img_src = urljoin(final_url, (img_el.get("src") or "").strip()) if img_el else ""

                check_blob = f"{link_label} {unquote(full_href)} {unquote(img_src)}"
                a_strong, a_ctx = find_gambling_terms(check_blob)

                shortlink_suspect_reason = ""
                resolved_dest = full_href
                if is_shortener_domain(host):
                    chk = inspect_shortlink_destination(session, full_href)
                    resolved_dest = chk["final_url"]
                    if chk["is_suspicious"]:
                        shortlink_suspect_reason = chk["reason"]

                is_gambling_link = (
                    bool(a_strong)
                    or len(a_ctx) >= 2
                    or has_high_risk_tld(host)
                    or bool(shortlink_suspect_reason)
                )

                if is_gambling_link:
                    loc = locate_tag_details(a, html_text, raw_needle=raw_href)
                    reasons = []
                    if a_strong or a_ctx:
                        reasons.append(f"คำค้นบนลิงก์/แบนเนอร์: {', '.join(list(dict.fromkeys(a_strong + a_ctx))[:5])}")
                    if has_high_risk_tld(host):
                        reasons.append(f"โดเมนความเสี่ยงสูง ({host})")
                    if shortlink_suspect_reason:
                        reasons.append(shortlink_suspect_reason)

                    findings.append(
                        make_finding(
                            severity="CRITICAL",
                            priority=1,
                            category="พบลิงก์/แบนเนอร์เชื่อมไปเว็บพนัน",
                            page_url=final_url,
                            page_title=page_title,
                            parent_url=parent_url,
                            parent_title=parent_title,
                            matched_detail=" | ".join(reasons),
                            evidence_snippet=f'{link_kind}: "{link_label}" -> {resolved_dest}',
                            action_tip="ตรวจสอบจุดที่พบในหน้านี้และลบลิงก์/แบนเนอร์ที่ชี้ไปเว็บพนันออกทันที",
                            loc=loc,
                            link_kind=link_kind,
                            anchor_text=link_label,
                            target_link=resolved_dest,
                            dedup_signature=f"link|{loc['zone']}|{full_href}|{link_label}",
                        )
                    )

            # ตรวจ Iframe / Embed ที่ฝังหน้าเว็บพนันจากภายนอก
            for el in soup.find_all(["iframe", "embed", "object"]):
                src = (el.get("src") or el.get("data") or "").strip()
                if src:
                    full_src = urljoin(final_url, src)
                    src_host = (urlparse(full_src).hostname or "").lower()
                    s_strong, _ = find_gambling_terms(unquote(full_src))
                    if has_high_risk_tld(src_host) or s_strong:
                        loc = locate_tag_details(el, html_text, raw_needle=src)
                        findings.append(
                            make_finding(
                                severity="CRITICAL",
                                priority=1,
                                category=f"พบกล่องฝัง ({el.name.upper()}) เชื่อมไปเว็บพนัน",
                                page_url=final_url,
                                page_title=page_title,
                                parent_url=parent_url,
                                parent_title=parent_title,
                                matched_detail=f"ฝังลิงก์ปลายทาง: {full_src}",
                                evidence_snippet=full_src[:200],
                                action_tip="แจ้งฝ่ายไอทีลบกล่องฝังที่ชี้ไปเว็บภายนอกนี้ออกทันที",
                                loc=loc,
                                link_kind=f"กล่องฝังหน้าเว็บ (<{el.name}>)",
                                anchor_text=el.name.upper(),
                                target_link=full_src,
                                dedup_signature=f"embed|{el.name}|{full_src}",
                            )
                        )
                        break

            return {
                "ok": True,
                "status": status,
                "title": page_title,
                "final_url": final_url,
                "discovered_links": discovered_links,
                "findings": findings,
            }

        except Exception:
            if attempt == 0:
                time.sleep(1.5)
                continue
            return {
                "ok": False,
                "status": "ERROR",
                "title": url,
                "final_url": url,
                "discovered_links": [],
                "findings": [],
            }


def check_cloaking_and_redirect(url: str):
    personas = [
        ("ผู้เข้าชมจาก Google (มือถือ)", MOBILE_GOOGLE_REF_HEADERS),
        ("บอทค้นหา (Googlebot)", GOOGLEBOT_HEADERS),
    ]
    findings = []

    for persona_name, headers in personas:
        try:
            with requests.get(
                url,
                headers=headers,
                timeout=REQUEST_TIMEOUT,
                allow_redirects=True,
                stream=True,
            ) as resp:
                final_url = resp.url
                if not is_anamai_url(final_url):
                    loc = {
                        "zone": "การเปลี่ยนหน้าอัตโนมัติ (Cloaking Redirect)",
                        "visibility": f"เด้งไปเว็บอื่นเฉพาะตอนเข้าผ่าน {persona_name}",
                        "visibility_level": "visible",
                        "dom_path": "Server-side Redirect",
                        "line_no": None,
                        "html_snippet": f"{url} -> {final_url}",
                        "ctrl_f_hint": "ลองเปิดลิงก์ผ่านมือถือหรือค้นหาจาก Google เพื่อดูการเด้งไปยังปลายทาง",
                    }
                    findings.append(
                        make_finding(
                            severity="CRITICAL",
                            priority=1,
                            category="ลิงก์หน้าเว็บเด้งไปเว็บอื่นเมื่อเข้าจาก Google",
                            page_url=url,
                            page_title=f"ทดสอบผ่าน {persona_name}",
                            parent_url=TARGET_ROOT_URL,
                            parent_title="ตรวจการเด้งไปเว็บอื่น",
                            matched_detail=f"เมื่อเข้าผ่าน {persona_name} ถูกดีดไปยัง: {final_url}",
                            evidence_snippet=f"{url} ---> {final_url}",
                            action_tip="แจ้งฝ่ายไอทีตรวจสอบกฎการเปลี่ยนเส้นทาง (Redirect) บนเซิร์ฟเวอร์ด่วน",
                            loc=loc,
                            link_kind="ลิงก์เด้งไปปลายทาง",
                            target_link=final_url,
                            dedup_signature=f"cloak_redir|{url}|{final_url}",
                        )
                    )
                    break

                chunks = []
                total_read = 0
                for ch in resp.iter_content(chunk_size=32768):
                    if not ch:
                        continue
                    chunks.append(ch)
                    total_read += len(ch)
                    if total_read >= 512 * 1024:
                        break
                html_text = b"".join(chunks).decode(resp.encoding or "utf-8", errors="replace")

                soup = BeautifulSoup(html_text, "html.parser")
                for meta in soup.find_all("meta", attrs={"http-equiv": re.compile(r"^refresh$", re.I)}):
                    content = meta.get("content") or ""
                    m = re.search(r"url\s*=\s*['\"]?([^'\";\s]+)", content, re.I)
                    if m:
                        redir_target = urljoin(final_url, m.group(1))
                        if not is_anamai_url(redir_target):
                            loc = locate_tag_details(meta, html_text, raw_needle=content[:40])
                            findings.append(
                                make_finding(
                                    severity="CRITICAL",
                                    priority=1,
                                    category="พบคำสั่งเปลี่ยนหน้า (Meta Refresh) ชี้ไปเว็บภายนอก",
                                    page_url=url,
                                    page_title=extract_page_title(soup, url),
                                    parent_url=TARGET_ROOT_URL,
                                    parent_title="ตรวจการเด้งไปเว็บอื่น",
                                    matched_detail=f"ผ่าน {persona_name} สั่งเปลี่ยนหน้าไป: {redir_target}",
                                    evidence_snippet=content[:180],
                                    action_tip="แจ้งผู้ดูแลระบบลบแท็ก meta refresh ออกจากหน้านี้",
                                    loc=loc,
                                    link_kind="ลิงก์เปลี่ยนหน้าอัตโนมัติ",
                                    target_link=redir_target,
                                    dedup_signature=f"meta_refresh|{url}|{redir_target}",
                                )
                            )
                            break
        except Exception:
            continue

    return findings


def check_sitemap_and_robots(session):
    findings = []
    parsed_root = urlparse(TARGET_ROOT_URL)
    origin = f"{parsed_root.scheme}://{parsed_root.netloc}"
    target = origin + "/sitemap.xml"

    try:
        resp = session.get(target, timeout=REQUEST_TIMEOUT, allow_redirects=True)
        if resp.status_code == 200 and "<loc>" in resp.text.lower():
            root_xml = ET.fromstring(resp.text[: 1024 * 1024].encode("utf-8", errors="ignore"))
            bad_locs = []
            for loc_el in root_xml.iter():
                if loc_el.tag.lower().endswith("loc") and loc_el.text:
                    loc_url = loc_el.text.strip()
                    if not is_anamai_url(loc_url):
                        u_host = (urlparse(loc_url).hostname or "").lower()
                        u_strong, _ = find_gambling_terms(unquote(loc_url))
                        if has_high_risk_tld(u_host) or u_strong:
                            bad_locs.append(loc_url)
            if bad_locs:
                loc = {
                    "zone": "ไฟล์แผนผังเว็บไซต์ (/sitemap.xml)",
                    "visibility": "อยู่ในไฟล์ sitemap.xml",
                    "visibility_level": "hidden",
                    "dom_path": "sitemap.xml > url > loc",
                    "line_no": None,
                    "html_snippet": bad_locs[0][:200],
                    "ctrl_f_hint": f'เปิด {target} แล้วกด Ctrl+F ค้นหา "{bad_locs[0][:40]}"',
                }
                findings.append(
                    make_finding(
                        severity="CRITICAL",
                        priority=1,
                        category="พบลิงก์เว็บพนันแทรกใน sitemap.xml",
                        page_url=target,
                        page_title="แผนผังเว็บไซต์ (sitemap.xml)",
                        parent_url=TARGET_ROOT_URL,
                        parent_title="ตรวจแผนผังลิงก์",
                        matched_detail=f"พบลิงก์ปลายทางต้องสงสัย {len(bad_locs)} รายการ",
                        evidence_snippet=" | ".join(bad_locs[:3])[:200],
                        action_tip="แจ้งฝ่ายไอทีตรวจสอบและอัปเดตไฟล์ sitemap.xml ใหม่",
                        loc=loc,
                        link_kind="ลิงก์ใน sitemap.xml",
                        target_link=bad_locs[0],
                        dedup_signature=f"sitemap|{bad_locs[0]}",
                    )
                )
    except Exception:
        pass

    return findings


def check_public_search_index(session):
    findings = []
    seen_alert_urls = set()

    for query in SEARCH_DORK_QUERIES:
        rss_url = f"https://www.bing.com/search?q={quote_plus(query)}&format=rss"
        try:
            resp = session.get(rss_url, timeout=(6, 12))
            if resp.status_code != 200 or "<item>" not in resp.text:
                continue
            root_xml = ET.fromstring(resp.text.encode("utf-8", errors="ignore"))
            for item in root_xml.findall(".//item")[:8]:
                link_el = item.find("link")
                title_el = item.find("title")
                desc_el = item.find("description")
                link_url = (link_el.text or "").strip() if link_el is not None else ""
                title_txt = (title_el.text or "").strip() if title_el is not None else ""
                desc_txt = (desc_el.text or "").strip() if desc_el is not None else ""

                if not is_anamai_url(link_url) or link_url in seen_alert_urls:
                    continue

                combined = f"{title_txt} {desc_txt} {unquote(link_url)}"
                strong_terms, ctx_terms = find_gambling_terms(combined)
                if strong_terms or len(ctx_terms) >= 2:
                    seen_alert_urls.add(link_url)
                    matched = list(dict.fromkeys(strong_terms + ctx_terms))
                    loc = {
                        "zone": "หน้าเว็บย่อยที่ติดผลการค้นหา (Search Index)",
                        "visibility": "เปิดดูได้จากลิงก์หน้าเว็บที่พบ",
                        "visibility_level": "visible",
                        "dom_path": f"Search Query: {query}",
                        "line_no": None,
                        "html_snippet": (desc_txt or title_txt)[:200],
                        "ctrl_f_hint": "กดปุ่ม 'เปิดตรวจสอบหน้าเว็บนี้' เพื่อดูหน้าเว็บที่ติดผลค้นหานี้",
                    }
                    findings.append(
                        make_finding(
                            severity="CRITICAL",
                            priority=1,
                            category="พบหน้าเว็บย่อยติดคำพนันบนผลการค้นหา",
                            page_url=link_url,
                            page_title=title_txt[:150] or link_url,
                            parent_url=TARGET_ROOT_URL,
                            parent_title=f"ผลค้นหา: {query}",
                            matched_detail=f"พบคำค้น: {', '.join(matched[:6])}",
                            evidence_snippet=(desc_txt or title_txt)[:200],
                            action_tip="เปิดหน้าเว็บนี้ตรวจสอบว่ามีลิงก์หรือแบนเนอร์พนันแฝงอยู่หรือไม่",
                            loc=loc,
                            link_kind="หน้าเว็บที่ติดผลค้นหา",
                            target_link=link_url,
                            dedup_signature=f"search|{link_url}",
                        )
                    )
            time.sleep(0.4)
        except Exception:
            continue

    return findings


def group_and_deduplicate_findings(raw_findings: list):
    grouped = {}
    order = []

    for f in raw_findings:
        sig = f.get("dedup_signature") or f"{f['category']}|{f['page_url']}"
        if sig not in grouped:
            grouped[sig] = f
            order.append(sig)
        else:
            existing = grouped[sig]
            if f["page_url"] not in existing["sample_pages"]:
                existing["repeat_count"] += 1
                if len(existing["sample_pages"]) < 4:
                    existing["sample_pages"].append(f["page_url"])

    result = [grouped[k] for k in order]
    result.sort(key=lambda x: (x.get("priority", 2), -x.get("repeat_count", 1)))
    return result


# ================== ระบบจัดการโลโก้และ HUD GIF ==================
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


def _normalize_logo_bytes(data: bytes):
    subtype = detect_image_subtype(data)
    if subtype in ("png", "jpeg", "gif"):
        ext = "jpg" if subtype == "jpeg" else subtype
        return data, subtype, ext
    if HAS_PIL:
        try:
            with Image.open(io.BytesIO(data)) as im:
                out = io.BytesIO()
                im.convert("RGBA").save(out, format="PNG", optimize=True)
                return out.getvalue(), "png", "png"
        except Exception:
            pass
    return None, None, None


def _resample_lanczos():
    return getattr(getattr(Image, "Resampling", None), "LANCZOS", Image.LANCZOS)


def _load_hud_font(size: int, bold: bool = True):
    if not HAS_PIL:
        return None
    candidates = (
        [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
            "DejaVuSans-Bold.ttf",
            "C:/Windows/Fonts/arialbd.ttf",
        ]
        if bold
        else [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "DejaVuSans.ttf",
            "C:/Windows/Fonts/arial.ttf",
        ]
    )
    for path in candidates:
        try:
            return ImageFont.truetype(path, size=size)
        except Exception:
            continue
    try:
        return ImageFont.load_default(size=size)
    except Exception:
        return ImageFont.load_default()


def generate_fallback_emblem_png():
    if not HAS_PIL:
        return None
    try:
        S = 2
        W = 220 * S
        img = Image.new("RGB", (W, W), (255, 255, 255))
        draw = ImageDraw.Draw(img)
        cx = cy = W // 2
        draw.ellipse([2 * S, 2 * S, W - 2 * S, W - 2 * S], fill=(0, 118, 74))
        draw.ellipse(
            [12 * S, 12 * S, W - 12 * S, W - 12 * S],
            fill=(0, 143, 90),
            outline=(234, 179, 8),
            width=4 * S,
        )
        arm_w, arm_l, y_shift = 22 * S, 52 * S, -14 * S
        draw.rounded_rectangle(
            [cx - arm_w // 2, cy + y_shift - arm_l // 2, cx + arm_w // 2, cy + y_shift + arm_l // 2],
            radius=5 * S,
            fill=(255, 255, 255),
        )
        draw.rounded_rectangle(
            [cx - arm_l // 2, cy + y_shift - arm_w // 2, cx + arm_l // 2, cy + y_shift + arm_w // 2],
            radius=5 * S,
            fill=(255, 255, 255),
        )
        font_top = _load_hud_font(15 * S, bold=True)
        font_bot = _load_hud_font(11 * S, bold=True)
        draw.text((cx, cy + 32 * S), "ANAMAI", fill=(255, 255, 255), font=font_top, anchor="mm")
        draw.text((cx, cy + 50 * S), "SECURITY", fill=(253, 224, 71), font=font_bot, anchor="mm")
        out_img = img.resize((220, 220), resample=_resample_lanczos())
        out = io.BytesIO()
        out_img.save(out, format="PNG", optimize=True)
        return out.getvalue()
    except Exception:
        return None


def resolve_email_logo(session):
    repo_root = Path(__file__).resolve().parent.parent
    for root in (repo_root, Path.cwd()):
        for rel_path in LOCAL_LOGO_CANDIDATE_PATHS:
            p = root / rel_path
            if p.is_file():
                try:
                    norm_bytes, subtype, ext = _normalize_logo_bytes(p.read_bytes())
                    if norm_bytes and subtype:
                        return {
                            "mode": "bytes",
                            "fallback_url": "",
                            "bytes": norm_bytes,
                            "subtype": subtype,
                            "filename": f"org_logo.{ext}",
                        }
                except Exception:
                    pass

    if CUSTOM_LOGO_URL.strip():
        try:
            resp = session.get(CUSTOM_LOGO_URL.strip(), timeout=(6, 12), allow_redirects=True)
            norm_bytes, subtype, ext = _normalize_logo_bytes(resp.content)
            if resp.status_code == 200 and norm_bytes and len(norm_bytes) > 100:
                return {
                    "mode": "bytes",
                    "fallback_url": CUSTOM_LOGO_URL.strip(),
                    "bytes": norm_bytes,
                    "subtype": subtype,
                    "filename": f"org_logo.{ext}",
                }
        except Exception:
            pass

    fallback_png = generate_fallback_emblem_png()
    if fallback_png:
        return {
            "mode": "bytes",
            "fallback_url": "",
            "bytes": fallback_png,
            "subtype": "png",
            "filename": "org_logo.png",
        }
    return {"mode": "none", "fallback_url": "", "bytes": None, "subtype": None, "filename": ""}


def _lerp_color(c1, c2, t: float):
    t = max(0.0, min(1.0, t))
    return (
        int(round(c1[0] + (c2[0] - c1[0]) * t)),
        int(round(c1[1] + (c2[1] - c1[1]) * t)),
        int(round(c1[2] + (c2[2] - c1[2]) * t)),
    )


def _quantize_clean(img, colors: int = 128):
    method = getattr(getattr(Image, "Quantize", None), "FASTOCTREE", 2)
    dither = getattr(getattr(Image, "Dither", None), "NONE", 0)
    return img.quantize(colors=colors, method=method, dither=dither)


def generate_security_hud_gif(
    clean_pct: float,
    all_good: bool,
    clean_pages: int,
    total_scanned: int,
    alert_count: int,
):
    if not (HAS_PIL and ENABLE_ANIMATED_HUD_GIF):
        return None
    try:
        W, H = 590, 170
        S = 2
        OUT_W, OUT_H = int(round(W * 1.28)), int(round(H * 1.28))

        bg_panel = (247, 252, 249) if all_good else (255, 248, 249)
        border_panel = (198, 231, 215) if all_good else (254, 205, 211)
        white = (255, 255, 255)
        slate_dark = (15, 23, 42)
        slate_muted = (92, 108, 128)
        track_soft = (224, 241, 232)

        if all_good:
            accent = (0, 143, 90)
            accent_hi = (52, 211, 153)
            accent_bright = (167, 243, 208)
            ring_bg = (234, 252, 244)
            inactive_seg = (226, 241, 233)
            chip_bg = (230, 247, 239)
            chip_border = (110, 231, 183)
            chip_fg = (0, 107, 66)
            status_label = "CLEAN & SECURE"
        else:
            accent = (225, 29, 72)
            accent_hi = (251, 113, 133)
            accent_bright = (254, 205, 211)
            ring_bg = (255, 241, 242)
            inactive_seg = (255, 224, 229)
            chip_bg = (254, 242, 242)
            chip_border = (244, 63, 94)
            chip_fg = (190, 18, 60)
            status_label = f"{alert_count} LINK(S) FOUND"

        total_segments = 24
        target_segments = (
            total_segments
            if all_good
            else max(1, min(total_segments - 1, int(round((clean_pct / 100.0) * total_segments))))
        )

        font_pct = _load_hud_font(22 * S, bold=True)
        font_health = _load_hud_font(9 * S, bold=True)
        font_title = _load_hud_font(12 * S, bold=True)
        font_sub = _load_hud_font(10 * S, bold=True)
        font_chip = _load_hud_font(10 * S, bold=True)

        frames = []
        durations = []
        build_steps = 10
        idle_steps = 8
        total_frames = build_steps + idle_steps
        cx, cy = 88 * S, 85 * S

        for f_idx in range(total_frames):
            img = Image.new("RGB", (W * S, H * S), white)
            draw = ImageDraw.Draw(img)

            draw.rounded_rectangle(
                [2 * S, 2 * S, (W - 2) * S, (H - 2) * S],
                radius=18 * S,
                fill=bg_panel,
                outline=border_panel,
                width=int(1.6 * S),
            )

            if f_idx < build_steps:
                t = (f_idx + 1) / float(build_steps)
                eased = 1.0 - ((1.0 - t) ** 2.2)
                cur_pct = round(clean_pct * eased, 1)
                cur_segs = int(round(target_segments * eased))
            else:
                cur_pct = clean_pct
                cur_segs = target_segments

            r_outer, r_dash, r_core = 61 * S, 52 * S, 45 * S
            draw.ellipse(
                [cx - r_outer, cy - r_outer, cx + r_outer, cy + r_outer],
                fill=ring_bg,
                outline=track_soft,
                width=6 * S,
            )

            sweep_deg = max(4.0, 360.0 * (cur_pct / 100.0))
            if sweep_deg >= 359.5:
                draw.ellipse(
                    [cx - r_outer, cy - r_outer, cx + r_outer, cy + r_outer],
                    outline=accent,
                    width=6 * S,
                )
            else:
                draw.arc(
                    [cx - r_outer, cy - r_outer, cx + r_outer, cy + r_outer],
                    start=-90,
                    end=-90 + sweep_deg,
                    fill=accent,
                    width=6 * S,
                )

            rot_offset = f_idx * 14
            for deg in range(0, 360, 30):
                draw.arc(
                    [cx - r_dash, cy - r_dash, cx + r_dash, cy + r_dash],
                    start=deg + rot_offset,
                    end=deg + rot_offset + 15,
                    fill=accent_hi,
                    width=int(2.2 * S),
                )

            draw.ellipse(
                [cx - r_core, cy - r_core, cx + r_core, cy + r_core],
                fill=white,
                outline=border_panel,
                width=int(1.2 * S),
            )

            pct_str = "100%" if (all_good and cur_pct >= 99.95) else f"{cur_pct:.1f}%"
            draw.text((cx, cy - 8 * S), pct_str, fill=accent, font=font_pct, anchor="mm")
            draw.line(
                [(cx - 18 * S, cy + 10 * S), (cx + 18 * S, cy + 10 * S)],
                fill=border_panel,
                width=int(1.2 * S),
            )
            draw.text((cx, cy + 21 * S), "INTEGRITY", fill=slate_muted, font=font_health, anchor="mm")

            rx1, rx2 = 168 * S, 562 * S
            top_y = 35 * S
            draw.text(
                (rx1, top_y),
                f"GAMBLING LINK SCAN ({clean_pages}/{total_scanned})",
                fill=slate_dark,
                font=font_title,
                anchor="lm",
            )

            bar_top, bar_bot = 56 * S, 98 * S
            draw.rounded_rectangle(
                [rx1, bar_top, rx2, bar_bot],
                radius=10 * S,
                fill=white,
                outline=accent_hi if all_good else border_panel,
                width=int(1.8 * S),
            )

            inner_x1, inner_x2 = rx1 + 9 * S, rx2 - 9 * S
            gap = 3.5 * S
            seg_w = (inner_x2 - inner_x1 - (gap * (total_segments - 1))) / float(total_segments)
            shimmer_pos = ((f_idx - build_steps) * 3.4) if f_idx >= build_steps else -10.0

            for s_idx in range(total_segments):
                sx1 = int(round(inner_x1 + s_idx * (seg_w + gap)))
                sx2 = int(round(sx1 + seg_w))
                if s_idx < cur_segs:
                    dist_sh = abs(s_idx - shimmer_pos)
                    s_color = (
                        _lerp_color(accent, accent_bright, (1.0 - dist_sh / 1.8) * 0.85)
                        if dist_sh <= 1.8
                        else accent
                    )
                else:
                    s_color = inactive_seg
                draw.rounded_rectangle(
                    [sx1, bar_top + 8 * S, sx2, bar_bot - 8 * S],
                    radius=int(2.5 * S),
                    fill=s_color,
                )

            bot_y = 128 * S
            draw.ellipse([rx1 + 3 * S, bot_y - 4 * S, rx1 + 11 * S, bot_y + 4 * S], fill=accent)
            draw.text(
                (rx1 + 19 * S, bot_y),
                "OUTBOUND GAMBLING LINK GUARD",
                fill=slate_muted,
                font=font_sub,
                anchor="lm",
            )

            cb = draw.textbbox((0, 0), status_label, font=font_chip)
            chip_w = (cb[2] - cb[0]) + 26 * S
            chip_x2 = rx2
            chip_x1 = chip_x2 - chip_w
            draw.rounded_rectangle(
                [chip_x1, bot_y - 12 * S, chip_x2, bot_y + 12 * S],
                radius=12 * S,
                fill=chip_bg,
                outline=chip_border,
                width=int(1.6 * S),
            )
            draw.text(
                ((chip_x1 + chip_x2) // 2, bot_y),
                status_label,
                fill=chip_fg,
                font=font_chip,
                anchor="mm",
            )

            out_img = img.resize((OUT_W, OUT_H), resample=_resample_lanczos())
            frames.append(_quantize_clean(out_img, colors=128))
            durations.append(
                1600 if f_idx == total_frames - 1 else (120 if f_idx >= build_steps else 70)
            )

        out = io.BytesIO()
        frames[0].save(
            out,
            format="GIF",
            save_all=True,
            append_images=frames[1:],
            duration=durations,
            loop=0,
            optimize=True,
        )
        return out.getvalue()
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

    def _run_git(args, cwd):
        return subprocess.run(["git"] + args, cwd=cwd, check=True, capture_output=True, text=True)

    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            work_dir = os.path.join(tmpdir, "assets_repo")
            clone_res = subprocess.run(
                [
                    "git",
                    "clone",
                    "--depth",
                    "1",
                    "--branch",
                    branch,
                    "--single-branch",
                    remote_url,
                    work_dir,
                ],
                capture_output=True,
                text=True,
            )
            if clone_res.returncode != 0:
                if os.path.exists(work_dir):
                    shutil.rmtree(work_dir)
                os.makedirs(work_dir, exist_ok=True)
                _run_git(["init"], work_dir)
                _run_git(["checkout", "--orphan", branch], work_dir)
                _run_git(["remote", "add", "origin", remote_url], work_dir)

            _run_git(["config", "user.name", "Watchdog Security Bot"], work_dir)
            _run_git(["config", "user.email", "actions@users.noreply.github.com"], work_dir)

            for filename, payload in assets_dict.items():
                if payload:
                    Path(work_dir, filename).write_bytes(payload)

            ts_now = datetime.now(TH_TZ).strftime("%Y-%m-%d %H:%M:%S %z")
            Path(work_dir, "last_updated_security.txt").write_text(
                f"Security scan updated at {ts_now}\n", encoding="utf-8"
            )

            _run_git(["add", "-A"], work_dir)
            _run_git(["commit", "-m", f"Update Security Watchdog assets ({ts_now})"], work_dir)
            _run_git(["push", "origin", f"HEAD:refs/heads/{branch}"], work_dir)
            sha = _run_git(["rev-parse", "HEAD"], work_dir).stdout.strip()

        urls = {
            filename: f"https://raw.githubusercontent.com/{repo}/{sha}/{filename}"
            for filename, payload in assets_dict.items()
            if payload
        }
        time.sleep(1.5)
        return urls
    except Exception:
        return {}


def build_email_html(
    date_th: str,
    time_th: str,
    total_scanned: int,
    cloaking_checked: int,
    affected_page_count: int,
    findings: list,
    logo_src: str = "",
    hud_gif_src: str = "",
):
    alert_count = len(findings)
    all_good = alert_count == 0
    clean_pages = max(0, total_scanned - affected_page_count)
    clean_pct = round((clean_pages / total_scanned) * 100, 1) if total_scanned > 0 else 100.0

    if all_good:
        pill_bg, pill_border, pill_fg, pill_dot = "#ecfdf5", "#a7f3d0", "#065f46", "#059669"
        pill_text = "ปลอดภัย • ไม่พบลิงก์หรือแบนเนอร์เชื่อมไปเว็บพนัน"
    else:
        pill_bg, pill_border, pill_fg, pill_dot = "#fef2f2", "#fecaca", "#b91c1c", "#e11d48"
        pill_text = f"พบลิงก์/แบนเนอร์เชื่อมไปเว็บพนัน {alert_count} จุด"

    logo_cell_html = ""
    if logo_src:
        logo_cell_html = f"""
          <td width="{LOGO_SIZE_PX + 20}" valign="middle" style="padding-right:16px;">
            <table role="presentation" cellspacing="0" cellpadding="0" style="border-radius:50%; border:2px solid #10b981; background:#ecfdf5; padding:3px;">
              <tr>
                <td>
                  <img src="{html.escape(logo_src, quote=True)}" alt="" width="{LOGO_SIZE_PX}" height="{LOGO_SIZE_PX}"
                       style="display:block; width:{LOGO_SIZE_PX}px; height:{LOGO_SIZE_PX}px; object-fit:cover; border-radius:50%; background:#ffffff;" />
                </td>
              </tr>
            </table>
          </td>
        """

    hud_block = ""
    if hud_gif_src:
        hud_block = f"""
          <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="margin-top:16px;">
            <tr>
              <td align="center">
                <img src="{html.escape(hud_gif_src, quote=True)}" alt="Web Integrity {clean_pct}%" width="590"
                     style="display:block; width:100%; max-width:590px; height:auto; border-radius:18px; border:0;" />
              </td>
            </tr>
          </table>
        """

    if findings:
        cards = []
        for idx, item in enumerate(findings[:MAX_ISSUES_IN_EMAIL], start=1):
            safe_page_url = html.escape(item["page_url"], quote=True)
            repeat_badge = ""
            if item.get("repeat_count", 1) > 1:
                repeat_badge = f"""
                  <span style="display:inline-block; background:#eff6ff; border:1px solid #bfdbfe; color:#1d4ed8; font-size:11px; font-weight:700; padding:3px 10px; border-radius:999px; margin-left:4px;">
                    พบซ้ำ {item['repeat_count']} หน้า
                  </span>
                """

            parent_row = ""
            if item.get("parent_url") and item["parent_url"] != item["page_url"]:
                parent_row = f"""
                  <div><strong style="color:#007a4d;">คลิก/เข้ามาจากหน้า:</strong> {html.escape(item.get("parent_title", ""))}
                  (<a href="{html.escape(item['parent_url'], quote=True)}" target="_blank" style="color:#0284c7;">เปิดหน้าต้นทาง</a>)</div>
                """

            kind_row = (
                f'<div><strong style="color:#be123c;">ลักษณะจุดที่พบ:</strong> {html.escape(item["link_kind"])}</div>'
                if item.get("link_kind")
                else ""
            )
            anchor_row = (
                f'<div><strong style="color:#007a4d;">ข้อความบนลิงก์/แบนเนอร์:</strong> "{html.escape(item["anchor_text"])}"</div>'
                if item.get("anchor_text")
                else ""
            )
            target_row = (
                f'<div style="word-break:break-all;"><strong style="color:#be123c;">ลิงก์ปลายทางที่ชี้ไป:</strong> <a href="{html.escape(item["target_link"], quote=True)}" target="_blank" style="color:#be123c; font-weight:700;">{html.escape(item["target_link"])}</a></div>'
                if item.get("target_link")
                else ""
            )
            line_text = f"บรรทัดที่ ~{item['line_no']} (กด Ctrl+U)" if item.get("line_no") else "ไม่ระบุบรรทัด"

            cards.append(
                f"""
                <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background:#ffffff; border:1px solid #fecdd3; border-left:4px solid #e11d48; border-radius:14px; margin-bottom:15px;">
                  <tr>
                    <td style="padding:17px 18px;">
                      <div style="margin-bottom:8px;">
                        <span style="display:inline-block; background:#fef2f2; border:1px solid #fecaca; color:#be123c; font-size:11px; font-weight:700; padding:3px 10px; border-radius:999px; margin-right:6px;">
                          &#9679; เชื่อมไปเว็บพนัน
                        </span>
                        <span style="display:inline-block; background:#f8fafc; border:1px solid #e2e8f0; color:#334155; font-size:11px; font-weight:700; padding:3px 10px; border-radius:999px;">
                          {html.escape(item["category"])}
                        </span>
                        {repeat_badge}
                      </div>

                      <div style="font-size:15px; font-weight:700; color:#0f172a; line-height:1.45; margin-bottom:10px;">
                        {idx}. หน้า: {html.escape(item["page_title"])}
                      </div>

                      <div style="background:#f7fcf9; border:1px solid #cce9db; border-radius:11px; padding:11px 13px; font-size:12.5px; color:#334155; line-height:1.65; margin-bottom:10px;">
                        {kind_row}
                        {anchor_row}
                        {target_row}
                        <div><strong style="color:#007a4d;">โซน/การแสดงผล:</strong> {html.escape(item["zone"])} &bull; {html.escape(item["visibility"])}</div>
                        {parent_row}
                        <div><strong style="color:#007a4d;">พิกัดโค้ด:</strong> <code style="background:#e6f7ef; color:#065f46; padding:1px 6px; border-radius:5px;">{html.escape(item.get("dom_path", "-"))}</code> &bull; {html.escape(line_text)}</div>
                        <div><strong style="color:#be123c;">เหตุผลที่เข้าข่าย:</strong> {html.escape(item["matched_detail"])}</div>
                        <div style="margin-top:4px; font-family:Consolas,'Courier New',monospace; font-size:11px; color:#64748b; word-break:break-all;">
                          <strong style="color:#334155;">หน้าที่พบลิงก์:</strong> {html.escape(item["page_url"])}
                        </div>
                      </div>

                      <div style="background:#fffbeb; border:1px solid #fde68a; border-radius:10px; padding:9px 12px; font-size:12.5px; color:#78350f; line-height:1.55; margin-bottom:12px;">
                        <div><strong>วิธีหาให้เจอ:</strong> {html.escape(item.get("ctrl_f_hint", ""))}</div>
                        <div style="margin-top:3px;"><strong>การดำเนินการ:</strong> {html.escape(item["action_tip"])}</div>
                      </div>

                      <div>
                        <a href="{safe_page_url}" target="_blank" style="display:inline-block; background:#e11d48; color:#ffffff; text-decoration:none; font-size:13px; font-weight:600; padding:8px 16px; border-radius:9px;">
                          เปิดหน้าเว็บที่พบลิงก์ &#8594;
                        </a>
                      </div>
                    </td>
                  </tr>
                </table>
                """
            )
        body_section = f"""
          <div style="margin-top:22px;">
            <div style="font-size:15px; font-weight:700; color:#9f1239; margin-bottom:12px;">
              รายการลิงก์และแบนเนอร์ที่เชื่อมไปเว็บพนัน ({alert_count} จุด)
            </div>
            {''.join(cards)}
          </div>
        """
    else:
        body_section = f"""
          <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="margin-top:22px; background:#f2fbf7; border:1px solid #a7f3d0; border-radius:16px;">
            <tr>
              <td align="center" style="padding:26px 20px;">
                <div style="width:48px; height:48px; line-height:48px; border-radius:50%; background:#008f5a; color:#ffffff; font-size:22px; font-weight:700; text-align:center; margin:0 auto 12px auto;">
                  &#10003;
                </div>
                <div style="font-size:17px; font-weight:700; color:#065f46; margin-bottom:6px;">
                  ไม่พบลิงก์หรือแบนเนอร์ที่เชื่อมไปเว็บพนัน
                </div>
                <div style="font-size:13.5px; color:#047857; line-height:1.55;">
                  สแกนหน้าเว็บและลิงก์ย่อยภายใต้ <strong>anamai.moph.go.th</strong> รวม {total_scanned} หน้า<br/>
                  (ตรวจปลายทางลิงก์ย่อและทดสอบ Redirect แล้ว {cloaking_checked} หน้า) ไม่พบลิงก์เชื่อมไปเว็บพนันครับ
                </div>
              </td>
            </tr>
          </table>
        """

    return f"""<!DOCTYPE html>
<html lang="th">
<head><meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1.0"></head>
<body style="margin:0; padding:0; background-color:#f2f8f5; font-family:Tahoma,'Segoe UI','Leelawadee UI',Arial,sans-serif; color:#0f172a;">
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background-color:#f2f8f5; padding:26px 12px;">
    <tr>
      <td align="center">
        <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="max-width:650px; background:#ffffff; border-radius:22px; overflow:hidden; border:1px solid #d4e9de;">
          <tr>
            <td style="background-color:#008253; height:7px; line-height:7px; font-size:1px;">&nbsp;</td>
          </tr>
          <tr>
            <td style="background:#ffffff; padding:24px 26px 20px 26px; border-bottom:1px solid #e6f2ec;">
              <table role="presentation" width="100%" cellspacing="0" cellpadding="0">
                <tr>
                  {logo_cell_html}
                  <td valign="middle">
                    <div style="font-size:13px; font-weight:700; color:#007a4d; line-height:1.4;">
                      {html.escape(ORG_FULL_NAME)}
                    </div>
                    <div style="font-size:20px; font-weight:700; color:#0f172a; line-height:1.35; margin-top:2px;">
                      ระบบเฝ้าระวังลิงก์และแบนเนอร์เว็บพนัน
                    </div>
                    <div style="margin-top:9px;">
                      <span style="display:inline-block; background:{pill_bg}; border:1px solid {pill_border}; color:{pill_fg}; font-size:12px; font-weight:700; padding:4px 12px; border-radius:999px;">
                        <span style="color:{pill_dot};">&#9679;</span>&nbsp;{pill_text}
                      </span>
                    </div>
                  </td>
                </tr>
              </table>

              <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="margin-top:16px; background:#f8fcfa; border:1px solid #e2f0e8; border-radius:10px;">
                <tr>
                  <td style="padding:9px 13px; font-size:12.5px; color:#475569; line-height:1.5;">
                    เป้าหมาย: <strong style="color:#065f46;">www.anamai.moph.go.th/th/</strong>
                    &nbsp;&bull;&nbsp;
                    <span>{html.escape(date_th)} เวลา {html.escape(time_th)}</span>
                  </td>
                </tr>
              </table>

              {hud_block}
            </td>
          </tr>

          <tr>
            <td style="padding:22px 26px 26px 26px; background:#ffffff;">
              <table role="presentation" width="100%" cellspacing="0" cellpadding="0">
                <tr>
                  <td width="33.33%" style="padding-right:6px;">
                    <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background:#ffffff; border:1px solid #dcebe3; border-top:3px solid #008f5a; border-radius:14px;">
                      <tr>
                        <td align="center" style="padding:14px 8px;">
                          <div style="font-size:12px; font-weight:600; color:#475569; margin-bottom:4px;">หน้าที่สแกนทั้งหมด</div>
                          <div style="font-family:Consolas,'Segoe UI',monospace; font-size:24px; font-weight:700; color:#0f172a;">{total_scanned}</div>
                          <div style="font-size:11px; color:#64748b; margin-top:3px;">หน้า / ลิงก์ย่อย</div>
                        </td>
                      </tr>
                    </table>
                  </td>
                  <td width="33.33%" style="padding:0 3px;">
                    <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background:#ffffff; border:1px solid #dcebe3; border-top:3px solid #0284c7; border-radius:14px;">
                      <tr>
                        <td align="center" style="padding:14px 8px;">
                          <div style="font-size:12px; font-weight:600; color:#475569; margin-bottom:4px;">ตรวจ Redirect</div>
                          <div style="font-family:Consolas,'Segoe UI',monospace; font-size:24px; font-weight:700; color:#0284c7;">{cloaking_checked}</div>
                          <div style="font-size:11px; color:#64748b; margin-top:3px;">จำลองจาก Google</div>
                        </td>
                      </tr>
                    </table>
                  </td>
                  <td width="33.33%" style="padding-left:6px;">
                    <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background:{'#fff8f8' if alert_count > 0 else '#ffffff'}; border:1px solid {'#fecdd3' if alert_count > 0 else '#dcebe3'}; border-top:3px solid {'#e11d48' if alert_count > 0 else '#008f5a'}; border-radius:14px;">
                      <tr>
                        <td align="center" style="padding:14px 8px;">
                          <div style="font-size:12px; font-weight:600; color:#475569; margin-bottom:4px;">ลิงก์เชื่อมเว็บพนัน</div>
                          <div style="font-family:Consolas,'Segoe UI',monospace; font-size:24px; font-weight:700; color:{'#e11d48' if alert_count > 0 else '#008f5a'};">{alert_count}</div>
                          <div style="font-size:11px; color:{'#e11d48' if alert_count > 0 else '#008f5a'}; margin-top:3px;">{'พบลิงก์ต้องสงสัย' if alert_count > 0 else 'ไม่พบลิงก์พนัน'}</div>
                        </td>
                      </tr>
                    </table>
                  </td>
                </tr>
              </table>

              {body_section}
            </td>
          </tr>

          <tr>
            <td style="background:#f6fbf8; border-top:1px solid #dcebe3; padding:18px 26px; text-align:center;">
              <a href="{html.escape(TARGET_ROOT_URL, quote=True)}" target="_blank" style="display:inline-block; background:#ffffff; border:1px solid #9bd7ba; color:#007a4d; text-decoration:none; font-size:12.5px; font-weight:600; padding:8px 16px; border-radius:9px; margin-bottom:10px;">
                เปิดเว็บไซต์กรมอนามัย (anamai.moph.go.th) &#8599;
              </a>
              <div style="font-size:12px; color:#64748b; line-height:1.6;">
                ระบบเฝ้าระวังลิงก์และแบนเนอร์เว็บพนันอัตโนมัติ (รอบตรวจ 08.00 น. และ 17.00 น.)
              </div>
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>"""


def build_email_plain(date_th: str, time_th: str, total_scanned: int, findings: list):
    lines = [
        f"{ORG_FULL_NAME} — รายงานลิงก์และแบนเนอร์เชื่อมไปเว็บพนัน ({TARGET_ROOT_URL})",
        f"ประจำวันที่ {date_th} เวลา {time_th}",
        f"สแกนทั้งหมด {total_scanned} หน้า | พบลิงก์/แบนเนอร์เชื่อมไปเว็บพนัน {len(findings)} จุด",
        "",
    ]
    if findings:
        for idx, f in enumerate(findings, start=1):
            lines.append(f"{idx}. [{f.get('link_kind') or f['category']}] หน้า: {f['page_title']}")
            lines.append(f"   หน้าที่พบ: {f['page_url']}")
            if f.get("anchor_text"):
                lines.append(f"   ข้อความบนลิงก์/แบนเนอร์: {f['anchor_text']}")
            if f.get("target_link"):
                lines.append(f"   ลิงก์ปลายทาง: {f['target_link']}")
            lines.append(f"   โซน/การแสดงผล: {f.get('zone', '-')} | {f.get('visibility', '-')}")
            lines.append(f"   เหตุผล: {f['matched_detail']}")
            lines.append("")
    else:
        lines.append("ไม่พบลิงก์หรือแบนเนอร์ที่เชื่อมไปเว็บพนัน")
    return "\n".join(lines)


def send_alert_email(subject: str, plain_body: str, html_body: str, inline_assets: dict = None):
    sender = os.environ["GMAIL_SENDER"]
    app_password = os.environ["GMAIL_APP_PASSWORD"]
    receiver = os.environ["GMAIL_RECEIVER"]

    inline_assets = {k: v for k, v in (inline_assets or {}).items() if v}
    if inline_assets:
        msg = MIMEMultipart("related")
        msg["Subject"] = subject
        msg["From"] = sender
        msg["To"] = receiver

        msg_alt = MIMEMultipart("alternative")
        msg_alt.attach(MIMEText(plain_body, "plain", "utf-8"))
        msg_alt.attach(MIMEText(html_body, "html", "utf-8"))
        msg.attach(msg_alt)

        for filename, asset_bytes in inline_assets.items():
            subtype = detect_image_subtype(asset_bytes) or "png"
            cid_id = filename.rsplit(".", 1)[0]
            img_part = MIMEImage(asset_bytes, _subtype=subtype)
            img_part.add_header("Content-ID", f"<{cid_id}>")
            img_part.add_header("X-Attachment-Id", cid_id)
            img_part.add_header("Content-Disposition", "inline", filename=filename)
            msg.attach(img_part)
    else:
        msg = MIMEMultipart("alternative")
        msg["Subject"] = subject
        msg["From"] = sender
        msg["To"] = receiver
        msg.attach(MIMEText(plain_body, "plain", "utf-8"))
        msg.attach(MIMEText(html_body, "html", "utf-8"))

    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=20) as server:
        server.login(sender, app_password)
        server.send_message(msg)


def main():
    session = create_session()
    logo_info = resolve_email_logo(session)

    print(f"[ขั้นที่ 1] เริ่มสแกนลิงก์และแบนเนอร์จาก {TARGET_ROOT_URL} ...", flush=True)
    all_raw_findings = []
    all_raw_findings.extend(check_sitemap_and_robots(session))

    queue = deque(
        [{"url": normalize_url(TARGET_ROOT_URL), "depth": 0, "parent_url": "", "parent_title": "หน้าแรก"}]
    )
    visited = {normalize_url(TARGET_ROOT_URL)}
    scanned_urls = []

    while queue and len(scanned_urls) < MAX_PAGES_TO_SCAN:
        batch = []
        while (
            queue
            and len(batch) < MAX_WORKERS
            and (len(scanned_urls) + len(batch)) < MAX_PAGES_TO_SCAN
        ):
            batch.append(queue.popleft())

        with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
            fut_map = {executor.submit(inspect_single_page, session, item): item for item in batch}
            for fut in as_completed(fut_map):
                item = fut_map[fut]
                res = fut.result()
                scanned_urls.append(item["url"])
                if res["findings"]:
                    all_raw_findings.extend(res["findings"])
                    for f in res["findings"]:
                        print(
                            f"  [!] เจอลิงก์/แบนเนอร์: {f.get('target_link') or f['page_url']} ที่หน้า {f['page_url']}",
                            flush=True,
                        )

                for nxt in res["discovered_links"]:
                    n_url = nxt["url"]
                    if n_url not in visited and (len(visited) < MAX_PAGES_TO_SCAN * 2):
                        visited.add(n_url)
                        queue.append(nxt)

        if POLITE_DELAY_SEC > 0:
            time.sleep(POLITE_DELAY_SEC)

    print(f"สแกนเสร็จสิ้น รวม {len(scanned_urls)} หน้า", flush=True)

    cloaking_targets = scanned_urls[:MAX_CLOAKING_CHECK_PAGES]
    print(f"[ขั้นที่ 2] ตรวจการเด้งไปเว็บอื่นเมื่อเข้าจาก Google จำนวน {len(cloaking_targets)} หน้า ...", flush=True)
    with ThreadPoolExecutor(max_workers=3) as executor:
        fut_cloak = {executor.submit(check_cloaking_and_redirect, u): u for u in cloaking_targets}
        for fut in as_completed(fut_cloak):
            c_findings = fut.result()
            if c_findings:
                all_raw_findings.extend(c_findings)

    print("[ขั้นที่ 3] ตรวจหน้าเว็บย่อยที่ติดคำพนันบนผลการค้นหา ...", flush=True)
    all_raw_findings.extend(check_public_search_index(session))

    affected_urls = {f["page_url"] for f in all_raw_findings}
    grouped_findings = group_and_deduplicate_findings(all_raw_findings)
    alert_count = len(grouped_findings)

    if SEND_EMAIL_ONLY_WHEN_FOUND and alert_count == 0:
        print("ไม่พบลิงก์หรือแบนเนอร์ที่เชื่อมไปเว็บพนัน (ไม่ส่งอีเมล)", flush=True)
        return

    now_th = datetime.now(TH_TZ)
    date_th, time_th = format_thai_datetime(now_th)
    clean_pages = max(0, len(scanned_urls) - len(affected_urls))
    clean_pct = round((clean_pages / len(scanned_urls)) * 100, 1) if scanned_urls else 100.0

    assets_to_publish = {}
    hud_bytes = generate_security_hud_gif(
        clean_pct=clean_pct,
        all_good=(alert_count == 0),
        clean_pages=clean_pages,
        total_scanned=len(scanned_urls),
        alert_count=alert_count,
    )
    if hud_bytes:
        assets_to_publish["security_hud.gif"] = hud_bytes

    logo_filename = logo_info.get("filename", "")
    if logo_info.get("mode") == "bytes" and logo_info.get("bytes") and logo_filename:
        assets_to_publish[logo_filename] = logo_info["bytes"]

    hosted_urls = publish_assets_to_github_branch(assets_to_publish)

    logo_src = hosted_urls.get(logo_filename) or logo_info.get("fallback_url") or (
        f"cid:{logo_filename.rsplit('.', 1)[0]}" if logo_filename in assets_to_publish else ""
    )
    hud_gif_src = hosted_urls.get("security_hud.gif") or (
        "cid:security_hud" if "security_hud.gif" in assets_to_publish else ""
    )

    cid_assets = {
        fname: payload
        for fname, payload in assets_to_publish.items()
        if fname not in hosted_urls
    }

    if alert_count > 0:
        subject = f"[ด่วน! พบ {alert_count} ลิงก์/แบนเนอร์พนัน] กรมอนามัย ({date_th} {time_th})"
    else:
        subject = f"[ปลอดภัย] ไม่พบลิงก์พนัน กรมอนามัย {len(scanned_urls)} หน้า ({date_th} {time_th})"

    plain_body = build_email_plain(date_th, time_th, len(scanned_urls), grouped_findings)
    html_body = build_email_html(
        date_th=date_th,
        time_th=time_th,
        total_scanned=len(scanned_urls),
        cloaking_checked=len(cloaking_targets),
        affected_page_count=len(affected_urls),
        findings=grouped_findings,
        logo_src=logo_src,
        hud_gif_src=hud_gif_src,
    )

    send_alert_email(subject, plain_body, html_body, inline_assets=cid_assets)
    print(f"เสร็จสมบูรณ์! สแกน {len(scanned_urls)} หน้า พบลิงก์/แบนเนอร์ {alert_count} จุด", flush=True)


if __name__ == "__main__":
    main()
