"""Data access layer: login state, exam / homework lists, trends, study reports."""

from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from .api_client import AuthError, ZhixueClient, ZhixueError, _to_number


# --------------------------------------------------------------------------- helpers
def _first(data: dict[str, Any], *keys: str, default: Any = None) -> Any:
    if not isinstance(data, dict):
        return default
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
    if isinstance(ts, str):
        text = ts.strip()
        if text and not text.replace(".", "", 1).isdigit():
            for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d", "%Y/%m/%d"):
                try:
                    dt = datetime.strptime(text, fmt)
                    return dt.strftime("%Y-%m-%d %H:%M"), int(dt.timestamp() * 1000)
                except ValueError:
                    continue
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


def _exam_type_text(value: Any) -> str:
    """Human readable exam type; numeric codes are not mapped so they are dropped."""
    if isinstance(value, dict):
        value = _first(value, "typeName", "name", default="")
    text = str(value or "").strip()
    if not text or text.isdigit():
        return ""
    return text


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


def _sum_known(values: list[Optional[float]]) -> Optional[float]:
    known = [v for v in values if v is not None]
    if not known:
        return None
    return sum(known)


# --------------------------------------------------------------------------- normalizers
def normalize_report_item(item: dict[str, Any], kind: str) -> dict[str, Any]:
    """Normalize one row of the mobile ``getPageAllExamList`` (``wholeExamInfos[]``)."""
    detail = normalize_report_detail(item) if isinstance(item.get("subjectScores"), list) else {"subjects": [], "total": None}
    subjects: list[dict[str, Any]] = detail["subjects"]
    total = detail["total"] or {}

    exam_id = str(
        _first(item, "examId", "reportId", "hwId", "homeworkId", "homeWorkId", "id", "paperId", default="") or ""
    )
    name = str(
        _first(item, "examName", "reportName", "homeworkName", "homeWorkName", "hwTitle", "name", "title", default="")
        or "未命名"
    )
    ts_raw = _first(
        item,
        "examCreateDateTime",
        "examPublishTime",
        "examTime",
        "createTime",
        "publishTime",
        "beginTime",
        "examDate",
        "generateTime",
        "generateDateTime",
        default=None,
    )
    date_text, ts = _format_ts(ts_raw)
    if date_text.endswith(" 00:00"):
        date_text = date_text[:10]

    score = _to_number(_first(item, "score", "userScore", "myScore", "totalUserScore"))
    if score is None:
        score = _score_of(item.get("totalScore"))
    if score is None:
        score = total.get("score")
    full = _to_number(_first(item, "fullScore", "standardScore", "totalStandardScore", "maxScore"))
    if full is None:
        full = _full_of(item.get("totalScore"))
    if full is None:
        full = total.get("standardScore")
    if score is None and subjects:
        score = _sum_known([s.get("score") for s in subjects])
    if full is None and subjects:
        full = _sum_known([s.get("standardScore") for s in subjects])

    subject_name = str(_first(item, "subjectName", "paperName", "subject", default="") or "")
    if not subject_name and len(subjects) == 1:
        subject_name = str(subjects[0].get("subject") or "")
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
        "subjects": subjects,
        "isComposition": _is_composition_raw(item),
        "error": None,
        "raw": item,
    }


def normalize_report_detail(detail: dict[str, Any]) -> dict[str, Any]:
    """Normalize mobile ``getRecentAllExamInfo`` (``WholeExamInfo``) into subjects + total."""
    if not isinstance(detail, dict):
        return {"subjects": [], "total": None}
    papers = detail.get("subjectScores")
    if not isinstance(papers, list):
        papers = detail.get("paperList") if isinstance(detail.get("paperList"), list) else []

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

    # Mobile WholeExamInfo carries the exam total directly on the object; the 学情报告 H5
    # ``getReportMain`` wraps it in ``totalScore`` ({userScore, standardScore}).
    if total is None and isinstance(detail.get("totalScore"), dict):
        ts = detail["totalScore"]
        top_score = _to_number(_first(ts, "userScore", "score"))
        top_full = _to_number(_first(ts, "standardScore", "fullScore"))
        if top_score is not None or top_full is not None:
            total = {
                "paperId": "",
                "subject": "总分",
                "code": "99",
                "score": top_score,
                "standardScore": top_full,
                "rate": _rate(top_score, top_full),
                "classRank": None,
                "gradeRank": None,
                "percentile": None,
                "raw": ts,
            }
    if total is None:
        top_score = _to_number(detail.get("score"))
        top_full = _to_number(detail.get("fullScore"))
        if top_score is not None or top_full is not None:
            total = {
                "paperId": "",
                "subject": "总分",
                "code": "99",
                "score": top_score,
                "standardScore": top_full,
                "rate": _rate(top_score, top_full),
                "classRank": None,
                "gradeRank": None,
                "percentile": None,
                "raw": {},
            }

    # A single-subject homework only has a paper score; its full score is the exam total's.
    if len(subjects) == 1 and subjects[0].get("standardScore") is None and total and total.get("standardScore"):
        subjects[0]["standardScore"] = total["standardScore"]
        subjects[0]["rate"] = _rate(subjects[0].get("score"), subjects[0].get("standardScore"))

    if total is None and subjects:
        total_score = _sum_known([s["score"] for s in subjects])
        total_full = _sum_known([s["standardScore"] for s in subjects])
        if total_score is not None:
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


def _knowledge_names(row: dict[str, Any]) -> list[str]:
    names: list[str] = []
    groups = _json_maybe(row.get("relatedKnowledgeGroups"))
    if not isinstance(groups, list):
        return names
    for group in groups:
        if not isinstance(group, dict):
            continue
        for item in group.get("relatedKnowledges") or []:
            if isinstance(item, dict):
                name = str(item.get("name") or "").strip()
                if name and name not in names and name != "其他":
                    names.append(name)
    return names


def normalize_study_topics(analysis: Any) -> list[dict[str, Any]]:
    """Normalize ``getPaperAnalysis`` (per-topic scores, answers, analysis, knowledge points)."""
    if isinstance(analysis, str):
        analysis = _json_maybe(analysis)
    if not isinstance(analysis, dict):
        return []
    groups = _json_maybe(analysis.get("typeTopicAnalysis"))
    if isinstance(groups, dict):
        groups = groups.get("list") or groups.get("topicAnalysisList") or []
    topics: list[dict[str, Any]] = []
    seq = 0
    if isinstance(groups, list):
        for group in groups:
            if not isinstance(group, dict):
                continue
            group_name = str(group.get("topicType") or "").strip()
            if len(group_name) > 1 and group_name[0] == "s" and group_name[1].isdigit():
                group_name = ""  # the API sometimes returns raw answer-type codes here
            rows = _json_maybe(group.get("topicAnalysisDTOs"))
            if not isinstance(rows, list):
                continue
            for row in rows:
                if not isinstance(row, dict):
                    continue
                seq += 1
                num = str(row.get("topicNumber") if row.get("topicNumber") is not None else "").strip()
                title = str(_first(row, "dispTitle", "disTitleNumber", "title", default="") or num or seq)
                user_answer = row.get("userAnswer")
                standard_answer = _first(row, "standardAnswer", "correctAnswer", "answer", default="")
                if isinstance(standard_answer, (dict, list)):
                    standard_answer = json.dumps(standard_answer, ensure_ascii=False)
                score = _to_number(row.get("score"))
                full = _to_number(row.get("standardScore"))
                is_correct = row.get("isCorrect")
                if is_correct is not None and not isinstance(is_correct, bool):
                    is_correct = str(is_correct).strip().lower() == "true"
                topics.append(
                    {
                        "title": title,
                        "group": group_name,
                        "topicNumber": num,
                        "topicId": str(row.get("topicId") or ""),
                        "score": score,
                        "standardScore": full,
                        "userScoreRate": _to_number(row.get("userScoreRate")),
                        "classScoreRate": _to_number(row.get("classScoreRate")),
                        "isCorrect": is_correct,
                        "userAnswer": "" if user_answer is None else str(user_answer),
                        "standardAnswer": "" if standard_answer is None else str(standard_answer),
                        "answerType": str(row.get("answerType") or ""),
                        "analysisHtml": str(row.get("analysisHtml") or ""),
                        "answerHtml": str(row.get("answerHtml") or ""),
                        "knowledge": _knowledge_names(row),
                    }
                )
    return topics


def summarize_knowledge(topics: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate per-topic results into a knowledge-point mastery table."""
    buckets: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for topic in topics or []:
        for name in topic.get("knowledge") or []:
            bucket = buckets.get(name)
            if bucket is None:
                bucket = {"name": name, "count": 0, "correct": 0, "score": 0.0, "full": 0.0}
                buckets[name] = bucket
                order.append(name)
            bucket["count"] += 1
            if topic.get("isCorrect") is True:
                bucket["correct"] += 1
            if topic.get("score") is not None:
                bucket["score"] += float(topic["score"])
            if topic.get("standardScore") is not None:
                bucket["full"] += float(topic["standardScore"])
    total_topics = len(topics or [])
    items: list[dict[str, Any]] = []
    for name in order:
        bucket = buckets[name]
        mastery = _rate(bucket["score"], bucket["full"]) if bucket["full"] > 0 else None
        items.append(
            {
                "name": name,
                "weight": round(bucket["count"] / total_topics, 4) if total_topics else None,
                "mastery": mastery,
                "count": bucket["count"],
                "correct": bucket["correct"],
            }
        )
    items.sort(key=lambda it: (it["mastery"] if it["mastery"] is not None else 101))
    return {
        "title": "知识点掌握",
        "tip": "",
        "columns": {"name": "知识点", "weight": "题目占比", "mastery": "我的得分率"},
        "items": items,
    }


def normalize_score_gap(result: Any) -> dict[str, dict[str, Any]]:
    """Normalize ``getScoreGap`` (per-subject class / grade average & top score).

    The app's ``ScoreGapInfo`` model: ``{subjectCode, subjectName, score,
    classRank: {avgScore, highScore, differAvgScore, differHighScore}, gradeRank: {...}}``.
    Returns entries keyed by subject code and by ``name:<subject>``.
    """
    data = _json_maybe(result)
    rows: Any = None
    if isinstance(data, list):
        rows = data
    elif isinstance(data, dict):
        for key in ("list", "scoreGapList", "dataList", "result"):
            value = _json_maybe(data.get(key))
            if isinstance(value, list):
                rows = value
                break
            if isinstance(value, dict):
                for inner in ("list", "scoreGapList", "dataList"):
                    if isinstance(value.get(inner), list):
                        rows = value[inner]
                        break
            if rows is not None:
                break
    out: dict[str, dict[str, Any]] = {}
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        code = str(_first(row, "subjectCode", "code", default="") or "")
        name = str(_first(row, "subjectName", "name", default="") or "")
        cls = row.get("classRank") if isinstance(row.get("classRank"), dict) else {}
        grade = row.get("gradeRank") if isinstance(row.get("gradeRank"), dict) else {}
        info = {
            "score": _to_number(row.get("score")),
            "avgScore": _to_number(_first(cls, "avgScore", "avg")),
            "highScore": _to_number(_first(cls, "highScore", "maxScore")),
            "differAvgScore": _to_number(_first(cls, "differAvgScore", "differAvg")),
            "differHighScore": _to_number(cls.get("differHighScore")),
            "gradeAvgScore": _to_number(grade.get("avgScore")),
            "gradeHighScore": _to_number(grade.get("highScore")),
        }
        if not any(v is not None for k, v in info.items() if k != "score"):
            continue
        if code:
            out[code] = info
        if name:
            out.setdefault("name:" + name, info)
    return out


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
    if full is None and score is not None and rate:
        # The homework summary often only publishes the rate next to the score.
        full = round(score / (rate / 100.0), 2)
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


def _parent_topic_result(student_score: Optional[float], standard_score: Optional[float]) -> tuple[int, str]:
    """Map a raw score pair from the parent 作业报告 detail to the shared result codes."""
    if student_score is None:
        return 0, "未批"
    if standard_score is not None and standard_score > 0:
        if student_score >= standard_score:
            return 2, HOMEWORK_RESULT_NAMES[2]
        if student_score <= 0:
            return 1, HOMEWORK_RESULT_NAMES[1]
        return 3, HOMEWORK_RESULT_NAMES[3]
    if student_score <= 0:
        return 1, HOMEWORK_RESULT_NAMES[1]
    return 2, HOMEWORK_RESULT_NAMES[2]


def _parent_topics(detail: dict[str, Any]) -> list[dict[str, Any]]:
    """Flatten ``userHomeworkTopicDetailList`` of the parent 作业报告 detail API."""
    rows = detail.get("userHomeworkTopicDetailList") if isinstance(detail, dict) else None
    if not isinstance(rows, list):
        return []
    topics: list[dict[str, Any]] = []
    for index, raw in enumerate(rows):
        if not isinstance(raw, dict):
            continue
        dto = raw.get("topicDTO") if isinstance(raw.get("topicDTO"), dict) else {}
        student_score = _to_number(raw.get("studentScore"))
        standard_score = _to_number(raw.get("standardScore"))
        result_type, result_name = _parent_topic_result(student_score, standard_score)
        images: list[str] = []
        for attachment in raw.get("attachments") or []:
            if isinstance(attachment, dict) and attachment.get("path"):
                images.append(str(attachment["path"]))
        topics.append(
            {
                "title": str(raw.get("topicNo") or index + 1),
                "group": str(dto.get("categoryName") or ""),
                "studentAnswer": str(raw.get("myAnswer") or ""),
                "resultType": result_type,
                "resultName": result_name,
                "score": student_score,
                "standardScore": standard_score,
                "answerImages": images,
                "comments": [],
                "correctAnswer": str(dto.get("answer") or ""),
                "answerHtml": str(dto.get("answer") or ""),
                "analysisHtml": str(dto.get("topicAnalysis") or ""),
                "knowledge": list(dto.get("knowledgeNameList") or []),
            }
        )
    topics.sort(key=lambda t: _to_number(t.get("title")) or 0)
    return topics


def _is_composition_raw(row: Any) -> bool:
    """Whether a homework row / raw item is an AI-evaluated composition."""
    if not isinstance(row, dict):
        return False
    if row.get("isPyjCnComposition") or row.get("isPyjEnComposition"):
        return True
    query_type = str(row.get("hwQueryType") or "").lower()
    return "composition" in query_type or query_type in ("ai_hw_composition", "ai_composition")


def _json_string_list(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(v) for v in value if v]
    if isinstance(value, str) and value.strip():
        try:
            parsed = json.loads(value)
        except (ValueError, TypeError):
            return []
        if isinstance(parsed, list):
            return [str(v) for v in parsed if v]
    return []


def normalize_composition_report(
    raw: dict[str, Any],
    item: Optional[dict[str, Any]] = None,
    student_name: str = "",
) -> dict[str, Any]:
    """Normalize the parent H5 AI composition report (评批一体 ppytSelfAnalysis)."""
    raw = raw if isinstance(raw, dict) else {}
    item = item if isinstance(item, dict) else {}
    student = raw.get("student") if isinstance(raw.get("student"), dict) else {}
    school = raw.get("school") if isinstance(raw.get("school"), dict) else {}
    grade = school.get("grade") if isinstance(school.get("grade"), dict) else {}
    clazz = grade.get("clazz") if isinstance(grade.get("clazz"), dict) else {}
    analysis = raw.get("ppytSelfAnalysis") or raw.get("articleAnalysis") or {}
    if not isinstance(analysis, dict):
        analysis = {}
    article = analysis.get("article") if isinstance(analysis.get("article"), dict) else {}
    paragraphs = [
        {"id": p.get("id"), "content": str(p.get("content") or "")}
        for p in (article.get("paragraphs") or [])
        if isinstance(p, dict)
    ]

    overall = analysis.get("overallResult") if isinstance(analysis.get("overallResult"), dict) else {}
    total_comment = str(overall.get("totalComment") or "")
    total_suggestion = str(overall.get("totalSuggestion") or "")
    if not total_comment and isinstance(raw.get("articleAnalysis"), dict):
        ra = raw["articleAnalysis"]
        total_comment = str(ra.get("totalComment") or ra.get("comment") or "")
    dimensions = []
    for dim in overall.get("writeComment") or []:
        if not isinstance(dim, dict):
            continue
        dimensions.append(
            {
                "name": str(dim.get("name") or ""),
                "score": _to_number(dim.get("score")),
                "comment": str(dim.get("comment") or ""),
            }
        )

    overall_suggestion = analysis.get("overallSuggestion") if isinstance(analysis.get("overallSuggestion"), dict) else {}
    suggestion_sections: list[dict[str, Any]] = []
    for key, title in (("center", "中心"), ("header", "开头"), ("mid", "中间"), ("tail", "结尾")):
        obj = overall_suggestion.get(key)
        if not isinstance(obj, dict):
            continue
        pairs = []
        for pair in obj.get("suggestionAndInstances") or []:
            if not isinstance(pair, dict):
                continue
            suggestion = str(pair.get("suggestion") or "").strip()
            if suggestion.startswith("建议"):
                suggestion = suggestion[2:].lstrip("：: ")
            instance = str(pair.get("instance") or "").strip()
            if suggestion or instance:
                pairs.append({"suggestion": suggestion, "instance": instance})
        suggestion = str(obj.get("suggestion") or "").strip()
        if suggestion.startswith("建议"):
            suggestion = suggestion[2:].lstrip("：: ")
        examples = [str(x) for x in (obj.get("top2Instances") or []) if str(x or "").strip()]
        section = {
            "key": key,
            "title": title,
            "subTitle": str(obj.get("title") or "").strip(),
            "comment": str(obj.get("comment") or "").strip(),
            "suggestion": suggestion,
            "examples": examples,
            "pairs": pairs,
        }
        if section["comment"] or section["suggestion"] or section["examples"] or section["pairs"] or section["subTitle"]:
            suggestion_sections.append(section)

    # contextPolish is a flat list in two halves: original paragraphs first
    # (oriPara + marked polishResults), then polished paragraphs (polishPara + marks).
    context_polish = [e for e in (analysis.get("contextPolish") or []) if isinstance(e, dict)]
    original_entries = [e for e in context_polish if str(e.get("oriPara") or "").strip()]
    polished_entries = [e for e in context_polish if str(e.get("polishPara") or "").strip()]
    polish_paragraphs = []
    total_para = max(len(original_entries), len(polished_entries))
    for i in range(total_para):
        orig_entry = original_entries[i] if i < len(original_entries) else {}
        pol_entry = polished_entries[i] if i < len(polished_entries) else {}
        original = str(orig_entry.get("oriPara") or "")
        polished = str(pol_entry.get("polishPara") or "")
        orig_results = orig_entry.get("polishResults") or []
        pol_results = pol_entry.get("polishResults") or []
        changes = []
        for j in range(max(len(orig_results), len(pol_results))):
            a = orig_results[j] if j < len(orig_results) and isinstance(orig_results[j], dict) else {}
            b = pol_results[j] if j < len(pol_results) and isinstance(pol_results[j], dict) else {}
            src = str(a.get("from") or b.get("from") or "")
            dst = str(b.get("to") or a.get("to") or "")
            op = str(b.get("operation") or a.get("operation") or "")
            if src or dst:
                changes.append({"from": src, "to": dst, "operation": op})
        changed = bool(polished.strip()) and (polished.strip() != original.strip() or bool(changes))
        polish_paragraphs.append(
            {"original": original, "polished": polished, "changed": changed, "changes": changes}
        )

    fragments = analysis.get("fragmentCommentList") if isinstance(analysis.get("fragmentCommentList"), list) else []
    special_comments: list[dict[str, Any]] = []
    fragment_notes: list[dict[str, Any]] = []
    for frag in fragments:
        if not isinstance(frag, dict):
            continue
        content = str(frag.get("fragmentContent") or "").strip()
        pending_special = []
        notes = []
        for detail in frag.get("commentDetailList") or []:
            if not isinstance(detail, dict):
                continue
            label = str(detail.get("labelCode") or "")
            brief = str(detail.get("briefComment") or "").strip()
            comment = str(detail.get("comment") or "").strip()
            suggestion = str(detail.get("suggestion") or "").strip()
            note = {
                "label": label,
                "brief": brief,
                "comment": brief if brief else comment,
                "fullComment": comment,
                "suggestion": suggestion,
            }
            if label in ("标题", "开头", "结尾"):
                pending_special.append({**note, "fragment": content})
            else:
                notes.append(note)
        if pending_special:
            special_comments.extend(pending_special)
        if notes:
            fragment_notes.append({"fragment": content, "notes": notes})
    # 标题 / 开头 / 结尾 special comments go first, then regular fragments.
    ordered_specials = sorted(
        special_comments,
        key=lambda x: {"标题": 0, "开头": 1, "结尾": 3}.get(x.get("label") or "", 2),
    )
    annotations = [{"special": True, "fragment": c.get("fragment") or "", "label": c.get("label") or "", "notes": [c]} for c in ordered_specials]
    annotations.extend({"special": False, "fragment": f.get("fragment") or "", "label": "", "notes": f.get("notes") or []} for f in fragment_notes)

    corrections = []
    for w in analysis.get("wordsCorrectResultList") or []:
        if not isinstance(w, dict):
            continue
        corrections.append(
            {
                "from": str(w.get("from") or ""),
                "to": str(w.get("to") or ""),
                "type": str(w.get("type") or ""),
            }
        )

    score = _to_number(raw.get("score"))
    if score is None:
        score = _to_number(student.get("score"))
    standard = _to_number(raw.get("standScore"))
    if standard is None:
        standard = _to_number(student.get("standardScore"))
    rate = _to_number(raw.get("scoreRate"))
    if rate is None:
        rate = _to_number(_first(student, "scoreRate"))
    if rate is not None and rate <= 1:
        rate = rate * 100
    if rate is None:
        rate = _rate(score, standard)

    original_images = _json_string_list(student.get("cutImageAnswer"))
    if not original_images:
        original_images = _json_string_list(student.get("imageAnswer"))

    return {
        "examId": str(raw.get("businessId") or raw.get("exam", {}).get("examId") or item.get("id") or ""),
        "topicId": str(raw.get("topicId") or ""),
        "title": str(raw.get("businessName") or item.get("name") or ""),
        "studentName": str(student.get("studentName") or student_name or item.get("studentName") or ""),
        "className": " ".join(x for x in (str(grade.get("gradeName") or ""), str(clazz.get("clazzName") or "")) if x).strip(),
        "schoolName": str(school.get("schoolName") or ""),
        "score": score,
        "standardScore": standard,
        "rate": rate,
        "level": str(raw.get("level") or ""),
        "levelCount": _as_int(raw.get("levelCount")),
        "scoreGrade": _as_int(student.get("scoreGrade")),
        "showScore": raw.get("showScore") is not False,
        "totalComment": total_comment,
        "totalSuggestion": total_suggestion,
        "dimensions": dimensions,
        "suggestionSections": suggestion_sections,
        "polishParagraphs": polish_paragraphs,
        "annotations": annotations,
        "corrections": corrections,
        "originalImages": original_images,
        "paragraphs": paragraphs,
        "protocolVersion": str(analysis.get("protocolVersion") or ""),
        "appKey": str(raw.get("appKey") or ""),
    }


def normalize_parent_homework_report(
    info: dict[str, Any],
    detail: dict[str, Any],
    item: Optional[dict[str, Any]] = None,
    student_name: str = "",
) -> dict[str, Any]:
    """Normalize the parent H5 作业报告 (overview + detail) for the study-report view."""
    info = info if isinstance(info, dict) else {}
    detail = detail if isinstance(detail, dict) else {}
    item = item if isinstance(item, dict) else {}
    topics = _parent_topics(detail)

    my_rate = _to_number(_first(info, "myMasterRate", "masterRate", "scoreRate"))
    score = _to_number(detail.get("score"))
    score_rate = _to_number(detail.get("scoreRate"))
    if my_rate is None:
        my_rate = score_rate
    standard_total = _sum_known([t.get("standardScore") for t in topics])
    if my_rate is None:
        my_rate = _rate(score, standard_total)

    knowledge_points: list[dict[str, Any]] = []
    for kp in info.get("knowledgePointDetailList") or []:
        if not isinstance(kp, dict):
            continue
        name = str(kp.get("knowledgePointName") or "").strip()
        if not name:
            continue
        knowledge_points.append(
            {
                "name": name,
                "rate": _to_number(kp.get("knowledgePointMasterRate")),
            }
        )

    groups: list[dict[str, Any]] = []
    by_group: dict[str, dict[str, Any]] = {}
    for topic in topics:
        name = topic.get("group") or "题目"
        group = by_group.get(name)
        if group is None:
            group = {"categoryName": name, "questions": []}
            by_group[name] = group
            groups.append(group)
        group["questions"].append(
            {
                "title": topic.get("title"),
                "resultType": topic.get("resultType"),
                "resultName": topic.get("resultName"),
                "good": topic.get("resultType") == 2,
                "hasComment": bool(topic.get("comments")),
                "score": topic.get("score"),
                "standardScore": topic.get("standardScore"),
            }
        )

    title = str(_first(info, "title", "homeworkName", default="") or item.get("name") or "作业报告")
    subject = str(_first(info, "subjectName", default="") or item.get("subject") or "")
    return {
        "examId": str(item.get("id") or detail.get("hwId") or ""),
        "reportType": "homework",
        "source": "parent_report",
        "title": title,
        "hwTitle": title,
        "examName": title,
        "studentName": student_name or str(item.get("studentName") or ""),
        "subject": subject,
        "typeName": str(item.get("typeName") or "作业"),
        "date": str(item.get("date") or ""),
        "isComposition": bool(item.get("isComposition")) or _is_composition_raw(item.get("raw") or item),
        "compositionReport": None,
        "total": {
            "title": "得分",
            "score": score,
            "standardScore": standard_total,
            "rate": my_rate,
        },
        "masteryRate": my_rate,
        "stats": {
            "submittedTime": str(info.get("submitTime") or ""),
            "masteryRate": my_rate,
            "avgMasterRate": _to_number(info.get("avgMasterRate")),
            "maxMasterRate": _to_number(info.get("maxMasterRate")),
        },
        "description": str(info.get("description") or ""),
        "knowledgePoints": knowledge_points,
        "groups": groups,
        "questionCount": len(topics),
        "correctCount": sum(1 for t in topics if t.get("resultType") == 2),
        "halfCount": sum(1 for t in topics if t.get("resultType") == 3),
        "wrongCount": sum(1 for t in topics if t.get("resultType") == 1),
        "ungradedCount": sum(1 for t in topics if t.get("resultType") not in (1, 2, 3)),
        "isPubAnswerResult": bool(topics),
        "warnings": [],
    }


def normalize_parent_homework_score(
    info: Optional[dict[str, Any]], detail: Optional[dict[str, Any]]
) -> tuple[Optional[float], Optional[float], Optional[float]]:
    """Extract (score, standardScore, rate) from a parent 作业报告 detail payload."""
    info = info if isinstance(info, dict) else {}
    detail = detail if isinstance(detail, dict) else {}
    topics = _parent_topics(detail)
    score = _to_number(detail.get("score"))
    if score is None:
        score = _sum_known([t.get("score") for t in topics])
    full = _sum_known([t.get("standardScore") for t in topics])
    rate = _to_number(_first(detail, "scoreRate", "rightRate"))
    if rate is None:
        rate = _to_number(_first(info, "myMasterRate", "masterRate", "scoreRate"))
    if rate is not None and rate <= 1:
        rate = round(rate * 100, 1)
    if score is not None and rate and rate > 0 and (full is None or full < score):
        derived = score * 100 / rate
        full = round(derived, 1) if abs(derived - round(derived)) > 0.05 else float(round(derived))
    if rate is None:
        rate = _rate(score, full)
    return score, full, rate


def normalize_parent_homework_detail(
    detail: dict[str, Any], info: Optional[dict[str, Any]] = None
) -> dict[str, Any]:
    """Normalize the parent H5 作业报告 detail for the per-question modal."""
    info = info if isinstance(info, dict) else {}
    detail = detail if isinstance(detail, dict) else {}
    return {
        "title": str(_first(info, "title", default="") or ""),
        "description": str(info.get("description") or ""),
        "isPubAnswerResult": bool(detail.get("userHomeworkTopicDetailList")),
        "topics": _parent_topics(detail),
        "answerAttachments": detail.get("answerSheetImageList") if isinstance(detail.get("answerSheetImageList"), list) else [],
        "warnings": [],
    }


# --------------------------------------------------------------------------- parent H5 modules
_LEVEL_LABELS = {
    "excellent": "优秀",
    "good": "良好",
    "average": "中等",
    "poor": "待提升",
    "none": "暂无",
}
_DEFAULT_SUBJECTS = [
    {"code": "01", "name": "语文"},
    {"code": "02", "name": "数学"},
    {"code": "03", "name": "英语"},
    {"code": "05", "name": "物理"},
]


def _norm_error_counts(values: Any) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for row in values if isinstance(values, list) else []:
        if not isinstance(row, dict):
            continue
        rows.append(
            {
                "period": str(row.get("timePeriod") or ""),
                "count": _as_int(row.get("errTopicCount")) or 0,
                "avgCount": _as_int(row.get("levelAvgErrTopicCount")) or 0,
            }
        )
    return rows


def _norm_weak_points(values: Any) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for row in values if isinstance(values, list) else []:
        if not isinstance(row, dict):
            continue
        rows.append({"name": str(row.get("key") or ""), "value": _to_number(row.get("value"))})
    return rows


def _norm_error_trend(raw: Any) -> dict[str, Any]:
    raw = raw if isinstance(raw, dict) else {}
    return {
        "total": _as_int(raw.get("errorTopicTotalCount")) or 0,
        "topicTotal": _as_int(raw.get("topicTotalCount")) or 0,
        "levelCode": str(raw.get("levelCode") or ""),
        "levelLabel": _LEVEL_LABELS.get(str(raw.get("levelCode") or ""), ""),
        "avgLevelCode": str(raw.get("levelAvgCode") or ""),
        "counts": _norm_error_counts(raw.get("errorTopicCountList")),
        "weakPoints": _norm_weak_points(raw.get("weakExamPointList")),
    }


def normalize_ai_diagnosis(
    overview: dict[str, Any],
    month_payload: dict[str, Any],
    semester_payload: dict[str, Any],
    subjects: list[dict[str, Any]],
    subject_code: str,
) -> dict[str, Any]:
    overview = overview if isinstance(overview, dict) else {}
    month_payload = month_payload if isinstance(month_payload, dict) else {}
    semester_payload = semester_payload if isinstance(semester_payload, dict) else {}
    subject_name = next((s["name"] for s in subjects if s["code"] == subject_code), "")
    exams = []
    for row in overview.get("examList") or []:
        if not isinstance(row, dict):
            continue
        kind = str(row.get("type") or "")
        exams.append(
            {
                "id": str(row.get("examId") or ""),
                "name": str(row.get("examName") or ""),
                "time": str(row.get("examTime") or ""),
                "type": kind,
                "typeName": "考试" if kind == "exam" else ("作业" if kind == "homework" else kind or "练习"),
            }
        )
    months = []
    for row in month_payload.get("errorTopicList") or []:
        if not isinstance(row, dict):
            continue
        months.append(
            {
                "month": str(row.get("month") or ""),
                "trend": _norm_error_trend(row.get("errorTopicOneMonth")),
            }
        )
    return {
        "subjectCode": subject_code,
        "subjectName": subject_name,
        "subjects": subjects,
        "overview": {
            "examNum": _as_int(overview.get("examNum")) or 0,
            "hwNum": _as_int(overview.get("hwNum")) or 0,
            "examPointNum": _as_int(overview.get("examPointNum")) or 0,
            "incErrorTopicNum": _as_int(overview.get("incErrorTopicNum")) or 0,
            "incErrorTopicExamPointNum": _as_int(overview.get("incErrorTopicExamPointNum")) or 0,
            "region": str(overview.get("stuRegion") or ""),
            "term": str(overview.get("term") or ""),
            "timeStamp": str(overview.get("timeStamp") or ""),
            "hfExamPointList": [str(x) for x in (overview.get("hfExamPointList") or []) if x][:20],
            "recentExams": exams[:20],
        },
        "semester": {
            "semester": str(semester_payload.get("semester") or ""),
            "studentName": str(semester_payload.get("studentName") or ""),
            "trend": _norm_error_trend(semester_payload.get("errorTopicList")),
        },
        "months": months,
        "updatedAt": int(time.time()),
    }


def normalize_ai_plan_weeks(raw: dict[str, Any], subjects: list[dict[str, Any]]) -> dict[str, Any]:
    raw = raw if isinstance(raw, dict) else {}
    weeks = []
    for row in raw.get("weekList") or []:
        if not isinstance(row, dict):
            continue
        weeks.append(
            {
                "weekStart": str(row.get("weekStart") or ""),
                "weekEnd": str(row.get("weekEnd") or ""),
                "days": _as_int(row.get("weekDays")) or 7,
                "label": str(row.get("monthWeek") or ""),
            }
        )
    today = time.strftime("%Y-%m-%d")
    default_week = next(
        (w["weekStart"] for w in weeks if w["weekStart"] <= today <= w["weekEnd"]),
        weeks[-1]["weekStart"] if weeks else "",
    )
    return {
        "beginTime": str(raw.get("beginTime") or ""),
        "endTime": str(raw.get("endTime") or ""),
        "currentTerm": str(raw.get("currentTerm") or ""),
        "weeks": weeks,
        "defaultWeek": default_week,
        "subjects": subjects,
        "updatedAt": int(time.time()),
    }


def normalize_ai_plan_chapters(raw_chapters: list[Any]) -> list[dict[str, Any]]:
    chapters = []
    for row in raw_chapters if isinstance(raw_chapters, list) else []:
        if not isinstance(row, dict):
            continue
        points = []
        for pt in row.get("knowledgeList") or []:
            if not isinstance(pt, dict):
                continue
            points.append(
                {
                    "knowledgeId": str(pt.get("knowledgeId") or ""),
                    "knowledgeName": str(pt.get("knowledgeName") or ""),
                    "studyStatus": str(pt.get("studyStatus") or ""),
                    "hasResource": bool(pt.get("hasKnowledgeResource")),
                    "recommendTime": str(pt.get("recommendTime") or ""),
                }
            )
        chapters.append(
            {
                "resourceId": str(row.get("resourceId") or ""),
                "sourceId": str(row.get("sourceId") or ""),
                "resourceName": str(row.get("resourceName") or ""),
                "duration": str(row.get("estimatedStudyDuration") or ""),
                "points": points,
            }
        )
    return chapters


def _parse_post_content(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else {"content": raw}
        except ValueError:
            return {"content": raw}
    return {}


def normalize_community_post(row: dict[str, Any]) -> dict[str, Any]:
    row = row if isinstance(row, dict) else {}
    content = _parse_post_content(row.get("content"))
    images: list[str] = []
    for img in content.get("images") or []:
        if isinstance(img, str):
            images.append(img)
        elif isinstance(img, dict):
            url = img.get("url") or img.get("originalUrl") or img.get("imageUrl")
            if url:
                images.append(str(url))
    for cover in content.get("coverImages") or []:
        if isinstance(cover, dict):
            url = cover.get("originalUrl") or cover.get("url")
            if url and str(url) not in images:
                images.append(str(url))
        elif isinstance(cover, str) and cover not in images:
            images.append(cover)
    user = row.get("user") if isinstance(row.get("user"), dict) else {}
    body = str(content.get("content") or content.get("text") or "")
    summary = body.replace("\n", " ").strip()[:120]
    return {
        "id": str(row.get("id") or ""),
        "title": str(row.get("title") or ""),
        "body": body,
        "summary": summary,
        "boardName": str(row.get("boardName") or "推荐"),
        "author": str(user.get("userName") or "智学网"),
        "avatar": str(user.get("avatar") or ""),
        "createTime": _as_int(row.get("createTime")) or 0,
        "likeCount": _as_int(row.get("likeCount")) or 0,
        "viewCount": _as_int(row.get("viewCount")) or 0,
        "commentCount": _as_int(row.get("commentCount")) or 0,
        "liked": bool(row.get("like")),
        "favorited": bool(row.get("favour")),
        "images": images[:9],
    }


def normalize_message_row(row: dict[str, Any], kind: str) -> dict[str, Any]:
    row = row if isinstance(row, dict) else {}
    ts = _as_int(_first(row, "createTime", "sendTime", "pushTime", "time", "msgTime")) or 0
    if ts > 10_000_000_000:
        ts = ts // 1000
    title = str(_first(row, "title", "messageTitle", "subject", "name", "noticeTitle", default="") or "")
    content = str(_first(row, "content", "messageContent", "text", "info", "noticeContent", "desc", default="") or "")
    return {
        "id": str(_first(row, "id", "messageId", "msgId", "noticeId", default="") or ""),
        "kind": kind,
        "title": title or content[:30] or "消息通知",
        "content": content,
        "time": ts,
        "timeText": str(_first(row, "createTimeStr", "sendTimeStr", "timeStr", default="") or ""),
        "read": bool(_first(row, "read", "isRead", "readStatus", default=False) in (True, 1, "1", "true")),
    }


def _point_names(rows: Any) -> list[str]:
    names: list[str] = []
    for row in rows or []:
        if isinstance(row, dict):
            name = _first(row, "name", "knowledgeName", "pointName", "title", default="")
            if name:
                names.append(str(name))
        elif row:
            names.append(str(row))
    return names


def normalize_phase_report(raw: dict[str, Any], subject_code: str, subject_name: str) -> dict[str, Any]:
    """Normalize the 阶段成效报告 payload returned by ``report/phasePractice/getReport``."""
    raw = raw if isinstance(raw, dict) else {}
    purchased = bool(raw.get("istPurchased"))
    practice = _as_int(raw.get("stuPracticeCount")) or 0
    class_practice = _as_int(raw.get("classPracticeCount")) or 0
    return {
        "subjectCode": subject_code,
        "subjectName": subject_name,
        "purchased": purchased,
        "hasReportData": bool(purchased and practice > 0) or bool(not purchased and class_practice > 0),
        "homeworkCount": _as_int(raw.get("homeworkCount")) or 0,
        "examCount": _as_int(raw.get("examCount")) or 0,
        "practiceCount": practice,
        "classPracticeCount": class_practice,
        "weakPointCount": _as_int(raw.get("weakKnowledgeCount")) or 0,
        "masteredPointCount": _as_int(raw.get("conqueredCount")) or 0,
        "remainingPointCount": _as_int(raw.get("toConquerCount")) or 0,
        "suggestedPracticeCount": _as_int(raw.get("suggestPracticeCount")) or 0,
        "masteredPoints": _point_names(raw.get("conqueredKnowledges")),
        "weakPoints": _point_names(raw.get("toConquerKnowledges")),
        "expectedPoints": _point_names(raw.get("expectEffectKnowledges")),
    }


def normalize_photo_record(row: dict[str, Any], source_type: str) -> dict[str, Any]:
    """Normalize one 拍批记录 / AI 错题本 item from the two parent H5 endpoints."""
    row = row if isinstance(row, dict) else {}
    created = _first(row, "generateTime", "createdAt", "createTime", "submitTime", "time", default="")
    return {
        "id": str(_first(row, "homeworkId", "taskId", "id", default="") or ""),
        "title": str(_first(row, "homeworkName", "title", "name", default="") or "未命名批改"),
        "subjectCode": str(_first(row, "subjectCode", "subject", default="") or ""),
        "subject": str(_first(row, "subjectName", "subject", default="") or ""),
        "time": str(created or ""),
        "status": str(_first(row, "status", "correctStatus", default="") or ""),
        "wrongCount": _as_int(_first(row, "wrongNum", "wrongCount", "errorCount", default=0)) or 0,
        "sourceType": source_type,
        "raw": row,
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
        self._analysis_cache: dict[str, dict[str, Any]] = {}
        self._hw_raw: dict[str, dict[str, Any]] = {}
        self._aux_ctx_cache: Optional[dict[str, str]] = None
        self._aux_subjects_cache: list[dict[str, str]] = []
        self._ai_diag_cache: dict[str, dict[str, Any]] = {}
        self._ai_plan_weeks_cache: Optional[dict[str, Any]] = None
        self._ai_plan_detail_cache: dict[str, dict[str, Any]] = {}
        self._community_cache: dict[str, Any] = {}
        self._messages_cache: Optional[dict[str, Any]] = None
        self._profile_extra_cache: Optional[dict[str, Any]] = None
        self._phase_report_cache: dict[str, dict[str, Any]] = {}
        self._photo_records_cache: dict[str, dict[str, Any]] = {}
        self._photo_history_cache: Optional[dict[str, Any]] = None
        self._vocabulary_cache: Optional[dict[str, Any]] = None
        self._children_id_cache: str = ""
        self._student_id_cache: str = ""
        self._child_synced: bool = False
        self._load_device()
        self._load_session()
        self._load_cache()

    # ------------------------------------------------------------------ persistence
    def _session_path(self) -> Path:
        return self.data_dir / "session.json"

    def _device_path(self) -> Path:
        return self.data_dir / "device.json"

    def _cache_path(self) -> Path:
        return self.data_dir / "cache.json"

    def _load_device(self) -> None:
        """Stable device identity for the mobile protocol headers (``deviceId``/``deviceMac``)."""
        self.device_id = "zhixuewang-desktop-" + uuid.uuid4().hex
        self.device_mac = "00:00:00:00:00:00"
        path = self._device_path()
        try:
            if path.exists():
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, dict) and data.get("deviceId"):
                    self.device_id = str(data["deviceId"])
                    self.device_mac = str(data.get("deviceMac") or self.device_mac)
                    return
            path.write_text(
                json.dumps({"deviceId": self.device_id, "deviceMac": self.device_mac}, ensure_ascii=False),
                encoding="utf-8",
            )
        except (OSError, ValueError) as exc:
            self.log.info("device identity not persisted: %s", exc)

    def _load_session(self) -> None:
        path = self._session_path()
        if not path.exists():
            return
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            token = str(data.get("token") or "")
            if not token:
                return
            client = ZhixueClient(
                token=token,
                user_id=str(data.get("userId") or ""),
                device_id=self.device_id,
                device_mac=self.device_mac,
            )
            user = data.get("user") if isinstance(data.get("user"), dict) else None
            if not user:
                return
            with self._lock:
                self.client = client
                self.user = user
                self._children_id_cache = str(data.get("childrenId") or user.get("childId") or "")
                self._student_id_cache = str(data.get("studentId") or "")
            self.log.info("restored saved session for %s", user.get("name"))
        except Exception as exc:
            self.log.info("saved session not usable: %s", exc)
            self.client = None
            self.user = None

    def _save_session(self) -> None:
        if not self.client or not self.user:
            return
        payload = {
            "token": self.client.token,
            "userId": self.client.user_id,
            "childrenId": self._children_id_cache,
            "studentId": self._student_id_cache,
            "user": self.user,
            "savedAt": int(time.time()),
        }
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

    def _clear_cache_file(self) -> None:
        try:
            self._cache_path().unlink(missing_ok=True)
        except OSError:
            pass

    # ------------------------------------------------------------------ login
    def _reset_state(self) -> None:
        self._exams = None
        self._homeworks = None
        self._papers = {}
        self._study_reports = {}
        self._study_papers = {}
        self._analysis_cache = {}
        self._hw_raw = {}
        self._aux_ctx_cache = None
        self._aux_subjects_cache = []
        self._ai_diag_cache = {}
        self._ai_plan_weeks_cache = None
        self._ai_plan_detail_cache = {}
        self._community_cache = {}
        self._messages_cache = None
        self._profile_extra_cache = None
        self._phase_report_cache = {}
        self._photo_records_cache = {}
        self._photo_history_cache = None
        self._vocabulary_cache = None
        self._children_id_cache = ""
        self._student_id_cache = ""
        self._child_synced = False

    def _build_profile(self, client: ZhixueClient, login_info: dict[str, Any], login_name: str) -> dict[str, Any]:
        role = str(login_info.get("role") or "student").strip().lower() or "student"
        children: list[dict[str, Any]] = []
        for child in login_info.get("childrens") or []:
            if not isinstance(child, dict):
                continue
            stu = child.get("userInfo") if isinstance(child.get("userInfo"), dict) else {}
            clazz = child.get("clazzInfo") if isinstance(child.get("clazzInfo"), dict) else {}
            school = stu.get("school") if isinstance(stu.get("school"), dict) else {}
            children.append(
                {
                    "id": str(stu.get("id") or child.get("id") or ""),
                    "name": str(stu.get("name") or child.get("name") or ""),
                    "className": str(clazz.get("name") or ""),
                    "gradeName": str(clazz.get("phaseName") or ""),
                    "school": str(school.get("schoolName") or ""),
                    "selected": bool(child.get("isChange")),
                }
            )

        info: dict[str, Any] = {}
        try:
            info = client.get_user_info()
        except AuthError:
            raise
        except ZhixueError as exc:
            self.log.info("getUserInfo unavailable after login: %s", exc)

        cur_child = str(_first(info, "curChildId", "childId", default="") or "")
        if cur_child:
            for child in children:
                if child["id"] == cur_child:
                    child["selected"] = True
        selected = next((c for c in children if c["selected"]), None)
        if selected is None and children:
            selected = children[0]
            selected["selected"] = True

        user_info = login_info.get("userInfo") if isinstance(login_info.get("userInfo"), dict) else {}
        login_display = str(login_info.get("name") or user_info.get("name") or "")
        if role == "parent" or selected is not None:
            name = (selected or {}).get("name") or login_display or cur_child
            child_id = (selected or {}).get("id") or cur_child
            school = (selected or {}).get("school") or str(_first(info, "schoolName", "divisionName", default="") or "")
            class_name = (selected or {}).get("className") or str(_first(info, "className", "clazzName", default="") or "")
            grade_name = (selected or {}).get("gradeName") or str(_first(info, "gradeName", default="") or "")
        else:
            # Student account: the login result itself is the student.
            clazz = login_info.get("clazzInfo") if isinstance(login_info.get("clazzInfo"), dict) else {}
            school_info = user_info.get("school") if isinstance(user_info.get("school"), dict) else {}
            name = login_display or login_name
            child_id = ""
            school = str(school_info.get("schoolName") or _first(info, "schoolName", default="") or "")
            class_name = str(clazz.get("name") or _first(info, "className", default="") or "")
            grade_name = str(clazz.get("phaseName") or _first(info, "gradeName", default="") or "")
        student_id = cur_child if role == "student" and cur_child else (
            (selected or {}).get("id") if role == "student" else ""
        )
        if not student_id and role == "student":
            student_id = str(login_info.get("id") or "")

        return {
            "role": role,
            "name": name or login_name,
            "username": login_name,
            "school": school,
            "className": class_name,
            "gradeName": grade_name,
            "childId": child_id if role != "student" else "",
            "studentId": student_id,
            "children": [
                {k: v for k, v in child.items() if k != "selected"} for child in children
            ],
        }

    def login_captcha(self, username: str = "", password: str = "") -> dict[str, Any]:
        """Fetch a picture captcha for the account-password login.

        The passport login (same flow as the mobile App) needs a graphical captcha; the
        returned ``image`` is a data URL, ``captchaId`` must be echoed back with the login.
        """
        username = (username or "").strip()
        client = ZhixueClient(device_id=self.device_id, device_mac=self.device_mac)
        captcha = client.get_login_captcha()
        self.log.info("login captcha issued for %s", username or "-")
        return captcha

    def login_password(
        self, username: str, password: str, captcha_id: str = "", captcha_code: str = ""
    ) -> dict[str, Any]:
        """App account-password login: passport SSO (picture captcha) → casLogin → token."""
        username = (username or "").strip()
        if not username or not password:
            raise ZhixueError("请输入账号和密码")
        captcha_id = (captcha_id or "").strip()
        captcha_code = (captcha_code or "").strip()
        if not captcha_id:
            raise ZhixueError("图形验证码已失效，请点击验证码刷新后重试")
        if not captcha_code:
            raise ZhixueError("请输入图形验证码")
        client = ZhixueClient(device_id=self.device_id, device_mac=self.device_mac)
        login_info = client.login(username, password, captcha_id, captcha_code)
        try:
            user = self._build_profile(client, login_info, username)
        except ZhixueError:
            user = {
                "role": str(login_info.get("role") or "student"),
                "name": str(login_info.get("name") or username),
                "username": username,
                "school": "",
                "className": "",
                "gradeName": "",
                "childId": "",
                "studentId": str(login_info.get("id") or ""),
                "children": [],
            }
        with self._lock:
            self.client = client
            self.user = user
            self._reset_state()
            self._children_id_cache = str(user.get("childId") or "")
            self._student_id_cache = str(user.get("studentId") or "")
            self._child_synced = True
            self._save_session()
            self._clear_cache_file()
        return user

    def _ensure_current_child(self, client: ZhixueClient) -> None:
        """Make the server-side current child match the child selected in the UI.

        A parent account only receives the data of the server's ``curChildId`` (``childrenId``
        parameters are ignored), so after restoring a saved session the server-side child may
        still be an older selection.
        """
        user = self.user or {}
        child_id = str(user.get("childId") or "")
        if str(user.get("role") or "student") == "student" or not child_id:
            return
        with self._lock:
            if self._child_synced:
                return
        switch = getattr(client, "switch_child", None)
        if not callable(switch):
            with self._lock:
                self._child_synced = True
            return
        try:
            info = client.get_user_info()
        except AuthError:
            raise
        except ZhixueError:
            info = {}
        cur = str(_first(info, "curChildId", "childId", default="") or "")
        if cur != child_id:
            info = switch(child_id) or {}
            cur = str(_first(info, "curChildId", "childId", default="") or child_id)
        with self._lock:
            self._child_synced = True
            if cur:
                self._children_id_cache = cur

    def select_child(self, child_id: str) -> dict[str, Any]:
        """Switch the current child of a parent account and drop every cached child data set."""
        child_id = str(child_id or "").strip()
        with self._lock:
            user = dict(self.user or {})
            children = [dict(c) for c in (user.get("children") or []) if isinstance(c, dict)]
        if not user:
            raise AuthError("请先登录")
        child = next((c for c in children if str(c.get("id") or "") == child_id), None)
        if child is None:
            raise ZhixueError("未找到该孩子账号")
        if str(user.get("role") or "student") == "student":
            raise ZhixueError("学生账号无需切换孩子")
        client = self._require_client()
        switch = getattr(client, "switch_child", None)
        if callable(switch):
            switch(child_id)
        with self._lock:
            user.update(
                {
                    "name": child.get("name") or user.get("name") or "",
                    "school": child.get("school") or "",
                    "className": child.get("className") or "",
                    "gradeName": child.get("gradeName") or "",
                    "childId": child_id,
                }
            )
            self.user = user
            self._children_id_cache = child_id
            self._student_id_cache = ""
            self._child_synced = True
            self._exams = None
            self._homeworks = None
            self._papers = {}
            self._study_reports = {}
            self._study_papers = {}
            self._analysis_cache = {}
            self._hw_raw = {}
            self._aux_ctx_cache = None
            self._aux_subjects_cache = []
            self._ai_diag_cache = {}
            self._ai_plan_weeks_cache = None
            self._ai_plan_detail_cache = {}
            self._community_cache = {}
            self._messages_cache = None
            self._profile_extra_cache = None
            self._phase_report_cache = {}
            self._photo_records_cache = {}
            self._photo_history_cache = None
            self._vocabulary_cache = None
            self._save_session()
            self._clear_cache_file()
        return user

    def logout(self) -> None:
        with self._lock:
            client = self.client
            self.client = None
            self.user = None
            self._reset_state()
        if client is not None:
            try:
                client.logoff()
            except Exception:
                pass
        with self._lock:
            try:
                self._session_path().unlink(missing_ok=True)
            except OSError:
                pass
            self._clear_cache_file()

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {"loggedIn": bool(self.client and self.user and self.client.token), "user": self.user}

    def _require_client(self) -> ZhixueClient:
        if not self.client or not self.client.token:
            raise AuthError("请先登录")
        return self.client

    # ------------------------------------------------------------------ ids
    def _student_id(self, client: ZhixueClient) -> str:
        """Student (child) id used by the app APIs, needed by the homework H5 report."""
        with self._lock:
            if self._student_id_cache:
                return self._student_id_cache
            user = self.user or {}
        student_id = str(user.get("childId") or user.get("studentId") or "")
        if not student_id:
            try:
                info = client.get_user_info()
                student_id = str(_first(info, "curChildId", "childId", default="") or "")
            except AuthError:
                raise
            except ZhixueError:
                student_id = ""
        if not student_id:
            children = user.get("children") or []
            if children:
                student_id = str(children[0].get("id") or "")
        with self._lock:
            self._student_id_cache = student_id
        return student_id

    def _children_id(self, client: ZhixueClient) -> str:
        """``childrenId`` parameter: the selected child for parent accounts, empty for students."""
        user = self.user or {}
        if str(user.get("role") or "student") == "student":
            return ""
        return self._student_id(client)

    # ------------------------------------------------------------------ list loading
    def _find_cached_item(self, exam_id: str) -> Optional[dict[str, Any]]:
        with self._lock:
            for bucket in (self._exams, self._homeworks):
                for item in (bucket or {}).get("items") or []:
                    if isinstance(item, dict) and str(item.get("id") or "") == str(exam_id):
                        return item
        return None

    def _enrich_detail_meta(self, exam_id: str, detail: dict[str, Any]) -> dict[str, Any]:
        """Fill examName / examType from the cached list (the H5 report lacks them)."""
        if detail.get("examName") and detail.get("examType"):
            return detail
        item = self._find_cached_item(exam_id)
        if not item:
            return detail
        detail = dict(detail)
        if not detail.get("examName"):
            detail["examName"] = item.get("name") or ""
        if not detail.get("examType"):
            raw = item.get("raw") if isinstance(item.get("raw"), dict) else {}
            detail["examType"] = item.get("typeName") or raw.get("examType") or ""
        return detail

    def _fetch_detail(self, client: ZhixueClient, exam_id: str) -> dict[str, Any]:
        """Report detail: prefer the 学情报告 H5 ``getReportMain`` which carries real scores."""
        zxb = getattr(client, "get_zxb_report_main", None)
        if callable(zxb):
            try:
                detail = zxb(exam_id)
            except AuthError:
                raise
            except ZhixueError as exc:
                self.log.info("zxbReport getReportMain unavailable for %s: %s", exam_id, exc)
                detail = {}
            if isinstance(detail, dict) and detail:
                return self._enrich_detail_meta(exam_id, detail)
        detail = client.get_report_main(exam_id, self._children_id(client))
        return self._enrich_detail_meta(exam_id, detail) if isinstance(detail, dict) else detail

    def _mobile_homework_params(self, client: ZhixueClient, raw: dict[str, Any]) -> dict[str, str]:
        """Parameters expected by the app's homework report H5 endpoints."""
        raw = raw if isinstance(raw, dict) else {}
        params = self._hw_params_of_row(raw)
        if not params["hwId"]:
            params["hwId"] = str(raw.get("examId") or raw.get("id") or "")
        params["studentId"] = self._student_id(client)
        return params

    def _mobile_homework_rows(self, client: ZhixueClient) -> Optional[list[dict[str, Any]]]:
        """Homework list from the app's homework H5 APIs (``stuapp/getStudentHomeWorkList``).

        Returns ``None`` when the endpoints fail (e.g. the mhw host rejects the app token) so
        callers keep using the documented mobile report endpoints instead.
        """
        rows: list[dict[str, Any]] = []
        seen: set[str] = set()
        succeeded = False
        last_error: Optional[Exception] = None
        for status in (0, 1):
            page = 1
            cursor = int(time.time() * 1000)
            while page <= 30:
                try:
                    result = client.mobile_homework_page(
                        complete_status=status, subject_code="-1", page_index=page, page_size=20, create_time=cursor
                    )
                    succeeded = True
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
            self.log.warning("homework H5 list unavailable: %s", last_error)
            return None
        return rows

    def _load_mobile_homework_summary(self, client: ZhixueClient, item: dict[str, Any]) -> dict[str, Any]:
        """Fill one homework list item (score / rate / counts) from the app's 学情报告总览."""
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

    @staticmethod
    def _hw_params_of_row(row: dict[str, Any]) -> dict[str, str]:
        type_dto = row.get("homeWorkTypeDTO") if isinstance(row.get("homeWorkTypeDTO"), dict) else {}
        hw_type = row.get("hwType")
        if hw_type in (None, ""):
            hw_type = type_dto.get("typeCode")
        if hw_type in (None, ""):
            hw_type = type_dto.get("code")
        return {
            "hwId": str(row.get("hwId") or ""),
            "classId": str(row.get("classId") or ""),
            "hwType": "" if hw_type is None else str(hw_type),
            "stuHwId": str(row.get("stuHwId") or row.get("studentHomeworkId") or ""),
        }

    def _find_hw_raw(self, hw_id: str, item: Optional[dict[str, Any]] = None) -> Optional[dict[str, Any]]:
        """Locate the homework H5 row for an item (by hwId, cached params, then by title)."""
        with self._lock:
            raw = self._hw_raw.get(str(hw_id))
        if isinstance(raw, dict):
            return raw
        if isinstance(item, dict) and isinstance(item.get("hwParams"), dict) and item["hwParams"].get("hwId"):
            return item["hwParams"]
        if isinstance(item, dict) and isinstance(item.get("raw"), dict) and item["raw"].get("hwId"):
            return item["raw"]
        name = str((item or {}).get("name") or "").strip()
        if name:
            with self._lock:
                for row in self._hw_raw.values():
                    title = str(row.get("hwTitle") or row.get("title") or row.get("hwName") or "").strip()
                    if title and title == name:
                        return row
        return None

    def _parent_report_context(self, client: ZhixueClient) -> Optional[dict[str, str]]:
        """Current child + school + report student token used by the parent 作业报告 H5."""
        getter = getattr(client, "get_report_user_info", None)
        if not callable(getter):
            return None
        info = getter() or {}
        children = info.get("childrenDTOS") if isinstance(info.get("childrenDTOS"), list) else []
        current = next((c for c in children if isinstance(c, dict) and c.get("currentChild")), None) or {}
        student_id = str(current.get("userId") or self._student_id(client) or info.get("userId") or "")
        school_id = str(info.get("schoolId") or "")
        student_name = str(current.get("userName") or "")
        student_token = ""
        token_getter = getattr(client, "get_report_student_token", None)
        if student_id and callable(token_getter):
            student_token = str(token_getter(student_id) or "")
        return {
            "studentId": student_id,
            "schoolId": school_id,
            "studentName": student_name,
            "studentToken": student_token,
        }

    def _aux_context(self, client: ZhixueClient) -> Optional[dict[str, str]]:
        with self._lock:
            if self._aux_ctx_cache:
                return dict(self._aux_ctx_cache)
        ctx = self._parent_report_context(client)
        if ctx:
            with self._lock:
                self._aux_ctx_cache = dict(ctx)
        return ctx

    def _aux_subjects(self, client: ZhixueClient, ctx: dict[str, str]) -> list[dict[str, str]]:
        with self._lock:
            if self._aux_subjects_cache:
                return [dict(x) for x in self._aux_subjects_cache]
        subjects: list[dict[str, str]] = []
        getter = getattr(client, "get_homework_report_subjects", None)
        if callable(getter):
            try:
                raw = getter(ctx.get("studentId", ""), ctx.get("schoolId", ""), ctx.get("studentToken", ""))
            except AuthError:
                raise
            except ZhixueError as exc:
                self.log.info("report subjects unavailable: %s", exc)
                raw = []
            for row in raw or []:
                if isinstance(row, dict) and row.get("code") and row.get("name"):
                    subjects.append({"code": str(row["code"]), "name": str(row["name"])})
        if not subjects:
            subjects = [dict(x) for x in _DEFAULT_SUBJECTS]
        with self._lock:
            self._aux_subjects_cache = [dict(x) for x in subjects]
        return subjects

    def get_ai_diagnosis(self, subject_code: str = "", force: bool = False) -> dict[str, Any]:
        client = self._require_client()
        ctx = self._aux_context(client)
        if not ctx or not callable(getattr(client, "get_ai_diagnosis_overview", None)):
            raise ZhixueError("当前账号暂不支持 AI 诊断")
        subjects = self._aux_subjects(client, ctx)
        code = str(subject_code or "").strip()
        if not code or not any(s["code"] == code for s in subjects):
            code = "02" if any(s["code"] == "02" for s in subjects) else subjects[0]["code"]
        key = f"{ctx.get('studentId', '')}:{code}"
        with self._lock:
            if not force and key in self._ai_diag_cache:
                return self._ai_diag_cache[key]
        sid, school = ctx.get("studentId", ""), ctx.get("schoolId", "")

        def safe_overview() -> dict[str, Any]:
            try:
                return client.get_ai_diagnosis_overview(sid, school, code) or {}
            except AuthError:
                raise
            except ZhixueError as exc:
                self.log.warning("AI diagnosis overview failed: %s", exc)
                return {}

        def safe_month() -> dict[str, Any]:
            try:
                return client.get_ai_diagnosis_month(sid, school, code) or {}
            except AuthError:
                raise
            except ZhixueError as exc:
                self.log.warning("AI diagnosis month failed: %s", exc)
                return {}

        def safe_semester() -> dict[str, Any]:
            try:
                return client.get_ai_diagnosis_semester(sid, school, code) or {}
            except AuthError:
                raise
            except ZhixueError as exc:
                self.log.warning("AI diagnosis semester failed: %s", exc)
                return {}

        with ThreadPoolExecutor(max_workers=3) as pool:
            f_over = pool.submit(safe_overview)
            f_month = pool.submit(safe_month)
            f_term = pool.submit(safe_semester)
            overview = f_over.result()
            month = f_month.result()
            semester = f_term.result()
        result = normalize_ai_diagnosis(overview, month, semester, subjects, code)
        with self._lock:
            self._ai_diag_cache[key] = result
        return result

    def get_ai_plan(self, force: bool = False) -> dict[str, Any]:
        client = self._require_client()
        with self._lock:
            if not force and self._ai_plan_weeks_cache is not None:
                return self._ai_plan_weeks_cache
        ctx = self._aux_context(client)
        getter = getattr(client, "get_ai_plan_weeks", None)
        if not ctx or not callable(getter):
            raise ZhixueError("当前账号暂不支持 AI 规划")
        raw = getter(ctx.get("studentId", ""), ctx.get("schoolId", "")) or {}
        result = normalize_ai_plan_weeks(raw, self._aux_subjects(client, ctx))
        with self._lock:
            self._ai_plan_weeks_cache = result
        return result

    def get_ai_plan_detail(
        self, subject_code: str = "", week: str = "", force: bool = False
    ) -> dict[str, Any]:
        plan = self.get_ai_plan()
        subjects = plan.get("subjects") or []
        code = str(subject_code or "").strip()
        if not code or not any(s["code"] == code for s in subjects):
            code = "02" if any(s["code"] == "02" for s in subjects) else subjects[0]["code"]
        week = str(week or "").strip() or str(plan.get("defaultWeek") or "")
        term = str(plan.get("currentTerm") or "")
        key = f"{code}:{week}:{term}"
        with self._lock:
            if not force and key in self._ai_plan_detail_cache:
                return self._ai_plan_detail_cache[key]
        client = self._require_client()
        ctx = self._aux_context(client) or {}
        sid, school = ctx.get("studentId", ""), ctx.get("schoolId", "")
        state: dict[str, Any] = {}
        chapters: list[dict[str, Any]] = []
        notice = ""
        state_getter = getattr(client, "get_ai_plan_state", None)
        if callable(state_getter):
            try:
                raw_state = state_getter(sid, school, code, week, term) or {}
                state = {
                    "studyStatus": bool(raw_state.get("studyStatus")),
                    "currentStudyStatus": str(raw_state.get("currentStudyStatus") or ""),
                }
            except AuthError:
                raise
            except ZhixueError as exc:
                self.log.info("AI plan state unavailable: %s", exc)
                notice = str(exc)
        chapter_getter = getattr(client, "get_ai_plan_chapters", None)
        if callable(chapter_getter):
            try:
                chapters = normalize_ai_plan_chapters(chapter_getter(sid, school, code, week, term) or [])
            except AuthError:
                raise
            except ZhixueError as exc:
                self.log.info("AI plan chapters unavailable: %s", exc)
                notice = notice or str(exc)
        if not chapters:
            notice = "该周暂未生成 AI 学习规划，请关注老师或学校发布的规划内容"
        week_row = next((w for w in plan.get("weeks", []) if w["weekStart"] == week), {})
        result = {
            "subjectCode": code,
            "subjectName": next((s["name"] for s in subjects if s["code"] == code), ""),
            "week": week,
            "weekLabel": f"{week_row.get('label') or ''}（{week_row.get('weekStart') or week} ~ {week_row.get('weekEnd') or ''}）".strip(),
            "term": term,
            "state": state,
            "chapters": chapters,
            "notice": notice,
        }
        with self._lock:
            self._ai_plan_detail_cache[key] = result
        return result

    def get_phase_report(self, subject_code: str = "", force: bool = False) -> dict[str, Any]:
        client = self._require_client()
        ctx = self._aux_context(client)
        if not ctx or not callable(getattr(client, "get_phase_report", None)):
            raise ZhixueError("当前账号暂不支持阶段报告")
        subjects = self._aux_subjects(client, ctx)
        code = str(subject_code or "").strip()
        if not code or not any(s["code"] == code for s in subjects):
            code = "02" if any(s["code"] == "02" for s in subjects) else subjects[0]["code"]
        key = f"{ctx.get('studentId', '')}:{code}"
        with self._lock:
            if not force and key in self._phase_report_cache:
                return self._phase_report_cache[key]
        raw = client.get_phase_report(code, ctx.get("studentId", ""), ctx.get("schoolId", "")) or {}
        name = next((s["name"] for s in subjects if s["code"] == code), "")
        result = normalize_phase_report(raw, code, name)
        result["subjects"] = subjects
        result["updatedAt"] = int(time.time())
        with self._lock:
            self._phase_report_cache[key] = result
        return result

    def get_photo_records(
        self, source_type: str = "", subject_code: str = "", year_code: str = "", force: bool = False
    ) -> dict[str, Any]:
        client = self._require_client()
        ctx = self._aux_context(client)
        if not ctx or not callable(getattr(client, "get_any_correct_records", None)):
            raise ZhixueError("当前账号暂不支持拍批记录")
        subjects = self._aux_subjects(client, ctx) + [{"code": "other", "name": "其他"}]
        sources: list[dict[str, str]] = []
        try:
            for row in client.get_photo_correct_auth() or []:
                if isinstance(row, dict) and row.get("id"):
                    sources.append({"id": str(row["id"]), "title": str(row.get("title") or row["id"])})
        except AuthError:
            raise
        except ZhixueError as exc:
            self.log.info("photo correct sources unavailable: %s", exc)
        if not sources:
            sources = [{"id": "HOLIDAY_ASSIGNMENT", "title": "任意作业"}]
        years: list[dict[str, str]] = []
        try:
            for row in client.get_parent_academic_years() or []:
                if isinstance(row, dict) and row.get("code"):
                    years.append(
                        {
                            "code": str(row["code"]),
                            "name": str(row.get("name") or row["code"]),
                            "beginTime": str(row.get("beginTime") or ""),
                            "endTime": str(row.get("endTime") or ""),
                        }
                    )
        except AuthError:
            raise
        except ZhixueError as exc:
            self.log.info("academic years unavailable: %s", exc)
        source = str(source_type or "").strip()
        if not any(x["id"] == source for x in sources):
            source = sources[0]["id"]
        code = str(subject_code or "").strip()
        if not any(s["code"] == code for s in subjects):
            code = "02" if any(s["code"] == "02" for s in subjects) else subjects[0]["code"]
        year = next((y for y in years if y["code"] == year_code), years[0] if years else {"code": "", "beginTime": "", "endTime": ""})
        key = f"{ctx.get('studentId', '')}:{source}:{code}:{year['code']}"
        with self._lock:
            if not force and key in self._photo_records_cache:
                return self._photo_records_cache[key]
        sid = ctx.get("studentId", "")
        rows: list[dict[str, Any]] = []
        total = 0
        if source == "PHOTO_GRADING_ERROR_BOOK":
            raw_rows = client.get_ai_correct_records(
                sid, code, 1, 20, year.get("beginTime", ""), year.get("endTime", "")
            ) or []
            rows = [normalize_photo_record(r, source) for r in raw_rows if isinstance(r, dict)]
            total = len(rows)
        else:
            raw = client.get_any_correct_records(
                sid,
                code,
                source,
                1,
                20,
                (_as_int(year.get("beginTime")) or 0) // 1000,
                (_as_int(year.get("endTime")) or 0) // 1000,
            ) or {}
            raw_rows = raw.get("list") if isinstance(raw.get("list"), list) else []
            rows = [normalize_photo_record(r, source) for r in raw_rows if isinstance(r, dict)]
            total = _as_int(raw.get("totalCount")) or len(rows)
        result = {
            "sourceType": source,
            "subjectCode": code,
            "yearCode": year["code"],
            "sources": sources,
            "subjects": subjects,
            "years": years,
            "items": rows,
            "total": total,
            "updatedAt": int(time.time()),
        }
        with self._lock:
            self._photo_records_cache[key] = result
        return result

    def get_photo_history(self, force: bool = False) -> dict[str, Any]:
        with self._lock:
            if not force and self._photo_history_cache is not None:
                return self._photo_history_cache
        client = self._require_client()
        ctx = self._aux_context(client)
        getter = getattr(client, "get_photo_history", None)
        if not ctx or not callable(getter):
            raise ZhixueError("当前账号暂不支持历史报告")
        raw_rows = getter(ctx.get("studentId", ""), 1, 10) or []
        items = []
        for row in raw_rows:
            if not isinstance(row, dict):
                continue
            item = normalize_photo_record(row, "history")
            item["rightCount"] = _as_int(row.get("rightNum")) or 0
            item["wrongCount"] = _as_int(row.get("wrongNum")) or 0
            item["homeworkId"] = str(row.get("homeworkId") or "")
            items.append(item)
        result = {"items": items, "updatedAt": int(time.time())}
        with self._lock:
            self._photo_history_cache = result
        return result

    def get_vocabulary(self, force: bool = False) -> dict[str, Any]:
        with self._lock:
            if not force and self._vocabulary_cache is not None:
                return self._vocabulary_cache
        client = self._require_client()
        ctx = self._aux_context(client)
        getter = getattr(client, "get_vocabulary_report", None)
        if not ctx or not callable(getter):
            raise ZhixueError("当前账号暂不支持词汇报告")
        raw = getter(ctx.get("studentId", ""), ctx.get("schoolId", "")) or {}
        months = raw.get("monthList") if isinstance(raw.get("monthList"), list) else []
        result = {
            "unSubmittedCount": _as_int(raw.get("unSubmittedHomeworkCount")) or 0,
            "authorityStartTime": str(raw.get("authorityStartTime") or ""),
            "authorityEndTime": str(raw.get("authorityEndTime") or ""),
            "months": months,
            "updatedAt": int(time.time()),
        }
        with self._lock:
            self._vocabulary_cache = result
        return result

    def get_community_feed(self, page: int = 1, page_size: int = 10, force: bool = False) -> dict[str, Any]:
        key = f"{page}:{page_size}"
        with self._lock:
            cached = self._community_cache.get(key)
            if not force and cached:
                return cached
        client = self._require_client()
        getter = getattr(client, "get_community_feed", None)
        if not callable(getter):
            raise ZhixueError("当前账号暂不支持互动社区")
        raw = getter(page, page_size) or []
        items = [normalize_community_post(row) for row in raw if isinstance(row, dict)]
        result = {"items": items, "page": page, "pageSize": page_size, "hasMore": len(raw) >= page_size, "updatedAt": int(time.time())}
        with self._lock:
            self._community_cache[key] = result
        return result

    def get_messages(self, force: bool = False) -> dict[str, Any]:
        with self._lock:
            if not force and self._messages_cache is not None:
                return self._messages_cache
        client = self._require_client()

        def fetch(name: str, *args: Any) -> list[dict[str, Any]]:
            getter = getattr(client, name, None)
            if not callable(getter):
                return []
            try:
                rows = getter(*args) or []
                return [r for r in rows if isinstance(r, dict)]
            except AuthError:
                raise
            except ZhixueError as exc:
                self.log.info("%s unavailable: %s", name, exc)
                return []

        summary_raw = fetch("get_message_has_new")
        notice = [normalize_message_row(r, "notice") for r in fetch("get_notice_messages")]
        activity = [normalize_message_row(r, "activity") for r in fetch("get_activity_messages", 1, 20)]
        sns = [normalize_message_row(r, "sns") for r in fetch("get_sns_messages", 1, 20)]
        result = {
            "summary": {str(r.get("name") or ""): bool(r.get("hasNewMessage")) for r in summary_raw},
            "notice": notice,
            "activity": activity,
            "sns": sns,
            "updatedAt": int(time.time()),
        }
        with self._lock:
            self._messages_cache = result
        return result

    def get_profile_extra(self, force: bool = False) -> dict[str, Any]:
        with self._lock:
            if not force and self._profile_extra_cache is not None:
                return self._profile_extra_cache
        client = self._require_client()
        ctx = self._aux_context(client) or {}
        vip_raw: dict[str, Any] = {}
        getter = getattr(client, "get_vip_status", None)
        if callable(getter) and ctx.get("studentId"):
            try:
                vip_raw = getter(ctx.get("studentId", ""), ctx.get("schoolId", "")) or {}
            except AuthError:
                raise
            except ZhixueError as exc:
                self.log.info("VIP status unavailable: %s", exc)
        user = self.user or {}
        children = []
        for c in user.get("children") or []:
            if not isinstance(c, dict) or not c.get("id"):
                continue
            children.append(
                {
                    "id": str(c.get("id") or ""),
                    "name": str(c.get("name") or ""),
                    "school": str(c.get("school") or ""),
                    "gradeName": str(c.get("gradeName") or ""),
                    "className": str(c.get("className") or ""),
                    "current": str(c.get("id") or "") == str(user.get("childId") or ctx.get("studentId") or ""),
                }
            )
        vip = {
            "active": bool(vip_raw.get("pkgExpireFlag")),
            "pkgName": str(vip_raw.get("pkgName") or ""),
            "pkgType": str(vip_raw.get("pkgType") or ""),
            "remainingDay": _as_int(vip_raw.get("pkgRemainingDay")),
            "startTime": str(vip_raw.get("pkgStartTime") or ""),
            "endTime": str(vip_raw.get("pkgEndTime") or ""),
            "operationSchoolFlag": bool(vip_raw.get("operationSchoolFlag")),
        }
        result = {
            "account": {
                "name": str(user.get("name") or ""),
                "role": str(user.get("role") or ""),
                "school": str(user.get("school") or ""),
                "gradeName": str(user.get("gradeName") or ""),
                "className": str(user.get("className") or ""),
            },
            "children": children,
            "vip": vip,
            "updatedAt": int(time.time()),
        }
        with self._lock:
            self._profile_extra_cache = result
        return result

    def _load_parent_homework_score(
        self, client: ZhixueClient, ctx: Optional[dict[str, str]], item: dict[str, Any]
    ) -> None:
        """Fill score / standardScore / rate on a parent 作业报告 list row via its detail API."""
        if not ctx or item.get("score") is not None:
            return
        getter = getattr(client, "get_homework_report_detail", None)
        if not callable(getter):
            return
        try:
            detail = getter(ctx["studentId"], ctx["schoolId"], item["id"], ctx.get("studentToken") or "") or {}
        except AuthError:
            raise
        except ZhixueError as exc:
            self.log.info("homework detail score unavailable for %s: %s", item.get("id"), exc)
            return
        if not isinstance(detail, dict) or not detail:
            return
        score, full, rate = normalize_parent_homework_score({}, detail)
        if score is not None:
            item["score"] = score
        if full is not None:
            item["standardScore"] = full
        if rate is not None:
            item["rate"] = rate

    def _parent_homework_rows(self, client: ZhixueClient) -> Optional[list[dict[str, Any]]]:
        """Homeworks from the parent H5 学情报告 → 作业报告 API (``migrate/homework``)."""
        marker = getattr(client, "get_report_user_info", None)
        if not callable(marker):
            return None
        pkg_getter = getattr(client, "get_parent_report_pkg", None)
        if callable(pkg_getter):
            try:
                pkg = pkg_getter() or {}
            except AuthError:
                raise
            except ZhixueError as exc:
                self.log.info("parent report package unavailable: %s", exc)
                pkg = {}
            if pkg and pkg.get("homeWorkPkgFlag") is False:
                return []
        page_getter = getattr(client, "get_homework_report_page", None)
        if not callable(page_getter):
            return None
        ctx = self._parent_report_context(client)
        if not ctx or not ctx.get("studentId") or not ctx.get("schoolId"):
            return []
        subject_map: dict[str, str] = {}
        subject_getter = getattr(client, "get_homework_report_subjects", None)
        if ctx.get("studentToken") and callable(subject_getter):
            try:
                for subject in subject_getter(ctx["studentId"], ctx["schoolId"], ctx["studentToken"]) or []:
                    if isinstance(subject, dict) and subject.get("code"):
                        subject_map[str(subject["code"])] = str(subject.get("name") or "")
            except AuthError:
                raise
            except ZhixueError as exc:
                self.log.info("parent homework subjects unavailable: %s", exc)
        years: list[dict[str, Any]] = []
        try:
            years = client.get_zxb_academic_years() or []
        except AuthError:
            raise
        except ZhixueError as exc:
            self.log.info("parent homework academic years unavailable: %s", exc)
        ranges: list[tuple[str, str]] = []
        for year in years:
            begin = str(year.get("beginTime") or "")
            end = str(year.get("endTime") or "")
            if begin and end:
                ranges.append((begin, end))
        if not ranges:
            ranges = [("", "")]
        rows: list[dict[str, Any]] = []
        seen: set[str] = set()
        for begin, end in ranges:
            for page in range(1, 51):
                try:
                    page_rows = page_getter(
                        ctx["studentId"],
                        ctx["schoolId"],
                        begin,
                        end,
                        cur_page=page,
                        page_size=20,
                    )
                except AuthError:
                    raise
                except ZhixueError as exc:
                    self.log.warning("parent homework list page %s failed: %s", page, exc)
                    break
                if not isinstance(page_rows, list) or not page_rows:
                    break
                fresh = 0
                for row in page_rows:
                    if not isinstance(row, dict):
                        continue
                    hid = str(row.get("homeworkId") or row.get("homeWorkId") or row.get("id") or "")
                    if not hid or hid in seen:
                        continue
                    seen.add(hid)
                    row = dict(row)
                    row["homeworkId"] = hid
                    subject_name = str(row.get("subjectName") or subject_map.get(str(row.get("subjectCode") or "")) or "")
                    if subject_name:
                        row["subjectName"] = subject_name
                    row.setdefault("typeName", "作业")
                    rows.append(row)
                    fresh += 1
                if len(page_rows) < 20 or fresh == 0:
                    break
        return rows

    def _build_list(self, kind: str) -> dict[str, Any]:
        client = self._require_client()
        report_type = "exam" if kind == "exam" else "homework"
        source = "mobile"
        last_error: Optional[ZhixueError] = None
        self._ensure_current_child(client)
        raw_rows: list[dict[str, Any]] = []
        if kind == "homework":
            # 学情报告 → 作业报告 (parent H5).  Prefer it whenever it has rows; empty / error
            # falls back to the legacy zxbReport / mhw sources so existing data is not lost.
            parent_rows: Optional[list[dict[str, Any]]] = None
            try:
                parent_rows = self._parent_homework_rows(client)
            except AuthError:
                raise
            except ZhixueError as exc:
                self.log.warning("parent homework report list failed: %s", exc)
                parent_rows = None
            if parent_rows:
                raw_rows = parent_rows
                source = "parent_report"
            elif parent_rows is None:
                self.log.info("parent homework report API not available, falling back")
        zxb_ok = False
        if source != "parent_report":
            zxb_list = getattr(client, "get_zxb_all_reports", None)
            if callable(zxb_list):
                try:
                    zxb_rows = zxb_list(report_type)
                    raw_rows = [row for row in (zxb_rows or []) if isinstance(row, dict)]
                    zxb_ok = True
                except AuthError:
                    raise
                except ZhixueError as exc:
                    self.log.warning("zxbReport %s list failed: %s", report_type, exc)
                    last_error = exc
            if not zxb_ok:
                try:
                    raw_rows = client.get_all_reports(report_type, children_id=self._children_id(client))
                    last_error = None
                except AuthError:
                    raise
                except ZhixueError as exc:
                    self.log.warning("mobile %s list failed: %s", report_type, exc)
                    last_error = exc
                    raw_rows = []

        if kind == "homework" and source != "parent_report":
            # The app's homework H5 APIs carry the ids (hwId/classId/stuHwId) needed for the
            # homework 学情报告; merge them in as an enrichment, never as a hard dependency.
            mhw_rows: Optional[list[dict[str, Any]]] = None
            try:
                mhw_rows = self._mobile_homework_rows(client)
            except ZhixueError as exc:
                self.log.warning("homework H5 list failed: %s", exc)
            with self._lock:
                self._hw_raw = {
                    str(row.get("hwId")): row for row in (mhw_rows or []) if isinstance(row, dict) and row.get("hwId")
                }
            if not raw_rows and mhw_rows:
                raw_rows = mhw_rows
                source = "mobile_hw"
            elif not raw_rows and mhw_rows == []:
                # The H5 list answered with zero homework (common for parent accounts): that is
                # a valid empty result, not a failure of the report endpoint.
                source = "mobile_hw"
            elif not raw_rows and last_error is not None:
                raise last_error

        items = [normalize_report_item(row, kind) for row in raw_rows if isinstance(row, dict)]
        items = [it for it in items if it["id"]]
        dedup: dict[str, dict[str, Any]] = {}
        for it in items:
            dedup.setdefault(it["id"], it)
        items = list(dedup.values())

        if kind == "homework":
            if source == "parent_report":
                for it in items:
                    it["source"] = "parent_report"
            # Keep the H5 parameters on the item so the homework report keeps working after a
            # restart (when only the cached list is available).
            for it in items if source != "parent_report" else []:
                row = self._find_hw_raw(it["id"], it)
                if isinstance(row, dict) and row.get("hwId") and (row.get("classId") or row.get("stuHwId")):
                    it["hwParams"] = self._hw_params_of_row(row)

        parent_ctx = (
            self._parent_report_context(client)
            if kind == "homework" and source == "parent_report" and items
            else None
        )

        def load(item: dict[str, Any]) -> dict[str, Any]:
            try:
                if source == "parent_report":
                    self._load_parent_homework_score(client, parent_ctx, item)
                    return item
                if source == "mobile_hw":
                    self._load_mobile_homework_summary(client, item)
                    return item
                if item["subjects"] and item["score"] is not None:
                    return item
                detail = self._fetch_detail(client, item["id"])
                norm = normalize_report_detail(detail)
                if norm["subjects"]:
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
                    item["score"] = _sum_known([s["score"] for s in item["subjects"]])
                if item["standardScore"] is None and item["subjects"]:
                    item["standardScore"] = _sum_known([s["standardScore"] for s in item["subjects"]])
                item["rate"] = _rate(item["score"], item["standardScore"])
                item["subjectCount"] = len(item["subjects"])
                if not item["subject"] and len(item["subjects"]) == 1:
                    item["subject"] = item["subjects"][0]["subject"]
                if not norm["subjects"] and item["score"] == 0 and item.get("standardScore") in (None, 0):
                    # Report not published yet (the list row carries placeholder 0/0 scores).
                    item["score"] = None
                    item["standardScore"] = None
                    item["rate"] = None
            except AuthError:
                item["error"] = "登录状态已失效，请重新登录"
            except ZhixueError as exc:
                item["error"] = str(exc)
            return item

        workers = 8 if source == "parent_report" else 4
        with ThreadPoolExecutor(max_workers=workers) as pool:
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

    # ------------------------------------------------------------------ paper analysis helpers
    def _analysis_for_paper(self, client: ZhixueClient, paper_id: str, force: bool = False) -> dict[str, Any]:
        if not paper_id:
            return {}
        with self._lock:
            if not force and paper_id in self._analysis_cache:
                return self._analysis_cache[paper_id]
        analysis = client.get_paper_analysis(paper_id, self._children_id(client))
        if not isinstance(analysis, dict):
            analysis = {}
        with self._lock:
            self._analysis_cache[paper_id] = analysis
        return analysis

    @staticmethod
    def _analysis_totals(topics: list[dict[str, Any]]) -> tuple[Optional[float], Optional[float]]:
        score = _sum_known([t.get("score") for t in topics])
        full = _sum_known([t.get("standardScore") for t in topics])
        return score, full

    def _apply_analysis_to_subject(self, client: ZhixueClient, subject: dict[str, Any], force: bool = False) -> None:
        paper_id = str(subject.get("paperId") or "")
        if not paper_id:
            return
        try:
            analysis = self._analysis_for_paper(client, paper_id, force=force)
        except AuthError:
            raise
        except ZhixueError as exc:
            self.log.info("paper analysis unavailable for %s: %s", paper_id, exc)
            return
        topics = normalize_study_topics(analysis)
        if not topics:
            return
        topic_score, topic_full = self._analysis_totals(topics)
        if subject.get("score") is None and topic_score is not None:
            subject["score"] = topic_score
        if subject.get("standardScore") is None and topic_full:
            subject["standardScore"] = topic_full
        subject["rate"] = _rate(subject.get("score"), subject.get("standardScore"))
        subject["topicCount"] = len(topics)
        lost = [
            t
            for t in topics
            if t.get("isCorrect") is False
            or (t.get("score") is not None and t.get("standardScore") is not None and t["score"] < t["standardScore"])
        ]
        subject["lostCount"] = len(lost)

    # ------------------------------------------------------------------ paper detail (答题详情)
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
            analysis = self._analysis_for_paper(client, paper_id, force=force)
        except AuthError:
            raise
        except ZhixueError as exc:
            analysis = {}
            result["warnings"].append(f"获取逐题解析失败：{exc}")
        topics = normalize_study_topics(analysis)
        if topics:
            score, full = self._analysis_totals(topics)
            result["score"] = score
            result["standardScore"] = full
            result["topics"] = [
                {
                    "title": t["title"],
                    "score": t["score"],
                    "standardScore": t["standardScore"],
                    "isCorrect": t.get("isCorrect"),
                    "subtopics": [],
                }
                for t in topics
            ]
        else:
            result["warnings"].append("该科目暂未公开逐题解析")
        with self._lock:
            self._papers[key] = result
        return result

    # ------------------------------------------------------------------ study report (学情报告)
    @staticmethod
    def _is_parent_homework(item: Optional[dict[str, Any]]) -> bool:
        if not isinstance(item, dict):
            return False
        if item.get("source") == "parent_report":
            return True
        raw = item.get("raw") if isinstance(item.get("raw"), dict) else {}
        return bool(raw.get("homeworkId") and not raw.get("hwId"))

    def _build_parent_homework_report(self, client: ZhixueClient, hw_id: str) -> Optional[dict[str, Any]]:
        """作业报告 from the parent H5 API (getHomeworkReportInfo + getHomeworkReportDetail)."""
        item = self._find_homework_item(hw_id)
        if item is None:
            try:
                self.get_homeworks()
            except ZhixueError:
                pass
            item = self._find_homework_item(hw_id)
        if not self._is_parent_homework(item):
            return None
        info_getter = getattr(client, "get_homework_report_info", None)
        detail_getter = getattr(client, "get_homework_report_detail", None)
        if not callable(info_getter) or not callable(detail_getter):
            return None
        ctx = self._parent_report_context(client)
        if not ctx or not ctx.get("studentId") or not ctx.get("schoolId"):
            return None
        try:
            info = info_getter(ctx["studentId"], ctx["schoolId"], hw_id, ctx["studentToken"]) or {}
            detail: dict[str, Any] = {}
            try:
                detail = detail_getter(ctx["studentId"], ctx["schoolId"], hw_id, ctx["studentToken"]) or {}
            except AuthError:
                raise
            except ZhixueError as exc:
                self.log.info("parent homework detail unavailable for %s: %s", hw_id, exc)
        except AuthError:
            raise
        except ZhixueError as exc:
            self.log.warning("parent homework report unavailable for %s: %s", hw_id, exc)
            return None
        if not info and not detail:
            return None
        report = normalize_parent_homework_report(info, detail, item or {}, ctx.get("studentName") or "")
        if report.get("isComposition"):
            self._fill_composition_report(client, hw_id, item, report, info, ctx)
        return report

    def _fill_composition_report(
        self,
        client: ZhixueClient,
        hw_id: str,
        item: Optional[dict[str, Any]],
        report: dict[str, Any],
        info: dict[str, Any],
        ctx: dict[str, Any],
    ) -> None:
        """Attach the AI composition report (总评/全文润色/原文点评/原卷) to a composition homework report."""
        topic_getter = getattr(client, "get_ai_composition_topic", None)
        report_getter = getattr(client, "get_cn_composition_report", None)
        if not callable(topic_getter) or not callable(report_getter):
            return
        clazz = str(info.get("clazzId") or "")
        try:
            topic_res = topic_getter(ctx["studentId"], ctx["schoolId"], hw_id, clazz) or {}
            topics = topic_res.get("compositionTopicInfoList") or []
            topic_id = ""
            if topics and isinstance(topics[0], dict):
                topic_id = str(topics[0].get("topicId") or "")
            if not topic_id:
                report["compositionError"] = "该作文暂未生成 AI 批改报告"
                return
            raw = report_getter(hw_id, clazz, topic_id) or {}
            if not raw or not (raw.get("ppytSelfAnalysis") or raw.get("articleAnalysis")):
                report["compositionError"] = "作文报告暂未生成或暂无查看权限"
                return
            comp = normalize_composition_report(raw, item or {}, str(report.get("studentName") or ""))
            report["compositionReport"] = comp
            report["compositionError"] = ""
            total = report.get("total")
            if isinstance(total, dict):
                if comp.get("score") is not None:
                    total["score"] = comp["score"]
                if comp.get("standardScore") is not None:
                    total["standardScore"] = comp["standardScore"]
                if comp.get("rate") is not None:
                    total["rate"] = comp["rate"]
            if comp.get("rate") is not None:
                report["masteryRate"] = comp["rate"]
            report["subject"] = report.get("subject") or "语文"
        except AuthError:
            raise
        except ZhixueError as exc:
            self.log.warning("composition report unavailable for %s: %s", hw_id, exc)
            report["compositionError"] = str(exc)

    def _build_mobile_homework_report(self, client: ZhixueClient, hw_id: str) -> Optional[dict[str, Any]]:
        """作业学情报告 from the app's homework H5 API.  ``None`` when unavailable."""
        item = self._find_homework_item(hw_id)
        raw = self._find_hw_raw(hw_id, item)
        if not isinstance(raw, dict):
            return None
        # The H5 report needs hwId + classId/stuHwId (only present on rows from the homework H5 list).
        if not (raw.get("hwId") and (raw.get("classId") or raw.get("stuHwId"))):
            return None
        params = self._mobile_homework_params(client, raw)
        try:
            summary = client.mobile_homework_report_summary(params)
        except ZhixueError as exc:
            # mhw rejecting the token must not be treated as an expired app login.
            self.log.warning("homework report unavailable for %s: %s", hw_id, exc)
            return None
        report = normalize_homework_report(summary, item or {})
        report.update(
            {
                "examId": hw_id,
                "reportType": "homework",
                "examName": report.get("hwTitle") or (item or {}).get("name") or "",
                "source": "mobile",
                "date": (item or {}).get("date") or "",
            }
        )
        return report

    def get_homework_detail(self, hw_id: str, force: bool = False) -> dict[str, Any]:
        """作业逐题详情（优先家长端作业报告，回退旧作业 H5 ``getStuReportDetail``）。"""
        key = f"homework-detail:{hw_id}"
        with self._lock:
            if not force and key in self._study_papers:
                return self._study_papers[key]
        item = self._find_homework_item(hw_id)
        if item is None:
            try:
                self.get_homeworks()
            except ZhixueError:
                pass
            item = self._find_homework_item(hw_id)
        client = self._require_client()
        if self._is_parent_homework(item):
            detail_getter = getattr(client, "get_homework_report_detail", None)
            info_getter = getattr(client, "get_homework_report_info", None)
            if not callable(detail_getter):
                raise ZhixueError("当前版本暂不支持该作业的逐题详情")
            ctx = self._parent_report_context(client)
            if not ctx or not ctx.get("studentId") or not ctx.get("schoolId"):
                raise ZhixueError("无法获取孩子学校信息，请切换孩子后重试")
            detail = detail_getter(ctx["studentId"], ctx["schoolId"], hw_id, ctx.get("studentToken") or "") or {}
            info: dict[str, Any] = {}
            if callable(info_getter):
                try:
                    info = info_getter(ctx["studentId"], ctx["schoolId"], hw_id, ctx.get("studentToken") or "") or {}
                except AuthError:
                    raise
                except ZhixueError as exc:
                    self.log.info("parent homework info unavailable for %s: %s", hw_id, exc)
            result = normalize_parent_homework_detail(detail, info)
            result["hwId"] = hw_id
            if not result.get("title") and item is not None:
                result["title"] = item.get("name") or ""
            with self._lock:
                self._study_papers[key] = result
            return result
        raw = self._find_hw_raw(hw_id, item)
        if not isinstance(raw, dict):
            raise ZhixueError("该作业暂无逐题详情（报告尚未发布或该作业类型不支持）")
        params = self._mobile_homework_params(client, raw)
        if not (params["hwId"] and (params["classId"] or params["stuHwId"])):
            raise ZhixueError("该作业暂不支持逐题详情")
        try:
            detail = client.mobile_homework_report_detail(params)
        except AuthError as exc:
            raise ZhixueError(f"作业逐题详情接口不可用：{exc}")
        result = normalize_homework_detail(detail)
        result["hwId"] = hw_id
        if not result.get("title") and item is not None:
            result["title"] = item.get("name") or ""
        with self._lock:
            self._study_papers[key] = result
        return result

    def get_study_report(self, exam_id: str, report_type: str = "exam", force: bool = False) -> dict[str, Any]:
        """Full 学情报告 for one exam / homework: total, per-subject scores, class averages."""
        key = f"{report_type}:{exam_id}"
        with self._lock:
            if not force and key in self._study_reports:
                return self._study_reports[key]
        client = self._require_client()
        if report_type == "homework":
            parent_report = self._build_parent_homework_report(client, exam_id)
            if parent_report is not None:
                with self._lock:
                    self._study_reports[key] = parent_report
                return parent_report
            mobile_report = self._build_mobile_homework_report(client, exam_id)
            if mobile_report is not None:
                with self._lock:
                    self._study_reports[key] = mobile_report
                return mobile_report
        children_id = self._children_id(client)
        detail = self._fetch_detail(client, exam_id)
        norm = normalize_report_detail(detail)
        total = norm.get("total") or {}
        warnings: list[str] = []

        subjects: list[dict[str, Any]] = []
        for subj in norm.get("subjects", []):
            subjects.append(
                {
                    "paperId": subj.get("paperId") or "",
                    "subject": subj.get("subject") or "",
                    "code": subj.get("code") or "",
                    "score": subj.get("score"),
                    "standardScore": subj.get("standardScore"),
                    "rate": subj.get("rate"),
                    "topicCount": None,
                    "lostCount": None,
                    "avgScore": None,
                    "highScore": None,
                    "differAvgScore": None,
                    "differHighScore": None,
                }
            )

        # Fill missing per-subject full scores / rates from each paper's analysis (bounded, parallel).
        pending = [s for s in subjects if s.get("paperId")]
        if pending:
            def enrich(subject: dict[str, Any]) -> None:
                try:
                    self._apply_analysis_to_subject(client, subject, force=force)
                except AuthError:
                    raise
                except ZhixueError as exc:  # pragma: no cover - defensive
                    self.log.info("subject enrichment failed for %s: %s", subject.get("paperId"), exc)

            with ThreadPoolExecutor(max_workers=4) as pool:
                list(pool.map(enrich, pending))

        # Class average / top score per subject from the app's score-gap report.
        try:
            gap = normalize_score_gap(client.get_score_gap(exam_id, children_id))
        except AuthError:
            raise
        except ZhixueError as exc:
            gap = {}
            self.log.info("score gap unavailable for %s: %s", exam_id, exc)
            warnings.append(f"未获取到班级平均分/最高分：{exc}")
        for subject in subjects:
            info = gap.get(str(subject.get("code") or "")) or gap.get("name:" + str(subject.get("subject") or ""))
            if not info:
                continue
            subject["avgScore"] = info.get("avgScore")
            subject["highScore"] = info.get("highScore")
            subject["differAvgScore"] = info.get("differAvgScore")
            subject["differHighScore"] = info.get("differHighScore")

        # Write the enriched subject data (full scores / rates / lost counts) back into the
        # cached exam list so trends and lists benefit from it as well.
        with self._lock:
            for exam in (self._exams or {}).get("items") or []:
                if str(exam.get("id") or "") != str(exam_id):
                    continue
                by_paper = {str(s.get("paperId") or ""): s for s in subjects if s.get("paperId")}
                for subject in exam.get("subjects") or []:
                    enriched = by_paper.get(str(subject.get("paperId") or ""))
                    if not enriched:
                        continue
                    subject["standardScore"] = enriched.get("standardScore")
                    subject["rate"] = enriched.get("rate")
                    subject["topicCount"] = enriched.get("topicCount")
                    subject["lostCount"] = enriched.get("lostCount")
                break

        report = {
            "examId": exam_id,
            "reportType": report_type,
            "title": str(detail.get("examName") or "学情报告"),
            "examType": _exam_type_text(detail.get("examType")),
            "examName": str(detail.get("examName") or ""),
            "total": {
                "title": "总分",
                "score": total.get("score"),
                "standardScore": total.get("standardScore"),
                "rate": total.get("rate"),
            },
            "subjects": subjects,
            "warnings": warnings,
        }
        with self._lock:
            self._study_reports[key] = report
        return report

    def _subject_trend(self, exam_id: str, paper_id: str) -> dict[str, Any]:
        """Score-rate history of the same subject across cached exams."""
        with self._lock:
            exams = (self._exams or {}).get("items") or []
        subject_name = ""
        for exam in exams:
            if str(exam.get("id") or "") != str(exam_id):
                continue
            for subj in exam.get("subjects") or []:
                if str(subj.get("paperId") or "") == str(paper_id):
                    subject_name = str(subj.get("subject") or "")
                    break
            break
        points: list[dict[str, Any]] = []
        if subject_name:
            ordered = sorted([e for e in exams if e.get("date")], key=lambda e: (e.get("timestamp") or 0))
            for exam in ordered:
                for subj in exam.get("subjects") or []:
                    if str(subj.get("subject") or "") != subject_name:
                        continue
                    if subj.get("score") is None:
                        continue
                    points.append(
                        {
                            "id": exam.get("id"),
                            "name": exam.get("name"),
                            "date": exam.get("date"),
                            "score": subj.get("score"),
                            "standardScore": subj.get("standardScore"),
                            "rate": _rate(subj.get("score"), subj.get("standardScore")),
                        }
                    )
                    break
        return {"name": subject_name, "points": points}

    def get_study_paper(self, exam_id: str, paper_id: str, force: bool = False) -> dict[str, Any]:
        """Subject-level 学科报告: knowledge mastery, per-topic answers and score history."""
        key = f"{exam_id}:{paper_id}"
        with self._lock:
            if not force and key in self._study_papers:
                return self._study_papers[key]
        client = self._require_client()
        warnings: list[str] = []
        analysis: dict[str, Any] = {}
        try:
            analysis = self._analysis_for_paper(client, paper_id, force=force)
        except AuthError:
            raise
        except ZhixueError as exc:
            warnings.append(f"未获取到逐题解析：{exc}")
        topics = normalize_study_topics(analysis)
        score, full = self._analysis_totals(topics) if topics else (None, None)
        points = summarize_knowledge(topics)
        result = {
            "examId": exam_id,
            "paperId": paper_id,
            "score": score,
            "standardScore": full,
            "rate": _rate(score, full),
            "topics": topics,
            "points": points,
            "trend": self._subject_trend(exam_id, paper_id),
            "sheetImages": [],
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
        return {"exams": exam_series, "subjects": subjects}
