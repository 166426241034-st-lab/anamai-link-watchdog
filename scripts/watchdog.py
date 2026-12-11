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


def translate_issue_detail(status, err: str, ssl_days, url: str):
    err_lower = (err or "").lower()
    tag = "ต้องตรวจสอบ"
    reason = "พบความผิดปกติในการเข้าถึงหน้าเว็บ"
    tip = "กดปุ่มด้านล่างเพื่อลองเปิดหน้าเว็บด้วยตัวเอง หากยังเปิดไม่ได้ให้แจ้งผู้ดูแลระบบ"

    if status == "TIMEOUT":
        tag = "โหลดช้าเกินกำหนด"
        reason = "หน้าเว็บไม่ตอบสนองภายในเวลาที่กำหนด หรือเซิร์ฟเวอร์อาจกำลังทำงานหนัก"
        tip = "ลองกดเปิดดูอีกครั้ง หากเปิดไม่ได้หรือหมุนค้างนาน ให้แจ้งฝ่ายดูแลระบบตรวจสอบเซิร์ฟเวอร์"
    elif isinstance(status, int):
        if status == 404:
            tag = "ไม่พบหน้าเว็บ"
            reason = "ลิงก์ปลายทางอาจถูกลบ เปลี่ยนชื่อ หรือย้ายที่อยู่เอกสารแล้ว"
            tip = "ตรวจสอบลิงก์ในระบบหลังบ้าน แล้วอัปเดตลิงก์เมนูให้ชี้ไปยังหน้าเอกสารใหม่"
        elif status == 403:
            tag = "จำกัดสิทธิ์การเข้าถึง"
            reason = "หน้าเว็บไม่อนุญาตให้เข้าดูจากภายนอก หรือมีการตั้งค่าป้องกันการเข้าถึงไว้"
            tip = "ลองเปิดผ่านเครือข่ายภายในหน่วยงาน หากบุคคลทั่วไปควรเข้าได้ให้ตรวจสอบสิทธิ์หน้าเว็บ"
        elif 500 <= status < 600:
            tag = "ระบบหน้าเว็บขัดข้อง"
            reason = "เครื่องเซิร์ฟเวอร์ของหน้าเว็บนี้กำลังมีปัญหาชั่วคราว"
            tip = "รอสักครู่แล้วลองเปิดใหม่ หากยังเข้าไม่ได้ให้แจ้งผู้ดูแลระบบเว็บไซต์"
        elif status >= 400:
            tag = f"เปิดไม่ได้ (รหัส {status})"
            reason = "หน้าเว็บไม่สามารถเปิดใช้งานได้ตามปกติในขณะนี้"
    elif status == "ERROR":
        if "ssl" in err_lower or "certificate" in err_lower:
            tag = "ความปลอดภัยมีปัญหา"
            reason = "ใบรับรองความปลอดภัย (HTTPS) ของหน้าเว็บนี้ไม่สมบูรณ์หรือหมดอายุ"
            tip = "แจ้งผู้ดูแลระบบต่ออายุหรือตั้งค่าใบรับรองความปลอดภัย (SSL) ของโดเมนนี้"
        elif "nameresolution" in err_lower or "getaddrinfo" in err_lower:
            tag = "ไม่พบที่อยู่เว็บ"
            reason = "ระบบหาชื่อเว็บไซต์นี้ไม่พบ ลิงก์อาจพิมพ์ผิดหรือปิดการใช้งานไปแล้ว"
            tip = "ตรวจสอบความถูกต้องของลิงก์ในเมนู หรือนำเมนูที่เลิกใช้งานแล้วออก"
        elif url.startswith("http://"):
            tag = "เชื่อมต่อไม่ได้ (ลิงก์เก่า)"
            reason = "ไม่สามารถเชื่อมต่อหน้าเว็บได้ และลิงก์ยังใช้รูปแบบเก่า (http://) ซึ่งอาจปิดพอร์ตหรือปิดระบบไปแล้ว"
            tip = "ลองเปลี่ยนลิงก์เป็น https:// หรือเช็กว่าหน้าเว็บนี้ยังเปิดใช้งานอยู่หรือไม่"
        else:
            tag = "เชื่อมต่อไม่ได้"
            reason = "ไม่สามารถเชื่อมต่อหน้าเว็บได้ในขณะนี้ (อาจปิดปรับปรุงหรือลิงก์ขัดข้อง)"
            tip = "ลองกดเปิดหน้าเว็บด้วยตัวเอง หากเข้าไม่ได้ให้ตรวจสอบสถานะเซิร์ฟเวอร์หรืออัปเดตลิงก์"

    if ssl_days is not None and ssl_days <= 30:
        if isinstance(status, int) and 200 <= status < 400:
            tag = "ใบรับรองใกล้หมดอายุ"
            reason = f"หน้าเว็บยังเปิดได้ปกติ แต่ใบรับรองความปลอดภัย (HTTPS) เหลือเวลาใช้งานอีก {ssl_days} วัน"
            tip = "แจ้งฝ่ายไอทีเตรียมต่ออายุใบรับรองความปลอดภัยก่อนครบกำหนด"
        else:
            reason += f" (และใบรับรองความปลอดภัยเหลือ {ssl_days} วัน)"

    return tag, reason, tip


def summarize_speed(avg_sec):
    if avg_sec is None:
        return "ไม่สามารถวัดได้", "#64748b", "ไม่มีข้อมูลความเร็ว"
    if avg_sec < 1.5:
        return "ตอบสนองเร็วมาก", "#059669", f"เฉลี่ย {avg_sec:.2f} วินาที"
    if avg_sec < 3.5:
        return "ตอบสนองปกติ", "#0284c7", f"เฉลี่ย {avg_sec:.2f} วินาที"
    return "โหลดค่อนข้างช้า", "#d97706", f"เฉลี่ย {avg_sec:.2f} วินาที"


def build_email_html(
    date_th: str,
    time_th: str,
    total: int,
    ok_count: int,
    issue_items: list,
    min_ssl_days,
    avg_sec,
):
    issue_count = len(issue_items)
    all_good = issue_count == 0
    health_pct = round((ok_count / total) * 100, 1) if total > 0 else 0.0
    bar_width = int(round(health_pct))
    if health_pct > 0 and bar_width < 4:
        bar_width = 4

    if all_good:
        hero_bg_fallback = "#0f172a"
        hero_bg_gradient = "linear-gradient(135deg, #0f172a 0%, #0f4c5c 55%, #115e59 100%)"
        pill_bg = "rgba(16, 185, 129, 0.22)"
        pill_border = "rgba(52, 211, 153, 0.45)"
        pill_dot = "#34d399"
        pill_text = "สถานะปกติทั้งหมด"
        bar_fill = "#34d399"
        pct_color = "#6ee7b7"
    else:
        hero_bg_fallback = "#1e1b2e"
        hero_bg_gradient = "linear-gradient(135deg, #0f172a 0%, #4c1d24 60%, #7f1d1d 100%)"
        pill_bg = "rgba(244, 63, 94, 0.24)"
        pill_border = "rgba(251, 113, 133, 0.5)"
        pill_dot = "#fb7185"
        pill_text = f"ต้องตรวจสอบ {issue_count} จุด"
        bar_fill = "#fbbf24" if health_pct >= 80 else "#fb7185"
        pct_color = "#fde68a" if health_pct >= 80 else "#fda4af"

    speed_label, speed_dot, speed_sub = summarize_speed(avg_sec)

    if min_ssl_days is None:
        ssl_label = "ไม่มีข้อมูล HTTPS"
        ssl_dot = "#64748b"
        ssl_sub = "ไม่พบลิงก์ HTTPS"
    elif min_ssl_days <= 30:
        ssl_label = "ใกล้หมดอายุ"
        ssl_dot = "#d97706"
        ssl_sub = f"เหลือ {min_ssl_days} วัน • ควรต่ออายุ"
    else:
        ssl_label = "ปลอดภัยปกติ"
        ssl_dot = "#059669"
        ssl_sub = f"ใช้งานได้อีก {min_ssl_days} วัน"

    if issue_items:
        cards = []
        for idx, item in enumerate(issue_items, start=1):
            safe_tag = html.escape(item["tag"])
            safe_name = html.escape(item["name"])
            safe_reason = html.escape(item["reason"])
            safe_tip = html.escape(item["tip"])
            safe_url = html.escape(item["url"], quote=True)
            cards.append(
                f"""
                <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background:#ffffff; border:1px solid #e2e8f0; border-left:4px solid #e11d48; border-radius:14px; margin-bottom:14px;">
                  <tr>
                    <td style="padding:16px 18px;">
                      <div style="margin-bottom:8px;">
                        <span style="display:inline-block; background:#ffe4e6; color:#be123c; font-size:11px; font-weight:700; padding:3px 10px; border-radius:999px; letter-spacing:0.2px;">
                          &#9679; {safe_tag}
                        </span>
                      </div>
                      <div style="font-size:16px; font-weight:700; color:#0f172a; line-height:1.4; margin-bottom:6px;">
                        {idx}. {safe_name}
                      </div>
                      <div style="font-size:14px; color:#475569; line-height:1.55; margin-bottom:12px;">
                        {safe_reason}
                      </div>
                      <div style="background:#f8fafc; border:1px solid #e2e8f0; border-radius:10px; padding:10px 12px; font-size:13px; color:#334155; line-height:1.5; margin-bottom:14px;">
                        <strong style="color:#0f172a;">คำแนะนำ:</strong> {safe_tip}
                      </div>
                      <a href="{safe_url}" target="_blank" style="display:inline-block; background:#0f172a; color:#ffffff; text-decoration:none; font-size:13px; font-weight:600; padding:9px 16px; border-radius:9px;">
                        เปิดตรวจหน้าเว็บ &#8594;
                      </a>
                    </td>
                  </tr>
                </table>
                """
            )
        issue_section_html = f"""
            <div style="margin-top:24px;">
              <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="margin-bottom:12px;">
                <tr>
                  <td style="font-size:15px; font-weight:700; color:#0f172a;">
                    รายการที่ควรตรวจสอบ
                  </td>
                  <td align="right">
                    <span style="display:inline-block; background:#fef2f2; color:#b91c1c; border:1px solid #fecaca; font-size:12px; font-weight:700; padding:3px 10px; border-radius:999px;">
                      {issue_count} รายการ
                    </span>
                  </td>
                </tr>
              </table>
              {''.join(cards)}
            </div>
        """
    else:
        issue_section_html = """
            <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="margin-top:22px; background:#ecfdf5; border:1px solid #a7f3d0; border-radius:16px;">
              <tr>
                <td align="center" style="padding:26px 20px;">
                  <div style="width:46px; height:46px; line-height:46px; border-radius:999px; background:#10b981; color:#ffffff; font-size:22px; font-weight:700; text-align:center; margin:0 auto 12px auto;">
                    &#10003;
                  </div>
                  <div style="font-size:17px; font-weight:700; color:#065f46; margin-bottom:6px;">
                    เว็บไซต์ทุกหน้าพร้อมใช้งาน 100%
                  </div>
                  <div style="font-size:14px; color:#047857; line-height:1.5;">
                    ไม่พบลิงก์เสีย หน้าเว็บขัดข้อง หรือใบรับรองความปลอดภัยใกล้หมดอายุครับ
                  </div>
                </td>
              </tr>
            </table>
        """

    if ok_count > 0 and issue_count > 0:
        normal_note_html = f"""
            <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="margin-top:6px; background:#f0fdf4; border:1px solid #bbf7d0; border-radius:12px;">
              <tr>
                <td style="padding:13px 16px; font-size:14px; color:#166534;">
                  <span style="display:inline-block; width:20px; height:20px; line-height:20px; text-align:center; border-radius:999px; background:#16a34a; color:#ffffff; font-size:12px; font-weight:700; margin-right:8px; vertical-align:middle;">&#10003;</span>
                  <span style="vertical-align:middle;">เมนูอื่นอีก <strong>{ok_count} รายการ</strong> เปิดใช้งานได้ตามปกติทั้งหมด</span>
                </td>
              </tr>
            </table>
        """
    else:
        normal_note_html = ""

    issue_num_color = "#e11d48" if issue_count > 0 else "#64748b"
    issue_card_bg = "#fff1f2" if issue_count > 0 else "#f8fafc"
    issue_card_border = "#fecdd3" if issue_count > 0 else "#e2e8f0"
    safe_base_url = html.escape(BASE_URL, quote=True)

    return f"""<!DOCTYPE html>
<html lang="th">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
</head>
<body style="margin:0; padding:0; background-color:#eef2f6; font-family:'Sarabun','Segoe UI',Tahoma,Arial,sans-serif; color:#0f172a;">
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background-color:#eef2f6; padding:24px 12px;">
    <tr>
      <td align="center">
        <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="max-width:620px; background:#ffffff; border-radius:20px; overflow:hidden; border:1px solid #dbe2ea;">
          
          <!-- HERO HEADER -->
          <tr>
            <td style="background-color:{hero_bg_fallback}; background-image:{hero_bg_gradient}; padding:26px 26px 24px 26px; color:#ffffff;">
              <table role="presentation" width="100%" cellspacing="0" cellpadding="0">
                <tr>
                  <td style="font-size:11px; font-weight:700; letter-spacing:1.2px; color:#cbd5e1; text-transform:uppercase;">
                    ANAMAI PLANNING &bull; WEB MONITOR
                  </td>
                  <td align="right">
                    <span style="display:inline-block; background:{pill_bg}; border:1px solid {pill_border}; color:#ffffff; font-size:12px; font-weight:700; padding:4px 12px; border-radius:999px;">
                      <span style="color:{pill_dot};">&#9679;</span>&nbsp;{pill_text}
                    </span>
                  </td>
                </tr>
              </table>

              <div style="font-size:23px; font-weight:700; line-height:1.3; margin-top:14px; color:#ffffff;">
                รายงานสุขภาพเว็บไซต์
              </div>
              <div style="font-size:14px; color:#e2e8f0; margin-top:6px; line-height:1.5;">
                เมนู &ldquo;{html.escape(TARGET_MENU_NAME)}&rdquo; &bull; {html.escape(date_th)} เวลา {html.escape(time_th)}
              </div>

              <!-- HEALTH SCORE GLASS WIDGET -->
              <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="margin-top:18px; background:rgba(255,255,255,0.09); border:1px solid rgba(255,255,255,0.16); border-radius:14px;">
                <tr>
                  <td style="padding:14px 16px;">
                    <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="margin-bottom:10px;">
                      <tr>
                        <td style="font-size:13px; color:#e2e8f0; font-weight:600;">
                          ความพร้อมใช้งานรวม
                        </td>
                        <td align="right" style="font-size:20px; font-weight:700; color:{pct_color};">
                          {health_pct}%
                        </td>
                      </tr>
                    </table>
                    <!-- Progress Track -->
                    <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background:rgba(255,255,255,0.18); border-radius:999px; overflow:hidden;">
                      <tr>
                        <td width="{bar_width}%" style="background:{bar_fill}; height:8px; line-height:8px; font-size:1px; border-radius:999px;">&nbsp;</td>
                        <td width="{100 - bar_width}%" style="height:8px; line-height:8px; font-size:1px;">&nbsp;</td>
                      </tr>
                    </table>
                  </td>
                </tr>
              </table>
            </td>
          </tr>

          <!-- MAIN CONTENT -->
          <tr>
            <td style="padding:24px 26px 26px 26px;">

              <!-- BENTO KPI CARDS -->
              <table role="presentation" width="100%" cellspacing="0" cellpadding="0">
                <tr>
                  <td width="33.33%" style="padding-right:6px;">
                    <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background:#f8fafc; border:1px solid #e2e8f0; border-radius:14px;">
                      <tr>
                        <td align="center" style="padding:15px 8px;">
                          <div style="font-size:12px; font-weight:600; color:#64748b; margin-bottom:4px;">ตรวจทั้งหมด</div>
                          <div style="font-size:26px; font-weight:700; color:#0f172a; line-height:1.1;">{total}</div>
                          <div style="font-size:11px; color:#94a3b8; margin-top:4px;">รายการ</div>
                        </td>
                      </tr>
                    </table>
                  </td>
                  <td width="33.33%" style="padding:0 3px;">
                    <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background:#f0fdf4; border:1px solid #bbf7d0; border-radius:14px;">
                      <tr>
                        <td align="center" style="padding:15px 8px;">
                          <div style="font-size:12px; font-weight:600; color:#15803d; margin-bottom:4px;">ใช้งานได้ปกติ</div>
                          <div style="font-size:26px; font-weight:700; color:#15803d; line-height:1.1;">{ok_count}</div>
                          <div style="font-size:11px; color:#4ade80; margin-top:4px;">พร้อมใช้งาน</div>
                        </td>
                      </tr>
                    </table>
                  </td>
                  <td width="33.33%" style="padding-left:6px;">
                    <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background:{issue_card_bg}; border:1px solid {issue_card_border}; border-radius:14px;">
                      <tr>
                        <td align="center" style="padding:15px 8px;">
                          <div style="font-size:12px; font-weight:600; color:{issue_num_color}; margin-bottom:4px;">ต้องตรวจสอบ</div>
                          <div style="font-size:26px; font-weight:700; color:{issue_num_color}; line-height:1.1;">{issue_count}</div>
                          <div style="font-size:11px; color:{issue_num_color}; opacity:0.8; margin-top:4px;">{"ควรเช็กด่วน" if issue_count > 0 else "ไม่มีปัญหา"}</div>
                        </td>
                      </tr>
                    </table>
                  </td>
                </tr>
              </table>

              <!-- TELEMETRY STRIP (SPEED + HTTPS) -->
              <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="margin-top:12px;">
                <tr>
                  <td width="50%" style="padding-right:6px;">
                    <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background:#f8fafc; border:1px solid #e2e8f0; border-radius:14px;">
                      <tr>
                        <td style="padding:13px 14px;">
                          <div style="font-size:11px; font-weight:700; color:#64748b; letter-spacing:0.3px; margin-bottom:4px;">
                            ความเร็วการเปิดเว็บ
                          </div>
                          <div style="font-size:14px; font-weight:700; color:#0f172a;">
                            <span style="color:{speed_dot};">&#9679;</span>&nbsp;{html.escape(speed_label)}
                          </div>
                          <div style="font-size:12px; color:#64748b; margin-top:2px;">
                            {html.escape(speed_sub)}
                          </div>
                        </td>
                      </tr>
                    </table>
                  </td>
                  <td width="50%" style="padding-left:6px;">
                    <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background:#f8fafc; border:1px solid #e2e8f0; border-radius:14px;">
                      <tr>
                        <td style="padding:13px 14px;">
                          <div style="font-size:11px; font-weight:700; color:#64748b; letter-spacing:0.3px; margin-bottom:4px;">
                            ความปลอดภัย (HTTPS)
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

          <!-- FOOTER -->
          <tr>
            <td style="background:#f8fafc; border-top:1px solid #e2e8f0; padding:18px 26px; text-align:center;">
              <a href="{safe_base_url}" target="_blank" style="display:inline-block; background:#ffffff; border:1px solid #cbd5e1; color:#334155; text-decoration:none; font-size:12px; font-weight:600; padding:7px 14px; border-radius:8px; margin-bottom:10px;">
                เปิดหน้าหลักเว็บไซต์กองแผนงาน &#8599;
              </a>
              <div style="font-size:12px; color:#94a3b8; line-height:1.6;">
                ส่งรายงานอัตโนมัติทุกเช้า &bull; ตรวจสอบเฉพาะเว็บไซต์ในความดูแลของฝ่าย (planning.anamai.moph.go.th)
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
    total: int,
    ok_count: int,
    issue_items: list,
    min_ssl_days,
    avg_sec,
):
    health_pct = round((ok_count / total) * 100, 1) if total > 0 else 0.0
    speed_label, _, speed_sub = summarize_speed(avg_sec)
    lines = [
        f"รายงานสุขภาพเว็บไซต์ เมนู '{TARGET_MENU_NAME}'",
        f"ประจำวันที่ {date_th} เวลา {time_th}",
        f"ความพร้อมใช้งานรวม: {health_pct}% (ปกติ {ok_count}/{total} | ต้องตรวจสอบ {len(issue_items)})",
        f"ความเร็วเฉลี่ย: {speed_label} ({speed_sub})",
        "",
    ]
    if issue_items:
        lines.append("รายการที่ควรตรวจสอบ:")
        for idx, item in enumerate(issue_items, start=1):
            lines.append(f"{idx}. [{item['tag']}] {item['name']}")
            lines.append(f"   สาเหตุ: {item['reason']}")
            lines.append(f"   คำแนะนำ: {item['tip']}")
            lines.append(f"   ลิงก์: {item['url']}")
        lines.append("")
        if ok_count > 0:
            lines.append(f"เมนูอื่นอีก {ok_count} รายการ เปิดใช้งานได้ตามปกติทั้งหมด")
    else:
        lines.append("เว็บไซต์ทุกหน้าพร้อมใช้งาน 100% ไม่พบลิงก์เสีย")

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
    valid_secs = []

    for item, (status, sec, err) in zip(targets, results):
        if isinstance(sec, (int, float)):
            valid_secs.append(sec)

        domain = item["domain"] if item["url"].startswith("https://") else ""
        ssl_days = ssl_cache.get(domain)

        is_ok = isinstance(status, int) and 200 <= status < 400
        ssl_warning = ssl_days is not None and ssl_days <= 30

        if is_ok and not ssl_warning:
            ok_count += 1
        else:
            tag, reason, tip = translate_issue_detail(status, err, ssl_days, item["url"])
            issue_items.append(
                {
                    "name": item["name"],
                    "url": item["url"],
                    "tag": tag,
                    "reason": reason,
                    "tip": tip,
                }
            )

    valid_ssl_days = [days for days in ssl_cache.values() if days is not None]
    min_ssl_days = min(valid_ssl_days) if valid_ssl_days else None
    avg_sec = (sum(valid_secs) / len(valid_secs)) if valid_secs else None

    issue_count = len(issue_items)
    if issue_count == 0:
        subject = f"[ปกติ 100%] รายงานสุขภาพเว็บเมนู{TARGET_MENU_NAME} ({date_th})"
    else:
        subject = f"[พบ {issue_count} จุดต้องเช็ก] รายงานสุขภาพเว็บเมนู{TARGET_MENU_NAME} ({date_th})"

    plain_body = build_email_plain(
        date_th, time_th, total, ok_count, issue_items, min_ssl_days, avg_sec
    )
    html_body = build_email_html(
        date_th, time_th, total, ok_count, issue_items, min_ssl_days, avg_sec
    )

    send_morning_email(subject, plain_body, html_body)
    print(f"เสร็จสมบูรณ์! ตรวจครบ {total} รายการ และส่งรายงานแบบ Dashboard แล้ว", flush=True)


if __name__ == "__main__":
    main()
