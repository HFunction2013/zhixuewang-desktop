"""Excel / CSV export of exam and homework scores."""

from __future__ import annotations

import csv
import io
from typing import Any, Iterable, Optional


def _fmt_num(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def _fmt_rate(value: Any) -> Any:
    if value is None:
        return ""
    return f"{value:.1f}%"


def _exam_rows(exams: Iterable[dict[str, Any]]) -> list[list[Any]]:
    rows: list[list[Any]] = []
    for exam in exams:
        total_row = [
            exam.get("name") or "",
            exam.get("date") or "",
            "总分",
            _fmt_num(exam.get("score")),
            _fmt_num(exam.get("standardScore")),
            _fmt_rate(exam.get("rate")),
            _fmt_num(exam.get("classRank")),
            _fmt_num(exam.get("gradeRank")),
        ]
        rows.append(total_row)
        for subject in exam.get("subjects") or []:
            rows.append(
                [
                    exam.get("name") or "",
                    exam.get("date") or "",
                    subject.get("subject") or "",
                    _fmt_num(subject.get("score")),
                    _fmt_num(subject.get("standardScore")),
                    _fmt_rate(subject.get("rate")),
                    _fmt_num(subject.get("classRank")),
                    _fmt_num(subject.get("gradeRank")),
                ]
            )
    return rows


def _homework_rows(homeworks: Iterable[dict[str, Any]]) -> list[list[Any]]:
    rows: list[list[Any]] = []
    for hw in homeworks:
        rows.append(
            [
                hw.get("name") or "",
                hw.get("date") or "",
                hw.get("subject") or "",
                _fmt_num(hw.get("score")),
                _fmt_num(hw.get("standardScore")),
                _fmt_rate(hw.get("rate")),
                hw.get("typeName") or "",
            ]
        )
        for subject in hw.get("subjects") or []:
            if len(hw.get("subjects") or []) <= 1 and subject.get("subject") == hw.get("subject"):
                continue
            rows.append(
                [
                    hw.get("name") or "",
                    hw.get("date") or "",
                    subject.get("subject") or "",
                    _fmt_num(subject.get("score")),
                    _fmt_num(subject.get("standardScore")),
                    _fmt_rate(subject.get("rate")),
                    hw.get("typeName") or "",
                ]
            )
    return rows


EXAM_HEADER = ["考试名称", "考试时间", "科目", "得分", "满分", "得分率", "班级排名", "年级排名"]
HOMEWORK_HEADER = ["作业名称", "布置时间", "科目", "得分", "满分", "得分率", "类型"]


def export_xlsx(exams: Optional[list[dict[str, Any]]] = None, homeworks: Optional[list[dict[str, Any]]] = None) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = "考试各科成绩"
    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill("solid", fgColor="3B6EF6")
    header_align = Alignment(horizontal="center", vertical="center")

    def write_sheet(sheet, header: list[str], rows: list[list[Any]]) -> None:
        sheet.append(header)
        for col in range(1, len(header) + 1):
            cell = sheet.cell(row=1, column=col)
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = header_align
        for row in rows:
            sheet.append(row)
        sheet.freeze_panes = "A2"
        widths = [max(12, len(str(cell.value)) * 2 + 2) for cell in sheet[1]]
        for row in rows[:200]:
            for idx, value in enumerate(row):
                if idx < len(widths):
                    widths[idx] = max(widths[idx], min(48, len(str(value)) * 2 + 2))
        for idx, width in enumerate(widths, start=1):
            sheet.column_dimensions[get_column_letter(idx)].width = width

    write_sheet(ws, EXAM_HEADER, _exam_rows(exams or []))

    if homeworks is not None:
        ws_hw = wb.create_sheet("作业成绩")
        write_sheet(ws_hw, HOMEWORK_HEADER, _homework_rows(homeworks))

    # Summary sheet: total scores of all exams in chronological order.
    if exams:
        ws_sum = wb.create_sheet("考试总分")
        summary_rows = [
            [
                e.get("name") or "",
                e.get("date") or "",
                _fmt_num(e.get("score")),
                _fmt_num(e.get("standardScore")),
                _fmt_rate(e.get("rate")),
            ]
            for e in sorted(exams, key=lambda x: x.get("timestamp") or 0)
        ]
        write_sheet(ws_sum, ["考试名称", "考试时间", "总分", "满分", "得分率"], summary_rows)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def export_csv(kind: str, exams: Optional[list[dict[str, Any]]] = None, homeworks: Optional[list[dict[str, Any]]] = None) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf)
    if kind in ("exams", "all"):
        writer.writerow(EXAM_HEADER)
        writer.writerows(_exam_rows(exams or []))
    if kind in ("homeworks", "all"):
        if kind == "all":
            writer.writerow([])
        writer.writerow(HOMEWORK_HEADER)
        writer.writerows(_homework_rows(homeworks or []))
    return buf.getvalue().encode("utf-8-sig")