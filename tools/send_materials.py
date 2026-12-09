#!/usr/bin/env python3
"""Time-Net Korea 2026 발표자료 공유 안내 메일 발송.

등록자 전원에게 "발표자료를 원하시면 이 메일에 회신해 주세요" 라는 안내를
1인 1통으로 보냅니다. 명단 읽기·이름 정리·발송 계정은 등록확인 메일
(send_confirmation.py)의 것을 그대로 씁니다.
기본 동작은 미리보기(dry-run)이고, 실제 발송은 --send 를 붙여야 합니다.

    python3 tools/send_materials.py                       # 명단 점검 + 미리보기
    python3 tools/send_materials.py --preview-html out.html
    python3 tools/send_materials.py --send --only me@x.kr  # 나에게 1통 시험 발송
    python3 tools/send_materials.py --send                 # 전체 발송

회신은 Reply-To(--contact, 기본값은 보내는 주소)로 들어옵니다.
발송 결과는 tools/.sent_materials.log 에 남고, 다시 실행하면 이미 보낸 주소는
건너뜁니다(--resend 로 무시). 등록확인 메일의 발송 기록과는 따로 관리됩니다.
"""

from __future__ import annotations

import argparse
import getpass
import html
import re
import smtplib
import sys
import time
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent))
import send_confirmation as base  # noqa: E402  명단 처리·발송 계정을 함께 씁니다

TOOLS = base.TOOLS
SENT_LOG = TOOLS / ".sent_materials.log"

# ── 메일 문구에 들어가는 값 ────────────────────────────────────────────────
MAIL = {
    "SUBJECT": "[Time-Net Korea 2026] 발표자료 공유 안내 / Presentation materials available on request",
    "EVENT_DATE_KO": "2026. 10. 29.(목)",
    "EVENT_DATE_EN": "29 October 2026",
    "VENUE_KO": base.EVENT["VENUE_KO"],
    "VENUE_EN": "Korea Science & Technology Center, Seoul",
    "SITE_URL": base.EVENT["SITE_URL"],
    "SIGNATURE_KO": base.EVENT["SIGNATURE_KO"],
    "SIGNATURE_EN": base.EVENT["SIGNATURE_EN"].strip(),
}

# '요청하기' 버튼을 누르면 열리는 회신 메일의 제목·본문
REQUEST_SUBJECT = "[Time-Net Korea 2026] 발표자료 요청 / Request for presentation materials"
REQUEST_BODY = ("발표자료를 요청합니다.\n"
                "Please send me the presentation materials.\n\n"
                "성명 Name: {name}\n"
                "소속 Affiliation: {affiliation}\n")


# ── 메일 만들기 ────────────────────────────────────────────────────────────
def request_mailto(person: dict) -> str:
    body = REQUEST_BODY.format(name=person["name_plain"],
                               affiliation=person["affiliation"])
    return (f"mailto:{person['contact']}"
            f"?subject={quote(REQUEST_SUBJECT)}&body={quote(body)}")


def render(template: str, person: dict, as_html: bool) -> str:
    values = dict(MAIL)
    values.update({
        "NAME_KO": person["name_ko"],
        "NAME_EN": person["name_en"],
        "CONTACT_EMAIL": person["contact"],
        "REQUEST_MAILTO": request_mailto(person),
    })
    out = template
    for key, value in values.items():
        value = html.escape(str(value)) if as_html else str(value)
        out = out.replace("{{" + key + "}}", value)
    left = re.search(r"\{\{([A-Z_]+)\}\}", out)
    if left:
        raise SystemExit(f"템플릿에 채우지 못한 자리표시자가 있습니다: {{{{{left.group(1)}}}}}")
    return out


def build_message(person: dict, sender_name: str, sender_addr: str,
                  text_tpl: str, html_tpl: str, attachments: list[Path],
                  bcc: str | None) -> EmailMessage:
    msg = EmailMessage()
    msg["Subject"] = MAIL["SUBJECT"]
    msg["From"] = formataddr((sender_name, sender_addr))
    msg["To"] = formataddr((person["name_plain"], person["email"]))
    msg["Reply-To"] = person["contact"]
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=sender_addr.split("@")[-1])
    if bcc:
        msg["Bcc"] = bcc
    msg.set_content(render(text_tpl, person, as_html=False))
    msg.add_alternative(render(html_tpl, person, as_html=True), subtype="html")

    for path in attachments:
        subtype = path.suffix.lstrip(".").lower()
        maintype = "application"
        if subtype in {"png", "jpg", "jpeg", "gif"}:
            maintype, subtype = "image", ("jpeg" if subtype == "jpg" else subtype)
        elif subtype != "pdf":
            subtype = "octet-stream"
        msg.add_attachment(path.read_bytes(), maintype=maintype, subtype=subtype,
                           filename=path.name)
    return msg


# ── 발송 기록 ──────────────────────────────────────────────────────────────
def already_sent() -> set[str]:
    if not SENT_LOG.exists():
        return set()
    done = set()
    for line in SENT_LOG.read_text(encoding="utf-8").splitlines():
        parts = line.split("\t")
        if len(parts) >= 3 and parts[1] == "OK":
            done.add(parts[2].lower())
    return done


def log_result(status: str, email: str, note: str = "") -> None:
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    with SENT_LOG.open("a", encoding="utf-8") as fh:
        fh.write(f"{stamp}\t{status}\t{email}\t{note}\n")


# ── 실행 ───────────────────────────────────────────────────────────────────
def main() -> int:
    ap = argparse.ArgumentParser(
        description="Time-Net Korea 2026 발표자료 공유 안내 메일 발송 (기본은 미리보기)")
    ap.add_argument("--csv", type=Path, default=base.DEFAULT_CSV, help="등록자 CSV 경로")
    ap.add_argument("--send", action="store_true",
                    help="실제로 발송합니다. 없으면 미리보기만 합니다.")
    ap.add_argument("--only", action="append", default=[], metavar="EMAIL",
                    help="이 주소에만 보냅니다(여러 번 지정 가능). 시험 발송용.")
    ap.add_argument("--limit", type=int, help="앞에서 N 명만 처리")
    ap.add_argument("--resend", action="store_true",
                    help="이미 보낸 기록이 있어도 다시 보냅니다.")
    ap.add_argument("--attach", type=Path, action="append", default=[],
                    metavar="FILE", help="첨부 파일 (기본은 첨부 없음)")
    ap.add_argument("--bcc", help="발송 기록용 숨은참조 주소")
    ap.add_argument("--delay", type=float, default=2.0,
                    help="한 통마다 쉬는 시간(초). 기본 2초 — 한 번에 몰아 보내면 스팸으로 분류됩니다.")
    ap.add_argument("--preview-html", type=Path, metavar="FILE",
                    help="첫 수신자 기준 HTML 본문을 파일로 저장해 눈으로 확인합니다.")
    ap.add_argument("--smtp-host", default="smtp.gmail.com")
    ap.add_argument("--smtp-port", type=int, default=587)
    ap.add_argument("--user", default=base.GMAIL_USER,
                    help="SMTP 계정 (기본값: send_confirmation.py 의 GMAIL_USER)")
    ap.add_argument("--from-name", default="Time-Net Korea 2026 조직위")
    ap.add_argument("--from-addr", help="보내는 주소. 기본값은 SMTP 계정과 같습니다.")
    ap.add_argument("--contact",
                    help="회신(자료 요청)을 받을 주소. 기본값은 보내는 주소와 같습니다.")
    args = ap.parse_args()

    if args.send and not args.user and not args.from_addr:
        args.user = input("Gmail 주소: ").strip()

    if not args.csv.exists():
        print(f"CSV 를 찾을 수 없습니다: {args.csv}", file=sys.stderr)
        return 1
    missing_files = [p for p in args.attach if not p.exists()]
    if missing_files:
        print("첨부 파일을 찾을 수 없습니다: " + ", ".join(map(str, missing_files)),
              file=sys.stderr)
        return 1

    text_tpl = (TOOLS / "mail_materials.txt").read_text(encoding="utf-8")
    html_tpl = (TOOLS / "mail_materials.html").read_text(encoding="utf-8")

    recipients, skipped = base.load_recipients(args.csv)

    sender_addr = args.from_addr or args.user
    contact = args.contact or sender_addr or "(회신 주소 미지정)"
    for person in recipients:
        person["contact"] = contact

    # 명단 점검 결과
    print(f"등록자 CSV            {args.csv.name}")
    print(f"발송 대상(중복 정리 후) {len(recipients)} 명")
    if skipped:
        print(f"보낼 수 없는 행        {len(skipped)} 건 — 직접 확인이 필요합니다:")
        for s in skipped:
            print(f"  · {args.csv.name}:{s['line']}  {s['name_plain']} ({s['affiliation']})"
                  f"  → {s['reason']}" + (f" [{s['email']}]" if s["email"] else ""))
    dups = [r for r in recipients if "dup_of" in r]
    if dups:
        print(f"중복 등록 정리         {len(dups)} 건: "
              + ", ".join(f"{r['email']}(줄 {r['dup_of']}+{r['line']})" for r in dups))
    if args.attach:
        print("첨부                  " + ", ".join(p.name for p in args.attach))
    print(f"회신 받을 주소         {contact}")

    if args.only:
        wanted = {e.lower() for e in args.only}
        recipients = [r for r in recipients if r["email"].lower() in wanted]
        missing = wanted - {r["email"].lower() for r in recipients}
        for email in sorted(missing):  # 명단에 없는 주소도 시험 발송은 허용
            name_ko, name_en, plain = base.display_names(email.split("@")[0], "")
            recipients.append({
                "line": 0, "email": email, "name_ko": name_ko, "name_en": name_en,
                "name_plain": plain, "affiliation": "(시험 발송)", "contact": contact,
            })
        print(f"--only 적용           {len(recipients)} 명")

    done = set() if args.resend else already_sent()
    queue = [r for r in recipients if r["email"].lower() not in done]
    if len(queue) != len(recipients):
        print(f"이미 보낸 주소 제외     {len(recipients) - len(queue)} 명 (--resend 로 무시)")
    if args.limit:
        queue = queue[: args.limit]

    if args.preview_html and queue:
        args.preview_html.write_text(render(html_tpl, queue[0], as_html=True),
                                     encoding="utf-8")
        print(f"미리보기 저장          {args.preview_html}  ({queue[0]['email']} 기준)")

    print(f"제목                  {MAIL['SUBJECT']}")
    print("-" * 72)

    if not args.send:
        for person in queue:
            print(f"[미리보기] {person['email']:38s} {person['name_ko']} / {person['name_en']}")
        print("-" * 72)
        print(f"미리보기 {len(queue)} 통. 실제로 보내려면 --send 를 붙이세요.")
        print("먼저 본인 주소로 시험해 보시는 것을 권합니다:")
        print("  python3 tools/send_materials.py --send --only 내주소@example.com")
        return 0

    if not sender_addr:
        print("보내는 주소가 없습니다. send_confirmation.py 의 GMAIL_USER 나 --user 로 지정하세요.",
              file=sys.stderr)
        return 1
    password = base.GMAIL_APP_PASSWORD
    if not password:
        password = getpass.getpass("앱 비밀번호 16자 (입력해도 화면에 보이지 않습니다): ")
    if not password:
        print("앱 비밀번호가 비어 있습니다.", file=sys.stderr)
        return 1
    if not queue:
        print("보낼 대상이 없습니다.")
        return 0

    sent = failed = 0
    with smtplib.SMTP(args.smtp_host, args.smtp_port, timeout=60) as smtp:
        smtp.ehlo()
        smtp.starttls()
        smtp.ehlo()
        # PLAIN 이 거절되면 smtplib 가 LOGIN 으로 재시도하는데, Gmail 은 그때 연결을
        # 끊어 버려 실제 원인(535 인증 실패)이 가려집니다. PLAIN 만 시도합니다.
        if "PLAIN" in smtp.esmtp_features.get("auth", "").split():
            smtp.esmtp_features["auth"] = "PLAIN"
        try:
            smtp.login(args.user or sender_addr, password.replace(" ", ""))
        except smtplib.SMTPAuthenticationError as exc:
            print(f"로그인 실패 ({args.user or sender_addr}): {exc.smtp_error.decode(errors='replace')}",
                  file=sys.stderr)
            print("send_confirmation.py 의 GMAIL_USER / GMAIL_APP_PASSWORD 를 확인하세요.",
                  file=sys.stderr)
            return 1
        for idx, person in enumerate(queue, start=1):
            msg = build_message(person, args.from_name, sender_addr,
                                text_tpl, html_tpl, args.attach, args.bcc)
            try:
                smtp.send_message(msg)
            except Exception as exc:  # 한 통이 실패해도 나머지는 계속 보냅니다
                failed += 1
                log_result("FAIL", person["email"], repr(exc))
                print(f"[{idx}/{len(queue)}] 실패 {person['email']} — {exc}")
            else:
                sent += 1
                log_result("OK", person["email"], person["name_plain"])
                print(f"[{idx}/{len(queue)}] 발송 {person['email']}")
            if idx < len(queue) and args.delay:
                time.sleep(args.delay)

    print("-" * 72)
    print(f"발송 {sent} 통, 실패 {failed} 통. 기록: {SENT_LOG}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
