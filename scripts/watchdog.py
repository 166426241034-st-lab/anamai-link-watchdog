import csv
import io
import os
import smtplib
import socket
import ssl
import time
from datetime import datetime, timezone
from email.mime.text import MIMEText
import requests


def load_targets_from_sheet(sheet_id: str, sheet_name: str):
    url = f"https://docs.google.com/spreadsheets/d/{sheet_id}/gviz/tq?tqx=out:csv&sheet={sheet_name}"
    resp = requests.get(url, timeout=20)
    resp.raise_for_status()

    reader = csv.DictReader(io.StringIO(resp.text))
    targets = []
    for row in reader:
        name = (row.get("Name") or row.get("name") or "").strip()
        target_url = (row.get("Url") or row.get("url") or "").strip()
        domain = (row.get("Domain") or row.get("domain") or "").strip()
        if name and target_url:
            targets.append({"name": name, "url": target_url, "domain": domain})
    return targets


def check_url_status(url: str):
    headers = {
        "User-Agent": "AnamaiPlanning-InternWatchdog/1.0 (+public-link-check)"
    }
    try:
        r = requests.get(url, headers=headers, timeout=15, allow_redirects=True)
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
                days_left = (exp_dt - datetime.now(timezone.utc)).days
                return days_left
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
    sheet_id = os.environ["SHEET_ID"]
    sheet_name = os.environ.get("SHEET_NAME", "ชีต1")

    targets = load_targets_from_sheet(sheet_id, sheet_name)
    now_th = datetime.now(timezone.utc).astimezone()
    date_str = now_th.strftime("%Y-%m-%d")

    ok_count = 0
    issue_lines = []
    detail_lines = []

    for item in targets:
        status, sec, err = check_url_status(item["url"])
        ssl_days = check_ssl_days_left(item["domain"])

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
            f"- {item['name']} | สถานะ: {status} | เวลาตอบสนอง: {sec_text} | SSL เหลือ: {ssl_text}"
        )

        time.sleep(1.5)

    total = len(targets)
    issue_count = total - ok_count

    subject = f"[เช้านี้] รายงานสถานะเว็บกองแผนงาน ({date_str}) | ปกติ {ok_count}/{total}"

    body_parts = [
        f"สรุปสถานะประจำวัน ({date_str}) — ส่งวันละ 1 ครั้งตอนเช้า",
        "=" * 50,
        f"ตรวจสอบทั้งหมด: {total} รายการ | ปกติ: {ok_count} | พบปัญหา/ต้องเช็ก: {issue_count}",
        "",
    ]

    if issue_lines:
        body_parts.append("รายการที่ต้องตรวจสอบ:")
        body_parts.extend(issue_lines)
        body_parts.append("")
    else:
        body_parts.append("ทุกรายการอยู่ในสถานะปกติ ไม่พบลิงก์เสียหรือ SSL ใกล้หมดอายุ")
        body_parts.append("")

    body_parts.append("รายละเอียดทั้งหมด:")
    body_parts.extend(detail_lines)

    send_morning_email(subject, "\n".join(body_parts))
    print("ส่งรายงานเข้า Gmail เรียบร้อยแล้ว")


if __name__ == "__main__":
    main()
