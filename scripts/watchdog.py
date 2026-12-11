import html
import os
import smtplib
import socket
import ssl
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

BASE_URL = "https://planning.anamai.moph.go.th/th/home"
TARGET_MENU_NAME = "ดาวน์โหลดเอกสาร"
REQUIRED_DOMAIN_KEYWORD = "planning"
HEADERS = {
    "User-Agent": "AnamaiPlanning-InternWatchdog/1.0 (+public-link-check)"
}
TH_TZ = timezone(timedelta(hours=7))
MAX_WORKERS = 5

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


def format_thai_datetime(dt: datetime):
    thai_year = dt.year + 543
    date_th = f"{dt.day} {THAI_MONTHS[dt.month]} {thai_year}"
    time_th = dt.strftime("%H:%M น.")
    return date_th, time_th


def _collect_valid_links(container, base_url: str, limit: int = 120):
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
        text = a.get_text(" ", strip=True)
        name = text if text else (parsed.path or full_url)
        found.append({"name": name[:80], "url": full_url, "domain": parsed.hostname})

        if len(found) >= limit:
            break
    return found


def crawl_download_menu(base_url: str):
    print(f"กำลังดึงลิงก์เฉพาะเมนู '{TARGET_MENU_NAME}' จาก {base_url} ...", flush=True)
    resp = requests.get(base_url, headers=HEADERS, timeout=(8, 15))
    resp.raise_for_status()
    resp.encoding = resp.apparent_encoding or "utf-8"

    soup = BeautifulSoup(resp.text, "html.parser")

    candidates = []
    for el in soup.find_all(["a", "button", "span", "div", "li"]):
        txt = el.get_text(" ", strip=True)
        if txt == TARGET_MENU_NAME or (
            TARGET_MENU_NAME in txt and len(txt) <= len(TARGET_MENU_NAME) + 10
        ):
            candidates.append(el)

    raw_links = []
    for el in candidates:
        parent = el.parent
        for _ in range(4):
            if not parent:
                break
            links = _collect_valid_links(parent, base_url)
            if 4 <= len(links) <= 100:
                raw_links = links
                break
            parent = parent.parent
        if raw_links:
            break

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

    filtered_links = [
        item
        for item in raw_links
        if REQUIRED_DOMAIN_KEYWORD in (item["domain"] or "").lower()
    ]
    print(
        f"พบในเมนูทั้งหมด {len(raw_links)} รายการ -> กรองเฉพาะโดเมนที่มี '{REQUIRED_DOMAIN_KEYWORD}' เหลือ {len(filtered_links)} รายการ",
        flush=True,
    )
    return filtered_links


def check_url_status(url: str):
    try:
        with requests.get(
            url, headers=HEADERS, timeout=(5, 8), allow_redirects=True, stream=True
        ) as r:
            elapsed_sec = round(r.elapsed.total_seconds(), 2)
            return r.status_code, elapsed_sec, ""
    except requests.Timeout:
        return "TIMEOUT", None, "TIMEOUT"
    except Exception as e:
        return "ERROR", None, str(e)[:200]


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


def translate_issue_reason(status, err: str, ssl_days, url: str):
    reasons = []
    err_lower = (err or "").lower()

    if status == "TIMEOUT":
        reasons.append("หน้าเว็บโหลดช้าผิดปกติหรือไม่ตอบสนอง")
    elif isinstance(status, int):
        if status == 404:
            reasons.append("ไม่พบหน้าเว็บนี้ (ลิงก์อาจถูกลบหรือเปลี่ยนที่อยู่)")
        elif status == 403:
            reasons.append("ถูกจำกัดสิทธิ์ ไม่สามารถเข้าดูหน้าเว็บได้")
        elif 500 <= status < 600:
            reasons.append("ระบบหน้าเว็บขัดข้องชั่วคราว")
        elif status >= 400:
            reasons.append(f"หน้าเว็บไม่พร้อมใช้งาน (รหัส {status})")
    elif status == "ERROR":
        if "ssl" in err_lower or "certificate" in err_lower:
            reasons.append("ใบรับรองความปลอดภัย (HTTPS) มีปัญหา")
        elif "nameresolution" in err_lower or "getaddrinfo" in err_lower:
            reasons.append("ไม่พบที่อยู่เว็บไซต์นี้")
        elif url.startswith("http://"):
            reasons.append("ไม่สามารถเชื่อมต่อหน้าเว็บได้ (อาจปิดปรับปรุงหรือใช้ลิงก์แบบเก่า http://)")
        else:
            reasons.append("ไม่สามารถเชื่อมต่อหน้าเว็บได้ (อาจปิดปรับปรุงหรือลิงก์ขัดข้อง)")

    if ssl_days is not None and ssl_days <= 30:
        reasons.append(f"ใบรับรองความปลอดภัยใกล้หมดอายุ (เหลือ {ssl_days} วัน)")

    return " และ ".join(reasons) if reasons else "พบความผิดปกติ กรุณาตรวจสอบหน้าเว็บ"


def build_email_html(
    date_th: str,
    time_th: str,
    total: int,
    ok_count: int,
    issue_items: list,
    min_ssl_days,
):
    issue_count = len(issue_items)
    all_good = issue_count == 0

    header_bg = "#0f766e" if all_good else "#b45309"
    badge_bg = "#dcfce7" if all_good else "#fef3c7"
    badge_color = "#166534" if all_good else "#92400e"
    badge_text = (
        "ทุกเมนูใช้งานได้ปกติ"
        if all_good
        else f"พบ {issue_count} รายการที่ต้องตรวจสอบ"
    )

    if issue_items:
        cards = []
        for idx, item in enumerate(issue_items, start=1):
            safe_name = html.escape(item["name"])
            safe_reason = html.escape(item["reason"])
            safe_url = html.escape(item["url"], quote=True)
            cards.append(
                f"""
                <div style="background:#fff7f7; border:1px solid #fecaca; border-left:4px solid #dc2626; border-radius:8px; padding:14px 16px; margin-bottom:12px;">
                  <div style="font-size:15px; font-weight:700; color:#1f2937; margin-bottom:6px;">
                    {idx}. {safe_name}
                  </div>
                  <div style="font-size:14px; color:#b91c1c; margin-bottom:10px; line-height:1.5;">
                    สาเหตุ: {safe_reason}
                  </div>
                  <a href="{safe_url}" target="_blank" style="display:inline-block; background:#dc2626; color:#ffffff; text-decoration:none; font-size:13px; font-weight:600; padding:7px 14px; border-radius:6px;">
                    เปิดตรวจหน้าเว็บ &#8599;
                  </a>
                </div>
                """
            )
        issue_section_html = f"""
            <div style="margin-top:22px;">
              <div style="font-size:16px; font-weight:700; color:#991b1b; margin-bottom:12px;">
                รายการที่ต้องตรวจสอบ ({issue_count} รายการ)
              </div>
              {''.join(cards)}
            </div>
        """
    else:
        issue_section_html = """
            <div style="margin-top:22px; background:#ecfdf5; border:1px solid #a7f3d0; border-radius:10px; padding:18px; text-align:center;">
              <div style="font-size:16px; font-weight:700; color:#065f46; margin-bottom:4px;">
                ทุกรายการเปิดใช้งานได้ตามปกติ
              </div>
              <div style="font-size:14px; color:#047857;">
                ไม่พบลิงก์เสียหรือปัญหาการเชื่อมต่อในเมนูนี้ครับ
              </div>
            </div>
        """

    if ok_count > 0 and issue_count > 0:
        normal_note_html = f"""
            <div style="margin-top:14px; background:#f0fdf4; border:1px solid #bbf7d0; border-radius:8px; padding:12px 14px; font-size:14px; color:#166534;">
              &#10004; เมนูอื่นอีก <strong>{ok_count} รายการ</strong> เปิดใช้งานได้ตามปกติทั้งหมด
            </div>
        """
    else:
        normal_note_html = ""

    if min_ssl_days is not None:
        if min_ssl_days <= 30:
            ssl_box_html = f"""
                <div style="margin-top:12px; background:#fffbeb; border:1px solid #fde68a; border-radius:8px; padding:12px 14px; font-size:13px; color:#92400e;">
                  &#9888; ความปลอดภัยเว็บไซต์ (HTTPS): ใกล้หมดอายุ (เหลือ {min_ssl_days} วัน) ควรแจ้งต่ออายุใบรับรอง
                </div>
            """
        else:
            ssl_box_html = f"""
                <div style="margin-top:12px; background:#f8fafc; border:1px solid #e2e8f0; border-radius:8px; padding:12px 14px; font-size:13px; color:#475569;">
                  &#128274; ความปลอดภัยเว็บไซต์ (HTTPS): <strong>ปกติ</strong> (ใช้งานได้อีก {min_ssl_days} วัน)
                </div>
            """
    else:
        ssl_box_html = ""

    issue_num_color = "#dc2626" if issue_count > 0 else "#64748b"
    issue_box_bg = "#fef2f2" if issue_count > 0 else "#f8fafc"
    issue_box_border = "#fecaca" if issue_count > 0 else "#e2e8f0"

    return f"""<!DOCTYPE html>
<html lang="th">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
</head>
<body style="margin:0; padding:0; background-color:#f1f5f9; font-family:'Sarabun','Segoe UI',Tahoma,Arial,sans-serif; color:#1e293b;">
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background-color:#f1f5f9; padding:24px 12px;">
    <tr>
      <td align="center">
        <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="max-width:600px; background:#ffffff; border-radius:14px; overflow:hidden; border:1px solid #e2e8f0;">
          <!-- Header -->
          <tr>
            <td style="background:{header_bg}; padding:22px 24px; color:#ffffff;">
              <div style="font-size:13px; opacity:0.9; margin-bottom:4px;">
                ระบบตรวจสอบเว็บไซต์อัตโนมัติ &bull; กองแผนงาน กรมอนามัย
              </div>
              <div style="font-size:20px; font-weight:700; line-height:1.35;">
                รายงานเมนู "{html.escape(TARGET_MENU_NAME)}"
              </div>
              <div style="margin-top:10px; font-size:13px; opacity:0.95;">
                ประจำวันที่ {html.escape(date_th)} เวลา {html.escape(time_th)}
              </div>
              <div style="margin-top:12px;">
                <span style="display:inline-block; background:{badge_bg}; color:{badge_color}; font-size:13px; font-weight:700; padding:5px 12px; border-radius:999px;">
                  {badge_text}
                </span>
              </div>
            </td>
          </tr>

          <!-- Body -->
          <tr>
            <td style="padding:22px 24px;">
              <!-- Summary KPI Cards -->
              <table role="presentation" width="100%" cellspacing="0" cellpadding="0">
                <tr>
                  <td width="33.33%" style="padding-right:6px;">
                    <div style="background:#f8fafc; border:1px solid #e2e8f0; border-radius:10px; padding:14px 8px; text-align:center;">
                      <div style="font-size:12px; color:#64748b; margin-bottom:4px;">ตรวจสอบทั้งหมด</div>
                      <div style="font-size:24px; font-weight:700; color:#0f172a;">{total}</div>
                    </div>
                  </td>
                  <td width="33.33%" style="padding:0 3px;">
                    <div style="background:#f0fdf4; border:1px solid #bbf7d0; border-radius:10px; padding:14px 8px; text-align:center;">
                      <div style="font-size:12px; color:#15803d; margin-bottom:4px;">ใช้งานได้ปกติ</div>
                      <div style="font-size:24px; font-weight:700; color:#15803d;">{ok_count}</div>
                    </div>
                  </td>
                  <td width="33.33%" style="padding-left:6px;">
                    <div style="background:{issue_box_bg}; border:1px solid {issue_box_border}; border-radius:10px; padding:14px 8px; text-align:center;">
                      <div style="font-size:12px; color:{issue_num_color}; margin-bottom:4px;">ต้องตรวจสอบ</div>
                      <div style="font-size:24px; font-weight:700; color:{issue_num_color};">{issue_count}</div>
                    </div>
                  </td>
                </tr>
              </table>

              {issue_section_html}
              {normal_note_html}
              {ssl_box_html}
            </td>
          </tr>

          <!-- Footer -->
          <tr>
            <td style="background:#f8fafc; border-top:1px solid #e2e8f0; padding:14px 24px; font-size:12px; color:#64748b; text-align:center; line-height:1.6;">
              อีเมลนี้ส่งโดยอัตโนมัติ ตรวจสอบเฉพาะหน้าเว็บในความดูแลของฝ่าย (planning.anamai.moph.go.th)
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
    total: int,
    ok_count: int,
    issue_items: list,
    min_ssl_days,
):
    lines = [
        f"รายงานตรวจสอบเว็บไซต์เมนู '{TARGET_MENU_NAME}'",
        f"ประจำวันที่ {date_th} เวลา {time_th}",
        f"ตรวจสอบทั้งหมด: {total} รายการ | ปกติ: {ok_count} | ต้องตรวจสอบ: {len(issue_items)}",
        "",
    ]
    if issue_items:
        lines.append("รายการที่ต้องตรวจสอบ:")
        for idx, item in enumerate(issue_items, start=1):
            lines.append(f"{idx}. {item['name']}")
            lines.append(f"   สาเหตุ: {item['reason']}")
            lines.append(f"   ลิงก์: {item['url']}")
        lines.append("")
        if ok_count > 0:
            lines.append(f"เมนูอื่นอีก {ok_count} รายการ เปิดใช้งานได้ตามปกติทั้งหมด")
    else:
        lines.append("ทุกรายการเปิดใช้งานได้ตามปกติ ไม่พบลิงก์เสีย")

    if min_ssl_days is not None:
        lines.append(f"ความปลอดภัยเว็บไซต์ (HTTPS): ใช้งานได้อีก {min_ssl_days} วัน")

    return "\n".join(lines)


def send_morning_email(subject: str, plain_body: str, html_body: str):
    sender = os.environ["GMAIL_SENDER"]
    app_password = os.environ["GMAIL_APP_PASSWORD"]
    receiver = os.environ["GMAIL_RECEIVER"]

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
    targets = crawl_download_menu(BASE_URL)
    total = len(targets)
    print(
        f"กำลังตรวจสอบลิงก์ที่มี '{REQUIRED_DOMAIN_KEYWORD}' ทั้งหมด {total} รายการ",
        flush=True,
    )

    https_domains = sorted(
        {t["domain"] for t in targets if t["url"].startswith("https://") and t["domain"]}
    )
    ssl_cache = {}
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        future_to_domain = {
            executor.submit(check_ssl_days_left, d): d for d in https_domains
        }
        for future in as_completed(future_to_domain):
            d = future_to_domain[future]
            ssl_cache[d] = future.result()

    results = [None] * total
    completed = 0
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        future_to_idx = {
            executor.submit(check_url_status, item["url"]): idx
            for idx, item in enumerate(targets)
        }
        for future in as_completed(future_to_idx):
            idx = future_to_idx[future]
            status, sec, err = future.result()
            results[idx] = (status, sec, err)
            completed += 1
            item = targets[idx]
            print(
                f"[{completed}/{total}] {status} | {sec if sec is not None else '-'}s | {item['name']}",
                flush=True,
            )

    now_th = datetime.now(TH_TZ)
    date_th, time_th = format_thai_datetime(now_th)

    ok_count = 0
    issue_items = []

    for item, (status, sec, err) in zip(targets, results):
        domain = item["domain"] if item["url"].startswith("https://") else ""
        ssl_days = ssl_cache.get(domain)

        is_ok = isinstance(status, int) and 200 <= status < 400
        ssl_warning = ssl_days is not None and ssl_days <= 30

        if is_ok and not ssl_warning:
            ok_count += 1
        else:
            issue_items.append(
                {
                    "name": item["name"],
                    "url": item["url"],
                    "reason": translate_issue_reason(status, err, ssl_days, item["url"]),
                }
            )

    valid_ssl_days = [days for days in ssl_cache.values() if days is not None]
    min_ssl_days = min(valid_ssl_days) if valid_ssl_days else None

    issue_count = len(issue_items)
    if issue_count == 0:
        subject = f"[ปกติ] รายงานตรวจเว็บเมนู{TARGET_MENU_NAME} ({date_th})"
    else:
        subject = f"[พบ {issue_count} จุดต้องเช็ก] รายงานตรวจเว็บเมนู{TARGET_MENU_NAME} ({date_th})"

    plain_body = build_email_plain(
        date_th, time_th, total, ok_count, issue_items, min_ssl_days
    )
    html_body = build_email_html(
        date_th, time_th, total, ok_count, issue_items, min_ssl_days
    )

    send_morning_email(subject, plain_body, html_body)
    print(f"เสร็จสมบูรณ์! ตรวจครบ {total} รายการ และส่งรายงานแบบใหม่แล้ว", flush=True)


if __name__ == "__main__":
    main()
