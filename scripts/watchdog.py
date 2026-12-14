import html
import io
import math
import os
import re
import shutil
import smtplib
import socket
import ssl
import subprocess
import tempfile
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

# Direct Link โลโก้กองแผนงาน (ใช้เป็นแหล่งสำรองหากยังไม่ได้อัปโหลดไฟล์ logo.png / logo.jpg ลงใน Repo)
CUSTOM_LOGO_URL = "https://i.postimg.cc/Njp510Cj/Gemini-Generated-Image-eu6fm9eu6fm9eu6f.jpg"

# ขนาดโลโก้ในหัวรายงาน (พิกเซล)
LOGO_SIZE_PX = 84

# เปิด/ปิดเอฟเฟกต์เคลื่อนไหวในอีเมล (.gif)
ENABLE_ANIMATED_HUD_GIF = True

# อัปโหลด .gif และโลโก้ขึ้น Branch แยกของ GitHub เพื่อซ่อนป้ายไฟล์แนบ (noname) หน้ากล่องจดหมาย Gmail 100%
HOST_ASSETS_ON_GITHUB_BRANCH = True
GITHUB_ASSETS_BRANCH = "hud-assets"

# ไฟล์โลโก้ใน Repo (สคริปต์จะตรวจสอบรายการเหล่านี้ก่อนเป็นอันดับแรก)
LOCAL_LOGO_CANDIDATE_PATHS = (
    "assets/logo.png",
    "assets/logo.jpg",
    "assets/logo.jpeg",
    "assets/logo.webp",
    "assets/logo.jfif",
    "assets/images.jfif",
    "logo.png",
    "logo.jpg",
    "logo.jpeg",
    "logo.webp",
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


def _resample_lanczos():
    return getattr(getattr(Image, "Resampling", None), "LANCZOS", Image.LANCZOS)


def prepare_logo_bytes(data: bytes, subtype: str):
    """ครอปและย่อรูปโลโก้เป็นสี่เหลี่ยมจัตุรัส 2x Retina เพื่อให้แสดงผลคมชัดไม่ยืดเบี้ยวใน Gmail"""
    if not (data and HAS_PIL):
        return data, subtype
    try:
        with Image.open(io.BytesIO(data)) as im:
            has_alpha = im.mode in ("RGBA", "LA") or (
                im.mode == "P" and "transparency" in im.info
            )
            im = im.convert("RGBA") if has_alpha else im.convert("RGB")
            w, h = im.size
            side = min(w, h)
            left = (w - side) // 2
            top = (h - side) // 2
            im = im.crop((left, top, left + side, top + side))
            target_px = LOGO_SIZE_PX * 2
            im = im.resize((target_px, target_px), resample=_resample_lanczos())
            buf = io.BytesIO()
            if has_alpha:
                im.save(buf, format="PNG", optimize=True)
                return buf.getvalue(), "png"
            im.save(buf, format="JPEG", quality=92, optimize=True)
            return buf.getvalue(), "jpeg"
    except Exception as e:
        print(f"ปรับขนาดโลโก้ไม่สำเร็จ (ใช้ไฟล์ต้นฉบับแทน): {e}", flush=True)
        return data, subtype


def resolve_email_logo(session):
    """ค้นหาไฟล์โลโก้จากใน Repo ก่อน แล้วค่อยดึงจาก Direct Link เพื่อนำไปฝากบน Branch hud-assets"""
    repo_root = Path(__file__).resolve().parent.parent
    for root in (repo_root, Path.cwd()):
        for rel_path in LOCAL_LOGO_CANDIDATE_PATHS:
            candidate = root / rel_path
            if candidate.is_file():
                try:
                    data = candidate.read_bytes()
                    subtype = detect_image_subtype(data)
                    if data and subtype:
                        print(f"พบไฟล์โลโก้ใน Repo: {candidate} ({subtype})", flush=True)
                        return {
                            "mode": "bytes",
                            "url": "cid:planning_logo",
                            "bytes": data,
                            "subtype": subtype,
                        }
                except Exception as e:
                    print(f"อ่านไฟล์โลโก้ {candidate} ไม่สำเร็จ: {e}", flush=True)

    candidate_urls = []
    if CUSTOM_LOGO_URL.strip():
        candidate_urls.append(CUSTOM_LOGO_URL.strip())

    repo_env = (os.environ.get("GITHUB_REPOSITORY") or "").strip()
    if repo_env:
        for rel in ("logo.png", "logo.jpg", "logo.jpeg", "assets/logo.png", "assets/logo.jpg"):
            candidate_urls.append(f"https://raw.githubusercontent.com/{repo_env}/main/{rel}")

    for url in candidate_urls:
        try:
            resp = session.get(
                url,
                headers={
                    "User-Agent": HEADERS["User-Agent"],
                    "Accept": "image/avif,image/webp,image/png,image/jpeg,*/*;q=0.8",
                    "Referer": "https://postimg.cc/",
                },
                timeout=(5, 10),
                allow_redirects=True,
            )
            subtype = detect_image_subtype(resp.content) if resp.status_code == 200 else None
            if resp.status_code == 200 and len(resp.content) > 100 and subtype:
                print(f"ดึงไฟล์โลโก้จากลิงก์สำเร็จ: {url} ({subtype})", flush=True)
                return {
                    "mode": "bytes",
                    "url": "cid:planning_logo",
                    "bytes": resp.content,
                    "subtype": subtype,
                }
            print(f"โหลดภาพโลโก้จาก {url} ไม่สำเร็จ (HTTP {resp.status_code})", flush=True)
        except Exception as e:
            print(f"เชื่อมต่อลิงก์โลโก้ {url} ไม่สำเร็จ: {e}", flush=True)

    print("ไม่พบไฟล์โลโก้ใหม่ (จะตรวจหาโลโก้เดิมใน hud-assets หรืออัปโหลดไฟล์ logo.jpg / logo.png ไว้ใน Repo)", flush=True)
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


def _lerp_color(c1, c2, t: float):
    t = max(0.0, min(1.0, t))
    return (
        int(round(c1[0] + (c2[0] - c1[0]) * t)),
        int(round(c1[1] + (c2[1] - c1[1]) * t)),
        int(round(c1[2] + (c2[2] - c1[2]) * t)),
    )


def _quantize_clean(img, colors: int = 128):
    """แปลงเป็นโหมด Palette แบบคมชัดไร้จุดแตก (No Dither)"""
    method = getattr(getattr(Image, "Quantize", None), "FASTOCTREE", 2)
    dither = getattr(getattr(Image, "Dither", None), "NONE", 0)
    return img.quantize(colors=colors, method=method, dither=dither)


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


def _draw_hud_corner_brackets(
    draw,
    x1: int,
    y1: int,
    x2: int,
    y2: int,
    arm: int,
    width: int,
    colors: tuple,
    dot_r: int = 0,
):
    """วาดมุมฉาก HUD ทั้ง 4 มุม (TL, TR, BL, BR) พร้อมจุดแสงเน้นมุม"""
    c_tl, c_tr, c_bl, c_br = colors
    draw.line([(x1, y1 + arm), (x1, y1), (x1 + arm, y1)], fill=c_tl, width=width, joint="curve")
    draw.line([(x2 - arm, y1), (x2, y1), (x2, y1 + arm)], fill=c_tr, width=width, joint="curve")
    draw.line([(x1, y2 - arm), (x1, y2), (x1 + arm, y2)], fill=c_bl, width=width, joint="curve")
    draw.line([(x2 - arm, y2), (x2, y2), (x2, y2 - arm)], fill=c_br, width=width, joint="curve")

    if dot_r > 0:
        for (px, py, col) in (
            (x1, y1, c_tl),
            (x2, y1, c_tr),
            (x1, y2, c_bl),
            (x2, y2, c_br),
        ):
            draw.ellipse([px - dot_r, py - dot_r, px + dot_r, py + dot_r], fill=col)


def generate_top_beam_gif(all_good: bool):
    """สร้างแถบแสงสแกนสีเขียวกรมอนามัยวิ่งผ่านขอบบนสุดของอีเมล (.gif น้ำหนักเบา)"""
    if not (HAS_PIL and ENABLE_ANIMATED_HUD_GIF):
        return None
    try:
        W, H = 650, 8
        c_left = (0, 107, 66)
        c_mid = (0, 153, 99)
        c_right = (52, 211, 153)
        beam_peak = (209, 250, 229) if all_good else (254, 243, 199)

        base_row = []
        for x in range(W):
            u = x / float(W - 1)
            if u < 0.55:
                col = _lerp_color(c_left, c_mid, u / 0.55)
            else:
                col = _lerp_color(c_mid, c_right, (u - 0.55) / 0.45)
            base_row.append(col)

        frames = []
        n_frames = 18
        for fi in range(n_frames):
            img = Image.new("RGB", (W, H), c_mid)
            draw = ImageDraw.Draw(img)
            center_x = -80 + (W + 160) * (fi / float(n_frames - 1))
            beam_half = 85.0
            for x in range(W):
                dist = abs(x - center_x)
                col = base_row[x]
                if dist < beam_half:
                    glow = math.cos((dist / beam_half) * (math.pi / 2.0)) ** 2
                    col = _lerp_color(col, beam_peak, glow * 0.85)
                draw.line([(x, 0), (x, H - 1)], fill=col)
            frames.append(_quantize_clean(img, colors=64))

        out = io.BytesIO()
        frames[0].save(
            out,
            format="GIF",
            save_all=True,
            append_images=frames[1:],
            duration=[80] * (n_frames - 1) + [900],
            loop=0,
            optimize=True,
        )
        return out.getvalue()
    except Exception as e:
        print(f"สร้าง Top Beam GIF ไม่สำเร็จ: {e}", flush=True)
        return None


def generate_alert_header_gif(issue_count: int):
    """สร้างแถบหัวข้อเน้นจุดเสียเคลื่อนไหว (มุมฉากแดงกระพริบ + จุดเรดาร์ + เส้นสแกน)"""
    if not (HAS_PIL and ENABLE_ANIMATED_HUD_GIF and issue_count > 0):
        return None
    try:
        W, H = 590, 48
        S = 2
        OUT_W, OUT_H = int(round(W * 1.25)), int(round(H * 1.25))

        bg_soft = (255, 245, 246)
        border_soft = (254, 205, 211)
        crimson = (225, 29, 72)
        crimson_hi = (251, 113, 133)
        crimson_deep = (159, 18, 57)
        white = (255, 255, 255)

        font_main = _load_hud_font(12 * S, bold=True)
        font_badge = _load_hud_font(10 * S, bold=True)

        frames = []
        n_frames = 14
        for fi in range(n_frames):
            img = Image.new("RGB", (W * S, H * S), white)
            draw = ImageDraw.Draw(img)

            phase = (fi / float(n_frames)) * 2.0 * math.pi
            pulse = 0.5 + 0.5 * math.sin(phase)

            draw.rounded_rectangle(
                [2 * S, 2 * S, (W - 2) * S, (H - 2) * S],
                radius=12 * S,
                fill=bg_soft,
                outline=_lerp_color(border_soft, crimson_hi, pulse * 0.45),
                width=int(1.5 * S),
            )

            c_on = _lerp_color(crimson_hi, crimson, pulse)
            c_off = _lerp_color(border_soft, crimson_hi, 1.0 - pulse)
            _draw_hud_corner_brackets(
                draw,
                9 * S,
                8 * S,
                (W - 9) * S,
                (H - 8) * S,
                arm=11 * S,
                width=2 * S,
                colors=(c_on, c_off, c_off, c_on),
                dot_r=int(1.8 * S),
            )

            scan_x = int((28 + (W - 140) * (fi / float(n_frames - 1))) * S)
            draw.rounded_rectangle(
                [scan_x, (H - 4) * S, scan_x + 84 * S, (H - 2) * S],
                radius=1 * S,
                fill=_lerp_color(crimson_hi, crimson, 0.7),
            )

            rx, ry = 32 * S, (H // 2) * S
            halo_r = int((6 + 5 * pulse) * S)
            halo_col = _lerp_color(crimson_hi, bg_soft, pulse * 0.75)
            draw.ellipse([rx - halo_r, ry - halo_r, rx + halo_r, ry + halo_r], outline=halo_col, width=2 * S)
            draw.ellipse([rx - 5 * S, ry - 5 * S, rx + 5 * S, ry + 5 * S], fill=crimson)

            title_txt = "PRIORITY INSPECTION REQUIRED"
            draw.text((52 * S, ry), title_txt, fill=crimson_deep, font=font_main, anchor="lm")

            badge_txt = f"{issue_count} ALERTS" if issue_count > 1 else "1 ALERT"
            tb = draw.textbbox((0, 0), badge_txt, font=font_badge)
            bw = (tb[2] - tb[0]) + 26 * S
            bx2 = (W - 22) * S
            bx1 = bx2 - bw
            badge_bg = _lerp_color(white, (254, 226, 226), pulse * 0.55)
            draw.rounded_rectangle(
                [bx1, ry - 12 * S, bx2, ry + 12 * S],
                radius=12 * S,
                fill=badge_bg,
                outline=c_on,
                width=int(1.6 * S),
            )
            draw.text(((bx1 + bx2) // 2, ry), badge_txt, fill=crimson_deep, font=font_badge, anchor="mm")

            out_img = img.resize((OUT_W, OUT_H), resample=_resample_lanczos())
            frames.append(_quantize_clean(out_img, colors=96))

        out = io.BytesIO()
        frames[0].save(
            out,
            format="GIF",
            save_all=True,
            append_images=frames[1:],
            duration=[95] * n_frames,
            loop=0,
            optimize=True,
        )
        return out.getvalue()
    except Exception as e:
        print(f"สร้าง Alert Banner GIF ไม่สำเร็จ: {e}", flush=True)
        return None


def generate_animated_hud_gif(
    health_pct: float,
    all_good: bool,
