import html
import io
import math
import os
import re
import smtplib
import socket
import ssl
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from email.mime.image import MIMEImage
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path
from urllib.parse import unquote, urljoin, urlparse

import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter

try:
    from pypdf import PdfReader

    HAS_PYPDF = True
except ImportError:
    HAS_PYPDF = False

try:
    from PIL import Image, ImageDraw, ImageFont

    HAS_PIL = True
except ImportError:
    HAS_PIL = False

# ================== ตั้งค่าหลัก (ปรับแก้ได้ตามต้องการ) ==================
BASE_URL = "https://planning.anamai.moph.go.th/th/home"
TARGET_MENU_NAME = "ดาวน์โหลดเอกสาร"
REQUIRED_DOMAIN_KEYWORD = "planning"
ORG_FULL_NAME = "กองแผนงาน กรมอนามัย กระทรวงสาธารณสุข"

# Direct Link โลโก้กองแผนงาน
CUSTOM_LOGO_URL = "https://i.postimg.cc/Njp510Cj/Gemini-Generated-Image-eu6fm9eu6fm9eu6f.jpg"

# ขนาดโลโก้ในหัวรายงาน (พิกเซล)
LOGO_SIZE_PX = 84

# เปิด/ปิดเอฟเฟกต์มาตรวัด HUD ขยับได้ (.gif)
ENABLE_ANIMATED_HUD_GIF = True

# ลิงก์สำรองกรณีเว้นว่าง CUSTOM_LOGO_URL
PUBLIC_LOGO_CANDIDATE_URLS = (
    "https://raw.githubusercontent.com/Chanya2011/planning-watchdog/main/logo.png",
    "https://raw.githubusercontent.com/Chanya2011/planning-watchdog/main/logo.jpg",
    "https://raw.githubusercontent.com/Chanya2011/planning-watchdog/main/logo.jpeg",
    "https://raw.githubusercontent.com/Chanya2011/planning-watchdog/main/assets/logo.png",
    "https://raw.githubusercontent.com/Chanya2011/planning-watchdog/main/assets/logo.jpg",
)

# ไฟล์สำรองใน Repo กรณีไม่ได้ตั้งลิงก์โลโก้สาธารณะ
LOCAL_LOGO_CANDIDATE_PATHS = (
    "assets/logo.png",
    "assets/logo.jpg",
    "assets/logo.jpeg",
    "assets/logo.jfif",
    "assets/images.jfif",
    "logo.png",
    "logo.jpg",
    "logo.jpeg",
    "logo.jfif",
    "images.jfif",
)

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/pdf,*/*;q=0.8",
    "Accept-Language": "th-TH,th;q=0.9,en-US;q=0.8,en;q=0.7",
}

BROWSER_FILE_HEADERS = {
    "User-Agent": HEADERS["User-Agent"],
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,application/pdf,*/*;q=0.8",
    "Accept-Language": "th-TH,th;q=0.9,en-US;q=0.8,en;q=0.7",
    "Cache-Control": "no-cache",
    "Pragma": "no-cache",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "same-origin",
    "Upgrade-Insecure-Requests": "1",
}

TH_TZ = timezone(timedelta(hours=7))

MAX_WORKERS = 3
FILE_CHECK_WORKERS = 2
POLITE_DELAY_SEC = 0.35
PAGE_TIMEOUT = (6, 15)
FILE_TIMEOUT = (8, 25)
RETRY_STATUSES = {429, 500, 502, 503, 504}
RETRY_DELAY_SEC = 2.5

MAX_SUBPAGES_PER_MENU = 25
MAX_TOTAL_SUBPAGES = 250
MAX_TOTAL_FILES = 600
MAX_PDF_DEEP_CHECK_MB = 15
MAX_ISSUES_IN_EMAIL = 40
# =====================================================================

FILE_EXTENSIONS = (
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
    ".csv",
    ".rtf",
)

IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".ico", ".bmp")

DIRECT_STORAGE_HINTS = (
    "/web-upload/",
    "/uploads/",
    "/upload/",
    "/assets/upload",
    "/storage/",
    "/files/",
    "download.php",
    "getfile",
)

DOWNLOAD_ENDPOINT_REGEX = re.compile(
    r"/(download|file|files|attach|attachment)(/\d+)+/?$", re.I
)

NON_DOCUMENT_PATH_KEYWORDS = (
    "/poll",
    "/poll-detail",
    "/survey",
    "/questionnaire",
    "/vote",
)

SKIP_PATH_KEYWORDS = (
    "/login",
    "/logout",
    "/register",
    "/search",
    "/contact",
    "/sitemap",
    "/rss",
    "/feed",
    "/cart",
    "/share",
) + NON_DOCUMENT_PATH_KEYWORDS

GENERIC_BUTTON_TEXTS = {
    "",
    "ดาวน์โหลด",
    "download",
    "โหลดไฟล์",
    "ดาวน์โหลดไฟล์",
    "คลิกดาวน์โหลด",
    "คลิกเพื่อดาวน์โหลด",
    "ดูเอกสาร",
    "เปิดดู",
    "เปิดไฟล์",
    "view",
    "open",
    "pdf",
    "doc",
    "docx",
    "xls",
    "xlsx",
}

HTML_ERROR_PATTERNS = (
    "404 not found",
    "page not found",
    "file not found",
    "ไม่พบไฟล์",
    "ไม่พบเอกสาร",
    "ไม่พบหน้าที่คุณต้องการ",
    "500 internal server error",
    "server error",
    "whoops, looks like something went wrong",
    "sorry, the page you are looking for",
    "the requested url was not found",
)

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


def fix_thai_typos(text: str):
    """ซ่อมคำว่า ดาวน์โหลด กรณีข้อความต้นทางหรือการตัดคำทำให้ตัว ด หน้าหรือหลังหาย"""
    if not text:
        return ""
    t = str(text)
    t = re.sub(r"(?<![ก-ฮ])าวน์โหลด", "ดาวน์โหลด", t)
    t = re.sub(r"(?<![ก-ฮ])าวโหลด", "ดาวน์โหลด", t)
    t = re.sub(r"ดาวน์โหล(?![ดก-ฮ])", "ดาวน์โหลด", t)
    t = re.sub(r"ดาวโหล(?![ดก-ฮ])", "ดาวน์โหลด", t)
    return t


def detect_image_subtype(data: bytes):
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def resolve_email_logo(session):
    """ค้นหาโลโก้จาก Direct Link หรือไฟล์ใน Repo"""
    custom_url = CUSTOM_LOGO_URL.strip()
    if custom_url:
        print(f"ใช้โลโก้จาก Direct Link: {custom_url}", flush=True)
        return {"mode": "url", "url": custom_url, "bytes": None, "subtype": None}

    for url in PUBLIC_LOGO_CANDIDATE_URLS:
        try:
            resp = session.get(url, timeout=(4, 8), allow_redirects=True)
            ctype = (resp.headers.get("Content-Type") or "").lower()
            if (
                resp.status_code == 200
                and ctype.startswith("image/")
                and len(resp.content) > 100
                and detect_image_subtype(resp.content) is not None
            ):
                print(f"ใช้โลโก้จากลิงก์สาธารณะ: {url}", flush=True)
                return {"mode": "url", "url": url, "bytes": None, "subtype": None}
        except Exception:
            continue

    repo_root = Path(__file__).resolve().parent.parent
    for root in (repo_root, Path.cwd()):
        for rel_path in LOCAL_LOGO_CANDIDATE_PATHS:
            candidate = root / rel_path
            if candidate.is_file():
                try:
                    data = candidate.read_bytes()
                    subtype = detect_image_subtype(data)
                    if data and subtype:
                        print(f"ฝังโลโก้จากไฟล์ใน Repo: {candidate} ({subtype})", flush=True)
                        return {
                            "mode": "cid",
                            "url": "cid:planning_logo",
                            "bytes": data,
                            "subtype": subtype,
                        }
                except Exception as e:
                    print(f"อ่านไฟล์โลโก้ {candidate} ไม่สำเร็จ: {e}", flush=True)

    print("ไม่พบไฟล์โลโก้ (จะส่งรายงานโดยไม่มีรูปโลโก้)", flush=True)
    return {"mode": "none", "url": "", "bytes": None, "subtype": None}


def create_session():
    session = requests.Session()
    adapter = HTTPAdapter(pool_connections=MAX_WORKERS * 2, pool_maxsize=MAX_WORKERS * 2)
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    session.headers.update(HEADERS)
    return session


def format_thai_datetime(dt: datetime):
    thai_year = dt.year + 543
    date_th = f"{dt.day} {THAI_MONTHS[dt.month]} {thai_year}"
    time_th = dt.strftime("%H:%M น.")
    return date_th, time_th


def format_size(size_bytes):
    if size_bytes is None:
        return "-"
    if size_bytes < 1024:
        return f"{size_bytes} B"
    if size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f} KB"
    return f"{size_bytes / (1024 * 1024):.2f} MB"


def is_planning_url(url: str):
    parsed = urlparse(url)
    return (
        parsed.scheme in ("http", "https")
        and bool(parsed.hostname)
        and REQUIRED_DOMAIN_KEYWORD in parsed.hostname.lower()
    )


def is_non_document_url(url: str, name: str = ""):
    path_lower = urlparse(url).path.lower()
    if any(kw in path_lower for kw in NON_DOCUMENT_PATH_KEYWORDS):
        return True
    name_lower = (name or "").strip().lower()
    if name_lower.startswith("แบบสอบถามประเมินความพึงพอใจ"):
        return True
    return False


def get_ext_from_string(text: str):
    if not text:
        return ""
    clean = unquote(text).split("?")[0].split("#")[0].strip().lower()
    for ext in FILE_EXTENSIONS:
        if clean.endswith(ext):
            return ext
    return ""


def parse_filename_from_cd(cd_header: str):
    if not cd_header:
        return ""
    m_star = re.search(r"filename\*\s*=\s*[^']*'[^']*'([^;]+)", cd_header, re.I)
    if m_star:
        return unquote(m_star.group(1).strip().strip('"'))
    m = re.search(r'filename\s*=\s*"?([^";]+)"?', cd_header, re.I)
    if m:
        return unquote(m.group(1).strip())
    return ""


def get_url_file_ref(url: str):
    path = unquote(urlparse(url).path).rstrip("/")
    if not path:
        return ""
    return path.split("/")[-1][:100]


def clean_document_title(text: str):
    if not text:
        return ""
    t = re.sub(r"\s+", " ", text).strip()
    t = re.sub(r"ดาวน์โหลด\s*[\d,]+\s*ครั้ง", " ", t, flags=re.I)
    t = re.sub(r"เข้าชม\s*[\d,]+\s*ครั้ง", " ", t, flags=re.I)
    t = re.sub(r"\b\d+(?:\.\d+)?\s*(?:KB|MB|GB|Bytes?)\b", " ", t, flags=re.I)
    t = re.sub(
        r"(?<!\S)(คลิกเพื่อดาวน์โหลด|คลิกดาวน์โหลด|ดาวน์โหลดไฟล์|ดาวน์โหลด|download|โหลดไฟล์|ดูรายละเอียด|ขนาดไฟล์|เปิดดู)(?!\S)",
        " ",
        t,
        flags=re.I,
    )
    t = re.sub(r"\s+", " ", t).strip(" -|:•/[]()")
    return fix_thai_typos(t)


def is_file_link_candidate(url: str, link_text: str, a_tag=None):
    parsed = urlparse(url)
    path_lower = parsed.path.lower()
    text_lower = (link_text or "").strip().lower()

    if a_tag is not None and a_tag.has_attr("download"):
        return True
    if any(path_lower.endswith(ext) for ext in FILE_EXTENSIONS):
        return True
    if DOWNLOAD_ENDPOINT_REGEX.search(path_lower):
        return True
    if any(hint in path_lower for hint in DIRECT_STORAGE_HINTS):
        return True
    if text_lower in GENERIC_BUTTON_TEXTS - {""}:
        if text_lower != TARGET_MENU_NAME.lower():
            return True
    if text_lower.startswith("ดาวน์โหลด") and len(text_lower) <= 18 and "เอกสาร" not in text_lower:
        return True
    return False


def is_skippable_subpage(url: str):
    parsed = urlparse(url)
    path_lower = parsed.path.rstrip("/").lower()
    if path_lower in ("", "/th", "/th/home", "/en", "/en/home"):
        return True
    if any(path_lower.endswith(ext) for ext in IMAGE_EXTENSIONS):
        return True
    if any(kw in path_lower for kw in SKIP_PATH_KEYWORDS):
        return True
    page_match = re.search(r"[?&]page=(\d+)", url, re.I)
    if page_match and int(page_match.group(1)) > 2:
        return True
    return False


def _collect_valid_links(container, base_url: str, limit: int = 200):
    found = []
    seen = set()
    for a in container.find_all("a", href=True):
        raw_href = (a.get("href") or "").strip()
        if not raw_href or raw_href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue
        full_url = urljoin(base_url, raw_href).split("#")[0].strip()
        parsed = urlparse(full_url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            continue
        if full_url in seen:
            continue
        seen.add(full_url)
        text = fix_thai_typos(a.get_text(" ", strip=True))
        name = text if text else (parsed.path or full_url)
        found.append({"name": name[:160], "url": full_url, "domain": parsed.hostname})
        if len(found) >= limit:
            break
    return found


def _find_menu_links_in_scope(scope, base_url: str):
    candidates = []
    for el in scope.find_all(["a", "button", "span", "div", "li"]):
        txt = el.get_text(" ", strip=True)
        if txt == TARGET_MENU_NAME or (
            TARGET_MENU_NAME in txt and len(txt) <= len(TARGET_MENU_NAME) + 10
        ):
            candidates.append(el)

    for el in candidates:
        parent = el.parent
        for _ in range(4):
            if not parent or parent.name in ("body", "html", "nav", "header"):
                break
            parent_text = parent.get_text(" ", strip=True)
            if "เกี่ยวกับหน่วยงาน" in parent_text and (
                "ติดต่อหน่วยงาน" in parent_text or "ข่าวประชาสัมพันธ์" in parent_text
            ):
                break
            links = _collect_valid_links(parent, base_url, limit=200)
            if 4 <= len(links) <= 200:
                return links
            parent = parent.parent
    return []


def crawl_download_menu(session, base_url: str):
    print(f"[ขั้นที่ 1] กำลังดึงเมนูและเมนูย่อยภายใต้ '{TARGET_MENU_NAME}' ...", flush=True)
    resp = session.get(base_url, timeout=PAGE_TIMEOUT)
    resp.raise_for_status()
    resp.encoding = resp.apparent_encoding or "utf-8"

    soup = BeautifulSoup(resp.text, "html.parser")

    raw_links = []
    nav_scopes = soup.find_all(["nav", "header"])
    for scope in nav_scopes:
        raw_links = _find_menu_links_in_scope(scope, base_url)
        if raw_links:
            break

    if not raw_links:
        raw_links = _find_menu_links_in_scope(soup, base_url)

    if not raw_links:
        for a in soup.find_all("a", href=True):
            if TARGET_MENU_NAME in a.get_text(" ", strip=True):
                full_url = urljoin(base_url, a["href"]).split("#")[0].strip()
                parsed = urlparse(full_url)
                if parsed.scheme in ("http", "https") and parsed.hostname:
                    raw_links.append(
                        {
                            "name": TARGET_MENU_NAME,
                            "url": full_url,
                            "domain": parsed.hostname,
                        }
                    )
                    break

    filtered_links = []
    skipped_non_doc = 0
    for item in raw_links:
        if REQUIRED_DOMAIN_KEYWORD not in (item["domain"] or "").lower():
            continue
        if is_non_document_url(item["url"], item["name"]):
            skipped_non_doc += 1
            continue
        filtered_links.append(item)

    print(
        f"พบในเมนู '{TARGET_MENU_NAME}' ทั้งหมด {len(raw_links)} รายการ -> เฉพาะโดเมน '{REQUIRED_DOMAIN_KEYWORD}' เหลือ {len(filtered_links)} รายการ (ข้ามหน้าแบบสอบถาม/โพล {skipped_non_doc} รายการ)",
        flush=True,
    )
    return filtered_links


def extract_page_title(soup: BeautifulSoup, fallback_name: str):
    for sel in ("main h1", "article h1", ".page-title", ".detail-title", "h1", "h2"):
        el = soup.select_one(sel)
        if el:
            txt = fix_thai_typos(re.sub(r"\s+", " ", el.get_text(" ", strip=True)))
            if 4 <= len(txt) <= 220 and "กรมอนามัย" != txt:
                return txt[:180]
    if soup.title and soup.title.string:
        t = fix_thai_typos(re.sub(r"\s+", " ", soup.title.string).strip())
        if t and len(t) >= 4:
            return t[:180]
    return fix_thai_typos(fallback_name)[:180]


def extract_main_content(soup: BeautifulSoup):
    content = (
        soup.find("main")
        or soup.find(attrs={"role": "main"})
        or soup.find("article")
        or soup.find(
            "div",
            class_=re.compile(
                r"(main-content|page-content|content-area|entry-content|detail-content)",
                re.I,
            ),
        )
        or soup.body
        or soup
    )

    for tag in list(content.find_all(["header", "nav", "footer", "script", "style", "noscript"])):
        tag.decompose()

    noise_pattern = re.compile(
        r"\b(navbar|main-menu|top-menu|site-header|site-footer|footer-area|breadcrumb|cookie-consent)\b",
        re.I,
    )
    for tag in list(content.find_all(["div", "ul", "section"])):
        if not getattr(tag, "attrs", None):
            continue
        cls = " ".join(tag.get("class") or [])
        el_id = tag.get("id") or ""
        if noise_pattern.search(cls) or noise_pattern.search(el_id):
            tag.decompose()

    return content


def infer_file_label(a_tag, fallback_url: str, fallback_page_name: str = ""):
    for attr in ("title", "aria-label", "data-title", "data-original-title"):
        val = clean_document_title(a_tag.get(attr) or "")
        if len(val) >= 4 and val.lower() not in GENERIC_BUTTON_TEXTS:
            return val[:160]

    direct_text = clean_document_title(a_tag.get_text(" ", strip=True))
    if len(direct_text) >= 4 and direct_text.lower() not in GENERIC_BUTTON_TEXTS:
        return direct_text[:160]

    tr = a_tag.find_parent("tr")
    if tr:
        cell_texts = []
        for td in tr.find_all(["td", "th"], recursive=False):
            if td.find(lambda t: t == a_tag):
                continue
            ct = clean_document_title(td.get_text(" ", strip=True))
            if ct and not re.fullmatch(r"\d+\.?", ct):
                cell_texts.append(ct)
        if cell_texts:
            best = max(cell_texts, key=len)
            if len(best) >= 3:
                return best[:160]

    parent = a_tag.parent
    for _ in range(4):
        if not parent or parent.name in ("body", "main", "html"):
            break

        a_count = len(parent.find_all("a", href=True))
        if a_count > 4:
            break

        for sub in parent.find_all(
            ["h1", "h2", "h3", "h4", "h5", "h6", "strong", "b", "p", "span", "div"], limit=15
        ):
            if sub == a_tag or a_tag in sub.parents:
                continue
            cand = clean_document_title(sub.get_text(" ", strip=True))
            if 5 <= len(cand) <= 220 and cand.lower() not in GENERIC_BUTTON_TEXTS:
                return cand[:160]

        row_cleaned = clean_document_title(parent.get_text(" ", strip=True))
        if len(row_cleaned) >= 5 and row_cleaned.lower() not in GENERIC_BUTTON_TEXTS:
            return row_cleaned[:160]

        parent = parent.parent

    prev = a_tag.find_previous(["h1", "h2", "h3", "h4", "h5", "strong", "p", "li", "td"])
    if prev:
        prev_txt = clean_document_title(prev.get_text(" ", strip=True))
        if 4 <= len(prev_txt) <= 200:
            return prev_txt[:160]

    ref = get_url_file_ref(fallback_url)
    if ref and not ref.isdigit():
        return ref[:160]
    if fallback_page_name:
        return f"ไฟล์แนบในหน้า {fix_thai_typos(fallback_page_name)[:110]} (รหัส {ref or '-'})"
    return f"ไฟล์แนบรหัส {ref}" if ref else fallback_url[:140]


def inspect_pdf_pages(content_bytes: bytes):
    if b"%PDF" not in content_bytes[:1024]:
        return (
            False,
            "ไม่ใช่ไฟล์ PDF จริง",
            "เนื้อหาด้านในไม่ใช่โครงสร้างไฟล์ PDF (อาจเป็นไฟล์เสียหรือถูกแทนที่ด้วยข้อมูลอื่น)",
        )

    if len(content_bytes) < 100:
        return (
            False,
            "ไฟล์ PDF ว่าง/เล็กผิดปกติ",
            f"ไฟล์มีขนาดเพียง {len(content_bytes)} ไบต์ ไม่เพียงพอจะเป็นเอกสาร PDF ที่สมบูรณ์",
        )

    if not HAS_PYPDF:
        return True, "", "ตรวจหัวไฟล์ %PDF และขนาดผ่าน"

    try:
        reader = PdfReader(io.BytesIO(content_bytes), strict=False)
        if reader.is_encrypted:
            try:
                if reader.decrypt("") == 0:
                    return True, "", "ไฟล์ PDF ติดรหัสผ่าน/จำกัดสิทธิ์ (โครงสร้างไฟล์ปกติ)"
            except Exception:
                return True, "", "ไฟล์ PDF เข้ารหัสไว้ (โครงสร้างไฟล์ปกติ)"

        num_pages = len(reader.pages)
        if num_pages < 1:
            return False, "ไฟล์ PDF ไม่มีหน้าเอกสาร", "เปิดโครงสร้างไฟล์ได้แต่พบ 0 หน้า (ไฟล์ว่างเปล่า)"

        first_page = reader.pages[0]
        _ = first_page.mediabox

        if num_pages >= 2:
            try:
                _ = reader.pages[1].mediabox
            except Exception:
                return (
                    False,
                    "ไฟล์ PDF เสียหาย (หน้า 2 เปิดไม่ได้)",
                    "เปิดหน้า 1 ได้ แต่โครงสร้างหน้า 2 ของไฟล์ PDF เสียหาย",
                )

        if num_pages == 1:
            return True, "", "เปิดอ่านหน้า 1 ผ่าน (เอกสารมี 1 หน้า)"
        return True, "", f"เปิดอ่านหน้า 1-2 ผ่าน (ทั้งหมด {num_pages} หน้า)"
    except Exception as e:
        return (
            False,
            "ไฟล์ PDF เสียหาย",
            f"ไม่สามารถเปิดอ่านโครงสร้างไฟล์ PDF ได้ ({str(e)[:80]})",
        )


def is_html_error_page(html_bytes: bytes, final_url: str, original_url: str):
    text = html_bytes.decode("utf-8", errors="ignore")

    orig_path = urlparse(original_url).path.lower()
    final_path = urlparse(final_url).path.rstrip("/").lower()
    is_direct_storage = any(h in orig_path for h in DIRECT_STORAGE_HINTS)
    if is_direct_storage and final_path in ("", "/th", "/th/home", "/en", "/en/home"):
        return True, "ลิงก์ไฟล์เด้งกลับหน้าแรก (ไฟล์อาจถูกลบหรือย้ายที่อยู่แล้ว)"

    soup = BeautifulSoup(text, "html.parser")
    title_text = (soup.title.string or "").strip().lower() if soup.title and soup.title.string else ""
    body_text = re.sub(r"\s+", " ", soup.get_text(" ", strip=True)).lower()

    for pat in HTML_ERROR_PATTERNS:
        if pat in title_text or (pat in body_text and len(body_text) < 2500):
            return True, "ลิงก์ไฟล์ปลายทางเปิดไปเจอหน้าแจ้งข้อผิดพลาด (ไม่พบไฟล์เอกสาร)"

    if is_direct_storage and len(body_text) < 80:
        return True, "ลิงก์ไฟล์โดยตรงไม่ส่งข้อมูลไฟล์กลับมา แต่คืนหน้าเว็บว่างแทน"

    return False, ""


def inspect_file_response(resp, url: str):
    elapsed_sec = round(resp.elapsed.total_seconds(), 2)
    status = resp.status_code

    if not (200 <= status < 400):
        return {
            "ok": False,
            "status": status,
            "elapsed_sec": elapsed_sec,
            "size_bytes": None,
            "cd_filename": "",
            "tag": "ไม่พบไฟล์ (404)" if status == 404 else f"ดาวน์โหลดไม่ได้ (รหัส {status})",
            "reason": (
                "ไม่พบไฟล์เอกสารนี้บนเซิร์ฟเวอร์ (อาจถูกลบหรือเปลี่ยนชื่อไฟล์แล้ว)"
                if status == 404
                else f"ระบบเซิร์ฟเวอร์ขัดข้องเมื่อสั่งดาวน์โหลดไฟล์นี้ (ลองยิงซ้ำหลายรอบและทดสอบเดี่ยวแล้วยังขึ้นรหัส {status})"
            ),
            "tip": "เปิดหน้าเว็บที่เก็บไฟล์แล้วลองกดปุ่มดาวน์โหลดรายการนี้ หากโหลดไม่ได้ให้ลบหรืออัปโหลดไฟล์ใหม่ในระบบหลังบ้าน",
            "note": "",
            "pdf_deep": False,
            "priority": 1,
        }

    content_type = (resp.headers.get("Content-Type") or "").lower()
    cd_header = resp.headers.get("Content-Disposition") or ""
    cd_filename = parse_filename_from_cd(cd_header)
    content_length_raw = resp.headers.get("Content-Length")
    declared_size = (
        int(content_length_raw) if (content_length_raw and content_length_raw.isdigit()) else None
    )

    if declared_size == 0:
        return {
            "ok": False,
            "status": status,
            "elapsed_sec": elapsed_sec,
            "size_bytes": 0,
            "cd_filename": cd_filename,
            "tag": "ไฟล์ว่างเปล่า (0 ไบต์)",
            "reason": "ไฟล์มีขนาด 0 ไบต์ ไม่มีข้อมูลเอกสารข้างใน",
            "tip": "อัปโหลดไฟล์เอกสารฉบับสมบูรณ์ขึ้นระบบแทนไฟล์เดิม",
            "note": "",
            "pdf_deep": False,
            "priority": 1,
        }

    ext = get_ext_from_string(cd_filename) or get_ext_from_string(url)
    is_pdf = ext == ".pdf" or "application/pdf" in content_type

    iterator = resp.iter_content(chunk_size=16384)
    first_chunk = b""
    for chunk in iterator:
        if chunk:
            first_chunk = chunk
            break

    if not first_chunk:
        return {
            "ok": False,
            "status": status,
            "elapsed_sec": elapsed_sec,
            "size_bytes": 0,
            "cd_filename": cd_filename,
            "tag": "ไฟล์ว่างเปล่า (0 ไบต์)",
            "reason": "ดาวน์โหลดไฟล์ไม่ได้รับข้อมูลใดๆ กลับมา",
            "tip": "ลองกดทดสอบดาวน์โหลดไฟล์นี้และอัปโหลดไฟล์ใหม่หากไฟล์เสีย",
            "note": "",
            "pdf_deep": False,
            "priority": 1,
        }

    head_lower = first_chunk[:512].lstrip().lower()
    looks_like_html = (
        "text/html" in content_type
        or head_lower.startswith(b"<!doctype html")
        or head_lower.startswith(b"<html")
    )

    if looks_like_html:
        html_buf = bytearray(first_chunk)
        for chunk in iterator:
            if not chunk:
                continue
            html_buf.extend(chunk)
            if len(html_buf) >= 256 * 1024:
                break
        is_err, err_msg = is_html_error_page(bytes(html_buf), resp.url, url)
        if is_err:
            return {
                "ok": False,
                "status": status,
                "elapsed_sec": elapsed_sec,
                "size_bytes": declared_size or len(html_buf),
                "cd_filename": cd_filename,
                "tag": "ลิงก์ไฟล์เสีย (คืนหน้าเว็บ Error)",
                "reason": err_msg,
                "tip": "เปิดหน้าเว็บต้นทางเพื่อตรวจสอบปุ่มดาวน์โหลดรายการนี้และอัปโหลดไฟล์ใหม่",
                "note": "",
                "pdf_deep": False,
                "priority": 1,
            }
        return {
            "ok": True,
            "status": status,
            "elapsed_sec": elapsed_sec,
            "size_bytes": declared_size or len(html_buf),
            "cd_filename": cd_filename,
            "tag": "",
            "reason": "",
            "tip": "",
            "note": "เปิดเป็นหน้าเว็บ/หน้าพรีวิวเอกสารปกติ",
            "pdf_deep": False,
            "priority": 3,
        }

    if is_pdf:
        if b"%PDF" not in first_chunk[:1024]:
            return {
                "ok": False,
                "status": status,
                "elapsed_sec": elapsed_sec,
                "size_bytes": declared_size or len(first_chunk),
                "cd_filename": cd_filename,
                "tag": "ไฟล์ PDF เสียหาย",
                "reason": "ส่วนหัวของไฟล์ไม่ตรงกับมาตรฐาน PDF ทำให้เปิดอ่านไม่ได้",
                "tip": "เปิดเช็กไฟล์ต้นฉบับบนเครื่องแล้วอัปโหลดขึ้นเว็บใหม่อีกครั้ง",
                "note": "",
                "pdf_deep": False,
                "priority": 1,
            }

        max_bytes = MAX_PDF_DEEP_CHECK_MB * 1024 * 1024
        if declared_size is not None and declared_size > max_bytes:
            return {
                "ok": True,
                "status": status,
                "elapsed_sec": elapsed_sec,
                "size_bytes": declared_size,
                "cd_filename": cd_filename,
                "tag": "",
                "reason": "",
                "tip": "",
                "note": f"ไฟล์ใหญ่ ({format_size(declared_size)}) — ตรวจหัวไฟล์ %PDF ผ่าน",
                "pdf_deep": False,
                "priority": 3,
            }

        buf = bytearray(first_chunk)
        exceeded = False
        for chunk in iterator:
            if not chunk:
                continue
            buf.extend(chunk)
            if len(buf) > max_bytes:
                exceeded = True
                break

        if exceeded:
            return {
                "ok": True,
                "status": status,
                "elapsed_sec": elapsed_sec,
                "size_bytes": declared_size or len(buf),
                "cd_filename": cd_filename,
                "tag": "",
                "reason": "",
                "tip": "",
                "note": f"ไฟล์ใหญ่เกิน {MAX_PDF_DEEP_CHECK_MB} MB — ตรวจหัวไฟล์ %PDF ผ่าน",
                "pdf_deep": False,
                "priority": 3,
            }

        ok_pdf, err_tag, msg = inspect_pdf_pages(bytes(buf))
        if not ok_pdf:
            return {
                "ok": False,
                "status": status,
                "elapsed_sec": elapsed_sec,
                "size_bytes": len(buf),
                "cd_filename": cd_filename,
                "tag": err_tag,
                "reason": msg,
                "tip": "ลองเปิดไฟล์นี้ในเบราว์เซอร์ หากเปิดไม่ได้ให้บันทึกเป็น PDF ใหม่แล้วอัปโหลดแทน",
                "note": "",
                "pdf_deep": True,
                "priority": 1,
            }
        return {
            "ok": True,
            "status": status,
            "elapsed_sec": elapsed_sec,
            "size_bytes": len(buf),
            "cd_filename": cd_filename,
            "tag": "",
            "reason": "",
            "tip": "",
            "note": msg,
            "pdf_deep": HAS_PYPDF,
            "priority": 3,
        }

    if ext in (".docx", ".xlsx", ".pptx", ".zip"):
        if not first_chunk.startswith(b"PK"):
            return {
                "ok": False,
                "status": status,
                "elapsed_sec": elapsed_sec,
                "size_bytes": declared_size or len(first_chunk),
                "cd_filename": cd_filename,
                "tag": f"ไฟล์ {ext.upper()} เสียหาย",
                "reason": "โครงสร้างหัวไฟล์ไม่ถูกต้อง อาจเกิดจากการอัปโหลดไม่สมบูรณ์",
                "tip": "ตรวจสอบไฟล์ต้นฉบับและอัปโหลดไฟล์นี้ใหม่อีกครั้ง",
                "note": "",
                "pdf_deep": False,
                "priority": 1,
            }

    if ext == ".rar" and not first_chunk.startswith(b"Rar!"):
        return {
            "ok": False,
            "status": status,
            "elapsed_sec": elapsed_sec,
            "size_bytes": declared_size or len(first_chunk),
            "cd_filename": cd_filename,
            "tag": "ไฟล์ RAR เสียหาย",
            "reason": "โครงสร้างไฟล์บีบอัดไม่สมบูรณ์",
            "tip": "บีบอัดไฟล์ต้นฉบับใหม่แล้วอัปโหลดแทน",
            "note": "",
            "pdf_deep": False,
            "priority": 1,
        }

    if ext in (".doc", ".xls", ".ppt"):
        valid_legacy = (
            first_chunk.startswith(b"\xd0\xcf\x11\xe0")
            or first_chunk.startswith(b"PK")
            or first_chunk.lstrip().startswith(b"{\\rtf")
        )
        if not valid_legacy and len(first_chunk) < 256:
            return {
                "ok": False,
                "status": status,
                "elapsed_sec": elapsed_sec,
                "size_bytes": declared_size or len(first_chunk),
                "cd_filename": cd_filename,
                "tag": f"ไฟล์ {ext.upper()} ไม่สมบูรณ์",
                "reason": "ขนาดไฟล์เล็กผิดปกติและไม่ตรงกับรูปแบบเอกสารมาตรฐาน",
                "tip": "ลองกดเปิดไฟล์นี้และอัปโหลดใหม่หากไฟล์เสีย",
                "note": "",
                "pdf_deep": False,
                "priority": 1,
            }

    return {
        "ok": True,
        "status": status,
        "elapsed_sec": elapsed_sec,
        "size_bytes": declared_size or len(first_chunk),
        "cd_filename": cd_filename,
        "tag": "",
        "reason": "",
        "tip": "",
        "note": "ตรวจหัวไฟล์และขนาดผ่าน",
        "pdf_deep": False,
        "priority": 3,
    }


def check_file_deep(session, file_item: dict, polite_pause: bool = True):
    """ตรวจไฟล์ลึกพร้อมระบบ Retry 3 รอบ + สลับ Session ใหม่เมื่อเจอ 500 ชั่วขณะ"""
    if polite_pause and POLITE_DELAY_SEC > 0:
        time.sleep(POLITE_DELAY_SEC)

    url = file_item["url"]
    base_headers = {}
    if file_item.get("source_page_url"):
        base_headers["Referer"] = file_item["source_page_url"]

    last_result = None
    backoff_delays = (3.0, 6.5)

    for attempt in range(3):
        use_fresh_client = attempt == 2
        req_headers = dict(BROWSER_FILE_HEADERS if use_fresh_client else base_headers)
        if file_item.get("source_page_url"):
            req_headers["Referer"] = file_item["source_page_url"]

        try:
            requester = requests if use_fresh_client else session
            with requester.get(
                url,
                headers=req_headers,
                timeout=FILE_TIMEOUT,
                allow_redirects=True,
                stream=True,
            ) as resp:
                if resp.status_code in RETRY_STATUSES and attempt < 2:
                    time.sleep(backoff_delays[attempt])
                    continue
                return inspect_file_response(resp, url)
        except requests.Timeout:
            if attempt < 2:
                time.sleep(backoff_delays[attempt])
                continue
            last_result = {
                "ok": False,
                "status": "TIMEOUT",
                "elapsed_sec": None,
                "size_bytes": None,
                "cd_filename": "",
                "tag": "โหลดไฟล์ช้าเกินกำหนด",
                "reason": f"ไฟล์ไม่ตอบสนองภายใน {FILE_TIMEOUT[1]} วินาที (ลองซ้ำ 3 รอบแล้วยังค้าง)",
                "tip": "ลองกดทดสอบดาวน์โหลดไฟล์ด้วยตัวเอง หากโหลดไม่ได้ให้แจ้งผู้ดูแลระบบ",
                "note": "",
                "pdf_deep": False,
                "priority": 2,
            }
        except Exception as e:
            if attempt < 2:
                time.sleep(backoff_delays[attempt])
                continue
            err_lower = str(e).lower()
            tag = "เชื่อมต่อไฟล์ไม่ได้"
            reason = "ไม่สามารถเข้าถึงลิงก์ไฟล์ดาวน์โหลดได้ในขณะนี้"
            if "ssl" in err_lower or "certificate" in err_lower:
                tag = "ความปลอดภัยลิงก์ไฟล์มีปัญหา"
                reason = "ใบรับรองความปลอดภัย (HTTPS) ของลิงก์ไฟล์มีปัญหา"
            elif url.startswith("http://"):
                tag = "เชื่อมต่อไม่ได้ (ลิงก์เก่า http://)"
                reason = "ลิงก์ไฟล์ยังใช้รูปแบบเก่า (http://) และไม่สามารถเชื่อมต่อได้"
            last_result = {
                "ok": False,
                "status": "ERROR",
                "elapsed_sec": None,
                "size_bytes": None,
                "cd_filename": "",
                "tag": tag,
                "reason": reason,
                "tip": "เข้าไปตรวจสอบลิงก์ไฟล์ในหน้าเว็บต้นทางแล้วอัปเดตให้ถูกต้อง",
                "note": "",
                "pdf_deep": False,
                "priority": 1,
            }
    return last_result


def translate_page_error(status, err: str, url: str):
    err_lower = (err or "").lower()
    if status == "TIMEOUT":
        return (
            "โหลดช้าเกินกำหนด",
            f"หน้าเว็บไม่ตอบสนองภายใน {PAGE_TIMEOUT[1]} วินาที (ลองซ้ำแล้วยังค้าง)",
            "ลองกดเปิดหน้าเว็บด้วยตัวเอง หากยังหมุนค้างนานให้แจ้งฝ่ายดูแลระบบ",
            2,
        )
    if isinstance(status, int):
        if status == 404:
            return (
                "ไม่พบหน้าเว็บ (404)",
                "ลิงก์หน้าเว็บนี้อาจถูกลบหรือเปลี่ยนที่อยู่แล้ว",
                "ตรวจสอบลิงก์เมนูในระบบหลังบ้านแล้วอัปเดตให้ชี้ไปยังหน้าใหม่",
                1,
            )
        if status == 403:
            return (
                "จำกัดสิทธิ์การเข้าถึง (403)",
                "หน้าเว็บไม่อนุญาตให้เข้าดูจากภายนอก",
                "เช็กการตั้งค่าสิทธิ์เผยแพร่ของหน้าเว็บนี้ในระบบหลังบ้าน",
                2,
            )
        if 500 <= status < 600:
            return (
                f"ระบบหน้าเว็บขัดข้อง (รหัส {status})",
                "เซิร์ฟเวอร์ของหน้าเว็บนี้เกิดข้อผิดพลาด (ลองซ้ำแล้วยังเปิดไม่ได้)",
                "ลองกดเปิดดู หากขึ้นหน้า Error เหมือนกันให้แจ้งผู้ดูแลระบบเว็บไซต์",
                1,
            )
        return (
            f"เปิดหน้าเว็บไม่ได้ (รหัส {status})",
            "หน้าเว็บไม่พร้อมใช้งานในขณะนี้",
            "กดปุ่มเปิดตรวจหน้าเว็บเพื่อเช็กอาการจริง",
            1,
        )
    if "ssl" in err_lower or "certificate" in err_lower:
        return (
            "ความปลอดภัยมีปัญหา",
            "ใบรับรองความปลอดภัย (HTTPS) ของหน้าเว็บนี้ไม่สมบูรณ์หรือหมดอายุ",
            "แจ้งผู้ดูแลระบบตรวจสอบใบรับรอง SSL",
            1,
        )
    if url.startswith("http://"):
        return (
            "เชื่อมต่อไม่ได้ (ลิงก์เก่า http://)",
            "ไม่สามารถเชื่อมต่อหน้าเว็บได้ และลิงก์ยังใช้รูปแบบเก่า (http://)",
            "เข้าไปแก้ลิงก์ในเมนูหลังบ้านให้เป็น https:// หรือเช็กว่าหน้าเว็บนี้ยังใช้งานอยู่ไหม",
            2,
        )
    return (
        "เชื่อมต่อไม่ได้",
        "ไม่สามารถเชื่อมต่อหน้าเว็บได้ในขณะนี้ (อาจปิดปรับปรุงหรือลิงก์ขัดข้อง)",
        "กดปุ่มเปิดตรวจหน้าเว็บ หากเปิดไม่ได้ให้แจ้งฝ่ายดูแลระบบ",
        1,
    )


def fetch_and_scan_page(session, page_item: dict, discover_subpages: bool = True):
    url = page_item["url"]
    req_headers = {}
    if page_item.get("parent_url"):
        req_headers["Referer"] = page_item["parent_url"]

    for attempt in range(3):
        try:
            with session.get(
                url,
                headers=req_headers,
                timeout=PAGE_TIMEOUT,
                allow_redirects=True,
                stream=True,
            ) as resp:
                status = resp.status_code
                if status in RETRY_STATUSES and attempt < 2:
                    time.sleep(RETRY_DELAY_SEC * (attempt + 1))
                    continue

                elapsed_sec = round(resp.elapsed.total_seconds(), 2)
                content_type = (resp.headers.get("Content-Type") or "").lower()

                if not (200 <= status < 400):
                    tag, reason, tip, prio = translate_page_error(status, "", url)
                    return {
                        "kind": "page",
                        "ok": False,
                        "status": status,
                        "elapsed_sec": elapsed_sec,
                        "tag": tag,
                        "reason": reason,
                        "tip": tip,
                        "priority": prio,
                        "subpages": [],
                        "files": [],
                    }

                is_non_html = bool(content_type) and (
                    "text/html" not in content_type and "xhtml" not in content_type
                )
                if is_non_html:
                    file_res = inspect_file_response(resp, url)
                    file_res["kind"] = "direct_file"
                    return file_res

                chunks = []
                total_read = 0
                for ch in resp.iter_content(chunk_size=32768):
                    if not ch:
                        continue
                    chunks.append(ch)
                    total_read += len(ch)
                    if total_read >= 3 * 1024 * 1024:
                        break
                raw_bytes = b"".join(chunks)
                encoding = resp.encoding or "utf-8"
                html_text = raw_bytes.decode(encoding, errors="replace")

            soup = BeautifulSoup(html_text, "html.parser")
            real_page_title = extract_page_title(soup, page_item["name"])
            full_body_text = soup.body.get_text(" ", strip=True) if soup.body else ""
            main_area = extract_main_content(soup)

            found_files = []
            found_subpages = []
            seen_urls = set()
            menu_origin = fix_thai_typos(page_item.get("menu_name") or page_item["name"])

            for a in main_area.find_all("a", href=True):
                raw_href = (a.get("href") or "").strip()
                if not raw_href or raw_href.startswith(("#", "javascript:", "mailto:", "tel:")):
                    continue

                full_url = urljoin(url, raw_href).split("#")[0].strip()
                if not is_planning_url(full_url):
                    continue
                if full_url == url or full_url in seen_urls:
                    continue
                seen_urls.add(full_url)

                link_text = a.get_text(" ", strip=True)
                if is_file_link_candidate(full_url, link_text, a):
                    label = infer_file_label(a, full_url, real_page_title)
                    found_files.append(
                        {
                            "name": label,
                            "url": full_url,
                            "file_ref": get_url_file_ref(full_url),
                            "menu_name": menu_origin,
                            "source_page_name": real_page_title,
                            "source_page_url": url,
                        }
                    )
                elif discover_subpages and not is_skippable_subpage(full_url):
                    sub_name = (
                        clean_document_title(link_text)[:160]
                        if link_text
                        else unquote(urlparse(full_url).path)[-80:]
                    )
                    if not sub_name:
                        sub_name = fix_thai_typos(link_text)[:160] or full_url[:100]
                    found_subpages.append(
                        {
                            "name": sub_name,
                            "url": full_url,
                            "menu_name": menu_origin,
                            "parent_menu": real_page_title,
                            "parent_url": url,
                        }
                    )

            total_in_page = len(found_files)
            for idx_in_page, f in enumerate(found_files, start=1):
                f["position_text"] = f"ไฟล์ที่ {idx_in_page} จาก {total_in_page} ไฟล์ในหน้านี้"

            clean_text = main_area.get_text(" ", strip=True)
            has_interactive_or_media = bool(
                main_area.find(
                    ["form", "input", "select", "textarea", "iframe", "embed", "object", "img", "table"]
                )
            )
            if (
                len(clean_text) < 20
                and len(full_body_text) < 80
                and not found_files
                and not found_subpages
                and not has_interactive_or_media
            ):
                return {
                    "kind": "page",
                    "ok": False,
                    "status": status,
                    "elapsed_sec": elapsed_sec,
                    "tag": "หน้าเว็บว่างเปล่า",
                    "reason": "หน้าเว็บเปิดติดแต่ไม่พบเนื้อหา ฟอร์ม หรือรายการเอกสารข้างในเลย",
                    "tip": "เปิดตรวจหน้าเว็บว่าข้อมูลหายหรือยังไม่ได้ลงประกาศเอกสาร",
                    "priority": 2,
                    "subpages": [],
                    "files": [],
                }

            return {
                "kind": "page",
                "ok": True,
                "status": status,
                "elapsed_sec": elapsed_sec,
                "tag": "",
                "reason": "",
                "tip": "",
                "priority": 3,
                "subpages": found_subpages[:MAX_SUBPAGES_PER_MENU],
                "files": found_files,
            }

        except requests.Timeout:
            if attempt < 2:
                time.sleep(RETRY_DELAY_SEC * (attempt + 1))
                continue
            tag, reason, tip, prio = translate_page_error("TIMEOUT", "", url)
            return {
                "kind": "page",
                "ok": False,
                "status": "TIMEOUT",
                "elapsed_sec": None,
                "tag": tag,
                "reason": reason,
                "tip": tip,
                "priority": prio,
                "subpages": [],
                "files": [],
            }
        except Exception as e:
            if attempt < 2:
                time.sleep(RETRY_DELAY_SEC * (attempt + 1))
                continue
            tag, reason, tip, prio = translate_page_error("ERROR", str(e)[:200], url)
            return {
                "kind": "page",
                "ok": False,
                "status": "ERROR",
                "elapsed_sec": None,
                "tag": tag,
                "reason": reason,
                "tip": tip,
                "priority": prio,
                "subpages": [],
                "files": [],
            }


def check_ssl_days_left(domain: str):
    if not domain:
        return None
    try:
        ctx = ssl.create_default_context()
        with socket.create_connection((domain, 443), timeout=5) as sock:
            with ctx.wrap_socket(sock, server_hostname=domain) as ssock:
                cert = ssock.getpeercert()
                exp_str = cert["notAfter"]
                exp_dt = datetime.strptime(exp_str, "%b %d %H:%M:%S %Y %Z").replace(
                    tzinfo=timezone.utc
                )
                return (exp_dt - datetime.now(timezone.utc)).days
    except Exception:
        return None


def summarize_speed(avg_sec):
    if avg_sec is None:
        return "ไม่สามารถวัดได้", "#94a3b8", "ไม่มีข้อมูลความเร็ว", 1
    if avg_sec < 1.5:
        return "ตอบสนองเร็วมาก", "#008f5a", f"เฉลี่ย {avg_sec:.2f} วินาที", 4
    if avg_sec < 3.5:
        return "ตอบสนองปกติ", "#0284c7", f"เฉลี่ย {avg_sec:.2f} วินาที", 3
    return "โหลดค่อนข้างช้า", "#d97706", f"เฉลี่ย {avg_sec:.2f} วินาที", 2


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
            "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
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


def generate_animated_hud_gif(
    health_pct: float,
    all_good: bool,
    total_ok: int,
    total_checked: int,
    pdf_deep_count: int,
):
    """สร้างภาพ Animated GIF มาตรวัดวงแหวน HUD + หลอด % ขยับได้ (โทนโปร่งขาว-เขียวกรมอนามัย)"""
    if not (HAS_PIL and ENABLE_ANIMATED_HUD_GIF):
        return None

    try:
        W, H = 590, 128
        bg_panel = (247, 252, 249)
        border_panel = (204, 233, 219)
        white = (255, 255, 255)
        slate_dark = (15, 23, 42)
        slate_muted = (100, 116, 139)

        if all_good:
            accent = (0, 143, 90)
            accent_hi = (52, 211, 153)
            ring_bg = (236, 253, 245)
            inactive_seg = (228, 242, 235)
            chip_bg = (230, 247, 239)
            chip_fg = (0, 107, 66)
            status_label = "NORMAL 100%"
        elif health_pct >= 80:
            accent = (0, 153, 99)
            accent_hi = (52, 211, 153)
            ring_bg = (236, 253, 245)
            inactive_seg = (254, 205, 211)
            chip_bg = (255, 251, 235)
            chip_fg = (180, 83, 9)
            status_label = "CHECK REQUIRED"
        else:
            accent = (225, 29, 72)
            accent_hi = (251, 113, 133)
            ring_bg = (255, 241, 242)
            inactive_seg = (255, 228, 230)
            chip_bg = (254, 242, 242)
            chip_fg = (190, 18, 60)
            status_label = "ACTION NEEDED"

        total_segments = 24
        target_segments = int(round((health_pct / 100.0) * total_segments))
        if health_pct > 0 and target_segments < 1:
            target_segments = 1
        if all_good:
            target_segments = total_segments
        elif target_segments >= total_segments:
            target_segments = total_segments - 1

        font_pct = _load_hud_font(18, bold=True)
        font_sub = _load_hud_font(9, bold=True)
        font_title = _load_hud_font(12, bold=True)
        font_chip = _load_hud_font(10, bold=True)

        frames = []
        durations = []
        build_steps = 12
        idle_steps = 6
        total_frames = build_steps + idle_steps

        cx, cy = 66, 64

        for f_idx in range(total_frames):
            img = Image.new("RGB", (W, H), white)
            draw = ImageDraw.Draw(img)

            # กรอบพื้นหลังโค้งมนโทนโปร่ง
            draw.rounded_rectangle(
                [1, 1, W - 2, H - 2],
                radius=16,
                fill=bg_panel,
                outline=border_panel,
                width=2,
            )

            # คำนวณค่าความคืบหน้าของเฟรมนี้
            if f_idx < build_steps:
                t = (f_idx + 1) / float(build_steps)
                eased = 1.0 - ((1.0 - t) ** 2)
                cur_pct = round(health_pct * eased, 1)
                cur_segs = int(round(target_segments * eased))
            else:
                cur_pct = health_pct
                cur_segs = target_segments

            # --- ฝั่งซ้าย: วงแหวน HUD ซ้อน 2 ชั้น ---
            draw.ellipse([cx - 46, cy - 46, cx + 46, cy + 46], fill=ring_bg, outline=accent, width=3)

            # วงแหวนประหมุนตามเฟรม
            rot_offset = f_idx * 15
            for deg in range(0, 360, 30):
                start_a = deg + rot_offset
                end_a = start_a + 16
                draw.arc(
                    [cx - 39, cy - 39, cx + 39, cy + 39],
                    start=start_a,
                    end=end_a,
                    fill=accent_hi,
                    width=2,
                )

            draw.ellipse([cx - 33, cy - 33, cx + 33, cy + 33], fill=white, outline=border_panel, width=1)

            pct_str = f"{cur_pct:.1f}%"
            draw.text((cx, cy - 7), pct_str, fill=accent, font=font_pct, anchor="mm")
            draw.text((cx, cy + 12), "HEALTH", fill=slate_muted, font=font_sub, anchor="mm")

            # --- ฝั่งขวา: หัวข้อ + หลอดสเกลแนวตั้ง 24 ช่อง ---
            rx1, rx2 = 130, W - 18
            top_y = 22

            draw.text(
                (rx1, top_y),
                f"SYSTEM READINESS  ({total_ok}/{total_checked})",
                fill=slate_dark,
                font=font_title,
                anchor="lm",
            )

            # ขีดเฉียง /////// เคลื่อนไหว
            slash_chars = ["/", "/", "/", "/", "/", "/", "/"]
            active_slash = f_idx % len(slash_chars)
            for s_i in range(len(slash_chars)):
                sx = rx2 - (len(slash_chars) - s_i) * 8
                s_col = accent if s_i == active_slash else accent_hi
                draw.text((sx, top_y), "/", fill=s_col, font=font_title, anchor="mm")

            # กรอบหลอด HUD
            bar_top = 38
            bar_bot = 74
            draw.rounded_rectangle(
                [rx1, bar_top, rx2, bar_bot],
                radius=9,
                fill=white,
                outline=accent_hi if all_good else border_panel,
                width=2,
            )

            inner_x1 = rx1 + 8
            inner_x2 = rx2 - 8
            gap = 3
            seg_w = (inner_x2 - inner_x1 - (gap * (total_segments - 1))) / float(total_segments)

            shimmer_pos = (f_idx - build_steps) * 4 if f_idx >= build_steps else -10

            for s_idx in range(total_segments):
                sx1 = int(round(inner_x1 + s_idx * (seg_w + gap)))
                sx2 = int(round(sx1 + seg_w))
                if s_idx < cur_segs:
                    if abs(s_idx - shimmer_pos) <= 1:
                        s_color = accent_hi
                    else:
                        s_color = accent
                else:
                    s_color = inactive_seg

                draw.rounded_rectangle(
                    [sx1, bar_top + 7, sx2, bar_bot - 7],
                    radius=2,
                    fill=s_color,
                )

            # แถวล่าง: จุดไฟ Pulse + ข้อความสถานะ
            bot_y = 96
            pulse_on = (f_idx % 2 == 0)
            dot_col = accent if pulse_on else accent_hi
            dot_r = 4 if pulse_on else 3
            draw.ellipse([rx1 + 4 - dot_r, bot_y - dot_r, rx1 + 4 + dot_r, bot_y + dot_r], fill=dot_col)

            sub_info = (
                f"PDF DEEP SCAN: {pdf_deep_count} FILES VERIFIED"
                if HAS_PYPDF
                else "ALL DOCUMENTS & PAGES VERIFIED"
            )
            draw.text((rx1 + 14, bot_y), sub_info, fill=slate_muted, font=font_sub, anchor="lm")

            # ป้ายชิปสถานะมุมขวาล่าง
            chip_w = 114
            chip_x1 = rx2 - chip_w
            draw.rounded_rectangle(
                [chip_x1, bot_y - 10, rx2, bot_y + 10],
                radius=10,
                fill=chip_bg,
                outline=border_panel,
                width=1,
            )
            draw.text(
                ((chip_x1 + rx2) // 2, bot_y),
                status_label,
                fill=chip_fg,
                font=font_chip,
                anchor="mm",
            )

            # แปลงเป็นโหมด Palette (P) เพื่อลดขนาดไฟล์ GIF ให้เล็กที่สุดและคมชัด
            q_img = img.quantize(colors=48, method=Image.Quantize.MEDIANCUT)
            frames.append(q_img)
            if f_idx == total_frames - 1:
                durations.append(2400)
            elif f_idx >= build_steps:
                durations.append(160)
            else:
                durations.append(75)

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
        gif_data = out.getvalue()
        print(f"สร้างมาตรวัด HUD เคลื่อนไหว (.gif) สำเร็จ ขนาด {format_size(len(gif_data))}", flush=True)
        return gif_data
    except Exception as e:
        print(f"ไม่สามารถสร้าง HUD GIF ได้ (สลับใช้มาตรวัด HTML แทน): {e}", flush=True)
        return None


def build_hud_gauge_panel(
    health_pct: float,
    all_good: bool,
    deep_badge_text: str,
    total_ok: int,
    total_checked: int,
    use_animated_gif: bool = False,
):
    """มาตรวัดวงแหวน + หลอดเปอร์เซ็นต์แบบแท่งสเกลแนวตั้ง (รองรับทั้ง Animated GIF และ HTML)"""
    if use_animated_gif:
        alt_text = f"ความพร้อมใช้งานรวม {health_pct}% ({total_ok}/{total_checked}) - {deep_badge_text}"
        return f"""
          <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="margin-top:16px;">
            <tr>
              <td align="center">
                <img src="cid:hud_gauge" alt="{html.escape(alt_text, quote=True)}" width="590"
                     style="display:block; width:100%; max-width:590px; height:auto; border-radius:16px; border:0;" />
              </td>
            </tr>
          </table>
        """

    if all_good:
        accent_color = "#008f5a"
        ring_mid_color = "#6ee7b7"
        ring_outer_bg = "#ecfdf5"
        frame_border = "#86efac"
        inactive_seg = "#e4f2eb"
        slash_color = "#34d399"
        chip_bg = "#e6f7ef"
        chip_border = "#a7f3d0"
        chip_fg = "#006b42"
        status_code = "NORMAL 100%"
    elif health_pct >= 80:
        accent_color = "#009963"
        ring_mid_color = "#6ee7b7"
        ring_outer_bg = "#ecfdf5"
        frame_border = "#86efac"
        inactive_seg = "#fecdd3"
        slash_color = "#10b981"
        chip_bg = "#fffbeb"
        chip_border = "#fde68a"
        chip_fg = "#b45309"
        status_code = "CHECK REQUIRED"
    else:
        accent_color = "#e11d48"
        ring_mid_color = "#fda4af"
        ring_outer_bg = "#fff1f2"
        frame_border = "#fda4af"
        inactive_seg = "#ffe4e6"
        slash_color = "#fb7185"
        chip_bg = "#fef2f2"
        chip_border = "#fecaca"
        chip_fg = "#be123c"
        status_code = "ACTION NEEDED"

    total_segments = 24
    active_segments = int(round((health_pct / 100.0) * total_segments))
    if health_pct > 0 and active_segments < 1:
        active_segments = 1
    if all_good:
        active_segments = total_segments
    elif active_segments >= total_segments:
        active_segments = total_segments - 1

    segment_cells = []
    for i in range(total_segments):
        is_lit = i < active_segments
        seg_bg = accent_color if is_lit else inactive_seg
        pad_right = "2px" if i < total_segments - 1 else "0"
        segment_cells.append(
            f'<td style="padding-right:{pad_right};">'
            f'<div style="height:18px; background-color:{seg_bg}; border-radius:2px; font-size:1px; line-height:18px;">&nbsp;</div>'
            f"</td>"
        )

    return f"""
      <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="margin-top:16px; background:#f7fcf9; border:1px solid #cce9db; border-radius:16px;">
        <tr>
          <td style="padding:16px 18px;">
            <table role="presentation" width="100%" cellspacing="0" cellpadding="0">
              <tr>
                <td width="102" valign="middle" align="center" style="padding-right:16px;">
                  <table role="presentation" cellspacing="0" cellpadding="0" style="width:94px; height:94px; border-radius:50%; border:2.5px solid {accent_color}; background:{ring_outer_bg};">
                    <tr>
                      <td align="center" valign="middle" style="padding:4px;">
                        <table role="presentation" cellspacing="0" cellpadding="0" style="width:80px; height:80px; border-radius:50%; border:1.5px dashed {ring_mid_color}; background:#ffffff;">
                          <tr>
                            <td align="center" valign="middle">
                              <div style="font-family:Consolas,'Segoe UI',monospace; font-size:18px; font-weight:700; color:{accent_color}; line-height:1.1;">
                                {health_pct}%
                              </div>
                              <div style="font-family:Consolas,'Segoe UI',monospace; font-size:8.5px; font-weight:700; color:#64748b; letter-spacing:1px; margin-top:2px;">
                                HEALTH
                              </div>
                            </td>
                          </tr>
                        </table>
                      </td>
                    </tr>
                  </table>
                </td>
                <td valign="middle">
                  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="margin-bottom:7px;">
                    <tr>
                      <td style="font-size:13px; font-weight:700; color:#0f172a;">
                        ความพร้อมใช้งานรวม <span style="color:#047857; font-weight:600;">({total_ok}/{total_checked})</span>
                      </td>
                      <td align="right" style="font-family:Consolas,'Courier New',monospace; font-size:11px; font-weight:700; color:{slash_color}; letter-spacing:1.5px;">
                        ///////
                      </td>
                    </tr>
                  </table>
                  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background:#ffffff; border:1.5px solid {frame_border}; border-radius:10px;">
                    <tr>
                      <td style="padding:6px 7px;">
                        <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="table-layout:fixed;">
                          <tr>
                            {''.join(segment_cells)}
                          </tr>
                        </table>
                      </td>
                    </tr>
                  </table>
                  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="margin-top:8px;">
                    <tr>
                      <td style="font-size:11.5px; color:#475569; line-height:1.4;">
                        {html.escape(deep_badge_text)}
                      </td>
                      <td align="right" valign="middle" style="padding-left:8px; white-space:nowrap;">
                        <span style="display:inline-block; background:{chip_bg}; border:1px solid {chip_border}; color:{chip_fg}; font-family:Consolas,'Segoe UI',monospace; font-size:9.5px; font-weight:700; padding:2px 8px; border-radius:999px;">
                          {status_code}
                        </span>
                      </td>
                    </tr>
                  </table>
                </td>
              </tr>
            </table>
          </td>
        </tr>
      </table>
    """


def build_email_html(
    date_th: str,
    time_th: str,
    total_pages: int,
    ok_pages: int,
    total_files: int,
    ok_files: int,
    pdf_deep_count: int,
    issue_items: list,
    min_ssl_days,
    avg_sec,
    logo_src: str = "",
    use_animated_gif: bool = False,
):
    menu_display = fix_thai_typos(TARGET_MENU_NAME)
    total_checked = total_pages + total_files
    total_ok = ok_pages + ok_files
    issue_count = len(issue_items)
    all_good = issue_count == 0
    health_pct = round((total_ok / total_checked) * 100, 1) if total_checked > 0 else 0.0

    if all_good:
        pill_bg = "#ecfdf5"
        pill_border = "#a7f3d0"
        pill_text_color = "#065f46"
        pill_dot = "#059669"
        pill_text = "สถานะปกติทั้งหมด"
    else:
        pill_bg = "#fef2f2"
        pill_border = "#fecaca"
        pill_text_color = "#b91c1c"
        pill_dot = "#e11d48"
        pill_text = f"ต้องตรวจสอบ {issue_count} จุด"

    speed_label, speed_dot, speed_sub, signal_level = summarize_speed(avg_sec)

    signal_bars = []
    bar_heights = (6, 10, 14, 18)
    for lvl_idx, h_px in enumerate(bar_heights, start=1):
        bar_c = speed_dot if lvl_idx <= signal_level else "#dcebe3"
        signal_bars.append(
            f'<td valign="bottom" style="padding-left:2.5px;">'
            f'<div style="width:4.5px; height:{h_px}px; background:{bar_c}; border-radius:2px; font-size:1px; line-height:{h_px}px;">&nbsp;</div>'
            f"</td>"
        )
    signal_widget = f'<table role="presentation" cellspacing="0" cellpadding="0"><tr>{"".join(signal_bars)}</tr></table>'

    if min_ssl_days is None:
        ssl_label = "ไม่มีข้อมูล HTTPS"
        ssl_dot = "#94a3b8"
        ssl_sub = "ไม่พบลิงก์ HTTPS"
    elif min_ssl_days <= 30:
        ssl_label = "ใกล้หมดอายุ"
        ssl_dot = "#d97706"
        ssl_sub = f"เหลือ {min_ssl_days} วัน • ควรต่ออายุ"
    else:
        ssl_label = "ปลอดภัยปกติ"
        ssl_dot = "#008f5a"
        ssl_sub = f"ใช้งานได้อีก {min_ssl_days} วัน"

    logo_cell_html = ""
    if logo_src:
        safe_logo_src = html.escape(logo_src, quote=True)
        logo_td_width = LOGO_SIZE_PX + 20
        logo_cell_html = f"""
          <td width="{logo_td_width}" valign="middle" style="padding-right:16px;">
            <table role="presentation" cellspacing="0" cellpadding="0" style="border-radius:50%; border:2px solid #10b981; background:#ecfdf5; padding:3px;">
              <tr>
                <td>
                  <img src="{safe_logo_src}" alt="" width="{LOGO_SIZE_PX}" height="{LOGO_SIZE_PX}"
                       style="display:block; width:{LOGO_SIZE_PX}px; height:{LOGO_SIZE_PX}px; object-fit:cover; border-radius:50%; background:#ffffff;" />
                </td>
              </tr>
            </table>
          </td>
        """

    deep_badge_text = (
        f"เปิดตรวจโครงสร้างไฟล์ PDF แล้ว {pdf_deep_count} ไฟล์"
        if HAS_PYPDF
        else "ตรวจหัวไฟล์และขนาดไฟล์ทั้งหมด"
    )

    hud_gauge_html = build_hud_gauge_panel(
        health_pct=health_pct,
        all_good=all_good,
        deep_badge_text=deep_badge_text,
        total_ok=total_ok,
        total_checked=total_checked,
        use_animated_gif=use_animated_gif,
    )

    if issue_items:
        shown_issues = issue_items[:MAX_ISSUES_IN_EMAIL]
        hidden_count = max(0, len(issue_items) - len(shown_issues))
        cards = []
        for idx, item in enumerate(shown_issues, start=1):
            is_file = item["item_type"] == "file"
            type_badge_bg = "#ecfdf5" if is_file else "#f0f9ff"
            type_badge_border = "#a7f3d0" if is_file else "#bae6fd"
            type_badge_color = "#047857" if is_file else "#0369a1"
            type_label = "ไฟล์เอกสาร" if is_file else "หน้าเว็บ"

            safe_tag = html.escape(fix_thai_typos(item["tag"]))
            safe_name = html.escape(fix_thai_typos(item["name"]))
            safe_reason = html.escape(fix_thai_typos(item["reason"]))
            safe_tip = html.escape(fix_thai_typos(item["tip"]))
            safe_url = html.escape(item["url"], quote=True)
            safe_url_text = html.escape(item["url"])

            menu_clean = fix_thai_typos(item.get("menu_name", ""))
            source_clean = fix_thai_typos(item.get("source_page_name", ""))

            loc_rows = []
            if menu_clean and menu_clean != source_clean:
                loc_rows.append(
                    f"<div><strong style='color:#007a4d;'>หมวดเมนู:</strong> {html.escape(menu_clean)}</div>"
                )
            if source_clean:
                loc_rows.append(
                    f"<div><strong style='color:#007a4d;'>อยู่ในหน้าเว็บ:</strong> {html.escape(source_clean)}</div>"
                )
            if item.get("position_text"):
                pos_extra = (
                    f" &bull; รหัส/ชื่อไฟล์ท้ายลิงก์: <code style='color:#047857; background:#e6f7ef; padding:1px 6px; border-radius:5px;'>{html.escape(item['file_ref'])}</code>"
                    if item.get("file_ref")
                    else ""
                )
                loc_rows.append(
                    f"<div><strong style='color:#007a4d;'>ตำแหน่งในหน้า:</strong> {html.escape(item['position_text'])}{pos_extra}</div>"
                )
            elif item.get("file_ref") and is_file:
                loc_rows.append(
                    f"<div><strong style='color:#007a4d;'>รหัส/ชื่อไฟล์:</strong> <code style='color:#047857; background:#e6f7ef; padding:1px 6px; border-radius:5px;'>{html.escape(item['file_ref'])}</code></div>"
                )
            loc_rows.append(
                f"<div style='margin-top:4px; font-family:Consolas,\"Courier New\",monospace; font-size:11px; color:#64748b; word-break:break-all;'><strong style='color:#334155;'>ลิงก์:</strong> {safe_url_text}</div>"
            )

            location_box_html = f"""
              <div style="background:#f7fcf9; border:1px solid #d9efe4; border-radius:11px; padding:10px 13px; font-size:12.5px; color:#334155; line-height:1.65; margin-bottom:11px;">
                {''.join(loc_rows)}
              </div>
            """

            buttons_html = f"""
              <a href="{safe_url}" target="_blank" style="display:inline-block; background:#008253; color:#ffffff; text-decoration:none; font-size:13px; font-weight:600; padding:8px 16px; border-radius:9px; margin-right:8px; margin-bottom:6px;">
                {"ทดสอบลิงก์ไฟล์" if is_file else "เปิดตรวจหน้าเว็บ"} &#8594;
              </a>
            """
            if is_file and item.get("source_page_url"):
                safe_src_url = html.escape(item["source_page_url"], quote=True)
                buttons_html += f"""
                  <a href="{safe_src_url}" target="_blank" style="display:inline-block; background:#ffffff; border:1px solid #a7d7bf; color:#006b42; text-decoration:none; font-size:13px; font-weight:600; padding:7px 14px; border-radius:9px; margin-bottom:6px;">
                    เปิดหน้าเว็บที่เก็บไฟล์ &#8599;
                  </a>
                """

            cards.append(
                f"""
                <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background:#ffffff; border:1px solid #e2ece7; border-left:4px solid #e11d48; border-radius:14px; margin-bottom:14px;">
                  <tr>
                    <td style="padding:17px 18px;">
                      <div style="margin-bottom:8px;">
                        <span style="display:inline-block; background:{type_badge_bg}; border:1px solid {type_badge_border}; color:{type_badge_color}; font-size:11px; font-weight:700; padding:3px 10px; border-radius:999px; margin-right:6px;">
                          {type_label}
                        </span>
                        <span style="display:inline-block; background:#fef2f2; border:1px solid #fecaca; color:#be123c; font-size:11px; font-weight:700; padding:3px 10px; border-radius:999px;">
                          &#9679; {safe_tag}
                        </span>
                      </div>
                      <div style="font-size:15px; font-weight:700; color:#0f172a; line-height:1.45; margin-bottom:10px;">
                        {idx}. {safe_name}
                      </div>
                      {location_box_html}
                      <div style="font-size:13.5px; color:#334155; line-height:1.55; margin-bottom:10px;">
                        <strong style="color:#be123c;">อาการที่พบ:</strong> {safe_reason}
                      </div>
                      <div style="background:#fffbeb; border:1px solid #fde68a; border-radius:10px; padding:9px 12px; font-size:12.5px; color:#78350f; line-height:1.5; margin-bottom:13px;">
                        <strong>วิธีตรวจสอบต่อ:</strong> {safe_tip}
                      </div>
                      <div>{buttons_html}</div>
                    </td>
                  </tr>
                </table>
                """
            )

        extra_note = ""
        if hidden_count > 0:
            extra_note = f"""
              <div style="background:#fffbeb; border:1px solid #fde68a; border-radius:10px; padding:11px 14px; font-size:13px; color:#92400e; margin-bottom:14px;">
                ยังมีรายการที่ต้องตรวจสอบอีก <strong>{hidden_count} รายการ</strong> (ดูรายชื่อครบทั้งหมดได้ที่หน้า GitHub Actions Log)
              </div>
            """

        issue_section_html = f"""
            <div style="margin-top:24px;">
              <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="margin-bottom:12px;">
                <tr>
                  <td style="font-size:15px; font-weight:700; color:#064e3b;">
                    รายการที่ควรตรวจสอบ (เรียงตามความสำคัญ)
                  </td>
                  <td align="right">
                    <span style="display:inline-block; background:#fef2f2; color:#be123c; border:1px solid #fecaca; font-size:12px; font-weight:700; padding:3px 11px; border-radius:999px;">
                      {issue_count} รายการ
                    </span>
                  </td>
                </tr>
              </table>
              {''.join(cards)}
              {extra_note}
            </div>
        """
    else:
        issue_section_html = f"""
            <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="margin-top:22px; background:#f2fbf7; border:1px solid #a7f3d0; border-radius:16px;">
              <tr>
                <td align="center" style="padding:26px 20px;">
                  <div style="width:48px; height:48px; line-height:48px; border-radius:50%; background:#008f5a; color:#ffffff; font-size:22px; font-weight:700; text-align:center; margin:0 auto 12px auto;">
                    &#10003;
                  </div>
                  <div style="font-size:17px; font-weight:700; color:#065f46; margin-bottom:6px;">
                    หน้าเว็บและไฟล์เอกสารทั้งหมดพร้อมใช้งาน 100%
                  </div>
                  <div style="font-size:13.5px; color:#047857; line-height:1.5;">
                    ตรวจลึกครบ {total_pages} หน้าเว็บ และ {total_files} ไฟล์เอกสาร ไม่พบไฟล์เสีย ไฟล์ว่าง หรือลิงก์ขัดข้องครับ
                  </div>
                </td>
              </tr>
            </table>
        """

    normal_note_html = ""
    if total_ok > 0 and issue_count > 0:
        normal_note_html = f"""
            <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="margin-top:6px; background:#f2fbf7; border:1px solid #b7ebcf; border-radius:12px;">
              <tr>
                <td style="padding:13px 16px; font-size:13.5px; color:#065f46;">
                  <span style="display:inline-block; width:20px; height:20px; line-height:20px; text-align:center; border-radius:50%; background:#008f5a; color:#ffffff; font-size:12px; font-weight:700; margin-right:8px; vertical-align:middle;">&#10003;</span>
                  <span style="vertical-align:middle;">หน้าเว็บอีก <strong>{ok_pages} หน้า</strong> และไฟล์เอกสารอีก <strong>{ok_files} ไฟล์</strong> เปิดใช้งานได้ตามปกติทั้งหมด</span>
                </td>
              </tr>
            </table>
        """

    issue_num_color = "#e11d48" if issue_count > 0 else "#008f5a"
    issue_card_bg = "#fff8f8" if issue_count > 0 else "#ffffff"
    issue_card_border = "#fecdd3" if issue_count > 0 else "#dcebe3"
    issue_top_bar = "#e11d48" if issue_count > 0 else "#008f5a"
    safe_base_url = html.escape(BASE_URL, quote=True)

    return f"""<!DOCTYPE html>
<html lang="th">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
</head>
<body style="margin:0; padding:0; background-color:#f2f8f5; font-family:Tahoma,'Segoe UI','Leelawadee UI',Arial,sans-serif; color:#0f172a;">
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background-color:#f2f8f5; padding:26px 12px;">
    <tr>
      <td align="center">
        <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="max-width:650px; background:#ffffff; border-radius:22px; overflow:hidden; border:1px solid #d4e9de;">

          <!-- TOP ANAMAI EMERALD ACCENT BAR -->
          <tr>
            <td style="background-color:#008253; background-image:linear-gradient(90deg, #006b42 0%, #009963 55%, #34d399 100%); height:6px; line-height:6px; font-size:1px;">
              &nbsp;
            </td>
          </tr>

          <!-- CLEAN AIRY OFFICIAL HEADER -->
          <tr>
            <td style="background:#ffffff; padding:24px 26px 20px 26px; border-bottom:1px solid #e6f2ec;">
              <table role="presentation" width="100%" cellspacing="0" cellpadding="0">
                <tr>
                  {logo_cell_html}
                  <td valign="middle">
                    <div style="font-size:13px; font-weight:700; color:#007a4d; line-height:1.4;">
                      {html.escape(ORG_FULL_NAME)}
                    </div>
                    <div style="font-size:21px; font-weight:700; color:#0f172a; line-height:1.35; margin-top:2px;">
                      รายงานตรวจเว็บและไฟล์เอกสาร
                    </div>
                    <div style="margin-top:9px;">
                      <span style="display:inline-block; background:{pill_bg}; border:1px solid {pill_border}; color:{pill_text_color}; font-size:12px; font-weight:700; padding:4px 12px; border-radius:999px;">
                        <span style="color:{pill_dot};">&#9679;</span>&nbsp;{pill_text}
                      </span>
                    </div>
                  </td>
                </tr>
              </table>

              <!-- AIRY METADATA STRIP -->
              <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="margin-top:16px; background:#f8fcfa; border:1px solid #e2f0e8; border-radius:10px;">
                <tr>
                  <td style="padding:9px 13px; font-size:12.5px; color:#475569; line-height:1.5;">
                    เมนูที่ตรวจ: <strong style="color:#065f46;">{html.escape(menu_display)}</strong> (เจาะลึก 3 ชั้น)
                    &nbsp;&bull;&nbsp;
                    <span style="color:#334155;">{html.escape(date_th)} เวลา {html.escape(time_th)}</span>
                  </td>
                </tr>
              </table>

              <!-- HUD GAUGE + SEGMENTED PROGRESS BAR -->
              {hud_gauge_html}
            </td>
          </tr>

          <!-- MAIN AIRY DASHBOARD BODY -->
          <tr>
            <td style="padding:22px 26px 26px 26px; background:#ffffff;">

              <!-- CLEAN MODERN KPI CARDS -->
              <table role="presentation" width="100%" cellspacing="0" cellpadding="0">
                <tr>
                  <td width="33.33%" style="padding-right:6px;">
                    <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background:#ffffff; border:1px solid #dcebe3; border-top:3px solid #0ea5e9; border-radius:14px;">
                      <tr>
                        <td align="center" style="padding:14px 8px;">
                          <div style="font-family:Consolas,'Segoe UI',monospace; font-size:9.5px; font-weight:700; color:#0284c7; letter-spacing:1px; margin-bottom:2px;">WEB PAGES</div>
                          <div style="font-size:12px; font-weight:600; color:#475569; margin-bottom:5px;">หน้าเว็บที่ตรวจ</div>
                          <div style="font-family:Consolas,'Segoe UI',monospace; font-size:24px; font-weight:700; color:#0f172a; line-height:1.1;">{ok_pages}/{total_pages}</div>
                          <div style="font-size:11px; color:#64748b; margin-top:4px;">ปกติ / ทั้งหมด</div>
                        </td>
                      </tr>
                    </table>
                  </td>
                  <td width="33.33%" style="padding:0 3px;">
                    <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background:#ffffff; border:1px solid #cce9db; border-top:3px solid #008f5a; border-radius:14px;">
                      <tr>
                        <td align="center" style="padding:14px 8px;">
                          <div style="font-family:Consolas,'Segoe UI',monospace; font-size:9.5px; font-weight:700; color:#008f5a; letter-spacing:1px; margin-bottom:2px;">DOCUMENTS</div>
                          <div style="font-size:12px; font-weight:600; color:#475569; margin-bottom:5px;">ไฟล์เอกสารย่อย</div>
                          <div style="font-family:Consolas,'Segoe UI',monospace; font-size:24px; font-weight:700; color:#007a4d; line-height:1.1;">{ok_files}/{total_files}</div>
                          <div style="font-size:11px; color:#059669; margin-top:4px;">เปิดได้ / ทั้งหมด</div>
                        </td>
                      </tr>
                    </table>
                  </td>
                  <td width="33.33%" style="padding-left:6px;">
                    <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background:{issue_card_bg}; border:1px solid {issue_card_border}; border-top:3px solid {issue_top_bar}; border-radius:14px;">
                      <tr>
                        <td align="center" style="padding:14px 8px;">
                          <div style="font-family:Consolas,'Segoe UI',monospace; font-size:9.5px; font-weight:700; color:{issue_num_color}; letter-spacing:1px; margin-bottom:2px;">ALERTS</div>
                          <div style="font-size:12px; font-weight:600; color:#475569; margin-bottom:5px;">ต้องตรวจสอบ</div>
                          <div style="font-family:Consolas,'Segoe UI',monospace; font-size:24px; font-weight:700; color:{issue_num_color}; line-height:1.1;">{issue_count}</div>
                          <div style="font-size:11px; color:{issue_num_color}; margin-top:4px;">{"ควรเช็กด่วน" if issue_count > 0 else "ไม่พบจุดเสีย"}</div>
                        </td>
                      </tr>
                    </table>
                  </td>
                </tr>
              </table>

              <!-- TELEMETRY STRIP -->
              <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="margin-top:12px;">
                <tr>
                  <td width="50%" style="padding-right:6px;">
                    <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background:#f9fdfb; border:1px solid #dcebe3; border-radius:14px;">
                      <tr>
                        <td style="padding:13px 15px;">
                          <table role="presentation" width="100%" cellspacing="0" cellpadding="0">
                            <tr>
                              <td>
                                <div style="font-size:11px; font-weight:700; color:#047857; margin-bottom:3px;">
                                  ความเร็วการตอบสนอง
                                </div>
                                <div style="font-size:14px; font-weight:700; color:#0f172a;">
                                  <span style="color:{speed_dot};">&#9679;</span>&nbsp;{html.escape(speed_label)}
                                </div>
                                <div style="font-size:12px; color:#64748b; margin-top:2px;">
                                  {html.escape(speed_sub)}
                                </div>
                              </td>
                              <td align="right" valign="bottom">
                                {signal_widget}
                              </td>
                            </tr>
                          </table>
                        </td>
                      </tr>
                    </table>
                  </td>
                  <td width="50%" style="padding-left:6px;">
                    <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background:#f9fdfb; border:1px solid #dcebe3; border-radius:14px;">
                      <tr>
                        <td style="padding:13px 15px;">
                          <div style="font-size:11px; font-weight:700; color:#047857; margin-bottom:3px;">
                            ความปลอดภัยเว็บไซต์ (HTTPS)
                          </div>
                          <div style="font-size:14px; font-weight:700; color:#0f172a;">
                            <span style="color:{ssl_dot};">&#9679;</span>&nbsp;{html.escape(ssl_label)}
                          </div>
                          <div style="font-size:12px; color:#64748b; margin-top:2px;">
                            {html.escape(ssl_sub)}
                          </div>
                        </td>
                      </tr>
                    </table>
                  </td>
                </tr>
              </table>

              {issue_section_html}
              {normal_note_html}
            </td>
          </tr>

          <!-- CLEAN AIRY FOOTER -->
          <tr>
            <td style="background:#f6fbf8; border-top:1px solid #dcebe3; padding:18px 26px; text-align:center;">
              <a href="{safe_base_url}" target="_blank" style="display:inline-block; background:#ffffff; border:1px solid #9bd7ba; color:#007a4d; text-decoration:none; font-size:12.5px; font-weight:600; padding:8px 16px; border-radius:9px; margin-bottom:10px;">
                เปิดหน้าหลักเว็บไซต์กองแผนงาน กรมอนามัย &#8599;
              </a>
              <div style="font-size:12px; color:#64748b; line-height:1.6;">
                ระบบตรวจเอกสารอัตโนมัติ &bull; {html.escape(ORG_FULL_NAME)} (planning.anamai.moph.go.th)
              </div>
            </td>
          </tr>

        </table>
      </td>
    </tr>
  </table>
</body>
</html>"""


def build_email_plain(
    date_th: str,
    time_th: str,
    total_pages: int,
    ok_pages: int,
    total_files: int,
    ok_files: int,
    issue_items: list,
    min_ssl_days,
):
    menu_display = fix_thai_typos(TARGET_MENU_NAME)
    lines = [
        f"{ORG_FULL_NAME} — รายงานตรวจเว็บและไฟล์เอกสาร เมนู: {menu_display}",
        f"ประจำวันที่ {date_th} เวลา {time_th}",
        f"หน้าเว็บ: ปกติ {ok_pages}/{total_pages} | ไฟล์เอกสารย่อย: ปกติ {ok_files}/{total_files} | ต้องตรวจสอบ: {len(issue_items)}",
        "",
    ]
    if issue_items:
        lines.append("รายการที่ควรตรวจสอบ:")
        for idx, item in enumerate(issue_items, start=1):
            label = "ไฟล์" if item["item_type"] == "file" else "หน้าเว็บ"
            lines.append(f"{idx}. [{label} | {fix_thai_typos(item['tag'])}] {fix_thai_typos(item['name'])}")
            if item.get("menu_name"):
                lines.append(f"   หมวดเมนู: {fix_thai_typos(item['menu_name'])}")
            if item.get("source_page_name"):
                lines.append(f"   อยู่ในหน้า: {fix_thai_typos(item['source_page_name'])}")
            if item.get("position_text"):
                lines.append(f"   ตำแหน่ง: {item['position_text']} (รหัส: {item.get('file_ref', '-')})")
            lines.append(f"   สาเหตุ: {fix_thai_typos(item['reason'])}")
            lines.append(f"   ลิงก์: {item['url']}")
    else:
        lines.append("หน้าเว็บและไฟล์เอกสารทั้งหมดพร้อมใช้งาน 100%")

    if min_ssl_days is not None:
        lines.append(f"\nความปลอดภัยเว็บไซต์ (HTTPS): ใช้งานได้อีก {min_ssl_days} วัน")

    return "\n".join(lines)


def send_morning_email(
    subject: str,
    plain_body: str,
    html_body: str,
    logo_info: dict,
    hud_gif_bytes: bytes = None,
):
    sender = os.environ["GMAIL_SENDER"]
    app_password = os.environ["GMAIL_APP_PASSWORD"]
    receiver = os.environ["GMAIL_RECEIVER"]

    has_cid_logo = logo_info.get("mode") == "cid" and logo_info.get("bytes")
    has_hud_gif = bool(hud_gif_bytes)

    if has_cid_logo or has_hud_gif:
        msg = MIMEMultipart("related")
        msg["Subject"] = subject
        msg["From"] = sender
        msg["To"] = receiver

        msg_alt = MIMEMultipart("alternative")
        msg_alt.attach(MIMEText(plain_body, "plain", "utf-8"))
        msg_alt.attach(MIMEText(html_body, "html", "utf-8"))
        msg.attach(msg_alt)

        if has_cid_logo:
            img = MIMEImage(logo_info["bytes"], _subtype=logo_info["subtype"])
            img.add_header("Content-ID", "<planning_logo>")
            img.add_header("X-Attachment-Id", "planning_logo")
            img.add_header("Content-Disposition", "inline")
            msg.attach(img)

        if has_hud_gif:
            gif_img = MIMEImage(hud_gif_bytes, _subtype="gif")
            gif_img.add_header("Content-ID", "<hud_gauge>")
            gif_img.add_header("X-Attachment-Id", "hud_gauge")
            gif_img.add_header("Content-Disposition", "inline")
            msg.attach(gif_img)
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

    print(
        f"สถานะโหมดตรวจ PDF (pypdf): {'เปิดใช้งาน (ตรวจหน้า 1 และรองรับเอกสาร 1 หน้า)' if HAS_PYPDF else 'ตรวจหัวไฟล์+ขนาด'} | โหมด HUD เคลื่อนไหว (Pillow): {'พร้อมใช้งาน' if HAS_PIL else 'ไม่ได้ติดตั้ง (ใช้ HTML)'}",
        flush=True,
    )

    menu_targets = crawl_download_menu(session, BASE_URL)

    https_domains = sorted(
        {t["domain"] for t in menu_targets if t["url"].startswith("https://") and t["domain"]}
    )
    ssl_cache = {}
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        fut_map = {executor.submit(check_ssl_days_left, d): d for d in https_domains}
        for fut in as_completed(fut_map):
            ssl_cache[fut_map[fut]] = fut.result()

    valid_ssl_days = [d for d in ssl_cache.values() if d is not None]
    min_ssl_days = min(valid_ssl_days) if valid_ssl_days else None

    visited_pages = {BASE_URL}
    for t in menu_targets:
        visited_pages.add(t["url"])

    total_pages = 0
    ok_pages = 0
    total_files = 0
    ok_files = 0
    pdf_deep_count = 0
    valid_secs = []
    issue_items = []

    discovered_subpages = []
    seen_subpage_urls = set(visited_pages)
    discovered_files = []
    seen_file_urls = set()

    print(f"[ขั้นที่ 2] กำลังสแกนหน้าหมวดหมู่ในเมนู {len(menu_targets)} หน้า ...", flush=True)
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        fut_to_item = {
            executor.submit(
                fetch_and_scan_page,
                session,
                {**item, "menu_name": item["name"], "parent_url": BASE_URL},
                True,
            ): item
            for item in menu_targets
        }
        for fut in as_completed(fut_to_item):
            item = fut_to_item[fut]
            res = fut.result()
            if isinstance(res.get("elapsed_sec"), (int, float)):
                valid_secs.append(res["elapsed_sec"])

            if res["kind"] == "direct_file":
                total_files += 1
                seen_file_urls.add(item["url"])
                if res.get("pdf_deep"):
                    pdf_deep_count += 1
                if res["ok"]:
                    ok_files += 1
                else:
                    issue_items.append(
                        {
                            "item_type": "file",
                            "raw_status": res.get("status"),
                            "name": fix_thai_typos(res.get("cd_filename") or item["name"]),
                            "url": item["url"],
                            "file_ref": get_url_file_ref(item["url"]),
                            "menu_name": f"เมนู {TARGET_MENU_NAME}",
                            "source_page_name": f"เมนู {TARGET_MENU_NAME}",
                            "source_page_url": BASE_URL,
                            "position_text": "",
                            "tag": res["tag"],
                            "reason": res["reason"],
                            "tip": res["tip"],
                            "priority": res.get("priority", 1),
                        }
                    )
            else:
                total_pages += 1
                if res["ok"]:
                    ok_pages += 1
                    for f in res["files"]:
                        if f["url"] not in seen_file_urls and len(discovered_files) < MAX_TOTAL_FILES:
                            seen_file_urls.add(f["url"])
                            discovered_files.append(f)
                    for sp in res["subpages"]:
                        if sp["url"] not in seen_subpage_urls and len(discovered_subpages) < MAX_TOTAL_SUBPAGES:
                            seen_subpage_urls.add(sp["url"])
                            discovered_subpages.append(sp)
                else:
                    issue_items.append(
                        {
                            "item_type": "page",
                            "raw_status": res.get("status"),
                            "name": fix_thai_typos(item["name"]),
                            "url": item["url"],
                            "file_ref": "",
                            "menu_name": f"เมนู {TARGET_MENU_NAME}",
                            "source_page_name": f"เมนู {TARGET_MENU_NAME}",
                            "source_page_url": BASE_URL,
                            "position_text": "",
                            "tag": res["tag"],
                            "reason": res["reason"],
                            "tip": res["tip"],
                            "priority": res.get("priority", 1),
                        }
                    )

    print(f"[ขั้นที่ 3] พบหน้ารายการย่อย {len(discovered_subpages)} หน้า — กำลังเข้าไปดึงไฟล์ดาวน์โหลด ...", flush=True)
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        fut_to_sp = {
            executor.submit(fetch_and_scan_page, session, sp, False): sp
            for sp in discovered_subpages
        }
        for fut in as_completed(fut_to_sp):
            sp = fut_to_sp[fut]
            res = fut.result()
            if isinstance(res.get("elapsed_sec"), (int, float)):
                valid_secs.append(res["elapsed_sec"])

            if res["kind"] == "direct_file":
                total_files += 1
                seen_file_urls.add(sp["url"])
                if res.get("pdf_deep"):
                    pdf_deep_count += 1
                if res["ok"]:
                    ok_files += 1
                else:
                    issue_items.append(
                        {
                            "item_type": "file",
                            "raw_status": res.get("status"),
                            "name": fix_thai_typos(res.get("cd_filename") or sp["name"]),
                            "url": sp["url"],
                            "file_ref": get_url_file_ref(sp["url"]),
                            "menu_name": fix_thai_typos(sp.get("menu_name", "")),
                            "source_page_name": fix_thai_typos(sp.get("parent_menu", "")),
                            "source_page_url": sp.get("parent_url", ""),
                            "position_text": "",
                            "tag": res["tag"],
                            "reason": res["reason"],
                            "tip": res["tip"],
                            "priority": res.get("priority", 1),
                        }
                    )
            else:
                total_pages += 1
                if res["ok"]:
                    ok_pages += 1
                    for f in res["files"]:
                        if f["url"] not in seen_file_urls and len(discovered_files) < MAX_TOTAL_FILES:
                            seen_file_urls.add(f["url"])
                            discovered_files.append(f)
                else:
                    issue_items.append(
                        {
                            "item_type": "page",
                            "raw_status": res.get("status"),
                            "name": fix_thai_typos(sp["name"]),
                            "url": sp["url"],
                            "file_ref": "",
                            "menu_name": fix_thai_typos(sp.get("menu_name", "")),
                            "source_page_name": fix_thai_typos(sp.get("parent_menu", "")),
                            "source_page_url": sp.get("parent_url", ""),
                            "position_text": "",
                            "tag": res["tag"],
                            "reason": res["reason"],
                            "tip": res["tip"],
                            "priority": res.get("priority", 1),
                        }
                    )

    print(f"[ขั้นที่ 4] พบไฟล์เอกสารย่อยทั้งหมด {len(discovered_files)} ไฟล์ — กำลังตรวจความสมบูรณ์ทีละไฟล์ ...", flush=True)
    completed_files = 0
    with ThreadPoolExecutor(max_workers=FILE_CHECK_WORKERS) as executor:
        fut_to_file = {
            executor.submit(check_file_deep, session, f, True): f
            for f in discovered_files
        }
        for fut in as_completed(fut_to_file):
            f = fut_to_file[fut]
            res = fut.result()
            completed_files += 1
            total_files += 1

            if isinstance(res.get("elapsed_sec"), (int, float)):
                valid_secs.append(res["elapsed_sec"])
            if res.get("pdf_deep"):
                pdf_deep_count += 1

            if res["ok"]:
                ok_files += 1
                print(
                    f"  [ไฟล์ {completed_files}/{len(discovered_files)}] ผ่าน ({format_size(res['size_bytes'])}) | {res['note']} | {f['name'][:60]}",
                    flush=True,
                )
            else:
                display_name = fix_thai_typos(f["name"])
                if res.get("cd_filename") and res["cd_filename"] not in display_name:
                    display_name = f"{display_name} ({res['cd_filename']})"
                print(
                    f"  [ไฟล์ {completed_files}/{len(discovered_files)}] พบปัญหา: {res['tag']} | {display_name[:70]} -> {f['url']}",
                    flush=True,
                )
                issue_items.append(
                    {
                        "item_type": "file",
                        "raw_status": res.get("status"),
                        "name": display_name,
                        "url": f["url"],
                        "file_ref": f.get("file_ref") or get_url_file_ref(f["url"]),
                        "menu_name": fix_thai_typos(f.get("menu_name", "")),
                        "source_page_name": fix_thai_typos(f.get("source_page_name", "")),
                        "source_page_url": f.get("source_page_url", ""),
                        "position_text": f.get("position_text", ""),
                        "tag": res["tag"],
                        "reason": res["reason"],
                        "tip": res["tip"],
                        "priority": res.get("priority", 1),
                    }
                )

    transient_candidates = [
        it for it in issue_items if it.get("raw_status") in RETRY_STATUSES or it.get("raw_status") == "TIMEOUT"
    ]
    if transient_candidates:
        print(
            f"[ขั้นที่ 5] พัก 5 วินาที แล้วทดสอบเปิดเดี่ยวซ้ำเฉพาะรายการที่ติด 500/ช้า ({len(transient_candidates)} รายการ) ...",
            flush=True,
        )
        time.sleep(5.0)
        fresh_session = create_session()
        confirmed_issues = []
        for it in issue_items:
            if it not in transient_candidates:
                confirmed_issues.append(it)
                continue

            time.sleep(1.0)
            if it["item_type"] == "file":
                recheck = check_file_deep(
                    fresh_session,
                    {"url": it["url"], "source_page_url": it.get("source_page_url", "")},
                    polite_pause=False,
                )
                if recheck["ok"]:
                    ok_files += 1
                    if recheck.get("pdf_deep"):
                        pdf_deep_count += 1
                    print(f"  [ตรวจซ้ำยืนยัน] เปิดได้ปกติแล้ว (ตัดออกจากรายการเสีย): {it['name'][:65]}", flush=True)
                else:
                    it["tag"] = recheck["tag"]
                    it["reason"] = recheck["reason"]
                    confirmed_issues.append(it)
            else:
                recheck = fetch_and_scan_page(
                    fresh_session,
                    {"name": it["name"], "url": it["url"], "parent_url": it.get("source_page_url", BASE_URL)},
                    discover_subpages=False,
                )
                if recheck["ok"]:
                    ok_pages += 1
                    print(f"  [ตรวจซ้ำยืนยัน] หน้าเว็บเปิดได้ปกติแล้ว (ตัดออกจากรายการเสีย): {it['name'][:65]}", flush=True)
                else:
                    it["tag"] = recheck["tag"]
                    it["reason"] = recheck["reason"]
                    confirmed_issues.append(it)

        issue_items = confirmed_issues

    if min_ssl_days is not None and min_ssl_days <= 30:
        issue_items.insert(
            0,
            {
                "item_type": "page",
                "name": "ใบรับรองความปลอดภัยเว็บไซต์ (HTTPS / SSL)",
                "url": BASE_URL,
                "file_ref": "",
                "menu_name": "ทั้งเว็บไซต์กองแผนงาน",
                "source_page_name": "ทั้งเว็บไซต์กองแผนงาน",
                "source_page_url": BASE_URL,
                "position_text": "",
                "tag": "ใบรับรองใกล้หมดอายุ",
                "reason": f"ใบรับรองความปลอดภัย (HTTPS) เหลือเวลาใช้งานอีก {min_ssl_days} วัน",
                "tip": "แจ้งฝ่ายไอทีเตรียมต่ออายุใบรับรองก่อนครบกำหนด",
                "priority": 0,
            },
        )

    issue_items.sort(key=lambda x: (x.get("priority", 2), 0 if x["item_type"] == "file" else 1))

    now_th = datetime.now(TH_TZ)
    date_th, time_th = format_thai_datetime(now_th)
    avg_sec = (sum(valid_secs) / len(valid_secs)) if valid_secs else None

    total_checked = total_pages + total_files
    total_ok = ok_pages + ok_files
    all_good = len(issue_items) == 0
    health_pct = round((total_ok / total_checked) * 100, 1) if total_checked > 0 else 0.0

    hud_gif_bytes = generate_animated_hud_gif(
        health_pct=health_pct,
        all_good=all_good,
        total_ok=total_ok,
        total_checked=total_checked,
        pdf_deep_count=pdf_deep_count,
    )

    menu_display = fix_thai_typos(TARGET_MENU_NAME)
    issue_count = len(issue_items)
    if issue_count == 0:
        subject = f"[ปกติ 100%] ตรวจเว็บและไฟล์ {total_files} ไฟล์ เมนู {menu_display} ({date_th})"
    else:
        subject = f"[พบ {issue_count} จุดต้องเช็ก] ตรวจเว็บและไฟล์ เมนู {menu_display} ({date_th})"

    plain_body = build_email_plain(
        date_th, time_th, total_pages, ok_pages, total_files, ok_files, issue_items, min_ssl_days
    )
    html_body = build_email_html(
        date_th,
        time_th,
        total_pages,
        ok_pages,
        total_files,
        ok_files,
        pdf_deep_count,
        issue_items,
        min_ssl_days,
        avg_sec,
        logo_src=logo_info["url"],
        use_animated_gif=bool(hud_gif_bytes),
    )

    send_morning_email(subject, plain_body, html_body, logo_info, hud_gif_bytes=hud_gif_bytes)
    print(
        f"เสร็จสมบูรณ์! ตรวจหน้าเว็บ {ok_pages}/{total_pages} หน้า และไฟล์เอกสาร {ok_files}/{total_files} ไฟล์ (PDF ตรวจโครงสร้าง: {pdf_deep_count} ไฟล์)",
        flush=True,
    )


if __name__ == "__main__":
    main()
