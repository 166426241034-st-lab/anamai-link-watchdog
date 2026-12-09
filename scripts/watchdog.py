import csv
import os
import smtplib
import socket
import ssl
import time
from datetime import datetime, timedelta, timezone
from email.mime.text import MIMEText
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

BASE_URL = "https://planning.anamai.moph.go.th/th/home"
HEADERS = {
    "User-Agent": "AnamaiPlanning-InternWatchdog/1.0 (+public-link-check)"
}
TH_TZ = timezone(timedelta(hours=7))
MAX_AUTO_LINKS = 300


def load_targets_from_csv(csv_path: str = "targets.csv"):
    if not os.path.exists(csv_path):
        return []
    with open(csv_path, mode="r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        targets = []
        for row in reader:
            name = (row.get("Name") or row.get("name") or "").strip()
            target_url = (row.get("Url") or row.get("url") or "").strip()
            domain = (row.get("Domain") or row.get("domain") or "").strip()
            if name and target_url:
                if not domain:
                    domain = urlparse(target_url).hostname or ""
                targets.append({"name": name, "url": target_url, "domain": domain})
        return targets


def crawl_menu_links(session: requests.Session, base_url: str):
    resp = session.get(base_url, timeout=20)
    resp.raise_for_status()
    resp.encoding = resp.apparent_encoding or "utf-8"

    soup = BeautifulSoup(resp.text, "html.parser")
    # ดึงลิงก์จากแถบเมนูด้านบนและเมนูย่อยทั้งหมด (ถ้าโครงสร้างต่างออกไปจะดึงทุกลิงก์ในหน้าแรกแทน)
    anchors = soup.select(
        "header a[href], nav a[href], .navbar a[href], .nav a[href], [class*='menu'] a[href]"
    )
    if len(anchors) < 10:
        anchors = soup.find_all("a", href=True)

    found = []
    seen = set()
    for a in anchors:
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

        if len(found) >= MAX_AUTO_LINKS:
            break

    return found


def check_url_status(session: requests.Session, url: str):
    try:
        # ใช้ stream=True เพื่อเช็กสถานะโดยไม่เสียเวลาโหลดไฟล์ PDF/เอกสารขนาดใหญ่ทั้งไฟล์
        with session.get(url, timeout=15, allow_redirects=True, stream=True) as r:
            elapsed_sec = round(r.elapsed.total_seconds(), 2)
            return r.status_code, elapsed_sec, ""
    except requests.Timeout:
        return "TIMEOUT", None, "ไม่ตอบสนองภายในเวลาที่กำหนด"
    except Exception as e:
        return "ERROR", None, str(e)


def check_ssl_days_left(domain: str):
    if not domain:
        return None
    try:
        ctx = ssl.create_default_context()
        with socket.create_connection((domain, 443), timeout=10) as sock:
            with ctx.wrap_socket(sock, server_hostname=domain) as ssock:
                cert = ssock.getpeercert()
                exp_str = cert["notAfter"]
                exp_dt = datetime.strptime(exp_str, "%b %d %H:%M:%S %Y %Z").replace(
                    tzinfo=timezone.utc
                )
                return (exp_dt - datetime.now(timezone.utc)).days
    except Exception:
        return None


def send_morning_email(subject: str, body: str):
    sender = os.environ["GMAIL_SENDER"]
    app_password = os.environ["GMAIL_APP_PASSWORD"]
    receiver = os.environ["GMAIL_RECEIVER"]

    msg = MIMEText(body, "plain", "utf-8")
    msg["Subject"] = subject
    msg["From"] = sender
    msg["To"] = receiver

    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=20) as server:
        server.login(sender, app_password)
        server.send_message(msg)


def main():
    session = requests.Session()
    session.headers.update(HEADERS)

    targets = []
    seen_urls = set()

    # 1. โหลดลิงก์ที่ระบุเองจาก targets.csv
    for item in load_targets_from_csv("targets.csv"):
        if item["url"] not in seen_urls:
            seen_urls.add(item["url"])
            targets.append(item)

    # 2. ดูดลิงก์จากแถบเมนูและเมนูย่อยทั้งหมดบนหน้าเว็บอัตโนมัติ
    try:
        auto_links = crawl_menu_links(session, BASE_URL)
        for item in auto_links:
            if item["url"] not in seen_urls:
                seen_urls.add(item["url"])
                targets.append(item)
    except Exception as e:
        print(f"ไม่สามารถดึงลิงก์เมนูจากหน้าหลักได้: {e}")

    now_th = datetime.now(TH_TZ)
    date_str = now_th.strftime("%Y-%m-%d")
    time_str = now_th.strftime("%H:%M น.")

    ok_count = 0
    issue_lines = []
    detail_lines = []
    ssl_cache = {}

    for item in targets:
        status, sec, err = check_url_status(session, item["url"])

        domain = item["domain"] if item["url"].startswith("https://") else ""
        if domain and domain not in ssl_cache:
            ssl_cache[domain] = check_ssl_days_left(domain)
        ssl_days = ssl_cache.get(domain)

        is_ok = isinstance(status, int) and 200 <= status < 400
        ssl_warning = ssl_days is not None and ssl_days <= 30

        if is_ok and not ssl_warning:
            ok_count += 1
        else:
            reason = f"Status={status}" if not err else f"{status} ({err})"
            if ssl_warning:
                reason += f" | SSL เหลือ {ssl_days} วัน"
            issue_lines.append(f"- {item['name']}: {reason} -> {item['url']}")

        ssl_text = f"{ssl_days} วัน" if ssl_days is not None else "-"
        sec_text = f"{sec}s" if sec is not None else "-"
        detail_lines.append(
            f"- {item['name']} | สถานะ: {status} | เวลา: {sec_text} | SSL: {ssl_text} | {item['url']}"
        )

        time.sleep(0.3)

    total = len(targets)
    issue_count = total - ok_count

    subject = f"[เช้านี้] รายงานสถานะเว็บกองแผนงาน ({date_str}) | ปกติ {ok_count}/{total}"

    body_parts = [
        f"สรุปสถานะประจำวัน ({date_str} เวลา {time_str}) — ตรวจอัตโนมัติทั้งแถบเมนูและ targets.csv",
        "=" * 60,
        f"ตรวจสอบทั้งหมด: {total} รายการ | ปกติ: {ok_count} | พบปัญหา/ต้องเช็ก: {issue_count}",
        "",
    ]

    if issue_lines:
        body_parts.append(f"รายการที่ต้องตรวจสอบ ({len(issue_lines)} รายการ):")
        body_parts.extend(issue_lines)
        body_parts.append("")
    else:
        body_parts.append("ทุกรายการอยู่ในสถานะปกติ ไม่พบลิงก์เสียหรือ SSL ใกล้หมดอายุ")
        body_parts.append("")

    body_parts.append("รายละเอียดทั้งหมด:")
    body_parts.extend(detail_lines)

    send_morning_email(subject, "\n".join(body_parts))
    print(f"ตรวจสอบครบ {total} รายการ (พบปัญหา {issue_count}) และส่งรายงานเข้า Gmail เรียบร้อยแล้ว")


if __name__ == "__main__":
    main()
