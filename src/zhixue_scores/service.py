"""Data access layer: login state, exam / homework lists, trends, answer details."""

from __future__ import annotations

import json
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from .api_client import AuthError, ZhixueClient, ZhixueError, _to_number, parse_cookie_string
from .login_browser import login_with_browser


# --------------------------------------------------------------------------- helpers
def _first(data: dict[str, Any], *keys: str, default: Any = None) -> Any:
    for key in keys:
        if key in data and data[key] not in (None, ""):
            return data[key]
    return default


def _as_int(value: Any) -> Optional[int]:
    number = _to_number(value)
    if number is None:
        return None
    return int(round(number))


def _json_maybe(value: Any) -> Any:
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            return json.loads(text)
        except ValueError:
            return None
    return value


def _format_ts(ts: Any) -> tuple[str, int]:
    """Return (human readable local date, millisecond timestamp)."""
    ms = _to_number(ts)
    if ms is None or ms <= 0:
        return "", 0
    if ms < 10_000_000_000:  # seconds
        ms *= 1000
    try:
        dt = datetime.fromtimestamp(ms / 1000.0)
    except (OverflowError, OSError, ValueError):
        return "", 0
    return dt.strftime("%Y-%m-%d %H:%M"), int(ms)


def _rate(score: Optional[float], full: Optional[float]) -> Optional[float]:
    if score is None or full is None or full <= 0:
        return None
    return round(score / full * 100, 1)


def _score_of(value: Any) -> Optional[float]:
    if isinstance(value, dict):
        return _to_number(_first(value, "userScore", "score", "myScore"))
    return _to_number(value)


def _full_of(value: Any) -> Optional[float]:
    if isinstance(value, dict):
        return _to_number(_first(value, "standardScore", "fullScore", "totalScore"))
    return None


def _tag_of(value: Any) -> Optional[dict[str, str]]:
    """Normalize a subject tag such as ``{"code": "3", "name": "很赞"}``."""
    if isinstance(value, dict):
        name = str(value.get("name") or value.get("tagName") or "").strip()
        code = str(value.get("code") or value.get("tagCode") or "").strip()
        if name or code:
            return {"code": code, "name": name}
    elif isinstance(value, str) and value.strip():
        return {"code": "", "name": value.strip()}
    return None


# --------------------------------------------------------------------------- normalizers
def normalize_report_item(item: dict[str, Any], kind: str) -> dict[str, Any]:
    """Normalize one row of ``getPageAllExamList`` (or a legacy exam row)."""
    exam_id = str(_first(item, "examId", "reportId", "hwId", "id", "paperId", default="") or "")
    name = str(_first(item, "examName", "reportName", "hwTitle", "name", "title", default="") or "未命名")
    ts_raw = _first(
        item,
        "examCreateDateTime",
        "examTime",
        "createTime",
        "publishTime",
        "beginTime",
        "examDate",
        default=None,
    )
    date_text, ts = _format_ts(ts_raw)

    score = _to_number(_first(item, "score", "userScore", "totalScore", "myScore", "totalUserScore"))
    if score is None:
        score = _score_of(item.get("totalScore"))
    full = _to_number(_first(item, "standardScore", "fullScore", "totalStandardScore", "maxScore"))
    if full is None:
        full = _full_of(item.get("totalScore"))

    subject_name = str(_first(item, "subjectName", "paperName", "subject", default="") or "")
    exam_type = _first(item, "examType", "reportType", "typeName", "homeworkTypeName", default="")
    if isinstance(exam_type, dict):
        exam_type = _first(exam_type, "typeName", "name", "typeCode", "code", default="")
    type_dto = _first(item, "homeWorkTypeDTO", "homeWorkTypeDto", "homeworkType")
    if isinstance(type_dto, str) and type_dto.strip():
        type_dto = _json_maybe(type_dto)
    if isinstance(type_dto, dict):
        exam_type = type_dto.get("typeName") or type_dto.get("name") or exam_type

    return {
        "id": exam_id,
        "name": name,
        "kind": kind,
        "date": date_text,
        "timestamp": ts,
        "score": score,
        "standardScore": full,
        "rate": _rate(score, full),
        "subject": subject_name,
        "typeName": str(exam_type or ""),
        "subjects": [],
        "error": None,
        "raw": item,
    }


def normalize_report_detail(detail: dict[str, Any]) -> dict[str, Any]:
    """Normalize a ``getReportMain`` result into subjects + total."""
    papers = detail.get("paperList")
    if not isinstance(papers, list):
        papers = detail.get("subjectScores") if isinstance(detail.get("subjectScores"), list) else []
        if not papers and isinstance(detail.get("list"), list):
            papers = detail.get("list")

    subjects: list[dict[str, Any]] = []
    total: Optional[dict[str, Any]] = None

    for paper in papers or []:
        if not isinstance(paper, dict):
            continue
        name = str(_first(paper, "subjectName", "paperName", "name", default="") or "")
        code = str(_first(paper, "subjectCode", "code", default="") or "")
        score = _to_number(_first(paper, "userScore", "score", "myScore"))
        full = _to_number(_first(paper, "standardScore", "fullScore"))
        if score is None and isinstance(paper.get("score"), dict):
            score = _score_of(paper.get("score"))
        paper_id = str(_first(paper, "paperId", "topicSetId", "id", default="") or "")
        entry = {
            "paperId": paper_id,
            "subject": name or "未命名科目",
            "code": code,
            "score": score,
            "standardScore": full,
            "rate": _rate(score, full),
            "classRank": _as_int(_first(paper, "classRank", "clazzRank", "classRanking")),
            "gradeRank": _as_int(_first(paper, "gradeRank", "gradeRanking", "schoolRank")),
            "percentile": _to_number(_first(paper, "myRank", "rankRate", "beatRate")),
            "tag": _tag_of(paper.get("tag")),
            "raw": paper,
        }
        is_total = (
            code in ("99", "total", "TOTAL")
            or name in ("总分", "总成绩", "合计")
            or (not paper_id and "总" in name)
        )
        if is_total:
            total = entry
        else:
            subjects.append(entry)

    raw_total = detail.get("totalScore")
    if isinstance(raw_total, dict):
        name = str(_first(raw_total, "subjectName", "name", default="总分") or "总分")
        score = _score_of(raw_total)
        full = _full_of(raw_total)
        total = {
            "paperId": str(_first(raw_total, "paperId", "topicSetId", default="") or ""),
            "subject": name,
            "code": "99",
            "score": score,
            "standardScore": full,
            "rate": _rate(score, full),
            "classRank": _as_int(_first(raw_total, "classRank", "clazzRank")),
            "gradeRank": _as_int(_first(raw_total, "gradeRank", "gradeRanking")),
            "percentile": _to_number(_first(raw_total, "myRank", "rankRate")),
            "raw": raw_total,
        }

    if total is None and subjects:
        scores = [s["score"] for s in subjects]
        fulls = [s["standardScore"] for s in subjects]
        if any(v is not None for v in scores):
            total_score = sum(v for v in scores if v is not None)
            total_full = sum(v for v in fulls if v is not None) if any(v is not None for v in fulls) else None
            total = {
                "paperId": "",
                "subject": "总分",
                "code": "99",
                "score": total_score,
                "standardScore": total_full,
                "rate": _rate(total_score, total_full),
                "classRank": None,
                "gradeRank": None,
                "percentile": None,
                "raw": {},
            }

    return {"subjects": subjects, "total": total}


def parse_sheet_images(sheet: dict[str, Any]) -> list[str]:
    raw = _json_maybe(sheet.get("sheetImages"))
    if isinstance(raw, list):
        return [str(u) for u in raw if isinstance(u, str) and u.startswith("http")]
    return []


def _parse_answer_records(records: Any) -> list[dict[str, Any]]:
    topics: list[dict[str, Any]] = []
    if not isinstance(records, list):
        return topics
    for topic in records:
        if not isinstance(topic, dict):
            continue
        title = str(_first(topic, "dispTitle", "title", "topicNumber", "num", default="") or "").strip()
        score = _to_number(_first(topic, "score", "userScore"))
        full = _to_number(_first(topic, "standardScore", "fullScore"))
        subtopics: list[dict[str, Any]] = []
        for sub in topic.get("subTopics") or []:
            if not isinstance(sub, dict):
                continue
            sub_score = _to_number(_first(sub, "score", "userScore"))
            sub_full = _to_number(_first(sub, "standardScore", "stepStandardScore", "fullScore"))
            subtopics.append({"score": sub_score, "standardScore": sub_full})
        if score is None and subtopics:
            known = [s["score"] for s in subtopics if s["score"] is not None]
            if known:
                score = sum(known)
        if full is None and subtopics:
            known = [s["standardScore"] for s in subtopics if s["standardScore"] is not None]
            if known:
                full = sum(known)
        if not title and score is None:
            continue
        topics.append({"title": title, "score": score, "standardScore": full, "subtopics": subtopics})
    return topics


def _parse_step_datas(step_datas: Any) -> list[dict[str, Any]]:
    """Fallback: derive per-topic rows from ``stepDatas`` when answer records are absent."""
    data = _json_maybe(step_datas)
    rows: Any = None
    if isinstance(data, list):
        rows = data
    elif isinstance(data, dict):
        for key in ("stepList", "stepDatas", "list", "dataList"):
            if isinstance(data.get(key), list):
                rows = data.get(key)
                break
    topics: list[dict[str, Any]] = []
    if not isinstance(rows, list):
        return topics
    for row in rows:
        if not isinstance(row, dict):
            continue
        title = str(_first(row, "stepName", "dispTitle", "title", "topicNumber", "num", default="") or "")
        score = _to_number(_first(row, "score", "userScore"))
        full = _to_number(_first(row, "standardScore", "stepStandardScore", "fullScore"))
        if title and (score is not None or full is not None):
            topics.append({"title": title, "score": score, "standardScore": full, "subtopics": []})
    return topics


def parse_sheet_topics(sheet: dict[str, Any]) -> list[dict[str, Any]]:
    """Extract per-question scores from a check-sheet result (zxbReport or legacy)."""
    sheet_data = _json_maybe(sheet.get("sheetDatas"))
    topics: list[dict[str, Any]] = []
    if isinstance(sheet_data, dict):
        dto = None
        for key in ("userAnswerRecordDTO", "answerRecordDTO", "answerRecord"):
            if isinstance(sheet_data.get(key), dict):
                dto = sheet_data[key]
                break
        if dto is None and "answerRecordDetails" in sheet_data:
            dto = sheet_data
        if isinstance(dto, dict):
            topics = _parse_answer_records(dto.get("answerRecordDetails"))
    if not topics:
        topics = _parse_step_datas(sheet.get("stepDatas"))
    return topics


def normalize_error_book(result: Any) -> list[dict[str, Any]]:
    if not isinstance(result, dict):
        return []
    wrong = result.get("wrongTopicAnalysis")
    rows = wrong.get("topicList") if isinstance(wrong, dict) else None
    out: list[dict[str, Any]] = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        image_answer = row.get("imageAnswer")
        if isinstance(image_answer, str):
            image_answer = _json_maybe(image_answer) or []
        out.append(
            {
                "title": str(_first(row, "disTitleNumber", "title", default="") or ""),
                "contentHtml": str(row.get("contentHtml") or ""),
                "answerHtml": str(row.get("answerHtml") or ""),
                "analysisHtml": str(row.get("analysisHtml") or ""),
                "standardAnswer": str(row.get("standardAnswer") or ""),
                "score": _to_number(row.get("score")),
                "standardScore": _to_number(row.get("standardScore")),
                "beCorrect": bool(row.get("beCorrect", False)),
                "imageAnswer": image_answer if isinstance(image_answer, list) else [],
                "difficulty": row.get("difficultyValue"),
            }
        )
    return out


def normalize_diagnosis(result: Any) -> dict[str, Any]:
    """Normalize ``getSubjectDiagnosis`` (发挥水平学科诊断)."""
    if not isinstance(result, dict):
        return {"title": "学科诊断", "tips": "", "subTips": "", "items": []}
    items: list[dict[str, Any]] = []
    for row in result.get("list") or []:
        if not isinstance(row, dict):
            continue
        items.append(
            {
                "subject": str(_first(row, "subjectName", "name", default="") or ""),
                "code": str(_first(row, "subjectCode", "code", default="") or ""),
                "myRank": _to_number(_first(row, "myRank", "myLevel")),
                "avgRank": _to_number(_first(row, "avgRank", "avgLevel")),
                "rationalRank": _to_number(_first(row, "rationalRank")),
                "tag": _tag_of(row.get("tag")),
            }
        )
    return {
        "title": str(result.get("chartName") or result.get("title") or "学科诊断"),
        "tips": str(result.get("tips") or ""),
        "subTips": str(result.get("subTips") or ""),
        "items": items,
    }


def normalize_points(result: Any) -> dict[str, Any]:
    """Normalize ``getExamPointsAndScoringAbility`` (知识点掌握程度)."""
    empty = {"title": "知识点诊断", "tip": "", "subtitle": "", "columns": {}, "items": []}
    if not isinstance(result, dict):
        return empty
    cols_raw = result.get("columnNames") if isinstance(result.get("columnNames"), dict) else {}
    columns = {
        "name": str(cols_raw.get("firstColumnName") or "知识点"),
        "weight": str(cols_raw.get("secondColumnName") or "知识点权重"),
        "mastery": str(cols_raw.get("thirdColumnName") or "我的掌握程度"),
    }
    items: list[dict[str, Any]] = []
    for row in result.get("dataList") or []:
        if not isinstance(row, dict):
            continue
        color = row.get("color")
        items.append(
            {
                "name": str(row.get("name") or ""),
                "weight": _to_number(row.get("score")),
                "mastery": _to_number(row.get("myScoreAbility")),
                "color": str(color.get("name") or "") if isinstance(color, dict) else "",
            }
        )
    return {
        "title": str(result.get("title") or "知识点诊断"),
        "tip": str(result.get("tip") or ""),
        "subtitle": str(result.get("subtitle") or ""),
        "columns": columns,
        "items": items,
    }


def normalize_level_trend(result: Any) -> dict[str, Any]:
    """Normalize ``getLevelTrend`` for a whole exam or a single paper (近五次成绩变化)."""
    empty = {"chartName": "成绩趋势", "levels": [], "groups": []}
    if not isinstance(result, dict):
        return empty
    levels: list[dict[str, Any]] = []
    for row in result.get("levelList") or []:
        if not isinstance(row, dict):
            continue
        levels.append(
            {
                "name": str(row.get("name") or ""),
                "lowBound": _to_number(row.get("lowBound")),
                "upperBound": _to_number(row.get("upperBound")),
            }
        )
    groups: list[dict[str, Any]] = []
    for group in result.get("list") or []:
        if not isinstance(group, dict):
            continue
        group_tag = group.get("tag") if isinstance(group.get("tag"), dict) else {}
        points: list[dict[str, Any]] = []
        for row in group.get("dataList") or []:
            if not isinstance(row, dict):
                continue
            bar = row.get("improveBar") if isinstance(row.get("improveBar"), dict) else {}
            bar_tag = bar.get("tag") if isinstance(bar.get("tag"), dict) else {}
            date_text, ts = _format_ts(row.get("dateTime"))
            points.append(
                {
                    "id": str(row.get("id") or ""),
                    "name": str(row.get("name") or ""),
                    "date": str(row.get("dateDisp") or (date_text[5:10] if date_text else "")),
                    "timestamp": ts,
                    "level": str(row.get("level") or bar.get("levelScale") or ""),
                    "offset": _to_number(bar.get("offset")),
                    "trendTag": str(bar_tag.get("name") or bar_tag.get("code") or ""),
                    "totalNum": _to_number(row.get("totalNum")),
                    "statTotalNum": _to_number(row.get("statTotalNum")),
                }
            )
        groups.append(
            {
                "title": str(group.get("title") or ""),
                "groupName": str(group_tag.get("name") or group_tag.get("code") or ""),
                "totalNum": _to_number(group.get("totalNum")),
                "statTotalNum": _to_number(group.get("statTotalNum")),
                "points": points,
            }
        )
    return {"chartName": str(result.get("chartName") or "成绩趋势"), "levels": levels, "groups": groups}


def _knowledge_names(row: dict[str, Any]) -> list[str]:
    names: list[str] = []
    for group in row.get("relatedKnowledgeGroups") or []:
        if not isinstance(group, dict):
            continue
        for item in group.get("relatedKnowledges") or []:
            if isinstance(item, dict):
                name = str(item.get("name") or "").strip()
                if name and name not in names and name != "其他":
                    names.append(name)
    return names


def normalize_study_topics(sheet: Any, analysis: Any) -> list[dict[str, Any]]:
    """Merge check-sheet per-topic records with paper-analysis answers (正确答案/解析/知识点)."""
    records: list[dict[str, Any]] = []
    if isinstance(sheet, dict):
        sheet_data = _json_maybe(sheet.get("sheetDatas"))
        dto = None
        if isinstance(sheet_data, dict):
            for key in ("userAnswerRecordDTO", "answerRecordDTO", "answerRecord"):
                if isinstance(sheet_data.get(key), dict):
                    dto = sheet_data[key]
                    break
            if dto is None and "answerRecordDetails" in sheet_data:
                dto = sheet_data
        if isinstance(dto, dict):
            raw = dto.get("answerRecordDetails")
            records = [r for r in (raw or []) if isinstance(r, dict)]
    by_number: dict[str, dict[str, Any]] = {}
    by_title: dict[str, dict[str, Any]] = {}
    for rec in records:
        num = str(rec.get("topicNumber") or "").strip()
        if num and num not in by_number:
            by_number[num] = rec
        title_key = str(rec.get("dispTitle") or "").strip()
        if title_key and title_key not in by_title:
            by_title[title_key] = rec

    topics: list[dict[str, Any]] = []
    seq = 0
    seen_numbers: set[str] = set()
    seen_titles: set[str] = set()
    groups = analysis.get("typeTopicAnalysis") if isinstance(analysis, dict) else None
    if isinstance(groups, list):
        for group in groups:
            if not isinstance(group, dict):
                continue
            group_name = str(group.get("topicType") or "").strip()
            if len(group_name) > 1 and group_name[0] == "s" and group_name[1].isdigit():
                group_name = ""  # the API sometimes returns raw answer-type codes here
            for row in group.get("topicAnalysisDTOs") or []:
                if not isinstance(row, dict):
                    continue
                seq += 1
                num = str(row.get("topicNumber") if row.get("topicNumber") is not None else "").strip()
                title = str(_first(row, "dispTitle", "disTitleNumber", default="") or num or seq)
                rec = by_number.get(num) or by_title.get(title) or {}
                if not title or title == num:
                    title = str(rec.get("dispTitle") or title or seq)
                user_answer = row.get("userAnswer")
                if user_answer in (None, ""):
                    user_answer = rec.get("answer")
                is_correct = row.get("isCorrect")
                if is_correct is None and rec.get("isCorrect") is not None:
                    is_correct = str(rec.get("isCorrect")).strip().lower() == "true"
                score = _to_number(row.get("score"))
                if score is None:
                    score = _to_number(rec.get("score"))
                full = _to_number(row.get("standardScore"))
                if full is None:
                    full = _to_number(rec.get("standardScore"))
                if num:
                    seen_numbers.add(num)
                if title:
                    seen_titles.add(title)
                topics.append(
                    {
                        "title": title,
                        "group": group_name,
                        "topicNumber": num,
                        "score": score,
                        "standardScore": full,
                        "isCorrect": is_correct,
                        "userAnswer": "" if user_answer is None else str(user_answer),
                        "standardAnswer": str(row.get("standardAnswer") or ""),
                        "answerType": str(row.get("answerType") or rec.get("answerType") or ""),
                        "analysisHtml": str(row.get("analysisHtml") or ""),
                        "answerHtml": str(row.get("answerHtml") or ""),
                        "knowledge": _knowledge_names(row),
                    }
                )
    # Check-sheet rows that have no analysis entry (e.g. analysis forbidden) still get listed.
    for rec in records:
        num = str(rec.get("topicNumber") or "").strip()
        if num and num in seen_numbers:
            continue
        title = str(rec.get("dispTitle") or num or "").strip()
        if not title or title in seen_titles:
            continue
        is_correct = rec.get("isCorrect")
        topics.append(
            {
                "title": title,
                "group": "",
                "topicNumber": num,
                "score": _to_number(rec.get("score")),
                "standardScore": _to_number(rec.get("standardScore")),
                "isCorrect": str(is_correct).strip().lower() == "true" if is_correct is not None else None,
                "userAnswer": str(rec.get("answer") or ""),
                "standardAnswer": "",
                "answerType": str(rec.get("answerType") or ""),
                "analysisHtml": "",
                "answerHtml": "",
                "knowledge": [],
            }
        )
    if not topics and isinstance(sheet, dict):
        for t in parse_sheet_topics(sheet):
            topics.append(
                {
                    "title": t.get("title") or "",
                    "group": "",
                    "topicNumber": "",
                    "score": t.get("score"),
                    "standardScore": t.get("standardScore"),
                    "isCorrect": t.get("isCorrect"),
                    "userAnswer": t.get("answer") or "",
                    "standardAnswer": "",
                    "answerType": t.get("answerType") or "",
                    "analysisHtml": "",
                    "answerHtml": "",
                    "knowledge": [],
                }
            )
    return topics


# --------------------------------------------------------------------------- mobile homework normalizers
# ``resultType`` of one question in the app's homework report:
# 1 = wrong, 2 = right, 3 = partly right, 4 = not graded yet, 5 = acknowledged.
HOMEWORK_RESULT_NAMES = {1: "错误", 2: "正确", 3: "半对", 4: "未批", 5: "已阅"}
_HOMEWORK_REVISE_RESULT_NAMES = {1: "0分", 2: "正确", 3: "部分得分", 4: "未批改", 5: "已阅"}


def _non_negative(value: Any) -> Optional[float]:
    number = _to_number(value)
    if number is None or number < 0:
        return None
    return number


def normalize_homework_report(summary: dict[str, Any], item: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """Normalize the mobile ``hwreport/student/studentReport`` payload (作业学情报告总览)."""
    summary = summary if isinstance(summary, dict) else {}
    item = item if isinstance(item, dict) else {}
    score = _non_negative(summary.get("studentScore"))
    rate = _non_negative(summary.get("scoreRate"))
    full = _non_negative(_first(summary, "standardScore", "fullScore", "hwFullScore", "totalScore"))
    if full is not None and full <= 0:
        full = None
    if rate is None and score is not None and full:
        rate = _rate(score, full)
    avg_score = _non_negative(summary.get("avgScore"))
    top_score = _non_negative(summary.get("maxScore"))
    if summary.get("displayHighestAverageScores") is False:
        avg_score = None
        top_score = None
    cost_time = _non_negative(summary.get("costTime"))
    avg_time = _non_negative(summary.get("avgTime"))
    submitted_text, submitted_ms = _format_ts(summary.get("submittedTime"))
    time_limit = _non_negative(summary.get("timeLimit"))
    time_limit_min: Optional[float] = None
    if time_limit is not None and time_limit > 0:
        time_limit_min = round(time_limit / 1000 / 60, 1)
        if time_limit_min == int(time_limit_min):
            time_limit_min = int(time_limit_min)

    groups: list[dict[str, Any]] = []
    group_index: dict[str, dict[str, Any]] = {}
    flat: list[dict[str, Any]] = []
    for raw_question in summary.get("answerTopicList") or []:
        if not isinstance(raw_question, dict):
            continue
        result_type = _as_int(raw_question.get("resultType")) or 0
        question = {
            "groupSort": raw_question.get("groupSort"),
            "categoryName": str(raw_question.get("categoryName") or ""),
            "title": str(raw_question.get("title") or ""),
            "resultType": result_type,
            "resultName": HOMEWORK_RESULT_NAMES.get(result_type, "未批"),
            "answerFlag": _as_int(raw_question.get("answerFlag")) or 0,
            "good": _as_int(raw_question.get("answerFlag")) == 2,
            "hasComment": bool(raw_question.get("comment") or raw_question.get("commentAudio")),
            "hasCorrectVideo": bool(raw_question.get("hasCorrectVideo")),
            "index": len(flat),
        }
        flat.append(question)
        key = str(question["groupSort"]) if question["groupSort"] is not None else question["categoryName"]
        group = group_index.get(key)
        if group is None:
            group = {"groupSort": question["groupSort"], "categoryName": question["categoryName"], "questions": []}
            group_index[key] = group
            groups.append(group)
        group["questions"].append({"index": question["index"], "title": question["title"], "resultType": result_type,
                                   "resultName": question["resultName"], "good": question["good"],
                                   "hasComment": question["hasComment"]})

    counts = {1: 0, 2: 0, 3: 0, 4: 0}
    for question in flat:
        if question["resultType"] in counts:
            counts[question["resultType"]] += 1
    correct_video_titles = [q["title"] for q in flat if q["hasCorrectVideo"] and q["title"]]
    video_courses = [
        {
            "name": str(v.get("name") or ""),
            "cover": str(v.get("videoCoverUrl") or ""),
            "watched": bool(v.get("isWatch")),
            "attachmentId": str(v.get("attachmentId") or ""),
            "sourceType": v.get("sourceType"),
        }
        for v in (summary.get("videoCourseList") or [])
        if isinstance(v, dict) and v.get("sourceType") == 1
    ]
    return {
        "title": str(summary.get("hwTitle") or item.get("name") or "作业学情报告"),
        "hwTitle": str(summary.get("hwTitle") or item.get("name") or ""),
        "studentName": str(summary.get("studentName") or ""),
        "subjectCode": str(summary.get("subjectCode") or ""),
        "subject": str(item.get("subject") or ""),
        "typeName": str(item.get("typeName") or ""),
        "isPubAnswerResult": bool(summary.get("isPubAnswerResult")),
        "reviseStatus": _as_int(summary.get("reviseStatus")),
        "total": {"title": "得分", "score": score, "standardScore": full, "rate": rate},
        "stats": {
            "avgScore": avg_score,
            "maxScore": top_score,
            "costTime": int(cost_time) if cost_time is not None else None,
            "avgTime": int(avg_time) if avg_time is not None else None,
            "submittedTime": submitted_text,
            "submittedAt": submitted_ms,
            "correctUserName": str(summary.get("correctUserName") or ""),
            "timeLimitMinutes": time_limit_min,
        },
        "groups": groups,
        "questions": flat,
        "questionCount": len(flat),
        "correctCount": counts[2],
        "wrongCount": counts[1],
        "halfCount": counts[3],
        "ungradedCount": counts[4],
        "correctVideoTitles": correct_video_titles,
        "videoCourses": video_courses,
    }


def _homework_answer_images(rows: Any) -> list[str]:
    images: list[str] = []
    if isinstance(rows, list):
        for row in rows:
            if isinstance(row, dict):
                url = row.get("path") or row.get("url") or row.get("fileUrl")
                if isinstance(url, str) and url.strip():
                    images.append(url.strip())
            elif isinstance(row, str) and row.strip():
                images.append(row.strip())
    return images


def normalize_homework_detail(detail: dict[str, Any]) -> dict[str, Any]:
    """Normalize the mobile ``hwreport/question/getStuReportDetail`` payload (逐题详情)."""
    detail = detail if isinstance(detail, dict) else {}
    topics: list[dict[str, Any]] = []
    for main in detail.get("mainTopics") or []:
        if not isinstance(main, dict):
            continue
        section = str(main.get("sectionName") or "")
        sub_topics = main.get("subTopics") if isinstance(main.get("subTopics"), list) else []
        if not sub_topics:
            sub_topics = [{}]
        for sub in sub_topics:
            if not isinstance(sub, dict):
                sub = {}
            result_type = _as_int(sub.get("resultType"))
            revise_rows = sub.get("reviseProcessResList") if isinstance(sub.get("reviseProcessResList"), list) else []
            revise: dict[str, Any] = {}
            if revise_rows and isinstance(revise_rows[0], dict):
                revise = revise_rows[0]
            revise_code = _as_int(revise.get("reviseCorrectResult") if revise else None) or result_type or 0
            result_name = _HOMEWORK_REVISE_RESULT_NAMES.get(revise_code, HOMEWORK_RESULT_NAMES.get(revise_code, "未批"))
            comments = []
            for comment in sub.get("correctCommentList") or []:
                if not isinstance(comment, dict):
                    continue
                if _as_int(comment.get("commentType")) == 1 and comment.get("comment"):
                    comments.append({"type": "text", "text": str(comment.get("comment"))})
                elif _as_int(comment.get("commentType")) == 2 and comment.get("comment"):
                    comments.append({"type": "audio", "text": str(comment.get("comment"))})
            topics.append(
                {
                    "title": str(sub.get("title") or main.get("questionTitle") or ""),
                    "group": section,
                    "score": _to_number(revise.get("reviseStudentScore") if revise else None)
                    if revise.get("reviseStudentScore") not in (None, "")
                    else _to_number(sub.get("stuScore") if sub.get("stuScore") is not None else main.get("stuScore")),
                    "resultType": revise_code,
                    "resultName": result_name,
                    "studentAnswer": str(sub.get("stuAnswer") or ""),
                    "answerImages": _homework_answer_images(sub.get("submitResList")),
                    "objective": bool(sub.get("isObjective") if sub.get("isObjective") is not None else main.get("isObjective")),
                    "comments": comments,
                    "correctAnswer": str(sub.get("correctAnswer") or sub.get("answer") or ""),
                    "answerHtml": str(sub.get("answerHtml") or ""),
                    "analysisHtml": str(sub.get("analysisHtml") or ""),
                    "knowledge": [],
                }
            )
    return {
        "title": str(detail.get("hwTitle") or ""),
        "description": str(detail.get("hwDescription") or ""),
        "isPubAnswerResult": bool(detail.get("isPubAnswerResult") and detail.get("showAnswerResult")),
        "topics": topics,
        "answerAttachments": detail.get("answerAttachList") if isinstance(detail.get("answerAttachList"), list) else [],
        "warnings": [],
    }


# --------------------------------------------------------------------------- service
class ZhixueService:
    def __init__(self, data_dir: Path, log: Optional[logging.Logger] = None):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.log = log or logging.getLogger("zhixue_scores")
        self.client: Optional[ZhixueClient] = None
        self.user: Optional[dict[str, Any]] = None
        self._lock = threading.RLock()
        self._fetch_lock = threading.Lock()
        self._exams: Optional[dict[str, Any]] = None
        self._homeworks: Optional[dict[str, Any]] = None
        self._papers: dict[str, dict[str, Any]] = {}
        self._study_reports: dict[str, dict[str, Any]] = {}
        self._study_papers: dict[str, dict[str, Any]] = {}
        self._student_id_cache: str = ""
        self._load_session()
        self._load_cache()

    # ------------------------------------------------------------------ persistence
    def _session_path(self) -> Path:
        return self.data_dir / "session.json"

    def _cache_path(self) -> Path:
        return self.data_dir / "cache.json"

    def _load_session(self) -> None:
        path = self._session_path()
        if not path.exists():
            return
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            cookies = data.get("cookies")
            if isinstance(cookies, dict) and cookies:
                self._connect(cookies, persist=False)
                self.log.info("restored saved session for %s", (self.user or {}).get("name"))
        except Exception as exc:
            self.log.info("saved session not usable: %s", exc)
            self.client = None
            self.user = None

    def _save_session(self) -> None:
        if not self.client or not self.user:
            return
        payload = {"cookies": self.client.snapshot_cookies(), "savedAt": int(time.time()), "userHint": self.user.get("name")}
        try:
            self._session_path().write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        except OSError as exc:
            self.log.warning("failed to save session: %s", exc)

    def _load_cache(self) -> None:
        path = self._cache_path()
        if not path.exists():
            return
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data.get("exams"), dict):
                self._exams = data["exams"]
            if isinstance(data.get("homeworks"), dict):
                self._homeworks = data["homeworks"]
        except Exception:
            pass

    def _save_cache(self) -> None:
        payload = {"exams": self._exams, "homeworks": self._homeworks}
        try:
            self._cache_path().write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass

    # ------------------------------------------------------------------ login
    def _connect(self, cookies: dict[str, str], persist: bool) -> dict[str, Any]:
        client = ZhixueClient(cookies)
        current = client.get_current_user()  # raises AuthError when invalid
        role = str(current.get("role") or "student")
        student = client.get_student_account() if role == "student" else {}
        user: dict[str, Any] = {"role": role}
        if student:
            clazz = student.get("clazz") if isinstance(student.get("clazz"), dict) else {}
            division = clazz.get("division") if isinstance(clazz.get("division"), dict) else {}
            school = division.get("school") if isinstance(division.get("school"), dict) else {}
            grade = division.get("grade") if isinstance(division.get("grade"), dict) else {}
            user.update(
                {
                    "name": student.get("name") or "",
                    "school": school.get("name") or "",
                    "className": clazz.get("name") or "",
                    "gradeName": grade.get("name") or "",
                    "username": student.get("loginName") or student.get("code") or "",
                    "avatar": student.get("avatar") or "",
                }
            )
        else:
            app_info = client.get_app_user_info()
            user.update(
                {
                    "name": str(_first(app_info, "name", "userName", "realName", default="") or ""),
                    "school": str(_first(app_info, "schoolName", "divisionName", default="") or ""),
                    "className": str(_first(app_info, "className", "clazzName", default="") or ""),
                    "gradeName": str(_first(app_info, "gradeName", default="") or ""),
                    "username": str(_first(app_info, "loginName", "userName", default="") or ""),
                }
            )
        with self._lock:
            self.client = client
            self.user = user
            self._exams = None
            self._homeworks = None
            self._papers = {}
            self._study_reports = {}
            self._study_papers = {}
            self._student_id_cache = ""
            if persist:
                self._save_session()
                self._clear_cache_file()
        return user

    def _clear_cache_file(self) -> None:
        try:
            self._cache_path().unlink(missing_ok=True)
        except OSError:
            pass

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {"loggedIn": bool(self.client and self.user), "user": self.user}

    def login_cookie(self, cookie_text: str) -> dict[str, Any]:
        cookies = parse_cookie_string(cookie_text)
        if not cookies:
            raise AuthError("Cookie 内容为空或格式无法识别")
        return self._connect(cookies, persist=True)

    def login_password(self, username: str, password: str) -> dict[str, Any]:
        username = (username or "").strip()
        if not username or not password:
            raise ZhixueError("请输入账号和密码")
        cookies = login_with_browser(username, password, log=self.log.info)
        return self._connect(cookies, persist=True)

    def logout(self) -> None:
        with self._lock:
            self.client = None
            self.user = None
            self._exams = None
            self._homeworks = None
            self._papers = {}
            self._study_reports = {}
            self._study_papers = {}
            self._student_id_cache = ""
            try:
                self._session_path().unlink(missing_ok=True)
            except OSError:
                pass
            self._clear_cache_file()

    def _require_client(self) -> ZhixueClient:
        if not self.client:
            raise AuthError("请先登录")
        return self.client

    # ------------------------------------------------------------------ list loading
    def _legacy_exam_rows(self, client: ZhixueClient) -> list[dict[str, Any]]:
        """Fallback exam list built from the legacy zhixuebao endpoints."""
        rows: list[dict[str, Any]] = []
        try:
            years = client.legacy_academic_years()
        except ZhixueError:
            years = []
        if not years:
            return rows
        seen: set[str] = set()
        for year in years:
            if not isinstance(year, dict):
                continue
            begin = str(year.get("beginTime") or "")
            end = str(year.get("endTime") or "")
            for page in range(1, 30):
                try:
                    result = client.legacy_page_exams(page, begin, end)
                except ZhixueError:
                    break
                exams = result.get("examList") if isinstance(result, dict) else None
                if not isinstance(exams, list) or not exams:
                    break
                for row in exams:
                    exam_id = str(row.get("examId") or "")
                    if exam_id and exam_id in seen:
                        continue
                    if exam_id:
                        seen.add(exam_id)
                    rows.append(row)
                if not result.get("hasNextPage"):
                    break
        return rows

    def _legacy_homework_rows(self, client: ZhixueClient) -> Optional[list[dict[str, Any]]]:
        """Homework report list via the H5 report page APIs (works for parent accounts).

        ``zxbReport`` returns ``40210`` for parent sessions; the mobile/web report page
        instead reads ``reportList/baseInfo`` and ``getUserExamList?reportType=homework``.
        Returns ``None`` when even the legacy endpoints are unavailable.
        """
        try:
            base = client.legacy_report_base_info()
        except ZhixueError as exc:
            self.log.warning("legacy report baseInfo failed: %s", exc)
            return None
        info = base.get("hwReportBaseInfo") if isinstance(base.get("hwReportBaseInfo"), dict) else {}
        subjects = info.get("subjectList") if isinstance(info.get("subjectList"), list) else []
        codes = [str(s.get("code") or "") for s in subjects if isinstance(s, dict)]
        if "" not in codes:
            codes.insert(0, "")
        rows: list[dict[str, Any]] = []
        seen: set[str] = set()
        for code in codes:
            page = 1
            while page <= 20:
                try:
                    result = client.legacy_homework_page(page, 20, code)
                except ZhixueError as exc:
                    self.log.warning("legacy homework list failed (%s): %s", code, exc)
                    break
                exam_list = result.get("examList") if isinstance(result, dict) else None
                if not isinstance(exam_list, list) or not exam_list:
                    break
                for row in exam_list:
                    if not isinstance(row, dict):
                        continue
                    exam_id = str(row.get("examId") or "")
                    if exam_id and exam_id in seen:
                        continue
                    if exam_id:
                        seen.add(exam_id)
                    rows.append(row)
                has_next = result.get("hasNextPage")
                if has_next is None:
                    has_next = len(exam_list) >= 20
                if not has_next:
                    break
                page += 1
            if rows:
                # The "全科" (empty subject code) view already contains every homework.
                break
        return rows

    def _fetch_detail(self, client: ZhixueClient, exam_id: str) -> dict[str, Any]:
        try:
            return client.get_report_main(exam_id)
        except ZhixueError as primary_error:
            try:
                return client.legacy_report_main(exam_id)
            except ZhixueError:
                raise primary_error

    # ------------------------------------------------------------------ mobile homework (mhw.zhixue.com)
    def _mobile_student_id(self, client: ZhixueClient) -> str:
        """Student (child) id used by the app APIs: ``curChildId`` for parent accounts."""
        with self._lock:
            if self._student_id_cache:
                return self._student_id_cache
        student_id = ""
        get_app_info = getattr(client, "get_app_user_info", None)
        if get_app_info is not None:
            try:
                info = get_app_info()
                if isinstance(info, dict):
                    student_id = str(info.get("curChildId") or "")
            except ZhixueError:
                student_id = ""
        if not student_id:
            get_account = getattr(client, "get_student_account", None)
            if get_account is not None:
                try:
                    student = get_account()
                    if isinstance(student, dict):
                        student_id = str(student.get("id") or "")
                except ZhixueError:
                    student_id = ""
        with self._lock:
            self._student_id_cache = student_id
        return student_id

    def _mobile_homework_params(self, client: ZhixueClient, raw: dict[str, Any]) -> dict[str, str]:
        """Parameters expected by the app's homework report endpoints."""
        raw = raw if isinstance(raw, dict) else {}
        type_dto = raw.get("homeWorkTypeDTO") if isinstance(raw.get("homeWorkTypeDTO"), dict) else {}
        hw_type = raw.get("hwType")
        if hw_type in (None, ""):
            hw_type = type_dto.get("typeCode")
        if hw_type in (None, ""):
            hw_type = type_dto.get("code")
        return {
            "classId": str(raw.get("classId") or ""),
            "hwId": str(raw.get("hwId") or raw.get("examId") or raw.get("id") or ""),
            "hwType": "" if hw_type is None else str(hw_type),
            "stuHwId": str(raw.get("stuHwId") or raw.get("studentHomeworkId") or ""),
            "studentId": self._mobile_student_id(client),
        }

    def _mobile_homework_rows(self, client: ZhixueClient) -> Optional[list[dict[str, Any]]]:
        """Homework list from the mobile app APIs (``stuapp/getStudentHomeWorkList``).

        Returns ``None`` when the mobile endpoints are unavailable / failed so callers can
        fall back to the legacy web endpoints.
        """
        page_fn = getattr(client, "mobile_homework_page", None)
        if page_fn is None:
            return None
        rows: list[dict[str, Any]] = []
        seen: set[str] = set()
        succeeded = False
        last_error: Optional[Exception] = None
        for status in (0, 1):
            page = 1
            cursor = int(time.time() * 1000)
            while page <= 30:
                try:
                    result = page_fn(complete_status=status, subject_code="-1", page_index=page, page_size=20, create_time=cursor)
                    succeeded = True
                except AuthError:
                    raise
                except ZhixueError as exc:
                    last_error = exc
                    break
                page_rows = result.get("list") if isinstance(result, dict) else None
                if not isinstance(page_rows, list) or not page_rows:
                    break
                fresh = 0
                last_ts: Optional[float] = None
                for row in page_rows:
                    if not isinstance(row, dict):
                        continue
                    ts = _to_number(_first(row, "createTime", "beginTime"))
                    if ts is not None and ts > 0:
                        last_ts = ts
                    hw_id = str(row.get("hwId") or "")
                    if hw_id and hw_id in seen:
                        continue
                    if hw_id:
                        seen.add(hw_id)
                    rows.append(row)
                    fresh += 1
                if fresh == 0 or len(page_rows) < 20:
                    break
                page += 1
                if last_ts:
                    cursor = int(last_ts) if last_ts > 10_000_000_000 else int(last_ts * 1000)
        if not succeeded:
            self.log.warning("mobile homework list failed: %s", last_error)
            return None
        if not rows and last_error is not None:
            self.log.warning("mobile homework list returned no rows: %s", last_error)
        return rows

    def _load_mobile_homework_summary(self, client: ZhixueClient, item: dict[str, Any]) -> dict[str, Any]:
        """Fill one homework list item (score / rate / counts) from the mobile 学情报告总览."""
        raw = item.get("raw") if isinstance(item.get("raw"), dict) else {}
        params = self._mobile_homework_params(client, raw)
        if not params["hwId"]:
            raise ZhixueError("作业缺少 hwId，无法获取学情报告")
        summary = client.mobile_homework_report_summary(params)
        report = normalize_homework_report(summary, item)
        total = report["total"]
        item["score"] = total["score"] if total["score"] is not None else item.get("score")
        if total["standardScore"] is not None:
            item["standardScore"] = total["standardScore"]
        if total["rate"] is not None:
            item["rate"] = total["rate"]
        elif item.get("rate") is None:
            item["rate"] = _rate(item.get("score"), item.get("standardScore"))
        item["questionCount"] = report["questionCount"]
        item["correctCount"] = report["correctCount"]
        item["classAvgScore"] = report["stats"]["avgScore"]
        item["classMaxScore"] = report["stats"]["maxScore"]
        if not item.get("subject") and report.get("subject"):
            item["subject"] = report["subject"]
        return report

    def _find_homework_item(self, hw_id: str) -> Optional[dict[str, Any]]:
        with self._lock:
            homeworks = self._homeworks or {}
            items = homeworks.get("items") or []
        for item in items:
            if isinstance(item, dict) and str(item.get("id") or "") == str(hw_id):
                return item
        return None

    def _build_list(self, kind: str) -> dict[str, Any]:
        client = self._require_client()
        report_type = "exam" if kind == "exam" else "homework"
        try:
            raw_rows = client.get_all_reports(report_type)
            source = "zxbReport"
        except ZhixueError as exc:
            self.log.warning("zxbReport list failed for %s: %s", report_type, exc)
            if kind == "exam":
                raw_rows = self._legacy_exam_rows(client)
                source = "legacy"
                if not raw_rows:
                    raise
            else:
                # Parent sessions get 40210 from zxbReport; try the mobile app homework APIs first,
                # then the legacy web homework list.
                mobile_rows = self._mobile_homework_rows(client)
                if mobile_rows:
                    raw_rows = mobile_rows
                    source = "mobile"
                else:
                    legacy_rows = self._legacy_homework_rows(client)
                    if legacy_rows is None and mobile_rows is None:
                        raise
                    raw_rows = legacy_rows or []
                    source = "legacy"
        if kind == "homework" and source != "mobile" and not raw_rows:
            # zxbReport may answer with an empty list for parent accounts; try the mobile APIs.
            mobile_rows = self._mobile_homework_rows(client)
            if mobile_rows:
                raw_rows = mobile_rows
                source = "mobile"

        items = [normalize_report_item(row, kind) for row in raw_rows if isinstance(row, dict)]
        items = [it for it in items if it["id"]]
        # De-duplicate by id, keep first occurrence.
        dedup: dict[str, dict[str, Any]] = {}
        for it in items:
            dedup.setdefault(it["id"], it)
        items = list(dedup.values())

        def load(item: dict[str, Any]) -> dict[str, Any]:
            try:
                if source == "mobile":
                    self._load_mobile_homework_summary(client, item)
                    return item
                detail = self._fetch_detail(client, item["id"])
                norm = normalize_report_detail(detail)
                item["subjects"] = norm["subjects"]
                total = norm["total"]
                if total:
                    if total.get("score") is not None and (item["score"] in (None, 0) or not item["subjects"]):
                        item["score"] = total["score"]
                    if total.get("standardScore") is not None:
                        item["standardScore"] = total["standardScore"]
                    item["classRank"] = total.get("classRank")
                    item["gradeRank"] = total.get("gradeRank")
                if item["score"] is None and item["subjects"]:
                    known = [s["score"] for s in item["subjects"] if s["score"] is not None]
                    if known:
                        item["score"] = sum(known)
                if item["standardScore"] is None and item["subjects"]:
                    known = [s["standardScore"] for s in item["subjects"] if s["standardScore"] is not None]
                    if known:
                        item["standardScore"] = sum(known)
                item["rate"] = _rate(item["score"], item["standardScore"])
                item["subjectCount"] = len(item["subjects"])
                if not item["subject"] and len(item["subjects"]) == 1:
                    item["subject"] = item["subjects"][0]["subject"]
            except AuthError:
                item["error"] = "登录状态已失效，请重新登录"
            except ZhixueError as exc:
                item["error"] = str(exc)
            return item

        with ThreadPoolExecutor(max_workers=4) as pool:
            items = list(pool.map(load, items))

        items.sort(key=lambda it: it["timestamp"], reverse=True)
        return {"items": items, "updatedAt": int(time.time()), "source": source}

    def get_exams(self, force: bool = False) -> dict[str, Any]:
        with self._lock:
            if not force and self._exams is not None:
                return self._exams
        with self._fetch_lock:
            with self._lock:
                if not force and self._exams is not None:
                    return self._exams
            result = self._build_list("exam")
            with self._lock:
                self._exams = result
                self._save_cache()
            return result

    def get_homeworks(self, force: bool = False) -> dict[str, Any]:
        with self._lock:
            if not force and self._homeworks is not None:
                return self._homeworks
        with self._fetch_lock:
            with self._lock:
                if not force and self._homeworks is not None:
                    return self._homeworks
            result = self._build_list("homework")
            with self._lock:
                self._homeworks = result
                self._save_cache()
            return result

    # ------------------------------------------------------------------ paper detail
    def get_paper_detail(self, exam_id: str, paper_id: str, force: bool = False) -> dict[str, Any]:
        key = f"{exam_id}:{paper_id}"
        with self._lock:
            if not force and key in self._papers:
                return self._papers[key]
        client = self._require_client()
        result: dict[str, Any] = {
            "examId": exam_id,
            "paperId": paper_id,
            "score": None,
            "standardScore": None,
            "topics": [],
            "sheetImages": [],
            "errorbook": [],
            "warnings": [],
        }
        try:
            sheet = client.get_check_sheet(exam_id, paper_id)
        except ZhixueError as exc:
            sheet = None
            result["warnings"].append(f"获取答题卡失败：{exc}")
        if isinstance(sheet, dict):
            result["score"] = _to_number(sheet.get("score"))
            result["standardScore"] = _to_number(sheet.get("standardScore"))
            result["sheetImages"] = parse_sheet_images(sheet)
            result["topics"] = parse_sheet_topics(sheet)
        if not result["topics"]:
            try:
                legacy_sheet = client.legacy_check_sheet(exam_id, paper_id)
                if isinstance(legacy_sheet, dict):
                    if not result["sheetImages"]:
                        result["sheetImages"] = parse_sheet_images(legacy_sheet)
                    if not result["topics"]:
                        result["topics"] = parse_sheet_topics(legacy_sheet)
            except ZhixueError:
                pass
        try:
            error_book = client.legacy_error_book(exam_id, paper_id)
            result["errorbook"] = normalize_error_book(error_book)
        except ZhixueError as exc:
            result["warnings"].append(f"未获取到错题解析：{exc}")
        with self._lock:
            self._papers[key] = result
        return result

    # ------------------------------------------------------------------ study report (学情报告)
    def _build_mobile_homework_report(self, client: ZhixueClient, hw_id: str) -> Optional[dict[str, Any]]:
        """作业学情报告 from the mobile app API.  ``None`` when the homework is not mobile-sourced."""
        with self._lock:
            homeworks = self._homeworks or {}
            source = homeworks.get("source")
        item = self._find_homework_item(hw_id)
        if source != "mobile" or item is None:
            return None
        raw = item.get("raw") if isinstance(item.get("raw"), dict) else {}
        params = self._mobile_homework_params(client, raw)
        summary = client.mobile_homework_report_summary(params)
        report = normalize_homework_report(summary, item)
        report.update(
            {
                "examId": hw_id,
                "reportType": "homework",
                "examName": report.get("hwTitle") or item.get("name") or "",
                "source": "mobile",
                "date": item.get("date") or "",
            }
        )
        return report

    def get_homework_detail(self, hw_id: str, force: bool = False) -> dict[str, Any]:
        """作业逐题详情 from the mobile app API (``hwreport/question/getStuReportDetail``)."""
        key = f"homework-detail:{hw_id}"
        with self._lock:
            if not force and key in self._study_papers:
                return self._study_papers[key]
        item = self._find_homework_item(hw_id)
        if item is None:
            raise ZhixueError("未找到该作业，请刷新作业列表后重试")
        client = self._require_client()
        raw = item.get("raw") if isinstance(item.get("raw"), dict) else {}
        params = self._mobile_homework_params(client, raw)
        detail = client.mobile_homework_report_detail(params)
        result = normalize_homework_detail(detail)
        result["hwId"] = hw_id
        if not result.get("title"):
            result["title"] = item.get("name") or ""
        with self._lock:
            self._study_papers[key] = result
        return result

    def get_study_report(self, exam_id: str, report_type: str = "exam", force: bool = False) -> dict[str, Any]:
        """Full 学情报告 for one exam / homework: total, subjects, diagnosis and level trend."""
        key = f"{report_type}:{exam_id}"
        with self._lock:
            if not force and key in self._study_reports:
                return self._study_reports[key]
        client = self._require_client()
        if report_type == "homework":
            mobile_report = self._build_mobile_homework_report(client, exam_id)
            if mobile_report is not None:
                with self._lock:
                    self._study_reports[key] = mobile_report
                return mobile_report
        detail = self._fetch_detail(client, exam_id)
        norm = normalize_report_detail(detail)
        total = norm.get("total") or {}
        raw_total = total.get("raw") if isinstance(total.get("raw"), dict) else {}
        diagnosis = normalize_diagnosis(None)
        try:
            diagnosis = normalize_diagnosis(client.get_subject_diagnosis(exam_id))
        except ZhixueError as exc:
            self.log.warning("subject diagnosis failed for %s: %s", exam_id, exc)
        trend = normalize_level_trend(None)
        try:
            trend = normalize_level_trend(client.get_exam_level_trend(exam_id))
        except ZhixueError as exc:
            self.log.warning("exam level trend failed for %s: %s", exam_id, exc)
        # Attach diagnosis rank info to each subject row so the UI can label tags in one place.
        diag_by_code = {str(it.get("code") or ""): it for it in diagnosis.get("items", []) if it.get("code")}
        diag_by_name = {str(it.get("subject") or ""): it for it in diagnosis.get("items", []) if it.get("subject")}
        subjects: list[dict[str, Any]] = []
        for subj in norm.get("subjects", []):
            diag = diag_by_code.get(str(subj.get("code") or "")) or diag_by_name.get(str(subj.get("subject") or "")) or {}
            subjects.append(
                {
                    "paperId": subj.get("paperId") or "",
                    "subject": subj.get("subject") or "",
                    "code": subj.get("code") or "",
                    "score": subj.get("score"),
                    "standardScore": subj.get("standardScore"),
                    "rate": subj.get("rate"),
                    "tag": subj.get("tag") or diag.get("tag"),
                    "myRank": diag.get("myRank"),
                    "avgRank": diag.get("avgRank"),
                    "rationalRank": diag.get("rationalRank"),
                }
            )
        report = {
            "examId": exam_id,
            "reportType": report_type,
            "title": str(detail.get("title") or "学情报告"),
            "examTypeCode": str(detail.get("examTypeCode") or ""),
            "examName": str(_first(raw_total, "examName", "name", default="") or ""),
            "total": {
                "title": str(_first(raw_total, "title", "subjectName", default="总分") or "总分"),
                "score": total.get("score"),
                "standardScore": total.get("standardScore"),
                "rate": total.get("rate"),
            },
            "subjects": subjects,
            "diagnosis": diagnosis,
            "trend": trend,
        }
        with self._lock:
            self._study_reports[key] = report
        return report

    def get_study_paper(self, exam_id: str, paper_id: str, force: bool = False) -> dict[str, Any]:
        """Subject-level 学科报告: knowledge points, level trend, per-topic answers and sheet images."""
        key = f"{exam_id}:{paper_id}"
        with self._lock:
            if not force and key in self._study_papers:
                return self._study_papers[key]
        client = self._require_client()
        warnings: list[str] = []
        sheet: Any = None
        try:
            sheet = client.get_check_sheet(exam_id, paper_id)
        except ZhixueError as exc:
            warnings.append(f"获取答题卡失败：{exc}")
            try:
                sheet = client.legacy_check_sheet(exam_id, paper_id)
            except ZhixueError:
                sheet = None
        analysis: dict[str, Any] = {}
        try:
            analysis = client.get_paper_analysis(exam_id, paper_id)
        except ZhixueError as exc:
            warnings.append(f"未获取到正确答案与解析：{exc}")
        points = normalize_points(None)
        try:
            points = normalize_points(client.get_exam_points(exam_id, paper_id))
        except ZhixueError as exc:
            self.log.warning("knowledge points failed for %s/%s: %s", exam_id, paper_id, exc)
        trend = normalize_level_trend(None)
        try:
            trend = normalize_level_trend(client.get_paper_level_trend(exam_id, paper_id))
        except ZhixueError as exc:
            self.log.warning("paper level trend failed for %s/%s: %s", exam_id, paper_id, exc)
        score = _to_number(sheet.get("score")) if isinstance(sheet, dict) else None
        full = _to_number(sheet.get("standardScore")) if isinstance(sheet, dict) else None
        topics = normalize_study_topics(sheet, analysis)
        result = {
            "examId": exam_id,
            "paperId": paper_id,
            "score": score,
            "standardScore": full,
            "topics": topics,
            "points": points,
            "trend": trend,
            "sheetImages": parse_sheet_images(sheet) if isinstance(sheet, dict) else [],
            "warnings": warnings,
        }
        with self._lock:
            self._study_papers[key] = result
        return result

    # ------------------------------------------------------------------ trends
    def get_trends(self) -> dict[str, Any]:
        exams = self.get_exams()["items"]
        ordered = sorted([e for e in exams if e.get("date")], key=lambda e: (e.get("timestamp") or 0))
        exam_series = [
            {
                "id": e["id"],
                "name": e["name"],
                "date": e["date"],
                "score": e.get("score"),
                "standardScore": e.get("standardScore"),
                "rate": e.get("rate"),
            }
            for e in ordered
        ]
        subjects: dict[str, list[dict[str, Any]]] = {}
        for exam in ordered:
            for subject in exam.get("subjects") or []:
                name = subject.get("subject") or "未知科目"
                subjects.setdefault(name, []).append(
                    {
                        "id": exam["id"],
                        "name": exam["name"],
                        "date": exam["date"],
                        "score": subject.get("score"),
                        "standardScore": subject.get("standardScore"),
                        "rate": _rate(subject.get("score"), subject.get("standardScore")),
                    }
                )
        # Null out gaps so ECharts draws lines only through real data points.
        return {"exams": exam_series, "subjects": subjects}