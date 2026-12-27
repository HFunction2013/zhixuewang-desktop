"""Account + password login through Playwright driving the system browser.

Instead of downloading a bundled Chromium, Playwright launches Microsoft Edge
(preinstalled on Windows 10/11) or Google Chrome.  The login page is filled in
automatically; the user only has to finish the human verification (captcha) —
or even type the password manually — in the opened browser window.  As soon as
the site sets its session cookies they are collected and the browser closes.
"""

from __future__ import annotations

import time
from typing import Callable, Optional

from .api_client import USER_AGENT, ZhixueError

LOGIN_URL = "https://www.zhixue.com/wap_login.html"

_INIT_SCRIPT = """
Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
"""


def login_with_browser(
    username: str,
    password: str,
    timeout: int = 240,
    log: Optional[Callable[[str], None]] = None,
) -> dict[str, str]:
    """Open a real browser window, log in, and return the session cookies."""
    log = log or (lambda *_: None)
    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:  # pragma: no cover - depends on packaging
        raise ZhixueError(f"内置浏览器组件不可用：{exc}")

    with sync_playwright() as p:
        browser = None
        last_error: Optional[Exception] = None
        launch_args = ["--disable-blink-features=AutomationControlled"]
        for channel in ("msedge", "chrome", None):
            try:
                kwargs = {"headless": False, "args": launch_args}
                if channel:
                    kwargs["channel"] = channel
                browser = p.chromium.launch(**kwargs)
                log(f"browser launched: {channel or 'bundled chromium'}")
                break
            except Exception as exc:  # try the next channel
                last_error = exc
        if browser is None:
            raise ZhixueError(
                "无法启动浏览器：未找到 Microsoft Edge 或 Google Chrome，请先安装其中之一后重试。"
                f"（{last_error}）"
            )

        try:
            context = browser.new_context(
                viewport={"width": 1280, "height": 860},
                locale="zh-CN",
                timezone_id="Asia/Shanghai",
                user_agent=USER_AGENT,
            )
            context.add_init_script(_INIT_SCRIPT)
            page = context.new_page()
            try:
                page.goto(LOGIN_URL, wait_until="domcontentloaded", timeout=60000)
            except Exception as exc:
                raise ZhixueError(f"无法打开智学网登录页，请检查网络：{exc}")

            # Pre-fill credentials; if the page has changed, the user can still log in manually.
            try:
                page.fill("#txtUserName", username, timeout=8000)
                page.fill("#txtPassword", password, timeout=8000)
                page.click("#signup_button", timeout=8000)
                log("credentials submitted, waiting for captcha / redirect")
            except Exception as exc:
                log(f"auto-fill failed (user can log in manually): {exc}")

            deadline = time.time() + timeout
            logged_in = False
            while time.time() < deadline:
                try:
                    if not browser.is_connected():
                        break
                    cookies = {c["name"]: c["value"] for c in context.cookies()}
                    pages = context.pages
                    on_app = any("htm-vessel" in (pg.url or "") for pg in pages)
                    if cookies.get("loginUserName") or (on_app and cookies):
                        logged_in = True
                        time.sleep(1.0)  # let the remaining cookies settle
                        cookies = {c["name"]: c["value"] for c in context.cookies()}
                        if cookies.get("loginUserName") or cookies:
                            return cookies
                except Exception:
                    pass
                time.sleep(1.0)
            if not logged_in:
                raise ZhixueError("等待登录超时或浏览器窗口已关闭，请重试。")
            raise ZhixueError("登录未完成，请重试。")
        finally:
            try:
                browser.close()
            except Exception:
                pass