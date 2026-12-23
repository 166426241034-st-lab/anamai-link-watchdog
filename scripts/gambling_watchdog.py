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
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, as_completed, wait
from datetime import datetime, timedelta, timezone
from email.mime.image import MIMEImage
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path
from urllib.parse import parse_qsl, quote, unquote, urlencode, urljoin, urlparse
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

# True = ส่งอีเมลเฉพาะตอนพบจุดต้องสงสัย | False = ส่งรายงานสรุปทุก 08.00 และ 17.00 น.
SEND_EMAIL_ONLY_WHEN_FOUND = False

# True = ส่ง LINE เฉพาะตอนพบจุดต้องสงสัย | False = ส่ง LINE สรุปทุกรอบ (ปรับเป็น False ชั่วคราวตอนทดสอบการ์ดได้)
SEND_LINE_ONLY_WHEN_FOUND = False
MAX_ISSUES_IN_LINE = 10

# ล็อกเฉพาะกรมอนามัยหลัก ตั้งลิมิตสูงสุด 3,000 หน้า
MAX_CRAWL_DEPTH = 6
MAX_PAGES_TO_SCAN = 3000
MAX_CLOAKING_CHECK_PAGES = 25
MAX_ISSUES_IN_EMAIL = 60

# ล็อกจำนวนหน้าให้คงที่ทุกรอบด้วยฐานรายการ URL (urls_baseline.txt)
USE_FIXED_BASELINE = True
BASELINE_FILENAME = "urls_baseline.txt"
# ตั้ง True (หรือ env REFRESH_BASELINE=1) เพื่อเก็บฐาน URL ใหม่ 1 รอบ แล้วปรับกลับเป็น False
REFRESH_BASELINE = os.environ.get("REFRESH_BASELINE", "").strip().lower() in ("1", "true", "yes")
SYNC_BASELINE_WITH_GITHUB_BRANCH = True

MAX_WORKERS = 10
POLITE_DELAY_SEC = 0.05
REQUEST_TIMEOUT = (6, 12)
MAX_RETRIES = 3
RETRYABLE_HTTP_STATUS = (429, 500, 502, 503, 504)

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
_THREAD_LOCAL = threading.local()
_ALL_SESSIONS = []
_SESSIONS_LOCK = threading.Lock()


def compute_integrity_stats(total_scanned: int, affected_page_count: int):
    total = max(0, int(total_scanned or 0))
    affected = max(0, min(total, int(affected_page_count or 0)))
    clean_pages = max(0, total - affected)
    if total == 0:
        return 0, 100.0
    clean_pct = round((clean_pages / total) * 100.0, 1)
    if affected > 0 and clean_pct >= 100.0:
        clean_pct = 99.9
    return clean_pages, clean_pct


def create_session():
    session = requests.Session()
    adapter = HTTPAdapter(pool_connections=MAX_WORKERS * 2, pool_maxsize=MAX_WORKERS * 2)
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    session.headers.update(DESKTOP_HEADERS)
    return session


def get_thread_session():
    if not hasattr(_THREAD_LOCAL, "session"):
        sess = create_session()
        _THREAD_LOCAL.session = sess
        with _SESSIONS_LOCK:
            _ALL_SESSIONS.append(sess)
    return _THREAD_LOCAL.session


def close_thread_sessions():
    with _SESSIONS_LOCK:
        sessions = list(_ALL_SESSIONS)
        _ALL_SESSIONS.clear()
    for sess in sessions:
        try:
            sess.close()
        except Exception:
            pass


def _inspect_page_worker(page_info: dict):
    if POLITE_DELAY_SEC > 0:
        time.sleep(POLITE_DELAY_SEC)
    return inspect_single_page(get_thread_session(), page_info)


def format_thai_datetime(dt: datetime):
    thai_year = dt.year + 543
    date_th = f"{dt.day} {THAI_MONTHS[dt.month]} {thai_year}"
    time_th = dt.strftime("%H:%M น.")
    return date_th, time_th


def is_anamai_main_url(url: str):
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    return parsed.scheme in ("http", "https") and host in ALLOWED_MAIN_HOSTS


def is_safe_domain(hostname: str):
    host = (hostname or "").lower().strip(".")
    if not host:
        return True
    if host in ALLOWED_MAIN_HOSTS:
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
    parsed = urlparse(clean)
    if parsed.scheme in ("http", "https") and parsed.hostname:
        host = parsed.hostname.lower()
        netloc = parsed.netloc
        if host in ALLOWED_MAIN_HOSTS:
            canon_host = "www.anamai.moph.go.th"
            netloc = f"{canon_host}:{parsed.port}" if parsed.port else canon_host
        path = parsed.path
        if path.endswith("/") and len(path) > 1:
            path = path.rstrip("/")
        query = (
            urlencode(sorted(parse_qsl(parsed.query, keep_blank_values=True)), doseq=False)
            if parsed.query
            else ""
        )
        clean = parsed._replace(netloc=netloc, path=path, query=query).geturl()
    return clean


def is_binary_asset_url(url: str):
    path_lower = urlparse(url).path.lower()
    return any(path_lower.endswith(ext) for ext in BINARY_SKIP_EXTENSIONS)


# ================== จัดการฐานรายการหน้าคงที่ ==================
def _parse_baseline_text(raw_text: str):
    seen = set()
    urls = []
    for line in (raw_text or "").splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        norm = normalize_url(s)
        if is_anamai_main_url(norm) and norm not in seen:
            seen.add(norm)
            urls.append(norm)
    return urls


def load_baseline_from_local(filename: str = BASELINE_FILENAME):
    script_dir = Path(__file__).resolve().parent
    repo_root = script_dir.parent
    for root in (script_dir, repo_root, Path.cwd()):
        p = root / filename
        if p.is_file():
            try:
                urls = _parse_baseline_text(p.read_text(encoding="utf-8", errors="ignore"))
                if urls:
                    return urls, str(p)
            except Exception:
                pass
    return [], ""


def save_baseline_to_local(urls: list, filename: str = BASELINE_FILENAME):
    target_path = Path(__file__).resolve().parent / filename
    try:
        target_path.write_text("\n".join(urls) + "\n", encoding="utf-8")
        return str(target_path)
    except Exception as exc:
        print(f"คำเตือน: บันทึกไฟล์ {filename} ในเครื่องไม่สำเร็จ ({type(exc).__name__})", flush=True)
        return ""


def load_baseline_from_github_branch(
    filename: str = BASELINE_FILENAME,
    branch: str = GITHUB_ASSETS_BRANCH,
):
    if not SYNC_BASELINE_WITH_GITHUB_BRANCH:
        return "disabled", []
    token = (os.environ.get("GITHUB_TOKEN") or "").strip()
    repo = (os.environ.get("GITHUB_REPOSITORY") or "").strip()
    if not token or not repo:
        return "disabled", []

    remote_url = f"https://x-access-token:{token}@github.com/{repo}.git"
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
                stderr_low = (clone_res.stderr or "").lower()
                if "not found" in stderr_low or "did not match" in stderr_low:
                    return "missing", []
                print(
                    f"คำเตือน: ดึงฐานรายการจาก branch '{branch}' ไม่สำเร็จ (จะสแกนสดรอบนี้โดยไม่เขียนทับฐานเดิม)",
                    flush=True,
                )
                return "error", []

            p = Path(work_dir, filename)
            if not p.is_file():
                return "missing", []
            urls = _parse_baseline_text(p.read_text(encoding="utf-8", errors="ignore"))
            if not urls:
                return "missing", []
            return "loaded", urls
    except Exception as exc:
        print(
            f"คำเตือน: อ่านฐานรายการจาก branch '{branch}' ผิดพลาด ({type(exc).__name__})",
            flush=True,
        )
        return "error", []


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


def inspect_external_destination(session, ext_url: str):
    with EXTERNAL_CACHE_LOCK:
        if ext_url in EXTERNAL_DEST_CACHE:
            return EXTERNAL_DEST_CACHE[ext_url]

    result = {
        "is_gambling": False,
        "final_url": ext_url,
        "reason": "",
    }
    try:
        with session.get(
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
        "all_pages": [clean_page_url],
    }


def inspect_single_page(session, page_info: dict):
    url = normalize_url(page_info["url"])
    depth = page_info.get("depth", 0)
    parent_url = normalize_url(page_info.get("parent_url", "")) if page_info.get("parent_url") else ""
    parent_title = page_info.get("parent_title", "")

    req_headers = {}
    if parent_url:
        req_headers["Referer"] = parent_url

    for attempt in range(MAX_RETRIES):
        try:
            with session.get(
                url,
                headers=req_headers,
                timeout=REQUEST_TIMEOUT,
                allow_redirects=True,
                stream=True,
            ) as resp:
                status = resp.status_code
                final_url = normalize_url(resp.url)
                content_type = (resp.headers.get("Content-Type") or "").lower()

                if status in RETRYABLE_HTTP_STATUS and attempt < MAX_RETRIES - 1:
                    time.sleep(1.0 * (attempt + 1))
                    continue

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
                            "ok": False,
                            "kind": "external",
                            "status": status,
                            "title": url,
                            "final_url": final_url,
                            "discovered_links": [],
                            "findings": [
                                make_finding(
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
                        "kind": "external",
                        "status": status,
                        "title": url,
                        "final_url": final_url,
                        "discovered_links": [],
                        "findings": [],
                    }

                if status >= 400:
                    return {
                        "ok": False,
                        "kind": "http_error",
                        "status": status,
                        "title": url,
                        "final_url": final_url,
                        "discovered_links": [],
                        "findings": [],
                    }

                if content_type and ("text/html" not in content_type and "xhtml" not in content_type):
                    return {
                        "ok": True,
                        "kind": "non_html",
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

                if is_anamai_main_url(full_href):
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

                link_kind, link_label = classify_button_or_link(el)
                img_el = el.find("img")
                img_src = urljoin(final_url, (img_el.get("src") or "").strip()) if img_el else ""

                check_blob = f"{link_label} {unquote(full_href)} {unquote(img_src)}"
                a_strong, a_ctx = find_gambling_terms(check_blob)

                ext_dest_reason = ""
                resolved_dest = full_href

                if not is_anamai_main_url(full_href) and not is_binary_asset_url(full_href):
                    if is_shortener_domain(host) or (
                        not is_safe_domain(host) and not has_high_risk_tld(host) and not a_strong
                    ):
                        chk = inspect_external_destination(session, full_href)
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
                "kind": "html",
                "status": status,
                "title": page_title,
                "final_url": final_url,
                "discovered_links": discovered_links,
                "findings": findings,
            }

        except Exception as exc:
            if attempt < MAX_RETRIES - 1:
                time.sleep(1.0 * (attempt + 1))
                continue
            return {
                "ok": False,
                "kind": "error",
                "error": f"{type(exc).__name__}: {exc}",
                "status": "ERROR",
                "title": url,
                "final_url": url,
                "discovered_links": [],
                "findings": [],
            }


def check_cloaking_and_redirect(url: str):
    findings = []
    clean_u = normalize_url(url)
    try:
        with requests.get(
            clean_u,
            headers=MOBILE_GOOGLE_REF_HEADERS,
            timeout=REQUEST_TIMEOUT,
            allow_redirects=True,
            stream=True,
        ) as resp:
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
                            category="หน้าเว็บเด้งไปเว็บอื่นเมื่อเข้าจาก Google",
                            page_url=clean_u,
                            page_title=f"ทดสอบเข้าจาก Google: {clean_u}",
                            parent_url=TARGET_ROOT_URL,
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
                        category="พบลิงก์เว็บพนันแทรกในไฟล์ sitemap.xml",
                        page_url=target,
                        page_title="ไฟล์แผนผังเว็บไซต์ (sitemap.xml)",
                        parent_url=TARGET_ROOT_URL,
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


def group_and_deduplicate_findings(raw_findings: list):
    grouped = {}
    order = []

    for f in raw_findings:
        sig = f.get("dedup_signature") or f"{f['alert_tier']}|{f['category']}|{f['page_url']}"
        clean_p = normalize_url(f["page_url"])
        f["page_url"] = clean_p

        if sig not in grouped:
            f["sample_pages"] = [clean_p]
            f["all_pages"] = [clean_p]
            grouped[sig] = f
            order.append(sig)
        else:
            existing = grouped[sig]
            normalized_all = [
                normalize_url(u)
                for u in (existing.get("all_pages") or existing.get("sample_pages") or [])
            ]
            if clean_p not in normalized_all:
                normalized_all.append(clean_p)
            existing["all_pages"] = normalized_all
            existing["repeat_count"] = len(normalized_all)

            normalized_samples = [normalize_url(u) for u in existing.get("sample_pages", [])]
            existing["sample_pages"] = list(dict.fromkeys(normalized_samples))
            if clean_p not in existing["sample_pages"] and len(existing["sample_pages"]) < 6:
                existing["sample_pages"].append(clean_p)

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
    critical_count: int,
    backend_count: int,
    clean_pages: int,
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
        total_frames = 10
        cx, cy = 88 * S, 85 * S

        cur_pct = clean_pct
        cur_segs = target_segments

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
                f"ANAMAI MAIN LINK SCAN ({clean_pages:,}/{total_scanned:,})",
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
            shimmer_pos = float(f_idx * 3.2)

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
                "BUTTON & LINK DESTINATION GUARD",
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
            durations.append(5000 if f_idx == 0 else 220)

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
        if BASELINE_FILENAME in urls:
            print(f"บันทึกฐานรายการ '{BASELINE_FILENAME}' ขึ้น branch '{branch}' สำเร็จ", flush=True)
        time.sleep(1.5)
        return urls
    except Exception as exc:
        print(
            f"คำเตือน: อัปโหลดไฟล์ไปยัง branch '{branch}' ไม่สำเร็จ ({type(exc).__name__})",
            flush=True,
        )
        return {}


def render_finding_card(idx: int, item: dict):
    is_crit = item["alert_tier"] == "CRITICAL"
    card_border = "#fecdd3" if is_crit else "#fde68a"
    card_left = "#e11d48" if is_crit else "#d97706"
    badge_bg = "#fef2f2" if is_crit else "#fffbeb"
    badge_border = "#fecaca" if is_crit else "#fde68a"
    badge_fg = "#be123c" if is_crit else "#b45309"
    btn_bg = "#e11d48" if is_crit else "#d97706"

    safe_page_url = html.escape(item["page_url"], quote=True)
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
    total_scanned: int,
    affected_page_count: int,
    findings: list,
    logo_src: str = "",
    hud_gif_src: str = "",
    clean_pages: int = None,
    clean_pct: float = None,
):
    crit_items = [f for f in findings if f["alert_tier"] == "CRITICAL"]
    back_items = [f for f in findings if f["alert_tier"] != "CRITICAL"]
    crit_count = len(crit_items)
    back_count = len(back_items)
    all_good = (crit_count == 0 and back_count == 0)

    if clean_pages is None or clean_pct is None:
        clean_pages, clean_pct = compute_integrity_stats(total_scanned, affected_page_count)

    if all_good:
        pill_bg, pill_border, pill_fg, pill_dot = "#ecfdf5", "#a7f3d0", "#065f46", "#059669"
        pill_text = "ปลอดภัย • ไม่พบปุ่มหรือลิงก์เชื่อมไปเว็บพนัน"
    elif crit_count > 0:
        pill_bg, pill_border, pill_fg, pill_dot = "#fef2f2", "#fecaca", "#b91c1c", "#e11d48"
        pill_text = f"อันตรายร้ายแรง {crit_count} จุด (เข้าถึงได้) • ซ่อน/หลังบ้าน {back_count} จุด"
    else:
        pill_bg, pill_border, pill_fg, pill_dot = "#fffbeb", "#fde68a", "#b45309", "#d97706"
        pill_text = f"พบเว็บพนัน-ไม่อันตราย {back_count} จุด (ซ่อน/มีเฉพาะหลังบ้าน)"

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
        body_section = "".join(sections_html)
    else:
        body_section = f"""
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
                  สแกนหน้าเว็บและปุ่มกดย้ายหน้าเฉพาะภายใต้ <strong>www.anamai.moph.go.th</strong> รวม {total_scanned:,} หน้า<br/>
                  ไม่พบลิงก์เว็บพนันทั้งหน้าบ้านและหลังบ้านครับ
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
                      ระบบตรวจปุ่มกดและลิงก์ปลายทางเว็บพนัน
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
                    ขอบเขต: <strong style="color:#065f46;">www.anamai.moph.go.th (กรมอนามัยหลักเท่านั้น)</strong>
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
                          <div style="font-size:12px; font-weight:600; color:#475569; margin-bottom:4px;">หน้าที่สแกน</div>
                          <div style="font-family:Consolas,'Segoe UI',monospace; font-size:24px; font-weight:700; color:#0f172a;">{total_scanned:,}</div>
                          <div style="font-size:11px; color:#64748b; margin-top:3px;">ปกติ {clean_pages:,} ({clean_pct:.1f}%)</div>
                        </td>
                      </tr>
                    </table>
                  </td>
                  <td width="33.33%" style="padding:0 3px;">
                    <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background:{'#fff8f8' if crit_count > 0 else '#ffffff'}; border:1px solid {'#fecdd3' if crit_count > 0 else '#dcebe3'}; border-top:3px solid {'#e11d48' if crit_count > 0 else '#008f5a'}; border-radius:14px;">
                      <tr>
                        <td align="center" style="padding:14px 8px;">
                          <div style="font-size:12px; font-weight:600; color:#475569; margin-bottom:4px;">อันตรายร้ายแรง</div>
                          <div style="font-family:Consolas,'Segoe UI',monospace; font-size:24px; font-weight:700; color:{'#e11d48' if crit_count > 0 else '#008f5a'};">{crit_count}</div>
                          <div style="font-size:11px; color:{'#e11d48' if crit_count > 0 else '#64748b'}; margin-top:3px;">เข้าถึงได้/ดูเว็บเจอ</div>
                        </td>
                      </tr>
                    </table>
                  </td>
                  <td width="33.33%" style="padding-left:6px;">
                    <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background:{'#fffbeb' if back_count > 0 else '#ffffff'}; border:1px solid {'#fde68a' if back_count > 0 else '#dcebe3'}; border-top:3px solid {'#d97706' if back_count > 0 else '#008f5a'}; border-radius:14px;">
                      <tr>
                        <td align="center" style="padding:14px 8px;">
                          <div style="font-size:12px; font-weight:600; color:#475569; margin-bottom:4px;">ไม่อันตราย (ซ่อน/โค้ด)</div>
                          <div style="font-family:Consolas,'Segoe UI',monospace; font-size:24px; font-weight:700; color:{'#d97706' if back_count > 0 else '#008f5a'};">{back_count}</div>
                          <div style="font-size:11px; color:{'#b45309' if back_count > 0 else '#64748b'}; margin-top:3px;">พรางตา/หลังบ้าน</div>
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
                เปิดเว็บไซต์กรมอนามัย (www.anamai.moph.go.th) &#8599;
              </a>
              <div style="font-size:12px; color:#64748b; line-height:1.6;">
                ระบบตรวจปุ่มกดและลิงก์ปลายทางเว็บพนันอัตโนมัติ (รอบตรวจ 08.00 น. และ 17.00 น.)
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
    crit_items = [f for f in findings if f["alert_tier"] == "CRITICAL"]
    back_items = [f for f in findings if f["alert_tier"] != "CRITICAL"]
    lines = [
        f"{ORG_FULL_NAME} — รายงานตรวจปุ่มกดและลิงก์ปลายทางเว็บพนัน (www.anamai.moph.go.th)",
        f"ประจำวันที่ {date_th} เวลา {time_th}",
        f"สแกนทั้งหมด {total_scanned:,} หน้า | อันตรายร้ายแรง: {len(crit_items)} จุด | ซ่อน/หลังบ้าน (ไม่อันตราย): {len(back_items)} จุด",
        "",
    ]
    for idx, f in enumerate(findings, start=1):
        lines.append(f"{idx}. [{f['tier_label']}] หน้า: {f['page_title']}")
        lines.append(f"   URL: {f['page_url']}")
        if f.get("landmark"):
            lines.append(f"   จุดอ้างอิงบนหน้าเว็บ: {f['landmark']} ({f.get('scroll_pos', '')})")
        if f.get("target_link"):
            lines.append(f"   ปลายทาง: {f['target_link']}")
        lines.append(f"   สถานะ: {f['visibility']}")
        lines.append("")
    if not findings:
        lines.append("ไม่พบปุ่มกดหรือลิงก์ที่ปลายทางเชื่อมไปเว็บพนัน")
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
        return TARGET_ROOT_URL
    safe_path = quote(parsed.path, safe="/:@!$&'()*+,;=-._~%")
    safe_query = quote(parsed.query, safe="=&/:@!$&'()*+,;=-._~%")
    rebuilt = parsed._replace(path=safe_path, query=safe_query, fragment="").geturl()
    return rebuilt if len(rebuilt) <= 1000 else TARGET_ROOT_URL


def build_line_message(
    date_th: str,
    time_th: str,
    total_scanned: int,
    findings: list,
    logo_url: str = "",
    hud_gif_url: str = "",
    clean_pages: int = None,
    clean_pct: float = None,
) -> dict:
    crit_items = [f for f in findings if f["alert_tier"] == "CRITICAL"]
    back_items = [f for f in findings if f["alert_tier"] != "CRITICAL"]
    crit_count = len(crit_items)
    back_count = len(back_items)
    all_good = (crit_count == 0 and back_count == 0)

    if clean_pages is None or clean_pct is None:
        affected_urls = {
            normalize_url(u)
            for f in findings
            for u in ([f["page_url"]] + (f.get("all_pages") or f.get("sample_pages", [])))
        }
        clean_pages, clean_pct = compute_integrity_stats(total_scanned, len(affected_urls))

    header_bg = "#006B42"
    body_bg = "#F2FBF7"
    footer_bg = "#E6F7EF"
    border_green = "#B7E4CE"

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
        f"จำนวนหน้าที่ตรวจสอบ: {total_scanned:,} หน้า",
        f"Integrity: {clean_pages:,}/{total_scanned:,} หน้า ({clean_pct:.1f}%)",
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
            plain_lines.append(f"{idx}. [{tier_txt}] {(item.get('page_title') or item['page_url'])[:90]}")
            plain_lines.append(f"   หน้าเว็บ: {item['page_url']}")
            if item.get("link_kind") or item.get("anchor_text"):
                plain_lines.append(f"   จุดที่พบ: {item.get('link_kind', '-')} | ข้อความ: {item.get('anchor_text', '-')}")
            if item.get("target_link"):
                plain_lines.append(f"   ปลายทาง: {item['target_link']}")
            if item.get("landmark"):
                plain_lines.append(f"   จุดอ้างอิง: {item['landmark']} ({item.get('scroll_pos', '')})")
            plain_lines.append(f"   โซน/สถานะ: {item.get('zone', '-')} | {item.get('visibility', '-')}")
            if item.get("dom_path") or item.get("line_no"):
                line_txt = f"บรรทัด ~{item['line_no']}" if item.get("line_no") else "ไม่ระบุบรรทัด"
                plain_lines.append(f"   DOM/บรรทัด: {item.get('dom_path', '-')} | {line_txt}")
            if item.get("matched_detail"):
                plain_lines.append(f"   รายละเอียด: {item['matched_detail']}")
            if item.get("repeat_count", 1) > 1:
                plain_lines.append(f"   พบซ้ำ: {item['repeat_count']} หน้า")
            if item.get("action_tip"):
                plain_lines.append(f"   คำแนะนำ: {item['action_tip']}")
        if len(findings) > MAX_ISSUES_IN_LINE:
            plain_lines.append(
                f"หมายเหตุ: มีอีก {len(findings) - MAX_ISSUES_IN_LINE} รายการ โปรดดูฉบับเต็มทางอีเมล"
            )
    else:
        plain_lines.append("")
        plain_lines.append(
            "ผลการประเมิน: ไม่พบลิงก์หรือปุ่มเชื่อมโยงที่นำไปสู่เว็บไซต์การพนัน ทั้งในส่วนแสดงผลหน้าเว็บไซต์และโค้ดระบบหลังบ้าน"
        )

    header_contents = []
    chosen_logo = (logo_url or CUSTOM_LOGO_URL or "").strip()
    line_logo_uri = _safe_line_uri(chosen_logo) if chosen_logo else ""
    if line_logo_uri and line_logo_uri != TARGET_ROOT_URL:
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
                    "text": "รายงานผลการตรวจสอบ\nความปลอดภัยเว็บไซต์",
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

    summary_body = [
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
                _info_row("เว็บไซต์เป้าหมาย", "www.anamai.moph.go.th"),
                _info_row("วันและเวลาตรวจ", f"{date_th} {time_th}"),
                _info_row("จำนวนหน้าที่สแกน", f"{total_scanned:,} หน้า"),
                _info_row("Integrity", f"{clean_pages:,}/{total_scanned:,} ({clean_pct:.1f}%)"),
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
                        {"type": "text", "text": "ความเสี่ยงระดับสูง", "size": "xxs", "color": "#991B1B" if crit_count > 0 else "#065F46", "align": "center", "wrap": True},
                        {"type": "text", "text": f"{crit_count} รายการ", "size": "md", "weight": "bold", "color": "#B91C1C" if crit_count > 0 else "#007A4D", "align": "center", "margin": "xs"},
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
                        {"type": "text", "text": "ซ่อนในโค้ด/หลังบ้าน", "size": "xxs", "color": "#92400E" if back_count > 0 else "#065F46", "align": "center", "wrap": True},
                        {"type": "text", "text": f"{back_count} รายการ", "size": "md", "weight": "bold", "color": "#B45309" if back_count > 0 else "#007A4D", "align": "center", "margin": "xs"},
                    ],
                },
            ],
        },
    ]

    hud_uri = _safe_line_uri(hud_gif_url) if (hud_gif_url or "").strip() else ""
    if hud_uri and hud_uri != TARGET_ROOT_URL:
        summary_body.append(
            {
                "type": "box",
                "layout": "vertical",
                "margin": "md",
                "cornerRadius": "10px",
                "borderColor": border_green,
                "borderWidth": "1px",
                "contents": [
                    {
                        "type": "image",
                        "url": hud_uri,
                        "size": "full",
                        "aspectMode": "fit",
                        "aspectRatio": "590:170",
                    }
                ],
            }
        )

    if all_good:
        summary_body.append(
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
                        "text": "ไม่พบลิงก์หรือปุ่มเชื่อมโยงที่นำไปสู่เว็บไซต์การพนัน ทั้งในส่วนแสดงผลหน้าเว็บไซต์และโค้ดระบบหลังบ้าน",
                        "size": "xs",
                        "color": "#065F46",
                        "wrap": True,
                    }
                ],
            }
        )
        flex_contents = {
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
            "body": {"type": "box", "layout": "vertical", "backgroundColor": body_bg, "paddingAll": "14px", "contents": summary_body},
            "footer": {
                "type": "box",
                "layout": "vertical",
                "spacing": "sm",
                "paddingAll": "12px",
                "backgroundColor": footer_bg,
                "contents": [
                    {"type": "button", "style": "primary", "color": "#006B42", "height": "sm", "action": {"type": "uri", "label": "เปิดเว็บไซต์กรมอนามัย (หน้าหลัก)", "uri": TARGET_ROOT_URL}},
                    {"type": "text", "text": "ระบบเฝ้าระวังและตรวจสอบลิงก์อัตโนมัติ • กรมอนามัย", "size": "xxs", "color": "#047857", "align": "center"},
                ],
            },
        }
    else:
        shown_items = findings[:MAX_ISSUES_IN_LINE]
        bubbles = [
            {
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
                "body": {"type": "box", "layout": "vertical", "backgroundColor": body_bg, "paddingAll": "14px", "contents": summary_body},
                "footer": {
                    "type": "box",
                    "layout": "vertical",
                    "spacing": "sm",
                    "paddingAll": "12px",
                    "backgroundColor": footer_bg,
                    "contents": [
                        {"type": "text", "text": f"ปัดดูรายละเอียด {len(shown_items)} จาก {len(findings)} รายการ →", "size": "xs", "color": "#065F46", "weight": "bold", "align": "center"},
                        {"type": "button", "style": "primary", "color": "#006B42", "height": "sm", "action": {"type": "uri", "label": "เปิดเว็บไซต์กรมอนามัย (หน้าหลัก)", "uri": TARGET_ROOT_URL}},
                    ],
                },
            }
        ]

        for idx, item in enumerate(shown_items, start=1):
            is_crit = item["alert_tier"] == "CRITICAL"
            tier_txt = "ความเสี่ยงระดับสูง" if is_crit else "เฝ้าระวัง/หลังบ้าน"
            title_txt = (item.get("page_title") or item["page_url"] or "-")[:90]
            issue_uri = _safe_line_uri(item["page_url"])
            line_txt = f"บรรทัด ~{item['line_no']}" if item.get("line_no") else "ไม่ระบุบรรทัด"

            detail_rows = [
                {"type": "text", "text": f"{idx}. [{tier_txt}] {title_txt}", "size": "xs", "weight": "bold", "color": "#991B1B" if is_crit else "#92400E", "wrap": True},
                {"type": "text", "text": f"หน้าเว็บ: {item['page_url'][:180]}", "size": "xxs", "color": "#334155", "wrap": True, "margin": "xs"},
            ]
            if item.get("repeat_count", 1) > 1:
                detail_rows.append({"type": "text", "text": f"พบซ้ำ: {item['repeat_count']} หน้า", "size": "xxs", "color": "#1D4ED8", "weight": "bold", "wrap": True, "margin": "xs"})
            if item.get("link_kind") or item.get("anchor_text"):
                detail_rows.append({"type": "text", "text": f"จุดที่พบ: {item.get('link_kind', '-')} | \"{str(item.get('anchor_text', '-'))[:60]}\"", "size": "xxs", "color": "#0F172A", "wrap": True, "margin": "xs"})
            if item.get("target_link"):
                detail_rows.append({"type": "text", "text": f"ปลายทาง: {item['target_link'][:180]}", "size": "xxs", "color": "#B91C1C" if is_crit else "#B45309", "wrap": True, "margin": "xs"})
            if item.get("landmark"):
                detail_rows.append({"type": "text", "text": f"จุดอ้างอิง: {item['landmark'][:110]} ({item.get('scroll_pos', '')})", "size": "xxs", "color": "#334155", "wrap": True, "margin": "xs"})
            detail_rows.append({"type": "text", "text": f"โซน/สถานะ: {item.get('zone', '-')} • {item.get('visibility', '-')[:90]}", "size": "xxs", "color": "#047857", "wrap": True, "margin": "xs"})
            detail_rows.append({"type": "text", "text": f"DOM/บรรทัด: {str(item.get('dom_path', '-'))[:70]} • {line_txt}", "size": "xxs", "color": "#475569", "wrap": True, "margin": "xs"})
            if item.get("matched_detail"):
                detail_rows.append({"type": "text", "text": f"รายละเอียด: {item['matched_detail'][:160]}", "size": "xxs", "color": "#0F172A", "wrap": True, "margin": "xs"})
            if item.get("action_tip"):
                detail_rows.append({"type": "box", "layout": "vertical", "backgroundColor": "#FFFBEB", "borderColor": "#FDE68A", "borderWidth": "1px", "cornerRadius": "8px", "paddingAll": "8px", "margin": "sm", "contents": [{"type": "text", "text": f"คำแนะนำ: {item['action_tip'][:150]}", "size": "xxs", "color": "#78350F", "wrap": True}]})

            bubbles.append(
                {
                    "type": "bubble",
                    "size": "mega",
                    "header": {
                        "type": "box",
                        "layout": "horizontal",
                        "backgroundColor": "#B91C1C" if is_crit else "#B45309",
                        "paddingAll": "12px",
                        "contents": [{"type": "text", "text": f"รายละเอียดจุดที่ #{idx} / {len(shown_items)}", "color": "#FFFFFF", "size": "xs", "weight": "bold"}],
                    },
                    "body": {
                        "type": "box",
                        "layout": "vertical",
                        "backgroundColor": "#FFFFFF",
                        "paddingAll": "13px",
                        "contents": [{"type": "box", "layout": "vertical", "contents": detail_rows}],
                    },
                    "footer": {
                        "type": "box",
                        "layout": "vertical",
                        "paddingAll": "10px",
                        "backgroundColor": footer_bg,
                        "contents": [{"type": "button", "style": "primary", "color": "#007A4D", "height": "sm", "action": {"type": "uri", "label": f"เปิดหน้าเว็บที่พบปัญหา #{idx}", "uri": issue_uri}}],
                    },
                }
            )

        flex_contents = {"type": "carousel", "contents": bubbles[:12]}

    flex_message = {"type": "flex", "altText": alt_text[:390], "contents": flex_contents}
    return {"flex": flex_message, "plain": "\n".join(plain_lines)[:4900]}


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
    session = create_session()
    logo_info = resolve_email_logo(session)

    baseline_urls = []
    baseline_source = ""
    use_baseline_now = False
    need_save_baseline = False

    if USE_FIXED_BASELINE:
        if REFRESH_BASELINE:
            print(
                f"[โหมดฐานคงที่] เปิด REFRESH_BASELINE=True — จะสแกนสดรอบนี้เพื่อสร้างไฟล์ '{BASELINE_FILENAME}' ชุดใหม่",
                flush=True,
            )
            need_save_baseline = True
        else:
            local_urls, local_path = load_baseline_from_local(BASELINE_FILENAME)
            if local_urls:
                baseline_urls = local_urls
                baseline_source = f"ไฟล์ในเครื่อง ({local_path})"
                use_baseline_now = True
            else:
                gh_status, gh_urls = load_baseline_from_github_branch(
                    BASELINE_FILENAME, GITHUB_ASSETS_BRANCH
                )
                if gh_status == "loaded" and gh_urls:
                    baseline_urls = gh_urls
                    baseline_source = f"GitHub branch '{GITHUB_ASSETS_BRANCH}/{BASELINE_FILENAME}'"
                    use_baseline_now = True
                elif gh_status in ("missing", "disabled"):
                    print(
                        f"[โหมดฐานคงที่] ยังไม่พบ '{BASELINE_FILENAME}' — จะสแกนสดรอบนี้แล้วบันทึกเป็นฐานถาวร",
                        flush=True,
                    )
                    need_save_baseline = True

    all_raw_findings = []
    all_raw_findings.extend(check_sitemap_backend(session))

    affected_urls_direct = set()
    scanned_urls = []
    scanned_set = set()
    stats = {
        "ok_html": 0,
        "http_4xx": 0,
        "http_5xx_429": 0,
        "error": 0,
        "non_html": 0,
        "external": 0,
        "dup_final_url": 0,
    }
    logged_errors = 0
    last_milestone = 0

    try:
        with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
            if use_baseline_now:
                print(
                    f"[ขั้นที่ 1] สแกนตามฐานรายการคงที่ ({baseline_source}) รวม {len(baseline_urls):,} หน้า ...",
                    flush=True,
                )
                baseline_items = [
                    {
                        "url": u,
                        "depth": MAX_CRAWL_DEPTH,
                        "parent_url": "",
                        "parent_title": "ฐานรายการคงที่",
                    }
                    for u in baseline_urls
                ]
                item_iter = iter(baseline_items)
                in_flight = {}
                completed_count = 0

                def _submit_baseline():
                    try:
                        item = next(item_iter)
                    except StopIteration:
                        return False
                    fut = executor.submit(_inspect_page_worker, item)
                    in_flight[fut] = item
                    return True

                for _ in range(min(MAX_WORKERS, len(baseline_items))):
                    if not _submit_baseline():
                        break

                while in_flight:
                    done_futs, _ = wait(list(in_flight.keys()), return_when=FIRST_COMPLETED)
                    for fut in done_futs:
                        item = in_flight.pop(fut)
                        res = fut.result()
                        completed_count += 1

                        done_url = normalize_url(res.get("final_url") or item["url"])
                        if done_url != item["url"]:
                            stats["dup_final_url"] += 1

                        st = res.get("status")
                        kind = res.get("kind")
                        if kind == "external":
                            stats["external"] += 1
                        elif kind == "non_html":
                            stats["non_html"] += 1
                        elif st == "ERROR":
                            stats["error"] += 1
                            if logged_errors < 20:
                                logged_errors += 1
                                print(f"  [ERR] {item['url']} -> {res.get('error', '')}", flush=True)
                        elif isinstance(st, int) and (st == 429 or st >= 500):
                            stats["http_5xx_429"] += 1
                            if logged_errors < 20:
                                logged_errors += 1
                                print(f"  [HTTP {st}] {item['url']}", flush=True)
                        elif isinstance(st, int) and st >= 400:
                            stats["http_4xx"] += 1
                        else:
                            stats["ok_html"] += 1

                        if res["findings"]:
                            affected_urls_direct.add(item["url"])
                            all_raw_findings.extend(res["findings"])
                            for f in res["findings"]:
                                print(
                                    f"  [!] [{f['alert_tier']}] ปลายทาง: {f.get('target_link')} | พิกัด: {f.get('landmark')}",
                                    flush=True,
                                )

                        milestone = completed_count // 250
                        if milestone > last_milestone:
                            last_milestone = milestone
                            print(
                                f"  ... สแกนไปแล้ว {completed_count:,} / {len(baseline_items):,} หน้า",
                                flush=True,
                            )

                    while len(in_flight) < MAX_WORKERS:
                        if not _submit_baseline():
                            break

                scanned_urls = list(baseline_urls)
                scanned_set = set(scanned_urls)
            else:
                print(
                    f"[ขั้นที่ 1] เริ่มสแกนเฉพาะกรมอนามัยหลัก (www.anamai.moph.go.th) ลิมิตสูงสุด {MAX_PAGES_TO_SCAN:,} หน้า ...",
                    flush=True,
                )
                root_norm = normalize_url(TARGET_ROOT_URL)
                current_level = [
                    {"url": root_norm, "depth": 0, "parent_url": "", "parent_title": "หน้าแรก"}
                ]
                visited = {root_norm}

                for current_depth in range(MAX_CRAWL_DEPTH + 1):
                    if not current_level or len(scanned_urls) >= MAX_PAGES_TO_SCAN:
                        break

                    current_level.sort(key=lambda x: x["url"])
                    print(
                        f"  [Depth {current_depth}] คิว {len(current_level):,} หน้า (สะสมแล้ว {len(scanned_urls):,} หน้า)",
                        flush=True,
                    )

                    level_iter = iter(current_level)
                    in_flight = {}
                    level_results = []

                    def _submit_next():
                        try:
                            item = next(level_iter)
                        except StopIteration:
                            return False
                        fut = executor.submit(_inspect_page_worker, item)
                        in_flight[fut] = item
                        return True

                    remaining = MAX_PAGES_TO_SCAN - len(scanned_urls)
                    for _ in range(min(MAX_WORKERS, remaining)):
                        if not _submit_next():
                            break

                    while in_flight:
                        done_futs, _ = wait(list(in_flight.keys()), return_when=FIRST_COMPLETED)
                        for fut in done_futs:
                            item = in_flight.pop(fut)
                            res = fut.result()
                            level_results.append((item, res))

                            done_url = normalize_url(res.get("final_url") or item["url"])
                            visited.add(done_url)
                            if done_url not in scanned_set:
                                scanned_set.add(done_url)
                                scanned_urls.append(done_url)
                            else:
                                stats["dup_final_url"] += 1

                            st = res.get("status")
                            kind = res.get("kind")
                            if kind == "external":
                                stats["external"] += 1
                            elif kind == "non_html":
                                stats["non_html"] += 1
                            elif st == "ERROR":
                                stats["error"] += 1
                                if logged_errors < 20:
                                    logged_errors += 1
                                    print(f"  [ERR] {item['url']} -> {res.get('error', '')}", flush=True)
                            elif isinstance(st, int) and (st == 429 or st >= 500):
                                stats["http_5xx_429"] += 1
                                if logged_errors < 20:
                                    logged_errors += 1
                                    print(f"  [HTTP {st}] {item['url']}", flush=True)
                            elif isinstance(st, int) and st >= 400:
                                stats["http_4xx"] += 1
                            else:
                                stats["ok_html"] += 1

                            if res["findings"]:
                                affected_urls_direct.add(done_url)
                                all_raw_findings.extend(res["findings"])
                                for f in res["findings"]:
                                    print(
                                        f"  [!] [{f['alert_tier']}] ปลายทาง: {f.get('target_link')} | พิกัด: {f.get('landmark')}",
                                        flush=True,
                                    )

                            milestone = len(scanned_urls) // 250
                            if milestone > last_milestone:
                                last_milestone = milestone
                                print(
                                    f"  ... สแกนไปแล้ว {len(scanned_urls):,} / {MAX_PAGES_TO_SCAN:,} หน้า",
                                    flush=True,
                                )

                        while (
                            len(in_flight) < MAX_WORKERS
                            and (len(scanned_urls) + len(in_flight)) < MAX_PAGES_TO_SCAN
                        ):
                            if not _submit_next():
                                break

                    next_level_map = {}
                    if current_depth < MAX_CRAWL_DEPTH and len(scanned_urls) < MAX_PAGES_TO_SCAN:
                        level_results.sort(key=lambda pair: pair[0]["url"])
                        for _, res in level_results:
                            for nxt in res["discovered_links"]:
                                n_url = normalize_url(nxt["url"])
                                if n_url not in visited and n_url not in next_level_map:
                                    nxt["url"] = n_url
                                    nxt["depth"] = current_depth + 1
                                    next_level_map[n_url] = nxt

                    current_level = [next_level_map[u] for u in sorted(next_level_map.keys())]
                    for item in current_level:
                        visited.add(item["url"])
    finally:
        close_thread_sessions()

    if use_baseline_now:
        print(
            f"สแกนเสร็จสิ้น รวม {len(scanned_urls):,} หน้า (โหมดฐานคงที่) | "
            f"html={stats['ok_html']}, non_html={stats['non_html']}, external={stats['external']}, "
            f"4xx={stats['http_4xx']}, 5xx/429={stats['http_5xx_429']}, error={stats['error']}, "
            f"redirect={stats['dup_final_url']}",
            flush=True,
        )
    else:
        stop_reason = (
            "ชนเพดาน MAX_PAGES_TO_SCAN"
            if len(scanned_urls) >= MAX_PAGES_TO_SCAN
            else "สแกนครบทุกหน้าใน depth 0..6 แล้ว"
        )
        print(
            f"สแกนเสร็จสิ้น รวม {len(scanned_urls):,} หน้า ({stop_reason}) | "
            f"html={stats['ok_html']}, non_html={stats['non_html']}, external={stats['external']}, "
            f"4xx={stats['http_4xx']}, 5xx/429={stats['http_5xx_429']}, error={stats['error']}, "
            f"dup_final={stats['dup_final_url']}",
            flush=True,
        )

    baseline_bytes = None
    if need_save_baseline and scanned_urls:
        saved_local = save_baseline_to_local(scanned_urls, BASELINE_FILENAME)
        if saved_local:
            print(f"บันทึกฐานรายการคงที่ {len(scanned_urls):,} หน้า ไว้ที่: {saved_local}", flush=True)
        if SYNC_BASELINE_WITH_GITHUB_BRANCH:
            baseline_bytes = ("\n".join(scanned_urls) + "\n").encode("utf-8")

    cloaking_targets = scanned_urls[:MAX_CLOAKING_CHECK_PAGES]
    print(f"[ขั้นที่ 2] ตรวจการเด้งเมื่อเข้าจาก Google (มือถือ) จำนวน {len(cloaking_targets)} หน้า ...", flush=True)
    with ThreadPoolExecutor(max_workers=4) as executor:
        fut_cloak = {executor.submit(check_cloaking_and_redirect, u): u for u in cloaking_targets}
        for fut in as_completed(fut_cloak):
            c_findings = fut.result()
            if c_findings:
                for f in c_findings:
                    affected_urls_direct.add(normalize_url(f["page_url"]))
                all_raw_findings.extend(c_findings)

    grouped_findings = group_and_deduplicate_findings(all_raw_findings)
    affected_urls = set(affected_urls_direct) | {
        normalize_url(u)
        for f in grouped_findings
        for u in ([f["page_url"]] + (f.get("all_pages") or f.get("sample_pages", [])))
        if normalize_url(u) in scanned_set
    }

    crit_count = sum(1 for f in grouped_findings if f["alert_tier"] == "CRITICAL")
    back_count = sum(1 for f in grouped_findings if f["alert_tier"] != "CRITICAL")
    total_alerts = len(grouped_findings)

    should_send_email = (not SEND_EMAIL_ONLY_WHEN_FOUND) or (total_alerts > 0)
    should_send_line = (not SEND_LINE_ONLY_WHEN_FOUND) or (total_alerts > 0)

    assets_to_publish = {}
    if baseline_bytes:
        assets_to_publish[BASELINE_FILENAME] = baseline_bytes

    if not should_send_email and not should_send_line:
        if assets_to_publish:
            publish_assets_to_github_branch(assets_to_publish)
        print("ไม่พบปุ่มกดหรือลิงก์ที่ปลายทางเชื่อมไปเว็บพนัน (ไม่ส่งอีเมลและไม่ส่ง LINE)", flush=True)
        return

    now_th = datetime.now(TH_TZ)
    date_th, time_th = format_thai_datetime(now_th)

    clean_pages, clean_pct = compute_integrity_stats(len(scanned_urls), len(affected_urls))

    hud_bytes = generate_security_hud_gif(
        clean_pct=clean_pct,
        critical_count=crit_count,
        backend_count=back_count,
        clean_pages=clean_pages,
        total_scanned=len(scanned_urls),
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
            date_th,
            time_th,
            len(scanned_urls),
            grouped_findings,
            logo_url=public_logo_url,
            hud_gif_url=hosted_urls.get("security_hud.gif", ""),
            clean_pages=clean_pages,
            clean_pct=clean_pct,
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
            and fname.lower().endswith((".png", ".jpg", ".jpeg", ".gif", ".webp"))
        }

        if crit_count > 0:
            subject = f"[อันตรายร้ายแรง! พบ {crit_count} จุดเข้าถึงได้ | ซ่อนหลังบ้าน {back_count} จุด] กรมอนามัย ({date_th} {time_th})"
        elif back_count > 0:
            subject = f"[พบเว็บพนัน-ไม่อันตราย {back_count} จุด (ซ่อน/พรางตา)] กรมอนามัย ({date_th} {time_th})"
        else:
            subject = f"[ปลอดภัย] ตรวจปุ่มและลิงก์ กรมอนามัย {len(scanned_urls):,} หน้า ({date_th} {time_th})"

        plain_body = build_email_plain(date_th, time_th, len(scanned_urls), grouped_findings)
        html_body = build_email_html(
            date_th=date_th,
            time_th=time_th,
            total_scanned=len(scanned_urls),
            affected_page_count=len(affected_urls),
            findings=grouped_findings,
            logo_src=logo_src,
            hud_gif_src=hud_gif_src,
            clean_pages=clean_pages,
            clean_pct=clean_pct,
        )

        send_alert_email(subject, plain_body, html_body, inline_assets=cid_assets)

    print(
        f"เสร็จสมบูรณ์! สแกน {len(scanned_urls):,} หน้า | ปกติ {clean_pages:,} ({clean_pct:.1f}%) | อันตรายร้ายแรง: {crit_count} จุด | ซ่อน/หลังบ้าน: {back_count} จุด",
        flush=True,
    )


if __name__ == "__main__":
    main()
