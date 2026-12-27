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


# --------------------------------------------------------------------------- normalizers
def normalize_report_item(item: dict[str, Any], kind: str) -> dict[str, Any]:
    """Normalize one row of ``getPageAllExamList`` (or a legacy exam row)."""
    exam_id = str(_first(item, "examId", "reportId", "id", "paperId", default="") or "")
    name = str(_first(item, "examName", "reportName", "name", "title", default="") or "未命名")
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

    def _fetch_detail(self, client: ZhixueClient, exam_id: str) -> dict[str, Any]:
        try:
            return client.get_report_main(exam_id)
        except ZhixueError as primary_error:
            try:
                return client.legacy_report_main(exam_id)
            except ZhixueError:
                raise primary_error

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
                raise

        items = [normalize_report_item(row, kind) for row in raw_rows if isinstance(row, dict)]
        items = [it for it in items if it["id"]]
        # De-duplicate by id, keep first occurrence.
        dedup: dict[str, dict[str, Any]] = {}
        for it in items:
            dedup.setdefault(it["id"], it)
        items = list(dedup.values())

        def load(item: dict[str, Any]) -> dict[str, Any]:
            try:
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