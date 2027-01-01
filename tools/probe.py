"""Dump raw Zhixuewang mobile-protocol API responses to JSON files.

Used during development (and to verify a fresh login) against a real account:

    python tools/probe.py --username 13xxxxxxxxx --out probe_out

The password is read from ``--password`` or the ``ZHIXUE_PASSWORD`` environment variable and
is never written to the output directory.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from zhixue_scores.api_client import AuthError, ZhixueClient  # noqa: E402


def dump(out_dir: Path, name: str, data, error: Exception | None = None) -> None:
    path = out_dir / f"{name}.json"
    payload = {"__error__": f"{type(error).__name__}: {error}"} if error is not None else data
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    if error is not None:
        print(f"[ERR ] {name}: {type(error).__name__}: {error}")
    else:
        preview = json.dumps(payload, ensure_ascii=False)[:160]
        print(f"[ OK ] {name}: {preview}")


def safe(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs), None
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        return None, exc


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--username", help="Zhixuewang account (phone / exam id / username)")
    parser.add_argument("--password", help="password (or set ZHIXUE_PASSWORD)")
    parser.add_argument("--out", default="probe_out")
    parser.add_argument("--skip-homework-h5", action="store_true", help="skip mhw.zhixue.com probes")
    parser.add_argument("--captcha-id", default="", help="captchaId (skip fetching a new captcha)")
    parser.add_argument("--captcha-code", default="", help="captcha characters (skip the prompt)")
    args = parser.parse_args()

    username = args.username or os.environ.get("ZHIXUE_USERNAME")
    password = args.password or os.environ.get("ZHIXUE_PASSWORD")
    if not username or not password:
        parser.error("provide --username and --password (or ZHIXUE_USERNAME / ZHIXUE_PASSWORD)")

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    client = ZhixueClient()
    # The passport login needs a picture captcha: fetch one, save it next to the probe output
    # and ask for its characters (or pass --captcha-code together with --captcha-id).
    captcha_id = args.captcha_id
    captcha_code = args.captcha_code
    if not captcha_id or not captcha_code:
        try:
            captcha = client.get_login_captcha()
        except Exception as exc:  # noqa: BLE001
            print("captcha fetch failed:", exc)
            return 1
        captcha_id = captcha["captchaId"]
        image = captcha.get("image") or ""
        header, _, b64 = image.partition(",")
        ext = ".png" if "png" in header else ".jpg"
        captcha_path = out_dir / f"captcha{ext}"
        import base64

        captcha_path.write_bytes(base64.b64decode(b64))
        print(f"captcha image saved to {captcha_path} (captchaId={captcha_id})")
        if not captcha_code:
            try:
                captcha_code = input("enter the captcha characters: ").strip()
            except EOFError:
                print("no captcha code provided")
                return 1
    data = None
    err = None
    try:
        data = client.login(username, password, captcha_id, captcha_code)
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        err = exc
    login_info = data
    if err is not None or not isinstance(login_info, dict):
        print("login failed:", err)
        return 1
    dump(out_dir, "00_login", {k: ("***" if k == "token" else v) for k, v in login_info.items()})
    print("login ok, role:", login_info.get("role"))

    info, err = safe(client.get_user_info)
    dump(out_dir, "01_user_info", info, err)
    info = info if isinstance(info, dict) else {}
    role = str(login_info.get("role") or "student").lower()
    children_id = ""
    stu_id = ""
    if role != "student":
        children_id = str(info.get("curChildId") or "")
        if not children_id:
            for child in login_info.get("childrens") or []:
                stu = child.get("userInfo") if isinstance(child, dict) else {}
                if isinstance(child, dict) and (child.get("isChange") or not children_id):
                    children_id = str(stu.get("id") or child.get("id") or "")
        stu_id = children_id
    else:
        stu_id = str(info.get("curChildId") or login_info.get("id") or "")
    print("childrenId:", children_id, "studentId:", stu_id)

    data, err = safe(client.get_recent_exam)
    dump(out_dir, "02_recent_exam", data, err)

    data, err = safe(client.get_all_reports, "exam", children_id)
    dump(out_dir, "03_exam_list", data, err)
    exam_id = str(data[0].get("examId") or "") if isinstance(data, list) and data else ""
    print("first exam id:", exam_id)

    data, err = safe(client.get_all_reports, "homework", children_id)
    dump(out_dir, "04_homework_list", data, err)
    hw_id = str(data[0].get("examId") or "") if isinstance(data, list) and data else ""
    print("first homework id:", hw_id)

    for label, rid in (("05_report_main_exam", exam_id), ("06_report_main_homework", hw_id)):
        if not rid:
            continue
        detail, err = safe(client.get_report_main, rid, children_id)
        dump(out_dir, label, detail, err)
        paper_id = ""
        if isinstance(detail, dict):
            papers = detail.get("subjectScores") or []
            if papers and isinstance(papers[0], dict):
                paper_id = str(papers[0].get("topicSetId") or papers[0].get("paperId") or "")
                print(f"{label}: first paper", paper_id, papers[0].get("subjectName"))
        if label.startswith("05"):
            if paper_id:
                data, err = safe(client.get_paper_analysis, paper_id, children_id)
                dump(out_dir, "07_paper_analysis", data, err)
                data, err = safe(client.get_knowledge_category, paper_id, children_id)
                dump(out_dir, "08_knowledge_category", data, err)
            data, err = safe(client.get_score_gap, rid, children_id)
            dump(out_dir, "09_score_gap", data, err)
            data, err = safe(client.get_report_card, rid, children_id)
            dump(out_dir, "10_report_card", data, err)
        elif paper_id:
            data, err = safe(client.get_lost_topics, paper_id, children_id)
            dump(out_dir, "11_lost_topics", data, err)
            data, err = safe(client.get_score_distribution, paper_id, children_id)
            dump(out_dir, "12_score_distribution", data, err)

    data, err = safe(client.get_paper_url)
    dump(out_dir, "13_paper_url", data, err)

    if not args.skip_homework_h5:
        page, err = safe(client.mobile_homework_page)
        dump(out_dir, "14_homework_h5_list", page, err)
        rows = page.get("list") if isinstance(page, dict) else None
        if isinstance(rows, list) and rows and isinstance(rows[0], dict):
            row = rows[0]
            params = {
                "classId": str(row.get("classId") or ""),
                "hwId": str(row.get("hwId") or ""),
                "hwType": str(row.get("hwType") or ""),
                "stuHwId": str(row.get("stuHwId") or ""),
                "studentId": stu_id,
            }
            summary, err = safe(client.mobile_homework_report_summary, params)
            dump(out_dir, "15_homework_h5_report", summary, err)
            detail, err = safe(client.mobile_homework_report_detail, params)
            dump(out_dir, "16_homework_h5_report_detail", detail, err)
    print("done ->", out_dir.resolve())
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except AuthError as exc:
        print("AUTH ERROR:", exc)
        sys.exit(2)
