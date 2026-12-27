"""Pure-HTTP client for the Zhixuewang (智学网) student APIs.

A student web session is a cookie jar. Most report APIs (``/zxbReport/...`` and
the legacy ``/zhixuebao/...`` endpoints) additionally require a short-lived
``XToken`` JWT plus a per-request MD5 auth signature.  Both are handled here.
"""

from __future__ import annotations

import base64
import hashlib
import json
import threading
import time
import uuid
from typing import Any, Optional

import requests

BASE_URL = "https://www.zhixue.com"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)
AUTH_SALT = "iflytek!@#123student"


class ZhixueError(Exception):
    """Any non-auth API failure."""

    def __init__(self, message: str, code: Any = None, payload: Any = None):
        super().__init__(message)
        self.code = code
        self.payload = payload


class AuthError(ZhixueError):
    """Missing / expired session cookies."""


def parse_cookie_string(text: str) -> dict[str, str]:
    """Parse a browser Cookie header (``a=b; c=d``) or a JSON object into a dict."""
    if not text:
        return {}
    text = text.strip()
    if text.lower().startswith("cookie:"):
        text = text[len("cookie:"):].strip()
    if text.startswith("{"):
        try:
            data = json.loads(text)
            if isinstance(data, dict):
                return {str(k): str(v) for k, v in data.items() if str(k).strip()}
        except ValueError:
            pass
    cookies: dict[str, str] = {}
    for chunk in text.replace("\r", ";").replace("\n", ";").split(";"):
        chunk = chunk.strip()
        if not chunk or "=" not in chunk:
            continue
        key, value = chunk.split("=", 1)
        key = key.strip()
        if key:
            cookies[key] = value.strip()
    return cookies


def _to_number(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace(",", "")
    if text in ("", "-", "--", "null", "None", "None分"):
        return None
    try:
        return float(text)
    except ValueError:
        return None


class ZhixueClient:
    def __init__(self, cookies: Optional[dict[str, str]] = None):
        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": USER_AGENT,
                "Accept": "application/json, text/plain, */*",
                "X-Requested-With": "XMLHttpRequest",
            }
        )
        self._lock = threading.RLock()
        self._xtoken: Optional[str] = None
        self._xtoken_at = 0.0
        if cookies:
            self.set_cookies(cookies)

    # ------------------------------------------------------------------ cookies
    def set_cookies(self, cookies: dict[str, str]) -> dict[str, str]:
        parsed = cookies if isinstance(cookies, dict) else parse_cookie_string(str(cookies))
        if not parsed:
            raise AuthError("Cookie 为空，请检查是否已复制完整")
        self.session.cookies.clear()
        for key, value in parsed.items():
            self.session.cookies.set(str(key), str(value))
        login_name = parsed.get("loginUserName")
        if login_name:
            # The web client sends this derived cookie; some endpoints expect it.
            self.session.cookies.set("uname", base64.b64encode(login_name.encode("utf-8")).decode())
        self._xtoken = None
        return parsed

    def cookie_string(self) -> str:
        return "; ".join(f"{c.name}={c.value}" for c in self.session.cookies)

    def snapshot_cookies(self) -> dict[str, str]:
        return {c.name: c.value for c in self.session.cookies}

    # ------------------------------------------------------------------ auth
    def _sign_headers(self) -> dict[str, str]:
        guid = str(uuid.uuid4())
        timestamp = str(int(time.time() * 1000))
        token = hashlib.md5((guid + timestamp + AUTH_SALT).encode("utf-8")).hexdigest()
        return {
            "authbizcode": "0001",
            "authguid": guid,
            "authtimestamp": timestamp,
            "authtoken": token,
        }

    def get_xtoken(self, force: bool = False) -> str:
        with self._lock:
            if not force and self._xtoken and time.time() - self._xtoken_at < 1500:
                return self._xtoken
            r = self.session.get(
                BASE_URL + "/container/app/token/getToken",
                headers=self._sign_headers(),
                timeout=20,
            )
            if r.status_code in (301, 302, 401, 403):
                raise AuthError("登录状态已失效，请重新登录")
            try:
                data = r.json()
            except ValueError:
                raise ZhixueError(f"获取 XToken 失败：{r.text[:200]}")
            token = data.get("result")
            if not token or str(data.get("errorCode", 0)) not in ("0", "0000"):
                raise AuthError("登录状态已失效，请重新登录")
            self._xtoken = str(token)
            self._xtoken_at = time.time()
            return self._xtoken

    # ------------------------------------------------------------------ core requests
    def _request_json(
        self,
        method: str,
        path: str,
        *,
        params: Optional[dict[str, Any]] = None,
        data: Optional[dict[str, Any]] = None,
        timeout: int = 30,
        need_token: bool = True,
    ) -> dict[str, Any]:
        url = path if path.startswith("http") else BASE_URL + path
        headers = self._sign_headers()
        if need_token:
            headers["XToken"] = self.get_xtoken()
        r = self.session.request(method, url, params=params, data=data, headers=headers, timeout=timeout)
        if r.status_code in (301, 302, 401, 403):
            raise AuthError("登录状态已失效，请重新登录")
        if not r.ok:
            raise ZhixueError(f"请求失败（HTTP {r.status_code}）：{url}")
        body = r.text.strip()
        if not body:
            token_status = r.headers.get("tokenstatus", "")
            hint = "XToken 无效或登录已失效" if token_status else "接口返回空响应"
            raise ZhixueError(f"接口返回空响应（{hint}）")
        if not body.startswith("{"):
            # Redirected to an HTML login page or an error page.
            raise AuthError("登录状态已失效，请重新登录")
        try:
            payload = r.json()
        except ValueError:
            raise ZhixueError(f"接口返回了无法解析的内容：{body[:200]}")
        return self._unwrap(payload)

    @staticmethod
    def _unwrap(payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ZhixueError(f"接口返回格式异常：{str(payload)[:200]}")
        code = None
        for key in ("errorCode", "code"):
            if key in payload:
                code = payload[key]
                break
        ok = code is None or str(code).lower() in ("0", "0000", "none", "")
        if not ok:
            msg = payload.get("errorInfo") or payload.get("info") or payload.get("message") or str(code)
            raise ZhixueError(f"接口返回错误：{msg}（code={code}）", code=code, payload=payload)
        result = payload.get("result")
        return result if isinstance(result, dict) else {"_value": result, "_payload": payload}

    # ------------------------------------------------------------------ account
    def get_current_user(self) -> dict[str, Any]:
        r = self.session.get(BASE_URL + "/container/getCurrentUser", timeout=20)
        if not r.ok:
            raise AuthError("Cookie 无效或已过期")
        try:
            data = r.json()
        except ValueError:
            raise AuthError("Cookie 无效或已过期")
        result = data.get("result") if isinstance(data, dict) else None
        if not isinstance(result, dict) or not result.get("role"):
            raise AuthError("Cookie 无效或已过期")
        return result

    def get_student_account(self) -> dict[str, Any]:
        """Basic student profile (name / school / class). Empty dict if not a student account."""
        r = self.session.get(BASE_URL + "/container/container/student/account/", timeout=20)
        if not r.ok:
            return {}
        try:
            data = r.json()
        except ValueError:
            return {}
        student = data.get("student") if isinstance(data, dict) else None
        return student if isinstance(student, dict) else {}

    def get_app_user_info(self) -> dict[str, Any]:
        try:
            return self._request_json(
                "POST", "/zxbReport/base/common/getUserInfo", data={"token": self.get_xtoken()}
            )
        except ZhixueError:
            return {}

    # ------------------------------------------------------------------ zxbReport (exam + homework)
    def get_page_reports(self, report_type: str, page_index: int = 1, page_size: int = 20) -> dict[str, Any]:
        return self._request_json(
            "POST",
            "/zxbReport/report/getPageAllExamList",
            data={
                "reportType": report_type,
                "pageIndex": page_index,
                "pageSize": page_size,
                "actualPosition": 0,
            },
        )

    def get_all_reports(self, report_type: str, page_size: int = 20, max_pages: int = 40) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        for page in range(1, max_pages + 1):
            result = self.get_page_reports(report_type, page, page_size)
            rows = result.get("examInfoList")
            if rows is None:
                rows = result.get("list") or []
            if not isinstance(rows, list) or not rows:
                break
            fresh = 0
            for row in rows:
                if not isinstance(row, dict):
                    continue
                key = str(row.get("examId") or row.get("reportId") or row.get("id") or "")
                if key and key in seen:
                    continue
                if key:
                    seen.add(key)
                items.append(row)
                fresh += 1
            if fresh == 0:
                break
            has_next = result.get("hasNextPage")
            if has_next is None:
                pagination = result.get("pagination")
                if isinstance(pagination, dict):
                    has_next = pagination.get("hasNextPage")
                    if has_next is None and pagination.get("totalPage") is not None:
                        has_next = page < int(pagination.get("totalPage") or 0)
            if has_next is None:
                has_next = len(rows) >= page_size
            if not has_next:
                break
        return items

    def get_report_main(self, exam_id: str) -> dict[str, Any]:
        return self._request_json(
            "POST",
            "/zxbReport/report/exam/getReportMain",
            data={"examId": exam_id, "token": self.get_xtoken()},
        )

    def get_check_sheet(self, exam_id: str, paper_id: str) -> dict[str, Any]:
        return self._request_json(
            "POST",
            "/zxbReport/report/paper/getCheckSheet",
            data={"examId": exam_id, "paperId": paper_id, "token": self.get_xtoken()},
        )

    def get_subject_diagnosis(self, exam_id: str) -> dict[str, Any]:
        return self._request_json(
            "POST",
            "/zxbReport/report/exam/getSubjectDiagnosis",
            data={"examId": exam_id, "token": self.get_xtoken()},
        )

    def get_paper_analysis(self, exam_id: str, paper_id: str) -> dict[str, Any]:
        """Per-topic answers / analysis. The ``result`` field is a JSON string in the API."""
        result = self._request_json(
            "GET",
            "/zxbReport/report/getPaperAnalysis",
            params={"examId": exam_id, "paperId": paper_id, "token": self.get_xtoken()},
            timeout=45,
        )
        inner = result.get("_value") if isinstance(result, dict) and "_value" in result else result
        if isinstance(inner, str):
            try:
                inner = json.loads(inner)
            except ValueError:
                inner = {}
        return inner if isinstance(inner, dict) else {}

    def get_exam_points(self, exam_id: str, paper_id: str) -> dict[str, Any]:
        """Knowledge-point mastery (知识点掌握程度) for one subject paper."""
        return self._request_json(
            "POST",
            "/zxbReport/report/paper/getExamPointsAndScoringAbility",
            data={"examId": exam_id, "paperId": paper_id, "token": self.get_xtoken()},
        )

    def get_paper_level_trend(self, exam_id: str, paper_id: str, page_size: int = 10) -> dict[str, Any]:
        return self._request_json(
            "POST",
            "/zxbReport/report/paper/getLevelTrend",
            data={
                "examId": exam_id,
                "paperId": paper_id,
                "pageIndex": 1,
                "pageSize": page_size,
                "token": self.get_xtoken(),
            },
        )

    def get_exam_level_trend(self, exam_id: str, page_size: int = 10) -> dict[str, Any]:
        return self._request_json(
            "POST",
            "/zxbReport/report/exam/getLevelTrend",
            data={"examId": exam_id, "pageIndex": 1, "pageSize": page_size, "token": self.get_xtoken()},
        )

    # ------------------------------------------------------------------ legacy zhixuebao endpoints (fallback)
    def legacy_academic_years(self) -> list[dict[str, Any]]:
        result = self._request_json("GET", "/zhixuebao/base/common/academicYear")
        rows = result.get("_value")
        return rows if isinstance(rows, list) else []

    def legacy_page_exams(self, page_index: int, begin_time: str, end_time: str, page_size: int = 10) -> dict[str, Any]:
        return self._request_json(
            "GET",
            "/zhixuebao/report/exam/getUserExamList",
            params={
                "pageIndex": page_index,
                "pageSize": page_size,
                "startSchoolYear": begin_time,
                "endSchoolYear": end_time,
            },
        )

    def legacy_recent_exam(self, begin_time: str, end_time: str) -> dict[str, Any]:
        return self._request_json(
            "GET",
            "/zhixuebao/report/exam/getRecentExam",
            params={"startSchoolYear": begin_time, "endSchoolYear": end_time},
        )

    def legacy_report_main(self, exam_id: str) -> dict[str, Any]:
        return self._request_json("GET", "/zhixuebao/report/exam/getReportMain", params={"examId": exam_id})

    def legacy_check_sheet(self, exam_id: str, paper_id: str) -> dict[str, Any]:
        return self._request_json(
            "GET",
            "/zhixuebao/report/checksheet/",
            params={"examId": exam_id, "paperId": paper_id},
            timeout=45,
        )

    def legacy_error_book(self, exam_id: str, paper_id: str) -> dict[str, Any]:
        return self._request_json(
            "GET",
            "/zhixuebao/report/paper/getLostTopicAndAnalysis",
            params={"examId": exam_id, "paperId": paper_id},
            timeout=45,
        )

    def legacy_report_base_info(self) -> dict[str, Any]:
        """Report list config: whether homework reports are supported + homework subject list."""
        return self._request_json(
            "GET",
            "/zhixuebao/report/exam/reportList/baseInfo",
            params={"token": self.get_xtoken()},
        )

    def legacy_homework_page(self, page_index: int = 1, page_size: int = 10, subject_code: str = "") -> dict[str, Any]:
        """Homework report list used by the H5 report page (works for parent accounts)."""
        return self._request_json(
            "GET",
            "/zhixuebao/report/exam/getUserExamList",
            params={
                "reportType": "homework",
                "pageIndex": page_index,
                "pageSize": page_size,
                "subjectCode": subject_code,
                "searchName": "",
                "token": self.get_xtoken(),
            },
        )