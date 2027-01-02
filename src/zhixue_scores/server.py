"""Local HTTP server: JSON API + bundled static UI (127.0.0.1 only)."""

from __future__ import annotations

import json
import mimetypes
import subprocess
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Optional
from urllib.parse import parse_qs, quote, unquote, urlparse

from .api_client import AuthError, ZhixueError
from .config import web_dir
from .exporter import export_csv, export_xlsx
from .service import ZhixueService


class AppServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr: tuple[str, int], service: ZhixueService):
        self.service = service
        super().__init__(addr, Handler)


class Handler(BaseHTTPRequestHandler):
    server: AppServer
    protocol_version = "HTTP/1.1"

    # ------------------------------------------------------------------ plumbing
    def log_message(self, fmt: str, *args: Any) -> None:  # keep stdout/stderr quiet
        try:
            self.server.service.log.debug("http: " + fmt, *args)
        except Exception:
            pass

    def _send_bytes(self, status: int, body: bytes, content_type: str, extra: Optional[dict[str, str]] = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send_bytes(status, body, "application/json; charset=utf-8")

    def _ok(self, data: Any) -> None:
        self._send_json(200, {"ok": True, "data": data})

    def _fail(self, message: str, status: int = 400, auth: bool = False) -> None:
        self._send_json(status, {"ok": False, "error": message, "auth": auth})

    def _read_json(self) -> dict[str, Any]:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0:
            return {}
        raw = self.rfile.read(min(length, 2_000_000))
        try:
            data = json.loads(raw.decode("utf-8"))
            return data if isinstance(data, dict) else {}
        except ValueError:
            return {}

    def _serve_static(self, rel_path: str) -> None:
        base = web_dir().resolve()
        if rel_path in ("", "/"):
            rel_path = "index.html"
        target = (base / rel_path.lstrip("/")).resolve()
        if not str(target).startswith(str(base)) or not target.is_file():
            self._fail("页面不存在", 404)
            return
        ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        if target.suffix == ".js":
            ctype = "application/javascript; charset=utf-8"
        elif target.suffix == ".css":
            ctype = "text/css; charset=utf-8"
        elif target.suffix == ".html":
            ctype = "text/html; charset=utf-8"
        self._send_bytes(200, target.read_bytes(), ctype)

    # ------------------------------------------------------------------ routing
    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        query = {k: v[0] for k, v in parse_qs(parsed.query).items() if v}
        if not path.startswith("/api/"):
            self._serve_static(path)
            return
        service = self.server.service
        try:
            if path == "/api/status":
                self._ok(service.status())
            elif path == "/api/exams":
                self._ok(service.get_exams(force=query.get("force") == "1"))
            elif path == "/api/homeworks":
                self._ok(service.get_homeworks(force=query.get("force") == "1"))
            elif path == "/api/trends":
                self._ok(service.get_trends())
            elif path == "/api/paper":
                exam_id = query.get("examId") or ""
                paper_id = query.get("paperId") or ""
                if not exam_id or not paper_id:
                    self._fail("缺少参数 examId / paperId")
                    return
                self._ok(service.get_paper_detail(exam_id, paper_id, force=query.get("force") == "1"))
            elif path == "/api/study-report":
                exam_id = query.get("examId") or ""
                if not exam_id:
                    self._fail("缺少参数 examId")
                    return
                report_type = query.get("reportType") or "exam"
                self._ok(service.get_study_report(exam_id, report_type, force=query.get("force") == "1"))
            elif path == "/api/study-paper":
                exam_id = query.get("examId") or ""
                paper_id = query.get("paperId") or ""
                if not exam_id or not paper_id:
                    self._fail("缺少参数 examId / paperId")
                    return
                self._ok(service.get_study_paper(exam_id, paper_id, force=query.get("force") == "1"))
            elif path == "/api/homework-detail":
                exam_id = query.get("examId") or ""
                if not exam_id:
                    self._fail("缺少参数 examId")
                    return
                self._ok(service.get_homework_detail(exam_id, force=query.get("force") == "1"))
            elif path == "/api/ai-diagnosis":
                self._ok(
                    service.get_ai_diagnosis(
                        subject_code=query.get("subjectCode") or "",
                        force=query.get("force") == "1",
                    )
                )
            elif path == "/api/ai-plan":
                self._ok(service.get_ai_plan(force=query.get("force") == "1"))
            elif path == "/api/ai-plan/detail":
                self._ok(
                    service.get_ai_plan_detail(
                        subject_code=query.get("subjectCode") or "",
                        week=query.get("week") or "",
                        force=query.get("force") == "1",
                    )
                )
            elif path == "/api/community":
                try:
                    page = int(query.get("page") or "1")
                except ValueError:
                    page = 1
                try:
                    page_size = int(query.get("pageSize") or "10")
                except ValueError:
                    page_size = 10
                self._ok(
                    service.get_community_feed(
                        page=max(1, page), page_size=max(1, min(50, page_size)), force=query.get("force") == "1"
                    )
                )
            elif path == "/api/messages":
                self._ok(service.get_messages(force=query.get("force") == "1"))
            elif path == "/api/profile-extra":
                self._ok(service.get_profile_extra(force=query.get("force") == "1"))
            elif path == "/api/phase-report":
                self._ok(
                    service.get_phase_report(
                        subject_code=query.get("subjectCode") or "",
                        force=query.get("force") == "1",
                    )
                )
            elif path == "/api/photo-records":
                self._ok(
                    service.get_photo_records(
                        source_type=query.get("sourceType") or "",
                        subject_code=query.get("subjectCode") or "",
                        year_code=query.get("yearCode") or "",
                        force=query.get("force") == "1",
                    )
                )
            elif path == "/api/photo-history":
                self._ok(service.get_photo_history(force=query.get("force") == "1"))
            elif path == "/api/vocabulary":
                self._ok(service.get_vocabulary(force=query.get("force") == "1"))
            else:
                self._fail("接口不存在", 404)
        except AuthError as exc:
            self._fail(str(exc), 401, auth=True)
        except ZhixueError as exc:
            self._fail(str(exc), 502)
        except Exception as exc:  # pragma: no cover - defensive
            service.log.error("GET %s failed: %s\n%s", path, exc, traceback.format_exc())
            self._fail(f"服务器内部错误：{exc}", 500)

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        body = self._read_json()
        service = self.server.service
        try:
            if path == "/api/login/captcha":
                self._ok(
                    service.login_captcha(
                        str(body.get("username") or ""), str(body.get("password") or "")
                    )
                )
            elif path == "/api/login/password":
                user = service.login_password(
                    str(body.get("username") or ""),
                    str(body.get("password") or ""),
                    str(body.get("captchaId") or ""),
                    str(body.get("captchaCode") or ""),
                )
                self._ok({"user": user})
            elif path == "/api/child":
                child_id = str(body.get("childId") or body.get("child_id") or "")
                if not child_id:
                    self._fail("缺少参数 childId")
                    return
                user = service.select_child(child_id)
                self._ok({"user": user})
            elif path == "/api/logout":
                service.logout()
                self._ok({"loggedIn": False})
            elif path == "/api/export":
                self._handle_export_save(str(body.get("kind") or "exams"), str(body.get("format") or "xlsx").lower())
            elif path == "/api/reveal":
                self._handle_reveal(str(body.get("path") or ""))
            else:
                self._fail("接口不存在", 404)
        except AuthError as exc:
            self._fail(str(exc), 401, auth=True)
        except ZhixueError as exc:
            self._fail(str(exc), 502)
        except Exception as exc:  # pragma: no cover - defensive
            service.log.error("POST %s failed: %s\n%s", path, exc, traceback.format_exc())
            self._fail(f"服务器内部错误：{exc}", 500)

    # ------------------------------------------------------------------ export
    def _handle_export_save(self, kind: str, fmt: str) -> None:
        service = self.server.service
        if kind not in ("exams", "homeworks", "all"):
            self._fail("不支持的导出类型")
            return
        if fmt not in ("xlsx", "csv"):
            self._fail("不支持的导出格式")
            return
        exams = service.get_exams()["items"] if kind in ("exams", "all") else None
        homeworks = service.get_homeworks()["items"] if kind in ("homeworks", "all") else None
        stamp = time.strftime("%Y%m%d_%H%M%S")
        labels = {"exams": "考试成绩", "homeworks": "作业成绩", "all": "全部成绩"}
        if fmt == "csv":
            data = export_csv(kind, exams, homeworks)
            name = f"智学网{labels[kind]}_{stamp}.csv"
        else:
            data = export_xlsx(exams, homeworks)
            name = f"智学网{labels[kind]}_{stamp}.xlsx"
        out_dir = service.data_dir / "exports"
        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / name
        path.write_bytes(data)
        self._ok({"path": str(path), "name": name, "dir": str(out_dir)})

    def _handle_reveal(self, raw_path: str) -> None:
        service = self.server.service
        exports_dir = (service.data_dir / "exports").resolve()
        try:
            target = Path(raw_path).resolve()
        except (OSError, ValueError):
            self._fail("路径无效")
            return
        if not str(target).startswith(str(exports_dir)) or not target.exists():
            self._fail("只能打开导出的文件")
            return
        try:
            if sys.platform == "win32":
                subprocess.Popen(["explorer", "/select,", str(target)])
            elif sys.platform == "darwin":
                subprocess.Popen(["open", "-R", str(target)])
            else:
                subprocess.Popen(["xdg-open", str(target.parent)])
        except Exception as exc:
            self._fail(f"无法打开文件夹：{exc}")
            return
        self._ok({})


def start_server(service: ZhixueService, port: int = 0) -> tuple[AppServer, int]:
    server = AppServer(("127.0.0.1", port), service)
    thread = threading.Thread(target=server.serve_forever, name="zhixue-http", daemon=True)
    thread.start()
    return server, server.server_address[1]