"""Dump raw Zhixuewang API responses to JSON files.

Used during development (and to verify a fresh login) against a real account:

    python tools/probe.py --cookie-file cookie.txt --out probe_out

The cookie text is never written to the output directory.
"""

from __future__ import annotations

import argparse
import json
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from zhixue_scores.api_client import AuthError, ZhixueClient  # noqa: E402


def dump(out_dir: Path, name: str, data, error: Exception | None = None) -> None:
    path = out_dir / f"{name}.json"
    if error is not None:
        payload = {"__error__": f"{type(error).__name__}: {error}"}
    else:
        payload = data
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
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--cookie", help="Cookie header string")
    group.add_argument("--cookie-file", help="file containing the cookie string")
    parser.add_argument("--out", default="probe_out")
    parser.add_argument("--with-legacy", action="store_true", help="also probe legacy zhixuebao endpoints")
    parser.add_argument("--with-mobile", action="store_true", help="also probe the mobile app homework endpoints (mhw.zhixue.com)")
    args = parser.parse_args()

    cookie_text = args.cookie if args.cookie else Path(args.cookie_file).read_text(encoding="utf-8")
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    client = ZhixueClient()
    client.set_cookies(cookie_text)
    print(f"cookies: {sorted(c.name for c in client.session.cookies)}")

    data, err = safe(client.get_current_user)
    dump(out_dir, "01_current_user", data, err)
    role = (data or {}).get("role") if isinstance(data, dict) else None
    print("role:", role)

    data, err = safe(client.get_student_account)
    dump(out_dir, "02_student_account", data, err)

    data, err = safe(client.get_xtoken, True)
    if data:
        dump(out_dir, "03_xtoken", {"token_length": len(data), "prefix": data[:12] + "..."}, None)
    else:
        dump(out_dir, "03_xtoken", None, err)

    data, err = safe(client.get_page_reports, "exam", 1, 20)
    dump(out_dir, "04_exam_list_page1", data, err)
    exam_id = None
    if isinstance(data, dict):
        rows = data.get("examInfoList") or data.get("list") or []
        if rows and isinstance(rows[0], dict):
            exam_id = rows[0].get("examId") or rows[0].get("reportId") or rows[0].get("id")
    print("first exam id:", exam_id)

    data, err = safe(client.get_page_reports, "homework", 1, 20)
    dump(out_dir, "05_homework_list_page1", data, err)
    hw_id = None
    if isinstance(data, dict):
        rows = data.get("examInfoList") or data.get("list") or []
        if rows and isinstance(rows[0], dict):
            hw_id = rows[0].get("examId") or rows[0].get("reportId") or rows[0].get("id")
    print("first homework id:", hw_id)

    paper_ids: list[tuple[str, str, str]] = []
    for label, rid in (("06_report_main_exam", exam_id), ("07_report_main_homework", hw_id)):
        if not rid:
            continue
        data, err = safe(client.get_report_main, rid)
        dump(out_dir, label, data, err)
        if isinstance(data, dict):
            papers = data.get("paperList") or []
            if papers and isinstance(papers[0], dict):
                pid = papers[0].get("paperId") or papers[0].get("topicSetId") or ""
                pname = papers[0].get("subjectName") or papers[0].get("paperName") or ""
                if pid:
                    paper_ids.append((label, str(rid), str(pid)))
                    print(f"{label}: first paper", pid, pname)

    if exam_id:
        data, err = safe(client.get_subject_diagnosis, exam_id)
        dump(out_dir, "08_subject_diagnosis_exam", data, err)

    for label, rid, pid in paper_ids[:2]:
        data, err = safe(client.get_check_sheet, rid, pid)
        dump(out_dir, f"09_check_sheet_{label}", data, err)

    if args.with_legacy:
        data, err = safe(client.legacy_academic_years)
        dump(out_dir, "10_legacy_academic_years", data, err)
        years = data if isinstance(data, list) else []
        if years and isinstance(years[0], dict):
            begin, end = str(years[0].get("beginTime") or ""), str(years[0].get("endTime") or "")
            data, err = safe(client.legacy_page_exams, 1, begin, end)
            dump(out_dir, "11_legacy_exam_list_page1", data, err)
            data, err = safe(client.legacy_recent_exam, begin, end)
            dump(out_dir, "12_legacy_recent_exam", data, err)
        if exam_id:
            data, err = safe(client.legacy_report_main, exam_id)
            dump(out_dir, "13_legacy_report_main", data, err)
        for label, rid, pid in paper_ids[:1]:
            data, err = safe(client.legacy_check_sheet, rid, pid)
            dump(out_dir, "14_legacy_check_sheet", data, err)
            data, err = safe(client.legacy_error_book, rid, pid)
            dump(out_dir, "15_legacy_error_book", data, err)

    if args.with_mobile:
        data, err = safe(client.get_mobile_token, True)
        if data:
            dump(out_dir, "20_mobile_token", {"token_length": len(data), "prefix": data[:12] + "..."}, None)
        else:
            dump(out_dir, "20_mobile_token", None, err)
        data, err = safe(client.get_app_user_info)
        dump(out_dir, "21_app_user_info", data, err)
        child_id = ""
        if isinstance(data, dict):
            child_id = str(data.get("curChildId") or "")
        student = (client.get_student_account() if hasattr(client, "get_student_account") else {}) or {}
        if not child_id and isinstance(student, dict):
            child_id = str(student.get("id") or "")
        print("curChildId:", child_id)
        data, err = safe(client.mobile_homework_subjects)
        dump(out_dir, "22_mobile_homework_subjects", data, err)
        mobile_rows: list[dict] = []
        for status in (0, 1):
            data, err = safe(client.mobile_homework_page, status, "-1", 1, 20, None)
            dump(out_dir, f"23_mobile_homework_list_status{status}", data, err)
            if isinstance(data, dict) and isinstance(data.get("list"), list):
                mobile_rows.extend([r for r in data["list"] if isinstance(r, dict)])
        if mobile_rows:
            row = mobile_rows[0]
            type_dto = row.get("homeWorkTypeDTO") if isinstance(row.get("homeWorkTypeDTO"), dict) else {}
            params = {
                "classId": str(row.get("classId") or ""),
                "hwId": str(row.get("hwId") or ""),
                "hwType": str(row.get("hwType") if row.get("hwType") is not None else (type_dto.get("typeCode") or "")),
                "stuHwId": str(row.get("stuHwId") or ""),
                "studentId": child_id,
            }
            print("first mobile homework params:", params)
            data, err = safe(client.mobile_homework_report_summary, params)
            dump(out_dir, "24_mobile_homework_report_summary", data, err)
            data, err = safe(client.mobile_homework_report_detail, params)
            dump(out_dir, "25_mobile_homework_report_detail", data, err)

    print(f"done -> {out_dir.resolve()}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except AuthError as exc:
        print("AUTH ERROR:", exc)
        sys.exit(2)