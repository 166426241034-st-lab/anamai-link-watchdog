import os
import smtplib
import socket
import ssl
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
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
        return "TIMEOUT", None, "ไม่ตอบสนองภายใน 8 วินาที"
    except Exception as e:
        return "ERROR", None, str(e)[:120]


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
    date_str = now_th.strftime("%Y-%m-%d")
    time_str = now_th.strftime("%H:%M น.")

    ok_count = 0
    issue_lines = []
    detail_lines = []

    for item, (status, sec, err) in zip(targets, results):
        domain = item["domain"] if item["url"].startswith("https://") else ""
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

    issue_count = total - ok_count
    subject = f"[เช้านี้] รายงานเมนู{TARGET_MENU_NAME} (เฉพาะ {REQUIRED_DOMAIN_KEYWORD}) ({date_str}) | ปกติ {ok_count}/{total}"

    body_parts = [
        f"สรุปสถานะประจำวัน ({date_str} เวลา {time_str}) — เฉพาะเมนู '{TARGET_MENU_NAME}' (กรองเฉพาะโดเมน '{REQUIRED_DOMAIN_KEYWORD}')",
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
    print(f"เสร็จสมบูรณ์! ตรวจครบ {total} รายการ และส่งรายงานแล้ว", flush=True)


if __name__ == "__main__":
    main()
