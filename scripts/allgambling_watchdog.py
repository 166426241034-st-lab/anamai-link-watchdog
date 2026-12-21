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
from urllib.parse import quote, unquote, urljoin, urlparse
import xml.etree.ElementTree as ET

import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
import urllib3

try:
    from PIL import Image, ImageDraw, ImageFont

    HAS_PIL = True
except ImportError:
    HAS_PIL = False

# ================== ตั้งค่าหลัก ==================
ORG_FULL_NAME = "กรมอนามัย กระทรวงสาธารณสุข"
MAIN_PORTAL_URL = "https://www.anamai.moph.go.th/th/"

# True = ส่งอีเมลเฉพาะตอนพบจุดต้องสงสัย | False = ส่งรายงานสรุปทุกรอบ (เช่น 08.00 และ 17.00 น.)
SEND_EMAIL_ONLY_WHEN_FOUND = False

# True = ส่ง LINE เฉพาะตอนพบจุดต้องสงสัย | False = ส่ง LINE สรุปทุกรอบ
SEND_LINE_ONLY_WHEN_FOUND = False
MAX_ISSUES_IN_LINE = 10

# ตั้งค่าแบบไม่จำกัดหน้าและไม่จำกัดความลึก (ใส่ None = ไม่จำกัด | หรือใส่ตัวเลขหากต้องการจำกัดภายหลัง)
MAX_CRAWL_DEPTH = None             # None = ไม่จำกัดความลึกการไต่ลิงก์
MAX_PAGES_MAIN_SITE = None         # None = ไม่จำกัดหน้าสำหรับเว็บหลัก www.anamai.moph.go.th
MAX_PAGES_PER_SITE = None          # None = ไม่จำกัดหน้าสำหรับหน่วยงานย่อยทั้ง 42 แห่ง
MAX_CLOAKING_CHECK_PER_SITE = 3    # จำนวนหน้าสุ่มตรวจ Mobile/Google Redirect ต่อเว็บ
MAX_ISSUES_IN_EMAIL = 80

MAX_WORKERS = 10
POLITE_DELAY_SEC = 0.05
REQUEST_TIMEOUT = (5, 10)

# หากบางเว็บไซต์หน่วยงานราชการมีปัญหา SSL Certificate Chain บน Ubuntu Runner ให้เปลี่ยนเป็น True
ALLOW_INSECURE_SSL_FALLBACK = False

# โลโก้ (ใช้ลิงก์เดียวกันทั้งในอีเมลและการ์ดแจ้งเตือน LINE)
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

# ================== รายชื่อเป้าหมายทั้งหมด 43 เว็บไซต์ (เว็บหลัก + 42 หน่วยงานย่อย) ==================
# สามารถเพิ่ม/ลบ หรือใส่ "enabled": False เพื่อปิดชั่วคราว หรือใส่ "max_pages": 300 เพื่อกำหนดโควตาเฉพาะเว็บได้
TARGET_SITES = [
    # --- 1. เว็บหลักกรมอนามัย (1 แห่ง) ---
    {
        "name": "กรมอนามัย (เว็บหลัก)",
        "group": "เว็บหลัก",
        "url": "https://www.anamai.moph.go.th/th/",
        "hosts": ("www.anamai.moph.go.th", "anamai.moph.go.th"),
        "max_pages": MAX_PAGES_MAIN_SITE,
    },
    # --- 2. สำนัก / สำนักงาน ส่วนกลาง (11 แห่ง) ---
    {"name": "สำนักงานเลขานุการกรม", "group": "สำนัก/สำนักงาน", "url": "https://oots.anamai.moph.go.th/th/home"},
    {"name": "สำนักส่งเสริมสุขภาพ", "group": "สำนัก/สำนักงาน", "url": "https://hp.anamai.moph.go.th/th/home"},
    {"name": "สำนักโภชนาการ", "group": "สำนัก/สำนักงาน", "url": "https://nutrition2.anamai.moph.go.th/th/home"},
    {"name": "สำนักทันตสาธารณสุข", "group": "สำนัก/สำนักงาน", "url": "https://dental.anamai.moph.go.th/th"},
    {"name": "สำนักอนามัยสิ่งแวดล้อม", "group": "สำนัก/สำนักงาน", "url": "https://env.anamai.moph.go.th/th"},
    {"name": "สำนักอนามัยการเจริญพันธุ์", "group": "สำนัก/สำนักงาน", "url": "https://rh.anamai.moph.go.th/th"},
    {"name": "สำนักอนามัยผู้สูงอายุ", "group": "สำนัก/สำนักงาน", "url": "https://eh.anamai.moph.go.th/th/home"},
    {"name": "สำนักสุขาภิบาลอาหารและน้ำ", "group": "สำนัก/สำนักงาน", "url": "https://foodsan.anamai.moph.go.th/th/home"},
    {"name": "สำนักคณะกรรมการผู้ทรงคุณวุฒิ", "group": "สำนัก/สำนักงาน", "url": "https://oec.anamai.moph.go.th/th"},
    {"name": "สำนักงานตรวจราชการ", "group": "สำนัก/สำนักงาน", "url": "https://inspection.anamai.moph.go.th/th"},
    {"name": "สำนักงานประสานงานโครงการพระราชดำริฯ", "group": "สำนัก/สำนักงาน", "url": "https://cordp.anamai.moph.go.th"},
    # --- 3. กอง / กลุ่มงาน ส่วนกลาง (13 แห่ง) ---
    {"name": "กองแผนงาน", "group": "กอง/กลุ่มงาน", "url": "https://planning.anamai.moph.go.th/th"},
    {"name": "กองคลัง", "group": "กอง/กลุ่มงาน", "url": "https://finance.anamai.moph.go.th/th"},
    {"name": "กองการเจ้าหน้าที่", "group": "กอง/กลุ่มงาน", "url": "https://person.anamai.moph.go.th/th/home"},
    {"name": "กองกฎหมาย", "group": "กอง/กลุ่มงาน", "url": "https://laws.anamai.moph.go.th/th"},
    {"name": "กองประเมินผลกระทบต่อสุขภาพ", "group": "กอง/กลุ่มงาน", "url": "https://hia.anamai.moph.go.th/th"},
    {"name": "กองส่งเสริมความรอบรู้และสื่อสารสุขภาพ", "group": "กอง/กลุ่มงาน", "url": "https://borc.anamai.moph.go.th/th"},
    {"name": "กองกิจกรรมทางกายเพื่อสุขภาพ", "group": "กอง/กลุ่มงาน", "url": "https://dopah.anamai.moph.go.th/th"},
    {"name": "กองอนามัยฉุกเฉิน", "group": "กอง/กลุ่มงาน", "url": "https://dhem.anamai.moph.go.th"},
    {"name": "กองดิจิทัลเพื่อส่งเสริมสุขภาพ", "group": "กอง/กลุ่มงาน", "url": "https://ict.anamai.moph.go.th/th"},
    {"name": "กองห้องปฏิบัติการสาธารณสุขกรมอนามัย", "group": "กอง/กลุ่มงาน", "url": "https://phld.anamai.moph.go.th/th/search"},
    {"name": "กองนวัตบริการสุขภาวะ", "group": "กอง/กลุ่มงาน", "url": "https://wise.anamai.moph.go.th/th"},
    {"name": "กลุ่มตรวจสอบภายใน", "group": "กอง/กลุ่มงาน", "url": "https://audit.anamai.moph.go.th"},
    {"name": "กลุ่มพัฒนาระบบบริหาร (กพร.)", "group": "กอง/กลุ่มงาน", "url": "https://psdg.anamai.moph.go.th/th"},
    # --- 4. สถาบันและศูนย์เฉพาะทาง (6 แห่ง) ---
    {"name": "สถาบันพัฒนาสุขภาวะเขตเมือง", "group": "สถาบัน/ศูนย์เฉพาะทาง", "url": "https://mwi.anamai.moph.go.th/th/home"},
    {"name": "สถาบันพัฒนาอนามัยเด็กแห่งชาติ", "group": "สถาบัน/ศูนย์เฉพาะทาง", "url": "https://nich.anamai.moph.go.th"},
    {"name": "สถาบันเวชศาสตร์วิถีชีวิต", "group": "สถาบัน/ศูนย์เฉพาะทาง", "url": "https://lmi.anamai.moph.go.th"},
    {"name": "ศูนย์ความร่วมมือระหว่างประเทศ", "group": "สถาบัน/ศูนย์เฉพาะทาง", "url": "https://cic.anamai.moph.go.th/th/home"},
    {"name": "ศูนย์ทันตสาธารณสุขระหว่างประเทศ", "group": "สถาบัน/ศูนย์เฉพาะทาง", "url": "https://icoh.anamai.moph.go.th"},
    {"name": "ศูนย์อนามัยกลุ่มชาติพันธุ์ ชายขอบ และแรงงานข้ามชาติ", "group": "สถาบัน/ศูนย์เฉพาะทาง", "url": "https://hhdc.anamai.moph.go.th"},
    # --- 5. ศูนย์อนามัยที่ 1–12 ส่วนภูมิภาค (12 แห่ง) ---
    {"name": "ศูนย์อนามัยที่ 1 เชียงใหม่", "group": "ศูนย์อนามัยเขต", "url": "https://hpc1.anamai.moph.go.th"},
    {"name": "ศูนย์อนามัยที่ 2 พิษณุโลก", "group": "ศูนย์อนามัยเขต", "url": "https://hpc2.anamai.moph.go.th"},
    {"name": "ศูนย์อนามัยที่ 3 นครสวรรค์", "group": "ศูนย์อนามัยเขต", "url": "https://hpc3.anamai.moph.go.th"},
    {"name": "ศูนย์อนามัยที่ 4 สระบุรี", "group": "ศูนย์อนามัยเขต", "url": "https://hpc4.anamai.moph.go.th"},
    {
        "name": "ศูนย์อนามัยที่ 5 ราชบุรี",
        "group": "ศูนย์อนามัยเขต",
        "url": "https://hpc5.go.th/",
        "hosts": ("hpc5.go.th", "www.hpc5.go.th", "hpc5.anamai.moph.go.th"),
    },
    {"name": "ศูนย์อนามัยที่ 6 ชลบุรี", "group": "ศูนย์อนามัยเขต", "url": "https://hpc6.anamai.moph.go.th"},
    {"name": "ศูนย์อนามัยที่ 7 ขอนแก่น", "group": "ศูนย์อนามัยเขต", "url": "https://hpc7.anamai.moph.go.th"},
    {"name": "ศูนย์อนามัยที่ 8 อุดรธานี", "group": "ศูนย์อนามัยเขต", "url": "https://hpc8.anamai.moph.go.th"},
    {"name": "ศูนย์อนามัยที่ 9 นครราชสีมา", "group": "ศูนย์อนามัยเขต", "url": "https://hpc9.anamai.moph.go.th"},
    {"name": "ศูนย์อนามัยที่ 10 อุบลราชธานี", "group": "ศูนย์อนามัยเขต", "url": "https://hpc10.anamai.moph.go.th"},
    {"name": "ศูนย์อนามัยที่ 11 นครศรีธรรมราช", "group": "ศูนย์อนามัยเขต", "url": "https://hpc11.anamai.moph.go.th"},
    {"name": "ศูนย์อนามัยที่ 12 ยะลา", "group": "ศูนย์อนามัยเขต", "url": "https://hpc12.anamai.moph.go.th"},
]
# =================================================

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
    if ALLOW_INSECURE_SSL_FALLBACK:
        urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
    return session


def format_thai_datetime(dt: datetime):
    thai_year = dt.year + 543
    date_th = f"{dt.day} {THAI_MONTHS[dt.month]} {thai_year}"
    time_th = dt.strftime("%H:%M น.")
    return date_th, time_th


def get_site_allowed_hosts(site: dict) -> tuple:
    hosts = []
    for h in site.get("hosts") or ():
        h_low = h.lower().strip(".")
        if h_low and h_low not in hosts:
            hosts.append(h_low)
    parsed = urlparse(site["url"])
    base_host = (parsed.hostname or "").lower().strip(".")
    if base_host:
        if base_host not in hosts:
            hosts.append(base_host)
        if base_host.startswith("www."):
            bare = base_host[4:]
            if bare and bare not in hosts:
                hosts.append(bare)
        else:
            www_h = f"www.{base_host}"
            if www_h not in hosts:
                hosts.append(www_h)
    return tuple(hosts)


def is_site_url(url: str, allowed_hosts: tuple) -> bool:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower().strip(".")
    return parsed.scheme in ("http", "https") and host in allowed_hosts


def is_safe_domain(hostname: str, extra_safe_hosts: tuple = ()) -> bool:
    host = (hostname or "").lower().strip(".")
    if not host:
        return True
    if host in extra_safe_hosts:
        return True
    if host in SAFE_EXTERNAL_DOMAINS:
        return True
    if any(host.endswith(suf) for suf in SAFE_DOMAIN_SUFFIXES):
        return True
    return False


def is_shortener_domain(hostname: str) -> bool:
    host = (hostname or "").lower().strip(".")
    return any(host == d or host.endswith("." + d) for d in SHORTENER_DOMAINS)


def has_high_risk_tld(hostname: str) -> bool:
    host = (hostname or "").lower().strip(".")
    return any(host.endswith(tld) for tld in HIGH_RISK_TLDS)


def normalize_url(url: str) -> str:
    clean = (url or "").split("#")[0].strip()
    parsed = urlparse(clean)
    if parsed.scheme in ("http", "https") and parsed.hostname:
        host = parsed.hostname.lower()
        if host == "anamai.moph.go.th":
            netloc = "www.anamai.moph.go.th"
            if parsed.port:
                netloc = f"{netloc}:{parsed.port}"
            clean = parsed._replace(netloc=netloc).geturl()
    if clean.endswith("/") and len(urlparse(clean).path) > 1:
        clean = clean.rstrip("/")
    return clean


def is_binary_asset_url(url: str) -> bool:
    path_lower = urlparse(url).path.lower()
    return any(path_lower.endswith(ext) for ext in BINARY_SKIP_EXTENSIONS)


def _session_get_safe(session, url: str, **kwargs):
    try:
        return session.get(url, verify=True, **kwargs)
    except requests.exceptions.SSLError:
        if ALLOW_INSECURE_SSL_FALLBACK:
            return session.get(url, verify=False, **kwargs)
        raise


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


def inspect_external_destination(session, ext_url: str, allowed_hosts: tuple = ()):
    with EXTERNAL_CACHE_LOCK:
        if ext_url in EXTERNAL_DEST_CACHE:
            return EXTERNAL_DEST_CACHE[ext_url]

    result = {
        "is_gambling": False,
        "final_url": ext_url,
        "reason": "",
    }
    try:
        with _session_get_safe(
            session,
            ext_url,
            timeout=(4, 8),
            allow_redirects=True,
            stream=True,
        ) as resp:
            final_url = normalize_url(resp.url)
            final_host = (urlparse(final_url).hostname or "").lower()
            result["final_url"] = final_url

            url_strong, _ = find_gambling_terms(unquote(final_url))
            if has_high_risk_tld(final_host) or url_strong:
                result["is_gambling"] = True
                result["reason"] = f"ปลายทางชี้ไปโดเมนเสี่ยง/เว็บพนัน ({final_url})"
            elif not is_safe_domain(final_host, allowed_hosts):
                ctype = (resp.headers.get("Content-Type") or "").lower()
                if "text/html" in ctype or "xhtml" in ctype or not ctype:
                    chunks = []
                    total = 0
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
                        result["reason"] = (
                            f"ปลายทางเปิดไปหน้าเว็บพนัน ({final_url}) พบคำ: {', '.join(terms[:5])}"
                        )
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
    if any(k in cls_list for k in ("d-none", "hidden", "sr-only", "visually-hidden")):
        return True
    return False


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
        if prev in tag.parents:
            continue
        if prev.name in ("html", "body", "head", "script", "style", "meta", "link", "noscript", "br", "hr", "img"):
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

    hidden_sentence = re.sub(r"\s+", " ", container.get_text(" ", strip=True))[:260]
    raw_snippet = re.sub(r"\s+", " ", str(container))[:360]
    return hidden_sentence, raw_snippet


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

        if name in ("header", "nav") or any(
            k in ident for k in ("header", "navbar", "main-menu", "top-menu", "navigation", "topbar", "menubar")
        ):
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
        part = name
        if el_id:
            part += f"#{el_id}"
        elif el_cls:
            part += "." + ".".join(el_cls)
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
            if pct <= 30:
                band = "ช่วงบนของหน้า"
            elif pct <= 70:
                band = "ช่วงกลางหน้า"
            else:
                band = "ช่วงล่างของหน้า"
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

    vis_desc = (
        "อยู่ในเมนูย่อยด้านบน (คนเข้าเว็บเอาเมาส์ชี้เมนูก็เห็นและกดได้)"
        if is_in_nav_dropdown
        else "แสดงอยู่บนหน้าเว็บปกติ (คนเข้าเว็บเห็นและกดเข้าไปได้ทันที)"
    )
    hint = (
        f'เปิดหน้าเว็บแล้วกด Ctrl+F ค้นหา "{tag_text[:45]}"'
        if tag_text
        else f'เปิดหน้าเว็บแล้วกด Ctrl+U ค้นหา "{raw_needle[:45]}" เพื่อดูตำแหน่งแบนเนอร์/ปุ่ม'
    )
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
    site: dict,
    category: str,
    page_url: str,
    page_title: str,
    parent_url: str,
    parent_title: str,
    matched_detail: str,
    action_tip: str,
    loc: dict,
    link_kind: str = "",
    anchor_text: str = "",
    target_link: str = "",
    dedup_signature: str = "",
):
    is_critical = loc.get("alert_tier") == "CRITICAL"
    clean_page_url = normalize_url(page_url)
    site_name = site["name"]
    sig_prefix = f"{site_name}|"
    base_sig = dedup_signature or f"{loc.get('alert_tier')}|{category}|{target_link}|{anchor_text}"
    full_sig = base_sig if base_sig.startswith(sig_prefix) else f"{sig_prefix}{base_sig}"
    return {
        "site_name": site_name,
        "site_group": site.get("group", ""),
        "site_url": site["url"],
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
        "dedup_signature": full_sig,
        "repeat_count": 1,
        "sample_pages": [clean_page_url],
    }


def inspect_single_page(session, page_info: dict, site: dict, allowed_hosts: tuple):
    url = normalize_url(page_info["url"])
    depth = page_info.get("depth", 0)
    parent_url = normalize_url(page_info.get("parent_url", "")) if page_info.get("parent_url") else ""
    parent_title = page_info.get("parent_title", "")

    req_headers = {}
    if parent_url:
        req_headers["Referer"] = parent_url

    last_error = ""
    for attempt in range(2):
        try:
            with _session_get_safe(
                session,
                url,
                headers=req_headers,
                timeout=REQUEST_TIMEOUT,
                allow_redirects=True,
                stream=True,
            ) as resp:
                status = resp.status_code
                final_url = normalize_url(resp.url)
                content_type = (resp.headers.get("Content-Type") or "").lower()

                if not is_site_url(final_url, allowed_hosts):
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
                            "ok": True,
                            "status": status,
                            "error": "",
                            "title": url,
                            "final_url": final_url,
                            "discovered_links": [],
                            "findings": [
                                make_finding(
                                    site=site,
                                    category="ปุ่ม/ลิงก์ย้ายหน้าเด้งไปเว็บพนันโดยตรง",
                                    page_url=url,
                                    page_title=f"ลิงก์ต้นทาง: {url}",
                                    parent_url=parent_url,
                                    parent_title=parent_title,
                                    matched_detail=f"ปลายทางเด้งไปที่: {final_url}",
                                    action_tip="อันตรายร้ายแรง! คนกดลิงก์นี้จะถูกพาไปเว็บพนันทันที แจ้งไอทีแก้ไขด่วน",
                                    loc=loc,
                                    link_kind="ลิงก์เปลี่ยนเส้นทางอัตโนมัติ",
                                    anchor_text=url,
                                    target_link=final_url,
                                )
                            ],
                        }
                    return {
                        "ok": True,
                        "status": status,
                        "error": "",
                        "title": url,
                        "final_url": final_url,
                        "discovered_links": [],
                        "findings": [],
                    }

                if status >= 400:
                    return {
                        "ok": False if depth == 0 else True,
                        "status": status,
                        "error": f"HTTP {status}",
                        "title": url,
                        "final_url": final_url,
                        "discovered_links": [],
                        "findings": [],
                    }

                if content_type and ("text/html" not in content_type and "xhtml" not in content_type):
                    return {
                        "ok": True,
                        "status": status,
                        "error": "",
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
            discovered_links = []
            seen_hrefs = set()

            clickable_elements = (
                soup.find_all("a", href=True)
                + soup.find_all("button")
                + soup.find_all("area", href=True)
            )

            for el in clickable_elements:
                if el.name in ("a", "area"):
                    raw_href = (el.get("href") or "").strip()
                else:
                    raw_href = (
                        el.get("data-href")
                        or el.get("data-url")
                        or el.get("onclick")
                        or ""
                    ).strip()
                    m_url = re.search(r"https?://[^\s'\"<>()]+", raw_href)
                    raw_href = m_url.group(0) if m_url else ""

                if not raw_href or raw_href.startswith(("#", "javascript:", "mailto:", "tel:")):
                    continue

                full_href = normalize_url(urljoin(final_url, raw_href))
                parsed = urlparse(full_href)
                if parsed.scheme not in ("http", "https") or not parsed.hostname:
                    continue

                host = parsed.hostname.lower()

                if is_site_url(full_href, allowed_hosts):
                    if (
                        (MAX_CRAWL_DEPTH is None or depth < MAX_CRAWL_DEPTH)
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

                link_kind, link_label = classify_button_or_link(el)
                img_el = el.find("img")
                img_src = urljoin(final_url, (img_el.get("src") or "").strip()) if img_el else ""

                check_blob = f"{link_label} {unquote(full_href)} {unquote(img_src)}"
                a_strong, a_ctx = find_gambling_terms(check_blob)

                ext_dest_reason = ""
                resolved_dest = full_href

                if not is_site_url(full_href, allowed_hosts) and not is_binary_asset_url(full_href):
                    if is_shortener_domain(host) or (
                        not is_safe_domain(host, allowed_hosts)
                        and not has_high_risk_tld(host)
                        and not a_strong
                    ):
                        chk = inspect_external_destination(session, full_href, allowed_hosts)
                        resolved_dest = normalize_url(chk["final_url"])
                        if chk["is_gambling"]:
                            ext_dest_reason = chk["reason"]

                is_gambling_target = (
                    bool(a_strong)
                    or len(a_ctx) >= 2
                    or has_high_risk_tld(host)
                    or bool(ext_dest_reason)
                )

                if is_gambling_target:
                    loc = analyze_element_visibility(el, html_text, raw_needle=raw_href)
                    reasons = []
                    if a_strong or a_ctx:
                        reasons.append(
                            f"คำค้นบนปุ่ม/ลิงก์: {', '.join(list(dict.fromkeys(a_strong + a_ctx))[:5])}"
                        )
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

                    findings.append(
                        make_finding(
                            site=site,
                            category="ปุ่ม/ลิงก์ย้ายหน้าชี้ไปยังเว็บพนัน",
                            page_url=final_url,
                            page_title=page_title,
                            parent_url=parent_url,
                            parent_title=parent_title,
                            matched_detail=" | ".join(reasons),
                            action_tip=action_msg,
                            loc=loc,
                            link_kind=link_kind,
                            anchor_text=link_label,
                            target_link=resolved_dest,
                            dedup_signature=f"{loc['alert_tier']}|link|{loc['zone']}|{resolved_dest}|{link_label}",
                        )
                    )

            for el in soup.find_all(["iframe", "embed", "object"]):
                src = (el.get("src") or el.get("data") or "").strip()
                if src:
                    full_src = normalize_url(urljoin(final_url, src))
                    src_host = (urlparse(full_src).hostname or "").lower()
                    s_strong, _ = find_gambling_terms(unquote(full_src))
                    if has_high_risk_tld(src_host) or s_strong:
                        loc = analyze_element_visibility(el, html_text, raw_needle=src)
                        findings.append(
                            make_finding(
                                site=site,
                                category=f"กล่องฝัง ({el.name.upper()}) เชื่อมไปเว็บพนัน",
                                page_url=final_url,
                                page_title=page_title,
                                parent_url=parent_url,
                                parent_title=parent_title,
                                matched_detail=f"ปลายทางที่ฝัง: {full_src}",
                                action_tip="ตรวจสอบและลบโค้ดกล่องฝังที่เชื่อมไปเว็บพนันออก",
                                loc=loc,
                                link_kind=f"กล่องฝังหน้าเว็บ (<{el.name}>)",
                                anchor_text=el.name.upper(),
                                target_link=full_src,
                                dedup_signature=f"{loc['alert_tier']}|embed|{full_src}",
                            )
                        )
                        break

            return {
                "ok": True,
                "status": status,
                "error": "",
                "title": page_title,
                "final_url": final_url,
                "discovered_links": discovered_links,
                "findings": findings,
            }

        except requests.exceptions.SSLError:
            last_error = "SSL Certificate Error"
            break
        except requests.exceptions.ConnectTimeout:
            last_error = "เชื่อมต่อหมดเวลา (Connect Timeout)"
        except requests.exceptions.ReadTimeout:
            last_error = "รอการตอบกลับหมดเวลา (Read Timeout)"
        except requests.exceptions.ConnectionError:
            last_error = "ไม่สามารถเชื่อมต่อเซิร์ฟเวอร์ได้ (DNS/Connection Error)"
        except Exception as exc:
            last_error = str(exc)[:80]

        if attempt == 0:
            time.sleep(0.8)

    return {
        "ok": False,
        "status": "ERROR",
        "error": last_error or "เชื่อมต่อไม่ได้",
        "title": url,
        "final_url": url,
        "discovered_links": [],
        "findings": [],
    }


def check_cloaking_and_redirect(url: str, site: dict, allowed_hosts: tuple):
    findings = []
    clean_u = normalize_url(url)
    try:
        resp = None
        try:
            resp = requests.get(
                clean_u,
                headers=MOBILE_GOOGLE_REF_HEADERS,
                timeout=REQUEST_TIMEOUT,
                allow_redirects=True,
                stream=True,
                verify=True,
            )
        except requests.exceptions.SSLError:
            if ALLOW_INSECURE_SSL_FALLBACK:
                resp = requests.get(
                    clean_u,
                    headers=MOBILE_GOOGLE_REF_HEADERS,
                    timeout=REQUEST_TIMEOUT,
                    allow_redirects=True,
                    stream=True,
                    verify=False,
                )
            else:
                return findings

        with resp:
            final_url = normalize_url(resp.url)
            if not is_site_url(final_url, allowed_hosts):
                final_host = (urlparse(final_url).hostname or "").lower()
                u_strong, _ = find_gambling_terms(unquote(final_url))
                if has_high_risk_tld(final_host) or u_strong or not is_safe_domain(final_host, allowed_hosts):
                    loc = {
                        "alert_tier": "CRITICAL",
                        "tier_label": "อันตรายร้ายแรง (เข้าถึงได้ / คนดูเว็บเจอ)",
                        "zone": "การย้ายหน้าอัตโนมัติเมื่อเข้าจาก Google (มือถือ)",
                        "visibility": "คนค้นหาจาก Google บนมือถือแล้วกดเข้ามาจะถูกเด้งไปเว็บอื่นทันที",
                        "dom_path": "Mobile Google Redirect",
                        "line_no": None,
                        "scroll_pos": "เด้งทันทีเมื่อเปิดหน้า",
                        "landmark": "เกิดทันทีเมื่อกดลิงก์จาก Google บนมือถือ",
                        "hidden_sentence": "",
                        "raw_snippet": "",
                        "ctrl_f_hint": "ลองค้นหาชื่อหน้านี้ใน Google ผ่านมือถือแล้วกดเข้า จะเห็นการเด้งออกไปเว็บอื่น",
                    }
                    findings.append(
                        make_finding(
                            site=site,
                            category="หน้าเว็บเด้งไปเว็บอื่นเมื่อเข้าจาก Google",
                            page_url=clean_u,
                            page_title=f"ทดสอบเข้าจาก Google: {clean_u}",
                            parent_url=site["url"],
                            parent_title="ตรวจการเด้งไปเว็บอื่น",
                            matched_detail=f"ดีดปลายทางไปยัง: {final_url}",
                            action_tip="อันตรายร้ายแรง! คนทั่วไปที่กดมาจาก Google ถูกพาไปเว็บอื่น แจ้งไอทีแก้ไขด่วน",
                            loc=loc,
                            link_kind="ลิงก์เด้งอัตโนมัติ (Mobile/Google)",
                            target_link=final_url,
                            dedup_signature=f"CRITICAL|cloak_redir|{clean_u}|{final_url}",
                        )
                    )
    except Exception:
        pass
    return findings


def check_sitemap_backend(session, site: dict, allowed_hosts: tuple):
    findings = []
    parsed = urlparse(site["url"])
    if not parsed.scheme or not parsed.netloc:
        return findings
    target = f"{parsed.scheme}://{parsed.netloc}/sitemap.xml"
    try:
        resp = _session_get_safe(session, target, timeout=REQUEST_TIMEOUT, allow_redirects=True)
        if resp.status_code == 200 and "<loc>" in resp.text.lower():
            root_xml = ET.fromstring(resp.text[: 1024 * 1024].encode("utf-8", errors="ignore"))
            bad_locs = []
            for loc_el in root_xml.iter():
                if loc_el.tag.lower().endswith("loc") and loc_el.text:
                    loc_url = normalize_url(loc_el.text.strip())
                    if not is_site_url(loc_url, allowed_hosts):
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
                    "dom_path": "sitemap.xml > url > loc",
                    "line_no": None,
                    "scroll_pos": "ไฟล์ระบบหลังบ้าน",
                    "landmark": "อยู่ในไฟล์แผนผังเว็บไซต์ /sitemap.xml",
                    "hidden_sentence": "",
                    "raw_snippet": f"<loc>{bad_locs[0]}</loc>",
                    "ctrl_f_hint": f'เปิด {target} แล้วกด Ctrl+F ค้นหา "{bad_locs[0][:40]}"',
                }
                findings.append(
                    make_finding(
                        site=site,
                        category="พบลิงก์เว็บพนันแทรกในไฟล์ sitemap.xml",
                        page_url=target,
                        page_title="ไฟล์แผนผังเว็บไซต์ (sitemap.xml)",
                        parent_url=site["url"],
                        parent_title="ตรวจไฟล์หลังบ้าน",
                        matched_detail=f"พบลิงก์ต้องสงสัย {len(bad_locs)} รายการ",
                        action_tip="ไม่อันตรายต่อคนเปิดหน้าเว็บปกติ แจ้งฝ่ายไอทีอัปเดตไฟล์ sitemap.xml ตามรอบงาน",
                        loc=loc,
                        link_kind="ลิงก์ในไฟล์ sitemap.xml",
                        target_link=bad_locs[0],
                        dedup_signature=f"BACKEND_ONLY|sitemap|{bad_locs[0]}",
                    )
                )
    except Exception:
        pass
    return findings


def scan_single_site(session, site: dict, site_index: int, total_sites: int):
    start_ts = time.time()
    site_name = site["name"]
    root_url = normalize_url(site["url"])
    allowed_hosts = get_site_allowed_hosts(site)
    raw_max = site.get("max_pages", MAX_PAGES_PER_SITE)
    max_pages = int(raw_max) if raw_max is not None and int(raw_max) > 0 else None
    root_host = (urlparse(root_url).hostname or "").lower()

    limit_text = f"ลิมิต {max_pages:,} หน้า" if max_pages is not None else "ไม่จำกัดหน้า"
    print(
        f"\n[{site_index}/{total_sites}] กำลังสแกน: {site_name} ({root_url}) | {limit_text}",
        flush=True,
    )

    site_raw_findings = []

    # ตรวจหน้าแรกก่อน เพื่อคัดกรองเว็บที่เชื่อมต่อไม่ได้ทันทีโดยไม่เสียเวลา
    first_item = {"url": root_url, "depth": 0, "parent_url": "", "parent_title": "หน้าแรก"}
    first_res = inspect_single_page(session, first_item, site, allowed_hosts)

    if not first_res["ok"] and not first_res["findings"]:
        elapsed = round(time.time() - start_ts, 1)
        err_msg = first_res.get("error") or "เชื่อมต่อไม่ได้"
        print(f"  [x] เชื่อมต่อไม่ได้: {site_name} ({err_msg}) — ข้ามไปหน่วยงานถัดไป ({elapsed}s)", flush=True)
        return {
            "summary": {
                "name": site_name,
                "group": site.get("group", ""),
                "url": root_url,
                "host": root_host,
                "status": "UNREACHABLE",
                "status_note": err_msg,
                "scanned_pages": 0,
                "affected_pages": 0,
                "critical_count": 0,
                "backend_count": 0,
                "elapsed_sec": elapsed,
            },
            "findings": [],
        }

    # ตรวจ sitemap.xml หลังยืนยันว่าเซิร์ฟเวอร์ตอบสนอง
    site_raw_findings.extend(check_sitemap_backend(session, site, allowed_hosts))

    visited = {root_url}
    done_first = normalize_url(first_res.get("final_url") or root_url)
    visited.add(done_first)
    scanned_set = {done_first}
    cloaking_candidates = [done_first]
    last_logged_hundred = 0

    if first_res["findings"]:
        site_raw_findings.extend(first_res["findings"])
        for f in first_res["findings"]:
            print(f"  [!] [{f['alert_tier']}] ปลายทาง: {f.get('target_link')}", flush=True)

    queue = deque()
    for nxt in first_res["discovered_links"]:
        n_url = normalize_url(nxt["url"])
        if n_url not in visited:
            visited.add(n_url)
            nxt["url"] = n_url
            queue.append(nxt)

    while queue and (max_pages is None or len(scanned_set) < max_pages):
        batch = []
        while (
            queue
            and len(batch) < MAX_WORKERS
            and (max_pages is None or (len(scanned_set) + len(batch)) < max_pages)
        ):
            batch.append(queue.popleft())

        with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
            fut_map = {
                executor.submit(inspect_single_page, session, item, site, allowed_hosts): item
                for item in batch
            }
            for fut in as_completed(fut_map):
                item = fut_map[fut]
                res = fut.result()
                done_url = normalize_url(res.get("final_url") or item["url"])
                visited.add(done_url)
                if done_url not in scanned_set:
                    scanned_set.add(done_url)
                    if len(cloaking_candidates) < MAX_CLOAKING_CHECK_PER_SITE:
                        cloaking_candidates.append(done_url)

                if res["findings"]:
                    site_raw_findings.extend(res["findings"])
                    for f in res["findings"]:
                        print(
                            f"  [!] [{f['alert_tier']}] {site_name} -> ปลายทาง: {f.get('target_link')}",
                            flush=True,
                        )

                for nxt in res["discovered_links"]:
                    n_url = normalize_url(nxt["url"])
                    if n_url not in visited and (max_pages is None or len(visited) < max_pages * 2):
                        visited.add(n_url)
                        nxt["url"] = n_url
                        queue.append(nxt)

        if (len(scanned_set) // 100) > last_logged_hundred:
            last_logged_hundred = len(scanned_set) // 100
            print(
                f"  ... {site_name}: สแกนไปแล้ว {len(scanned_set):,} หน้า (คิวรอ {len(queue):,} หน้า)",
                flush=True,
            )

        if POLITE_DELAY_SEC > 0:
            time.sleep(POLITE_DELAY_SEC)

    # ตรวจ Mobile Google Redirect แบบสุ่มต่อเว็บ
    if cloaking_candidates:
        with ThreadPoolExecutor(max_workers=min(3, len(cloaking_candidates))) as executor:
            fut_cloak = {
                executor.submit(check_cloaking_and_redirect, u, site, allowed_hosts): u
                for u in cloaking_candidates
            }
            for fut in as_completed(fut_cloak):
                c_findings = fut.result()
                if c_findings:
                    site_raw_findings.extend(c_findings)

    site_grouped = group_and_deduplicate_findings(site_raw_findings)
    site_crit = sum(1 for f in site_grouped if f["alert_tier"] == "CRITICAL")
    site_back = sum(1 for f in site_grouped if f["alert_tier"] != "CRITICAL")
    site_affected = {
        normalize_url(u)
        for f in site_grouped
        for u in ([f["page_url"]] + f.get("sample_pages", []))
    }

    if site_crit > 0:
        site_status = "CRITICAL"
    elif site_back > 0:
        site_status = "BACKEND_ONLY"
    else:
        site_status = "CLEAN"

    elapsed = round(time.time() - start_ts, 1)
    print(
        f"  [✓] เสร็จสิ้น {site_name}: {len(scanned_set):,} หน้า | อันตรายร้ายแรง: {site_crit} | หลังบ้าน: {site_back} ({elapsed}s)",
        flush=True,
    )

    return {
        "summary": {
            "name": site_name,
            "group": site.get("group", ""),
            "url": root_url,
            "host": root_host,
            "status": site_status,
            "status_note": "",
            "scanned_pages": len(scanned_set),
            "affected_pages": len(site_affected),
            "critical_count": site_crit,
            "backend_count": site_back,
            "elapsed_sec": elapsed,
        },
        "findings": site_grouped,
    }


def group_and_deduplicate_findings(raw_findings: list):
    grouped = {}
    order = []

    for f in raw_findings:
        sig = f.get("dedup_signature") or f"{f.get('site_name', '')}|{f['alert_tier']}|{f['category']}|{f['page_url']}"
        clean_p = normalize_url(f["page_url"])
        f["page_url"] = clean_p

        if sig not in grouped:
            f["sample_pages"] = [clean_p]
            grouped[sig] = f
            order.append(sig)
        else:
            existing = grouped[sig]
            normalized_samples = [normalize_url(u) for u in existing["sample_pages"]]
            existing["sample_pages"] = list(dict.fromkeys(normalized_samples))
            if clean_p not in existing["sample_pages"]:
                existing["repeat_count"] += 1
                if len(existing["sample_pages"]) < 6:
                    existing["sample_pages"].append(clean_p)

    result = [grouped[k] for k in order]
    result.sort(key=lambda x: (x.get("priority", 2), -x.get("repeat_count", 1), x.get("site_name", "")))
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
    critical_count: int,
    backend_count: int,
    clean_sites: int,
    total_sites: int,
    total_scanned: int,
):
    if not (HAS_PIL and ENABLE_ANIMATED_HUD_GIF):
        return None
    try:
        W, H = 590, 170
        S = 2
        OUT_W, OUT_H = int(round(W * 1.28)), int(round(H * 1.28))

        all_good = (critical_count == 0 and backend_count == 0)
        has_critical = critical_count > 0

        white = (255, 255, 255)
        slate_dark = (15, 23, 42)
        slate_muted = (92, 108, 128)
        track_soft = (224, 241, 232)

        if all_good:
            bg_panel, border_panel = (247, 252, 249), (198, 231, 215)
            accent, accent_hi, accent_bright = (0, 143, 90), (52, 211, 153), (167, 243, 208)
            ring_bg, inactive_seg = (234, 252, 244), (226, 241, 233)
            chip_bg, chip_border, chip_fg = (230, 247, 239), (110, 231, 183), (0, 107, 66)
            status_label = "CLEAN & SECURE"
        elif has_critical:
            bg_panel, border_panel = (255, 248, 249), (254, 205, 211)
            accent, accent_hi, accent_bright = (225, 29, 72), (251, 113, 133), (254, 205, 211)
            ring_bg, inactive_seg = (255, 241, 242), (255, 224, 229)
            chip_bg, chip_border, chip_fg = (254, 242, 242), (244, 63, 94), (190, 18, 60)
            status_label = f"{critical_count} CRITICAL FOUND"
        else:
            bg_panel, border_panel = (255, 251, 245), (253, 230, 138)
            accent, accent_hi, accent_bright = (217, 119, 6), (251, 191, 36), (254, 243, 199)
            ring_bg, inactive_seg = (255, 251, 235), (254, 243, 199)
            chip_bg, chip_border, chip_fg = (254, 243, 199), (245, 158, 11), (180, 83, 9)
            status_label = f"{backend_count} HIDDEN / BACKEND"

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
                f"ANAMAI ALL-SITES ({clean_sites}/{total_sites} CLEAN | {total_scanned:,} PAGES)",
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
                "MULTI-SITE ANTI-GAMBLING GUARD",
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


def render_site_summary_table(site_summaries: list) -> str:
    status_order = {"CRITICAL": 0, "BACKEND_ONLY": 1, "UNREACHABLE": 2, "CLEAN": 3}
    ordered = sorted(
        site_summaries,
        key=lambda s: (status_order.get(s["status"], 9), -s["critical_count"], -s["backend_count"], s["name"]),
    )

    rows_html = []
    for idx, s in enumerate(ordered, start=1):
        st = s["status"]
        if st == "CRITICAL":
            st_badge = '<span style="display:inline-block;background:#fef2f2;border:1px solid #fecaca;color:#b91c1c;font-size:11px;font-weight:700;padding:2px 8px;border-radius:999px;">อันตรายร้ายแรง</span>'
            row_bg = "#fff8f8"
        elif st == "BACKEND_ONLY":
            st_badge = '<span style="display:inline-block;background:#fffbeb;border:1px solid #fde68a;color:#b45309;font-size:11px;font-weight:700;padding:2px 8px;border-radius:999px;">ซ่อนในโค้ด</span>'
            row_bg = "#fffdf5"
        elif st == "UNREACHABLE":
            note = html.escape(s.get("status_note", "เข้าไม่ได้")[:38])
            st_badge = f'<span style="display:inline-block;background:#f1f5f9;border:1px solid #cbd5e1;color:#475569;font-size:11px;font-weight:700;padding:2px 8px;border-radius:999px;" title="{note}">เข้าเว็บไม่ได้</span>'
            row_bg = "#f8fafc"
        else:
            st_badge = '<span style="display:inline-block;background:#ecfdf5;border:1px solid #a7f3d0;color:#065f46;font-size:11px;font-weight:700;padding:2px 8px;border-radius:999px;">ปลอดภัย</span>'
            row_bg = "#ffffff" if idx % 2 == 1 else "#f9fcfa"

        safe_u = html.escape(s["url"], quote=True)
        note_line = (
            f'<div style="font-size:10.5px;color:#64748b;margin-top:2px;">{html.escape(s["status_note"])}</div>'
            if s.get("status_note")
            else ""
        )
        rows_html.append(
            f"""
            <tr style="background:{row_bg};">
              <td style="padding:8px 8px;border-bottom:1px solid #e2e8f0;font-size:12px;color:#0f172a;">
                <a href="{safe_u}" target="_blank" style="color:#065f46;font-weight:700;text-decoration:none;">{html.escape(s["name"])}</a>
                <div style="font-size:10.5px;color:#64748b;">{html.escape(s["host"])}</div>
                {note_line}
              </td>
              <td align="center" style="padding:8px 6px;border-bottom:1px solid #e2e8f0;font-size:12px;color:#334155;font-family:Consolas,monospace;">{s["scanned_pages"]:,}</td>
              <td align="center" style="padding:8px 6px;border-bottom:1px solid #e2e8f0;font-size:12px;font-weight:700;color:{'#e11d48' if s['critical_count'] else '#94a3b8'};font-family:Consolas,monospace;">{s["critical_count"]}</td>
              <td align="center" style="padding:8px 6px;border-bottom:1px solid #e2e8f0;font-size:12px;font-weight:700;color:{'#d97706' if s['backend_count'] else '#94a3b8'};font-family:Consolas,monospace;">{s["backend_count"]}</td>
              <td align="center" style="padding:8px 6px;border-bottom:1px solid #e2e8f0;">{st_badge}</td>
            </tr>
            """
        )

    return f"""
    <div style="margin-top:24px;">
      <div style="font-size:15px;font-weight:700;color:#065f46;margin-bottom:10px;">
        &#128203; สรุปผลการตรวจรายหน่วยงาน ({len(site_summaries)} เว็บไซต์)
      </div>
      <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="border:1px solid #dcebe3;border-radius:12px;overflow:hidden;border-collapse:separate;">
        <thead>
          <tr style="background:#006b42;color:#ffffff;font-size:11.5px;">
            <th align="left" style="padding:9px 8px;">หน่วยงาน / โดเมน</th>
            <th align="center" style="padding:9px 6px;width:54px;">หน้า</th>
            <th align="center" style="padding:9px 6px;width:54px;">ร้ายแรง</th>
            <th align="center" style="padding:9px 6px;width:54px;">หลังบ้าน</th>
            <th align="center" style="padding:9px 6px;width:96px;">สถานะ</th>
          </tr>
        </thead>
        <tbody>
          {"".join(rows_html)}
        </tbody>
      </table>
    </div>
    """


def render_finding_card(idx: int, item: dict):
    is_crit = item["alert_tier"] == "CRITICAL"
    card_border = "#fecdd3" if is_crit else "#fde68a"
    card_left = "#e11d48" if is_crit else "#d97706"
    badge_bg = "#fef2f2" if is_crit else "#fffbeb"
    badge_border = "#fecaca" if is_crit else "#fde68a"
    badge_fg = "#be123c" if is_crit else "#b45309"
    btn_bg = "#e11d48" if is_crit else "#d97706"

    safe_page_url = html.escape(item["page_url"], quote=True)
    site_badge = f"""
      <span style="display:inline-block; background:#ecfdf5; border:1px solid #a7f3d0; color:#065f46; font-size:11px; font-weight:700; padding:3px 10px; border-radius:999px; margin-right:6px;">
        {html.escape(item.get("site_name", ORG_FULL_NAME))}
      </span>
    """
    repeat_badge = ""
    if item.get("repeat_count", 1) > 1:
        repeat_badge = f"""
          <span style="display:inline-block; background:#eff6ff; border:1px solid #bfdbfe; color:#1d4ed8; font-size:11px; font-weight:700; padding:3px 10px; border-radius:999px; margin-left:4px;">
            พบซ้ำ {item['repeat_count']} หน้า
          </span>
        """

    sample_pages_row = ""
    if len(item.get("sample_pages", [])) > 1:
        other_links = " | ".join(
            f'<a href="{html.escape(u, quote=True)}" target="_blank" style="color:#0284c7;">{html.escape(u)}</a>'
            for u in item["sample_pages"][1:]
        )
        sample_pages_row = f'<div style="margin-top:4px; word-break:break-all;"><strong style="color:#1d4ed8;">หน้าอื่นที่พบจุดซ้ำ:</strong> {other_links}</div>'

    landmark_row = (
        f'<div><strong style="color:#0f172a;">&#128205; จุดอ้างอิงบนหน้าเว็บ:</strong> {html.escape(item["landmark"])} ({html.escape(item.get("scroll_pos", ""))})</div>'
        if item.get("landmark")
        else ""
    )
    hidden_text_row = (
        f'<div style="margin-top:4px; background:#ffffff; border:1px dashed #cbd5e1; border-radius:6px; padding:6px 8px; color:#475569;">'
        f'<strong style="color:#b45309;">ข้อความก้อนที่แอบซ่อนไว้:</strong> "{html.escape(item["hidden_sentence"])}"</div>'
        if item.get("hidden_sentence")
        else ""
    )
    raw_snippet_row = (
        f'<div style="margin-top:5px;">'
        f'<div style="font-weight:700; color:#065f46; margin-bottom:2px;">ก้อนโค้ด HTML จริงในหลังบ้าน (ให้ไอทีค้นหาลบ):</div>'
        f'<div style="background:#0f172a; color:#f8fafc; font-family:Consolas,\'Courier New\',monospace; font-size:11px; padding:7px 9px; border-radius:7px; word-break:break-all; line-height:1.45;">'
        f'{html.escape(item["raw_snippet"])}</div></div>'
        if item.get("raw_snippet")
        else ""
    )

    kind_row = (
        f'<div><strong style="color:{badge_fg};">ประเภทจุดที่พบ:</strong> {html.escape(item["link_kind"])}</div>'
        if item.get("link_kind")
        else ""
    )
    anchor_row = (
        f'<div><strong style="color:#007a4d;">ข้อความบนปุ่ม/ลิงก์:</strong> "{html.escape(item["anchor_text"])}"</div>'
        if item.get("anchor_text")
        else ""
    )
    target_row = (
        f'<div style="word-break:break-all;"><strong style="color:{badge_fg};">ปลายทางที่ชี้ไป:</strong> <a href="{html.escape(item["target_link"], quote=True)}" target="_blank" style="color:{badge_fg}; font-weight:700;">{html.escape(item["target_link"])}</a></div>'
        if item.get("target_link")
        else ""
    )
    line_text = f"บรรทัดที่ ~{item['line_no']} (กด Ctrl+U)" if item.get("line_no") else "ไม่ระบุบรรทัด"

    return f"""
    <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background:#ffffff; border:1px solid {card_border}; border-left:4px solid {card_left}; border-radius:14px; margin-bottom:14px;">
      <tr>
        <td style="padding:16px 18px;">
          <div style="margin-bottom:8px;">
            {site_badge}
            <span style="display:inline-block; background:{badge_bg}; border:1px solid {badge_border}; color:{badge_fg}; font-size:11px; font-weight:700; padding:3px 10px; border-radius:999px; margin-right:6px;">
              &#9679; {html.escape(item["tier_label"])}
            </span>
            {repeat_badge}
          </div>

          <div style="font-size:15px; font-weight:700; color:#0f172a; line-height:1.45; margin-bottom:10px;">
            {idx}. หน้า: {html.escape(item["page_title"])}
          </div>

          <div style="background:#f8fafc; border:1px solid #e2e8f0; border-radius:11px; padding:11px 13px; font-size:12.5px; color:#334155; line-height:1.65; margin-bottom:10px;">
            {kind_row}
            {anchor_row}
            {target_row}
            {landmark_row}
            <div><strong style="color:#007a4d;">โซนและสถานะ:</strong> {html.escape(item["zone"])} &bull; {html.escape(item["visibility"])}</div>
            <div><strong style="color:#007a4d;">พิกัดโครงสร้าง HTML:</strong> <code style="background:#e6f7ef; color:#065f46; padding:1px 6px; border-radius:5px;">{html.escape(item.get("dom_path", "-"))}</code> &bull; {html.escape(line_text)}</div>
            <div><strong style="color:{badge_fg};">รายละเอียด:</strong> {html.escape(item["matched_detail"])}</div>
            {hidden_text_row}
            {raw_snippet_row}
            <div style="margin-top:5px; font-family:Consolas,'Courier New',monospace; font-size:11px; color:#64748b; word-break:break-all;">
              <strong style="color:#334155;">URL หน้าที่ตรวจ:</strong> {html.escape(item["page_url"])}
            </div>
            {sample_pages_row}
          </div>

          <div style="background:#fffbeb; border:1px solid #fde68a; border-radius:10px; padding:9px 12px; font-size:12.5px; color:#78350f; line-height:1.55; margin-bottom:12px;">
            <div><strong>วิธีเปิดดู / ค้นหาจุดนี้:</strong> {html.escape(item.get("ctrl_f_hint", ""))}</div>
            <div style="margin-top:3px;"><strong>คำแนะนำ:</strong> {html.escape(item["action_tip"])}</div>
          </div>

          <div>
            <a href="{safe_page_url}" target="_blank" style="display:inline-block; background:{btn_bg}; color:#ffffff; text-decoration:none; font-size:13px; font-weight:600; padding:8px 16px; border-radius:9px;">
              เปิดหน้าเว็บนี้ &#8594;
            </a>
          </div>
        </td>
      </tr>
    </table>
    """


def build_email_html(
    date_th: str,
    time_th: str,
    site_summaries: list,
    total_scanned: int,
    affected_page_count: int,
    findings: list,
    logo_src: str = "",
    hud_gif_src: str = "",
):
    crit_items = [f for f in findings if f["alert_tier"] == "CRITICAL"]
    back_items = [f for f in findings if f["alert_tier"] != "CRITICAL"]
    crit_count = len(crit_items)
    back_count = len(back_items)
    all_good = (crit_count == 0 and back_count == 0)

    total_sites = len(site_summaries)
    clean_sites = sum(1 for s in site_summaries if s["status"] == "CLEAN")
    unreachable_sites = sum(1 for s in site_summaries if s["status"] == "UNREACHABLE")
    affected_sites = sum(1 for s in site_summaries if s["status"] in ("CRITICAL", "BACKEND_ONLY"))

    clean_pages = max(0, total_scanned - affected_page_count)
    clean_pct = round((clean_pages / total_scanned) * 100, 1) if total_scanned > 0 else 100.0
    quota_subtext = f"เว็บละ ≤{MAX_PAGES_PER_SITE:,} หน้า" if MAX_PAGES_PER_SITE else "สแกนไม่จำกัดหน้า"

    if all_good:
        pill_bg, pill_border, pill_fg, pill_dot = "#ecfdf5", "#a7f3d0", "#065f46", "#059669"
        pill_text = f"ปลอดภัย • ไม่พบปุ่มหรือลิงก์เชื่อมไปเว็บพนัน ({clean_sites}/{total_sites} เว็บเชื่อมต่อได้)"
    elif crit_count > 0:
        pill_bg, pill_border, pill_fg, pill_dot = "#fef2f2", "#fecaca", "#b91c1c", "#e11d48"
        pill_text = f"อันตรายร้ายแรง {crit_count} จุด • ซ่อน/หลังบ้าน {back_count} จุด (พบปัญหา {affected_sites} หน่วยงาน)"
    else:
        pill_bg, pill_border, pill_fg, pill_dot = "#fffbeb", "#fde68a", "#b45309", "#d97706"
        pill_text = f"พบเว็บพนัน-ไม่อันตราย {back_count} จุด (ซ่อน/หลังบ้าน ใน {affected_sites} หน่วยงาน)"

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

    sections_html = []
    if crit_items:
        crit_cards = "".join(
            render_finding_card(i, item) for i, item in enumerate(crit_items[:MAX_ISSUES_IN_EMAIL], start=1)
        )
        sections_html.append(
            f"""
            <div style="margin-top:22px;">
              <div style="font-size:15.5px; font-weight:700; color:#be123c; margin-bottom:10px;">
                &#128680; แบบที่ 1: อันตรายร้ายแรง — คนทั่วไปเข้าเว็บเห็น / กดเข้าถึงได้ ({crit_count} จุด)
              </div>
              {crit_cards}
            </div>
            """
        )

    if back_items:
        rem_slots = max(1, MAX_ISSUES_IN_EMAIL - len(crit_items))
        back_cards = "".join(
            render_finding_card(i, item) for i, item in enumerate(back_items[:rem_slots], start=1)
        )
        sections_html.append(
            f"""
            <div style="margin-top:22px;">
              <div style="font-size:15.5px; font-weight:700; color:#b45309; margin-bottom:10px;">
                &#8505;&#65039; แบบที่ 2: พบเว็บพนัน-ไม่อันตราย — ซ่อน/พรางตาในโค้ดหลังบ้านเท่านั้น ({back_count} จุด)
              </div>
              {back_cards}
            </div>
            """
        )

    if sections_html:
        findings_section = "".join(sections_html)
    else:
        findings_section = f"""
          <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="margin-top:22px; background:#f2fbf7; border:1px solid #a7f3d0; border-radius:16px;">
            <tr>
              <td align="center" style="padding:26px 20px;">
                <div style="width:48px; height:48px; line-height:48px; border-radius:50%; background:#008f5a; color:#ffffff; font-size:22px; font-weight:700; text-align:center; margin:0 auto 12px auto;">
                  &#10003;
                </div>
                <div style="font-size:17px; font-weight:700; color:#065f46; margin-bottom:6px;">
                  ไม่พบปุ่มกดหรือลิงก์ที่ปลายทางเชื่อมไปเว็บพนัน
                </div>
                <div style="font-size:13.5px; color:#047857; line-height:1.55;">
                  สแกนเว็บไซต์ในสังกัดกรมอนามัยทั้งสิ้น <strong>{total_sites} หน่วยงาน</strong> รวม {total_scanned:,} หน้า<br/>
                  ไม่พบลิงก์เว็บพนันทั้งหน้าบ้านและหลังบ้านครับ
                </div>
              </td>
            </tr>
          </table>
        """

    site_table_html = render_site_summary_table(site_summaries)

    return f"""<!DOCTYPE html>
<html lang="th">
<head><meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1.0"></head>
<body style="margin:0; padding:0; background-color:#f2f8f5; font-family:Tahoma,'Segoe UI','Leelawadee UI',Arial,sans-serif; color:#0f172a;">
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background-color:#f2f8f5; padding:26px 12px;">
    <tr>
      <td align="center">
        <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="max-width:680px; background:#ffffff; border-radius:22px; overflow:hidden; border:1px solid #d4e9de;">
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
                      ระบบตรวจเว็บพนันครบทุกหน่วยงานในสังกัด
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
                    ขอบเขต: <strong style="color:#065f46;">เว็บหลัก + 42 หน่วยงานย่อย ({total_sites} เว็บไซต์ • เชื่อมต่อได้ {total_sites - unreachable_sites} แห่ง)</strong>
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
                  <td width="25%" style="padding-right:5px;">
                    <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background:#ffffff; border:1px solid #dcebe3; border-top:3px solid #008f5a; border-radius:14px;">
                      <tr>
                        <td align="center" style="padding:12px 6px;">
                          <div style="font-size:11.5px; font-weight:600; color:#475569; margin-bottom:4px;">หน่วยงาน</div>
                          <div style="font-family:Consolas,'Segoe UI',monospace; font-size:22px; font-weight:700; color:#0f172a;">{total_sites}</div>
                          <div style="font-size:10.5px; color:#64748b; margin-top:3px;">เข้าไม่ได้ {unreachable_sites}</div>
                        </td>
                      </tr>
                    </table>
                  </td>
                  <td width="25%" style="padding:0 3px;">
                    <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background:#ffffff; border:1px solid #dcebe3; border-top:3px solid #0284c7; border-radius:14px;">
                      <tr>
                        <td align="center" style="padding:12px 6px;">
                          <div style="font-size:11.5px; font-weight:600; color:#475569; margin-bottom:4px;">หน้าที่สแกน</div>
                          <div style="font-family:Consolas,'Segoe UI',monospace; font-size:22px; font-weight:700; color:#0f172a;">{total_scanned:,}</div>
                          <div style="font-size:10.5px; color:#64748b; margin-top:3px;">{quota_subtext}</div>
                        </td>
                      </tr>
                    </table>
                  </td>
                  <td width="25%" style="padding:0 3px;">
                    <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background:{'#fff8f8' if crit_count > 0 else '#ffffff'}; border:1px solid {'#fecdd3' if crit_count > 0 else '#dcebe3'}; border-top:3px solid {'#e11d48' if crit_count > 0 else '#008f5a'}; border-radius:14px;">
                      <tr>
                        <td align="center" style="padding:12px 6px;">
                          <div style="font-size:11.5px; font-weight:600; color:#475569; margin-bottom:4px;">อันตรายร้ายแรง</div>
                          <div style="font-family:Consolas,'Segoe UI',monospace; font-size:22px; font-weight:700; color:{'#e11d48' if crit_count > 0 else '#008f5a'};">{crit_count}</div>
                          <div style="font-size:10.5px; color:{'#e11d48' if crit_count > 0 else '#64748b'}; margin-top:3px;">หน้าเว็บเข้าถึงได้</div>
                        </td>
                      </tr>
                    </table>
                  </td>
                  <td width="25%" style="padding-left:5px;">
                    <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background:{'#fffbeb' if back_count > 0 else '#ffffff'}; border:1px solid {'#fde68a' if back_count > 0 else '#dcebe3'}; border-top:3px solid {'#d97706' if back_count > 0 else '#008f5a'}; border-radius:14px;">
                      <tr>
                        <td align="center" style="padding:12px 6px;">
                          <div style="font-size:11.5px; font-weight:600; color:#475569; margin-bottom:4px;">ซ่อน/หลังบ้าน</div>
                          <div style="font-family:Consolas,'Segoe UI',monospace; font-size:22px; font-weight:700; color:{'#d97706' if back_count > 0 else '#008f5a'};">{back_count}</div>
                          <div style="font-size:10.5px; color:{'#b45309' if back_count > 0 else '#64748b'}; margin-top:3px;">พรางตา/โค้ด</div>
                        </td>
                      </tr>
                    </table>
                  </td>
                </tr>
              </table>

              {findings_section}
              {site_table_html}
            </td>
          </tr>

          <tr>
            <td style="background:#f6fbf8; border-top:1px solid #dcebe3; padding:18px 26px; text-align:center;">
              <a href="{html.escape(MAIN_PORTAL_URL, quote=True)}" target="_blank" style="display:inline-block; background:#ffffff; border:1px solid #9bd7ba; color:#007a4d; text-decoration:none; font-size:12.5px; font-weight:600; padding:8px 16px; border-radius:9px; margin-bottom:10px;">
                เปิดเว็บไซต์กรมอนามัย (www.anamai.moph.go.th) &#8599;
              </a>
              <div style="font-size:12px; color:#64748b; line-height:1.6;">
                ระบบตรวจปุ่มกดและลิงก์ปลายทางเว็บพนันอัตโนมัติ (ครบ {total_sites} เว็บไซต์ในสังกัดกรมอนามัย)
              </div>
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>"""


def build_email_plain(date_th: str, time_th: str, site_summaries: list, total_scanned: int, findings: list):
    crit_items = [f for f in findings if f["alert_tier"] == "CRITICAL"]
    back_items = [f for f in findings if f["alert_tier"] != "CRITICAL"]
    unreachable = [s for s in site_summaries if s["status"] == "UNREACHABLE"]

    lines = [
        f"{ORG_FULL_NAME} — รายงานตรวจเว็บพนันครบทุกหน่วยงาน ({len(site_summaries)} เว็บไซต์)",
        f"ประจำวันที่ {date_th} เวลา {time_th}",
        f"สแกนรวม {total_scanned:,} หน้า | อันตรายร้ายแรง: {len(crit_items)} จุด | ซ่อน/หลังบ้าน: {len(back_items)} จุด | เข้าเว็บไม่ได้: {len(unreachable)} แห่ง",
        "",
    ]
    for idx, f in enumerate(findings, start=1):
        lines.append(f"{idx}. [{f.get('site_name', '')}] [{f['tier_label']}] หน้า: {f['page_title']}")
        lines.append(f"   URL: {f['page_url']}")
        if f.get("landmark"):
            lines.append(f"   จุดอ้างอิงบนหน้าเว็บ: {f['landmark']} ({f.get('scroll_pos', '')})")
        if f.get("target_link"):
            lines.append(f"   ปลายทาง: {f['target_link']}")
        lines.append(f"   สถานะ: {f['visibility']}")
        lines.append("")

    if not findings:
        lines.append("ไม่พบปุ่มกดหรือลิงก์ที่ปลายทางเชื่อมไปเว็บพนันในทุกหน่วยงานที่เชื่อมต่อได้")
        lines.append("")

    if unreachable:
        lines.append("หน่วยงานที่ไม่สามารถเชื่อมต่อได้ในรอบนี้:")
        for s in unreachable:
            lines.append(f" - {s['name']} ({s['url']}): {s.get('status_note', 'เชื่อมต่อไม่ได้')}")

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


def _safe_line_uri(url: str) -> str:
    raw = (url or "").strip()
    parsed = urlparse(raw)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return MAIN_PORTAL_URL
    safe_path = quote(parsed.path, safe="/:@!$&'()*+,;=-._~%")
    safe_query = quote(parsed.query, safe="=&/:@!$&'()*+,;=-._~%")
    rebuilt = parsed._replace(path=safe_path, query=safe_query, fragment="").geturl()
    return rebuilt if len(rebuilt) <= 1000 else MAIN_PORTAL_URL


def build_line_message(
    date_th: str,
    time_th: str,
    site_summaries: list,
    total_scanned: int,
    findings: list,
    logo_url: str = "",
) -> dict:
    crit_items = [f for f in findings if f["alert_tier"] == "CRITICAL"]
    back_items = [f for f in findings if f["alert_tier"] != "CRITICAL"]
    crit_count = len(crit_items)
    back_count = len(back_items)
    all_good = (crit_count == 0 and back_count == 0)

    total_sites = len(site_summaries)
    clean_sites = sum(1 for s in site_summaries if s["status"] == "CLEAN")
    affected_sites = sum(1 for s in site_summaries if s["status"] in ("CRITICAL", "BACKEND_ONLY"))
    unreachable_list = [s for s in site_summaries if s["status"] == "UNREACHABLE"]
    unreachable_sites = len(unreachable_list)

    header_bg = "#006B42"
    body_bg = "#F2FBF7"
    footer_bg = "#E6F7EF"
    border_green = "#B7E4CE"

    if crit_count > 0:
        status_bg, status_border, status_fg = "#FEF2F2", "#FCA5A5", "#991B1B"
        status_title = f"สถานะ: พบความเสี่ยงระดับสูง {crit_count} รายการ ({affected_sites} หน่วยงาน)"
        alt_text = f"[แจ้งเตือนด่วน] พบความเสี่ยงระดับสูง {crit_count} รายการ ใน {affected_sites} หน่วยงาน กรมอนามัย ({date_th} {time_th})"
    elif back_count > 0:
        status_bg, status_border, status_fg = "#FFFBEB", "#FCD34D", "#92400E"
        status_title = f"สถานะ: พบรายการซ่อนในโค้ด {back_count} รายการ ({affected_sites} หน่วยงาน)"
        alt_text = f"[รายงานเฝ้าระวัง] พบรายการซ่อนในโค้ด {back_count} รายการ ใน {affected_sites} หน่วยงาน ({date_th} {time_th})"
    else:
        status_bg, status_border, status_fg = "#DCFCE7", "#86EFAC", "#065F46"
        status_title = f"สถานะ: ปกติทุกหน่วยงานที่เข้าถึงได้ ({clean_sites}/{total_sites} เว็บ)"
        alt_text = f"[รายงานปกติ] ตรวจครบ {total_sites} เว็บไซต์กรมอนามัย รวม {total_scanned:,} หน้า ไม่พบความผิดปกติ ({date_th} {time_th})"

    plain_lines = [
        "รายงานผลการตรวจสอบความปลอดภัยเว็บไซต์ทั้งกรม",
        f"หน่วยงาน: {ORG_FULL_NAME} ({total_sites} เว็บไซต์)",
        f"วันและเวลาตรวจสอบ: {date_th} เวลา {time_th}",
        f"สรุปเว็บไซต์: ปกติ {clean_sites} | พบปัญหา {affected_sites} | เข้าไม่ได้ {unreachable_sites}",
        f"จำนวนหน้าที่ตรวจสอบรวม: {total_scanned:,} หน้า",
        "",
        status_title,
        f"- ความเสี่ยงระดับสูง (แสดงผลหน้าเว็บไซต์): {crit_count} รายการ",
        f"- รายการเฝ้าระวัง (ซ่อนในโค้ด/หลังบ้าน): {back_count} รายการ",
    ]
    if findings:
        plain_lines.append("")
        plain_lines.append(f"รายการที่ตรวจพบ (แสดง {min(len(findings), MAX_ISSUES_IN_LINE)} จาก {len(findings)} รายการ):")
        for idx, item in enumerate(findings[:MAX_ISSUES_IN_LINE], start=1):
            tier_txt = "ความเสี่ยงระดับสูง" if item["alert_tier"] == "CRITICAL" else "เฝ้าระวัง/หลังบ้าน"
            plain_lines.append(
                f"{idx}. [{item.get('site_name', '')}] [{tier_txt}] {(item.get('page_title') or item['page_url'])[:70]}"
            )
            plain_lines.append(f"   หน้าเว็บ: {item['page_url']}")
            if item.get("target_link"):
                plain_lines.append(f"   ปลายทาง: {item['target_link']}")
        if len(findings) > MAX_ISSUES_IN_LINE:
            plain_lines.append(
                f"หมายเหตุ: มีอีก {len(findings) - MAX_ISSUES_IN_LINE} รายการ โปรดตรวจสอบรายละเอียดฉบับเต็มทางอีเมล"
            )
    else:
        plain_lines.append("")
        plain_lines.append(
            "ผลการประเมิน: ไม่พบลิงก์หรือปุ่มเชื่อมโยงที่นำไปสู่เว็บไซต์การพนัน ทั้งหน้าเว็บไซต์และโค้ดหลังบ้าน"
        )

    if unreachable_list:
        plain_lines.append("")
        plain_lines.append(f"เว็บไซต์ที่เชื่อมต่อไม่ได้ ({unreachable_sites} แห่ง):")
        for s in unreachable_list[:8]:
            plain_lines.append(f"- {s['name']} ({s['host']})")

    header_contents = []
    chosen_logo = (logo_url or CUSTOM_LOGO_URL or "").strip()
    line_logo_uri = _safe_line_uri(chosen_logo) if chosen_logo else ""
    if line_logo_uri and line_logo_uri != MAIN_PORTAL_URL:
        header_contents.append(
            {
                "type": "box",
                "layout": "vertical",
                "width": "52px",
                "height": "52px",
                "cornerRadius": "26px",
                "backgroundColor": "#FFFFFF",
                "borderColor": "#A7F3D0",
                "borderWidth": "2px",
                "flex": 0,
                "contents": [
                    {
                        "type": "image",
                        "url": line_logo_uri,
                        "size": "full",
                        "aspectMode": "cover",
                        "aspectRatio": "1:1",
                    }
                ],
            }
        )

    header_contents.append(
        {
            "type": "box",
            "layout": "vertical",
            "flex": 1,
            "justifyContent": "center",
            "contents": [
                {
                    "type": "text",
                    "text": ORG_FULL_NAME,
                    "color": "#A7F3D0",
                    "size": "xs",
                    "weight": "bold",
                    "wrap": True,
                },
                {
                    "type": "text",
                    "text": f"รายงานตรวจเว็บพนันทั้งกรม\n({total_sites} เว็บไซต์ในสังกัด)",
                    "color": "#FFFFFF",
                    "size": "sm",
                    "weight": "bold",
                    "margin": "xs",
                    "wrap": True,
                },
            ],
        }
    )

    def _info_row(label: str, value: str) -> dict:
        return {
            "type": "box",
            "layout": "horizontal",
            "contents": [
                {"type": "text", "text": label or "-", "size": "xs", "color": "#047857", "flex": 4},
                {
                    "type": "text",
                    "text": value or "-",
                    "size": "xs",
                    "color": "#0F172A",
                    "weight": "bold",
                    "align": "end",
                    "flex": 6,
                    "wrap": True,
                },
            ],
        }

    body_contents = [
        {
            "type": "box",
            "layout": "vertical",
            "backgroundColor": status_bg,
            "borderColor": status_border,
            "borderWidth": "1px",
            "cornerRadius": "10px",
            "paddingAll": "11px",
            "contents": [
                {
                    "type": "text",
                    "text": status_title,
                    "color": status_fg,
                    "size": "sm",
                    "weight": "bold",
                    "wrap": True,
                }
            ],
        },
        {
            "type": "box",
            "layout": "vertical",
            "backgroundColor": "#FFFFFF",
            "borderColor": border_green,
            "borderWidth": "1px",
            "cornerRadius": "10px",
            "paddingAll": "12px",
            "spacing": "sm",
            "margin": "md",
            "contents": [
                _info_row("วันและเวลาตรวจ", f"{date_th} {time_th}"),
                _info_row("หน่วยงานทั้งหมด", f"{total_sites} เว็บ (ปกติ {clean_sites} / เข้าไม่ได้ {unreachable_sites})"),
                _info_row("หน้าที่สแกนรวม", f"{total_scanned:,} หน้า"),
            ],
        },
        {
            "type": "box",
            "layout": "horizontal",
            "spacing": "sm",
            "margin": "md",
            "contents": [
                {
                    "type": "box",
                    "layout": "vertical",
                    "flex": 1,
                    "backgroundColor": "#FEF2F2" if crit_count > 0 else "#FFFFFF",
                    "borderColor": "#FCA5A5" if crit_count > 0 else border_green,
                    "borderWidth": "1px",
                    "cornerRadius": "10px",
                    "paddingAll": "10px",
                    "contents": [
                        {
                            "type": "text",
                            "text": "ความเสี่ยงระดับสูง",
                            "size": "xxs",
                            "color": "#991B1B" if crit_count > 0 else "#065F46",
                            "align": "center",
                            "wrap": True,
                        },
                        {
                            "type": "text",
                            "text": f"{crit_count} รายการ",
                            "size": "md",
                            "weight": "bold",
                            "color": "#B91C1C" if crit_count > 0 else "#007A4D",
                            "align": "center",
                            "margin": "xs",
                        },
                    ],
                },
                {
                    "type": "box",
                    "layout": "vertical",
                    "flex": 1,
                    "backgroundColor": "#FFFBEB" if back_count > 0 else "#FFFFFF",
                    "borderColor": "#FCD34D" if back_count > 0 else border_green,
                    "borderWidth": "1px",
                    "cornerRadius": "10px",
                    "paddingAll": "10px",
                    "contents": [
                        {
                            "type": "text",
                            "text": "ซ่อนในโค้ด/หลังบ้าน",
                            "size": "xxs",
                            "color": "#92400E" if back_count > 0 else "#065F46",
                            "align": "center",
                            "wrap": True,
                        },
                        {
                            "type": "text",
                            "text": f"{back_count} รายการ",
                            "size": "md",
                            "weight": "bold",
                            "color": "#B45309" if back_count > 0 else "#007A4D",
                            "align": "center",
                            "margin": "xs",
                        },
                    ],
                },
            ],
        },
    ]

    if all_good:
        body_contents.append(
            {
                "type": "box",
                "layout": "vertical",
                "backgroundColor": "#FFFFFF",
                "borderColor": border_green,
                "borderWidth": "1px",
                "cornerRadius": "10px",
                "paddingAll": "11px",
                "margin": "md",
                "contents": [
                    {
                        "type": "text",
                        "text": f"ไม่พบลิงก์หรือปุ่มเชื่อมโยงที่นำไปสู่เว็บไซต์การพนัน ในทุกหน่วยงานที่เชื่อมต่อได้ ({clean_sites} แห่ง)",
                        "size": "xs",
                        "color": "#065F46",
                        "wrap": True,
                    }
                ],
            }
        )
    else:
        max_flex_items = 5
        body_contents.append(
            {
                "type": "text",
                "text": f"รายการที่พบปัญหา (แสดง {min(len(findings), max_flex_items)} จาก {len(findings)} รายการ)",
                "size": "xs",
                "weight": "bold",
                "color": "#065F46",
                "margin": "lg",
            }
        )
        for idx, item in enumerate(findings[:max_flex_items], start=1):
            is_crit = item["alert_tier"] == "CRITICAL"
            tier_txt = "ความเสี่ยงระดับสูง" if is_crit else "เฝ้าระวัง/หลังบ้าน"
            site_label = item.get("site_name", "")
            title_txt = (item.get("page_title") or item["page_url"] or "-")[:60]
            issue_uri = _safe_line_uri(item["page_url"])

            item_contents = [
                {
                    "type": "text",
                    "text": f"{idx}. [{site_label}]",
                    "size": "xs",
                    "weight": "bold",
                    "color": "#065F46",
                    "wrap": True,
                },
                {
                    "type": "text",
                    "text": f"[{tier_txt}] {title_txt}",
                    "size": "xs",
                    "weight": "bold",
                    "color": "#991B1B" if is_crit else "#92400E",
                    "wrap": True,
                    "margin": "xs",
                },
                {
                    "type": "text",
                    "text": f"หน้าเว็บ: {item['page_url']}",
                    "size": "xxs",
                    "color": "#334155",
                    "wrap": True,
                    "margin": "xs",
                },
            ]
            if item.get("target_link"):
                item_contents.append(
                    {
                        "type": "text",
                        "text": f"ปลายทาง: {item['target_link']}",
                        "size": "xxs",
                        "color": "#B91C1C" if is_crit else "#B45309",
                        "wrap": True,
                        "margin": "xs",
                    }
                )
            item_contents.append(
                {
                    "type": "button",
                    "style": "primary",
                    "color": "#007A4D",
                    "height": "sm",
                    "margin": "sm",
                    "action": {
                        "type": "uri",
                        "label": f"เปิดหน้าเว็บที่พบปัญหา #{idx}",
                        "uri": issue_uri,
                    },
                }
            )

            body_contents.append(
                {
                    "type": "box",
                    "layout": "vertical",
                    "backgroundColor": "#FFFFFF",
                    "borderColor": "#FCA5A5" if is_crit else border_green,
                    "borderWidth": "1px",
                    "cornerRadius": "10px",
                    "paddingAll": "10px",
                    "margin": "sm",
                    "contents": item_contents,
                }
            )

        if len(findings) > max_flex_items:
            body_contents.append(
                {
                    "type": "text",
                    "text": f"มีรายการเพิ่มเติมอีก {len(findings) - max_flex_items} รายการ โปรดตรวจสอบรายละเอียดฉบับเต็มทางอีเมล",
                    "size": "xxs",
                    "color": "#047857",
                    "wrap": True,
                    "margin": "sm",
                }
            )

    if unreachable_list:
        unreach_names = ", ".join(s["name"] for s in unreachable_list[:5])
        more_txt = f" และอีก {unreachable_sites - 5} แห่ง" if unreachable_sites > 5 else ""
        body_contents.append(
            {
                "type": "box",
                "layout": "vertical",
                "backgroundColor": "#F8FAFC",
                "borderColor": "#CBD5E1",
                "borderWidth": "1px",
                "cornerRadius": "10px",
                "paddingAll": "9px",
                "margin": "md",
                "contents": [
                    {
                        "type": "text",
                        "text": f"เว็บที่เชื่อมต่อไม่ได้ ({unreachable_sites} แห่ง): {unreach_names}{more_txt}",
                        "size": "xxs",
                        "color": "#475569",
                        "wrap": True,
                    }
                ],
            }
        )

    footer_contents = [
        {
            "type": "button",
            "style": "primary",
            "color": "#006B42",
            "height": "sm",
            "action": {
                "type": "uri",
                "label": "เปิดเว็บไซต์กรมอนามัย (หน้าหลัก)",
                "uri": MAIN_PORTAL_URL,
            },
        },
        {
            "type": "text",
            "text": f"ระบบเฝ้าระวังอัตโนมัติ • กรมอนามัย ({total_sites} เว็บไซต์)",
            "size": "xxs",
            "color": "#047857",
            "align": "center",
        },
    ]

    flex_message = {
        "type": "flex",
        "altText": alt_text[:390],
        "contents": {
            "type": "bubble",
            "size": "mega",
            "header": {
                "type": "box",
                "layout": "horizontal",
                "spacing": "md",
                "alignItems": "center",
                "backgroundColor": header_bg,
                "paddingAll": "16px",
                "contents": header_contents,
            },
            "body": {
                "type": "box",
                "layout": "vertical",
                "backgroundColor": body_bg,
                "paddingAll": "14px",
                "contents": body_contents,
            },
            "footer": {
                "type": "box",
                "layout": "vertical",
                "spacing": "sm",
                "paddingAll": "12px",
                "backgroundColor": footer_bg,
                "contents": footer_contents,
            },
        },
    }

    return {
        "flex": flex_message,
        "plain": "\n".join(plain_lines)[:4900],
    }


def send_line_alert(message) -> bool:
    token = (os.environ.get("LINE_CHANNEL_ACCESS_TOKEN") or "").strip()
    target_id = (os.environ.get("LINE_TARGET_ID") or "").strip()

    if not token or not target_id:
        print(
            "ข้ามการส่ง LINE: ยังไม่ได้ตั้งค่า LINE_CHANNEL_ACCESS_TOKEN หรือ LINE_TARGET_ID",
            flush=True,
        )
        return False

    url = "https://api.line.me/v2/bot/message/push"
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {token}",
    }

    if isinstance(message, dict) and "flex" in message:
        messages_payload = [message["flex"]]
        fallback_text = message.get("plain", "")
    else:
        messages_payload = [{"type": "text", "text": str(message)[:4900]}]
        fallback_text = ""

    try:
        resp = requests.post(
            url,
            headers=headers,
            json={"to": target_id, "messages": messages_payload},
            timeout=15,
        )
        if resp.status_code == 200:
            print("ส่งแจ้งเตือนเข้า LINE สำเร็จ (HTTP 200)", flush=True)
            return True

        print(f"ส่งการ์ด LINE ไม่สำเร็จ (HTTP {resp.status_code}): {resp.text}", flush=True)
        if fallback_text:
            resp_fb = requests.post(
                url,
                headers=headers,
                json={"to": target_id, "messages": [{"type": "text", "text": fallback_text[:4900]}]},
                timeout=15,
            )
            if resp_fb.status_code == 200:
                print("ส่งแจ้งเตือนเข้า LINE แบบข้อความสำรองสำเร็จ (HTTP 200)", flush=True)
                return True
            print(f"ส่งข้อความสำรอง LINE ไม่สำเร็จ (HTTP {resp_fb.status_code}): {resp_fb.text}", flush=True)
        return False
    except Exception as exc:
        print(f"เกิดข้อผิดพลาดขณะส่ง LINE: {exc}", flush=True)
        return False


def main():
    overall_start = time.time()
    session = create_session()
    logo_info = resolve_email_logo(session)

    active_sites = [s for s in TARGET_SITES if s.get("enabled", True)]
    total_sites = len(active_sites)

    main_quota_txt = f"≤{MAX_PAGES_MAIN_SITE:,} หน้า" if MAX_PAGES_MAIN_SITE else "ไม่จำกัดหน้า"
    sub_quota_txt = f"≤{MAX_PAGES_PER_SITE:,} หน้า" if MAX_PAGES_PER_SITE else "ไม่จำกัดหน้า"
    print(
        f"เริ่มสแกนครบทุกหน่วยงานในสังกัดกรมอนามัย จำนวน {total_sites} เว็บไซต์ "
        f"(เว็บหลัก {main_quota_txt} / หน่วยงานย่อย {sub_quota_txt})",
        flush=True,
    )

    site_summaries = []
    all_findings = []

    for idx, site in enumerate(active_sites, start=1):
        res = scan_single_site(session, site, idx, total_sites)
        site_summaries.append(res["summary"])
        all_findings.extend(res["findings"])

    grouped_findings = group_and_deduplicate_findings(all_findings)
    total_scanned = sum(s["scanned_pages"] for s in site_summaries)
    total_affected_pages = sum(s["affected_pages"] for s in site_summaries)
    clean_sites = sum(1 for s in site_summaries if s["status"] == "CLEAN")
    affected_sites = sum(1 for s in site_summaries if s["status"] in ("CRITICAL", "BACKEND_ONLY"))
    unreachable_sites = sum(1 for s in site_summaries if s["status"] == "UNREACHABLE")

    crit_count = sum(1 for f in grouped_findings if f["alert_tier"] == "CRITICAL")
    back_count = sum(1 for f in grouped_findings if f["alert_tier"] != "CRITICAL")
    total_alerts = len(grouped_findings)

    total_elapsed = round(time.time() - overall_start, 1)
    print(
        f"\nสรุปรวมทั้งกรม ({total_elapsed}s): สแกน {total_sites} เว็บไซต์ "
        f"(ปกติ {clean_sites} | พบปัญหา {affected_sites} | เข้าไม่ได้ {unreachable_sites}) "
        f"รวม {total_scanned:,} หน้า | อันตรายร้ายแรง: {crit_count} | หลังบ้าน: {back_count}",
        flush=True,
    )

    should_send_email = (not SEND_EMAIL_ONLY_WHEN_FOUND) or (total_alerts > 0)
    should_send_line = (not SEND_LINE_ONLY_WHEN_FOUND) or (total_alerts > 0)

    if not should_send_email and not should_send_line:
        print("ไม่พบปุ่มกดหรือลิงก์ที่ปลายทางเชื่อมไปเว็บพนัน (ไม่ส่งอีเมลและไม่ส่ง LINE)", flush=True)
        return

    now_th = datetime.now(TH_TZ)
    date_th, time_th = format_thai_datetime(now_th)

    clean_pages = max(0, total_scanned - total_affected_pages)
    clean_pct = round((clean_pages / total_scanned) * 100, 1) if total_scanned > 0 else 100.0

    assets_to_publish = {}
    if should_send_email:
        hud_bytes = generate_security_hud_gif(
            clean_pct=clean_pct,
            critical_count=crit_count,
            backend_count=back_count,
            clean_sites=clean_sites,
            total_sites=total_sites,
            total_scanned=total_scanned,
        )
        if hud_bytes:
            assets_to_publish["security_hud.gif"] = hud_bytes

    logo_filename = logo_info.get("filename", "")
    if logo_info.get("mode") == "bytes" and logo_info.get("bytes") and logo_filename:
        assets_to_publish[logo_filename] = logo_info["bytes"]

    hosted_urls = publish_assets_to_github_branch(assets_to_publish)
    public_logo_url = hosted_urls.get(logo_filename) or logo_info.get("fallback_url") or ""

    if should_send_line:
        line_msg = build_line_message(
            date_th=date_th,
            time_th=time_th,
            site_summaries=site_summaries,
            total_scanned=total_scanned,
            findings=grouped_findings,
            logo_url=public_logo_url,
        )
        send_line_alert(line_msg)

    if should_send_email:
        logo_src = public_logo_url or (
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

        if crit_count > 0:
            subject = f"[อันตรายร้ายแรง! พบ {crit_count} จุด ใน {affected_sites} หน่วยงาน] กรมอนามัย ({date_th} {time_th})"
        elif back_count > 0:
            subject = f"[พบเว็บพนันซ่อนในโค้ด {back_count} จุด ใน {affected_sites} หน่วยงาน] กรมอนามัย ({date_th} {time_th})"
        else:
            subject = f"[ปลอดภัย] ตรวจครบ {total_sites} เว็บไซต์กรมอนามัย ({total_scanned:,} หน้า) ({date_th} {time_th})"

        plain_body = build_email_plain(date_th, time_th, site_summaries, total_scanned, grouped_findings)
        html_body = build_email_html(
            date_th=date_th,
            time_th=time_th,
            site_summaries=site_summaries,
            total_scanned=total_scanned,
            affected_page_count=total_affected_pages,
            findings=grouped_findings,
            logo_src=logo_src,
            hud_gif_src=hud_gif_src,
        )

        send_alert_email(subject, plain_body, html_body, inline_assets=cid_assets)

    print("ส่งรายงานเสร็จสมบูรณ์!", flush=True)


if __name__ == "__main__":
    main()
