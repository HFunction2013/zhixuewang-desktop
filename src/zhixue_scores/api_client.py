"""Pure-HTTP client for the Zhixuewang (智学网) mobile app protocol.

This is a desktop port of what the Android app (``com.iflytek.elpmobile.smartlearning``
1.8.2624) sends over the wire.  There is no browser, no web cookie and no ``XToken``:

* Login: the account password is verified by the iFlytek passport (讯飞通行证) SSO API
  ``POST https://open.changyan.com/sso/v1/api`` (``method=sso.login.account.v2``) with the
  password RSA-encrypted exactly like the in-app OAuth SDK.  That call requires a graphical
  captcha (``method=sso.account.login.captcha`` → ``captchaType=pic``), which the desktop UI
  shows on the login card.  The returned ``tgt`` is then extended for the Zhixue container
  (``method=sso.extend.tgt``) and exchanged for the Zhixue token through
  ``POST https://www.zhixue.com/container/app/login/casLogin``.
* Authenticated calls: ``token`` is added to the query (GET) or form body (POST), and the
  headers ``sucUserToken: <token>`` plus ``userId: <rc4(userId)>`` are attached.
* Every call carries the mobile signature headers (``authbizcode`` / ``authguid`` /
  ``authtimestamp`` / ``authtoken``) and the device headers the gateway expects.

Endpoint list and parameter names come from the decompiled APK
(``com/iflytek/oauth/commonlogin/c.java``, ``i.java``, ``com/iflytek/elpmobile/framework/independent/module/module/SdkLoginHelper.java``
and ``com/iflytek/elpmobile/paper/engine/network/a.java``).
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
APP_BASE_URL = "https://app.zhixue.com"
# The app's homework 学情报告 is an H5 page served from this host.  The H5 bundle calls these
# endpoints with the very same login token (the WebView receives it through the JS bridge).
MOBILE_BASE_URL = "https://mhw.zhixue.com"
# 家长端「学情报告 → 作业报告」H5 (parentapp/htmHwReport) endpoints:
#   * ali-bg gateway: homework list + package entitlement (parent token, requires sucOriginAppKey)
#   * gece backend: student token exchange + per-homework report info/detail
PARENT_REPORT_BASE_URL = "https://ali-bg.zhixue.com"
GECE_BASE_URL = "https://gece.zhixue.com"
PARENT_REPORT_REFERER = "https://www.zhixue.com/parentapp/htmHwReport/index.html"
PARENT_ORIGIN_APP_KEY = "zhixue_parent"

RC4_KEY = b"iflytek_pass_edp"
AUTH_SALT = "iflytek!@#123student"
APP_NAME = "com.iflytek.elpmobile.smartlearning"
APP_VERSION = "1.8.2624"
CHANNEL = "11000001"
DEFAULT_DEVICE_ID = "zhixuewang-desktop"
DEFAULT_DEVICE_MAC = "00:00:00:00:00:00"
USER_AGENT = "okhttp/3.12.0"
ACCEPT = "application/json, text/plain, */*"
MOBILE_APP_HEADERS = {
    "appName": "com.zhixue.student",
    "sucOriginAppKey": "zhixue_student",
}

# --- iFlytek passport (讯飞通行证) SSO: the real login path of the in-app OAuth SDK. ---------
# The legacy ``POST /container/app/login?`` password endpoint now always answers code=1002,
# so the client logs in exactly like the app does: passport SSO (v2 + picture captcha) →
# ``sso.extend.tgt`` → ``/container/app/login/casLogin`` (at + userId) → Zhixue token.
SSO_URL = "https://open.changyan.com/sso/v1/api"
SSO_APP_ID = "zhixue_parent"
SSO_WEB_USER_AGENT = "Mozilla/5.0 (Linux; Android 12) AppleWebKit/537.36"
SSO_DEVICE_NAME = "Xiaomi,Redmi,Mi"
# RSA public key of the passport password field (com.iflytek.oauth.commonlogin.c.a).
LOGIN_RSA_MODULUS = int(
    "00ccd806a03c7391ee8f884f5902102d95f6d534d597ac42219dd8a79b1465e1"
    "86c0162a6771b55e7be7422c4af494ba0112ede4eb00fc751723f2c235ca4198"
    "76e7103ea904c29522b72d754f66ff1958098396f17c6cd2c9446e8c2bb5f400"
    "0a9c1c6577236a57e270bef07e7fe7bbec1f0e8993734c8bd4750e01feb21b6dc9",
    16,
)
LOGIN_RSA_EXPONENT = 65537

# ``code`` strings returned by the passport SSO API, mapped to readable hints.
SSO_ERROR_HINTS = {
    "error.credentials.bad": "账号或密码错误",
    "error.credentials.user.not.exist": "账号或密码错误",
    "error.credentials.user.forbidden": "账号已被限制登录，请在手机 App 上查看账号状态",
    "error.credentials.bad.multi": "密码错误次数过多，请稍后再试或在手机 App 上找回密码",
    "mismatched.argument.captcha": "图形验证码错误或已过期，请重新输入",
    "missing.argument.captcha": "请填写图形验证码",
    "missing.argument.captchaId": "图形验证码已过期，请点击验证码刷新",
    "missing.argument.captchaCode": "请填写图形验证码",
    "invalid.argument.captcha": "图形验证码已失效，请点击验证码刷新",
    "missing.argument.thirdCaptchaParam": "需要滑块验证，请稍后重试或在手机 App 上登录一次",
    "password.is.weak": "密码强度不足，请先在手机 App 上修改密码",
    "examno.multi.user": "该账号关联了多个用户，暂不支持密码登录",
    "mismatched.argument.deviceId": "登录设备校验失败，请重试",
}

# ``errorCode`` values the mobile login / gateway may return, mapped to readable hints.
LOGIN_ERROR_HINTS = {
    "5": "图形验证码错误，请稍后重新登录",
    "6": "短信验证码错误",
    "7": "短信验证码错误",
    "8": "验证码错误",
    "103": "验证码错误",
    "104": "验证码错误",
    "106": "账号或密码错误",
    "107": "账号需要完成滑块验证，请先在手机 App 上登录一次后再试",
    "108": "账号需要完成滑块验证，请先在手机 App 上登录一次后再试",
    "1002": "账号或密码错误",
    "1003": "账号或密码错误次数过多，请稍后再试",
    "11024": "账号注销中，暂时无法登录",
    "11025": "账号或密码错误",
    "50011": "账号或密码错误",
}


class ZhixueError(Exception):
    """Any non-auth API failure."""

    def __init__(self, message: str, code: Any = None, payload: Any = None):
        super().__init__(message)
        self.code = code
        self.payload = payload


class AuthError(ZhixueError):
    """Missing / expired login token."""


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


def _b64(text: str) -> str:
    # Android Base64.NO_WRAP, matching ``PackageUtils`` base64 helpers in the app.
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


def _rc4(key: bytes, data: bytes) -> bytes:
    box = list(range(256))
    j = 0
    for i in range(256):
        j = (j + box[i] + key[i % len(key)]) & 0xFF
        box[i], box[j] = box[j], box[i]
    out = bytearray()
    i = j = 0
    for byte in data:
        i = (i + 1) & 0xFF
        j = (j + box[i]) & 0xFF
        box[i], box[j] = box[j], box[i]
        out.append(byte ^ box[(box[i] + box[j]) & 0xFF])
    return bytes(out)


def rc4_hex(text: str, key: bytes = RC4_KEY) -> str:
    """Lower-case hex of RC4(text, key), truncating the ciphertext at the first NUL byte.

    Mirrors the native ``PackageUtils.jniEncryptPwd`` / ``jniCryptoRc4`` routines, which stop
    at a ``0x00`` byte before hex encoding.
    """
    raw = _rc4(key, str(text).encode("utf-8"))
    nul = raw.find(b"\x00")
    if nul >= 0:
        raw = raw[:nul]
    return raw.hex()


def encrypt_user_id(user_id: str) -> str:
    return rc4_hex(user_id)


def rsa_encrypt_password(password: str) -> str:
    """Encrypt the password the way the passport login does (``c.a()`` in the OAuth SDK).

    RSA/ECB/PKCS1Padding over ``reverse(password)`` with the passport public key, returned as
    lower-case hex.  PKCS#1 v1.5 type-2 padding needs random non-zero bytes, which the SDK's
    native helper builds the same way.
    """
    message = str(password)[::-1].encode("utf-8")
    size = (LOGIN_RSA_MODULUS.bit_length() + 7) // 8
    pad_len = size - len(message) - 3
    if pad_len < 8:
        raise ZhixueError("密码过长，无法加密")
    padding = bytearray()
    while len(padding) < pad_len:
        chunk = uuid.uuid4().bytes
        padding.extend(b for b in chunk if b != 0)
    block = b"\x00\x02" + bytes(padding[:pad_len]) + b"\x00" + message
    return pow(int.from_bytes(block, "big"), LOGIN_RSA_EXPONENT, LOGIN_RSA_MODULUS).to_bytes(size, "big").hex()


def is_ok_code(code: Any) -> bool:
    return code is None or str(code).lower() in ("0", "0000", "none", "")


class ZhixueClient:
    """Mobile-app protocol client.  Holds the login token and device identity only."""

    def __init__(
        self,
        token: str = "",
        user_id: str = "",
        device_id: str = "",
        device_mac: str = "",
    ):
        self.session = requests.Session()
        self.token = str(token or "")
        self.user_id = str(user_id or "")
        self.device_id = str(device_id or DEFAULT_DEVICE_ID)
        self.device_mac = str(device_mac or DEFAULT_DEVICE_MAC)
        self._lock = threading.RLock()

    # ------------------------------------------------------------------ headers / requests
    def _sign_headers(self) -> dict[str, str]:
        guid = str(uuid.uuid4())
        timestamp = str(int(time.time() * 1000))
        token = hashlib.md5((guid + timestamp + AUTH_SALT).encode("utf-8")).hexdigest()
        headers = {
            "User-Agent": USER_AGENT,
            "Accept": ACCEPT,
            "authbizcode": "0001",
            "authguid": guid,
            "authtimestamp": timestamp,
            "authtoken": token,
            "deviceId": _b64(self.device_id),
            "deviceMac": _b64(self.device_mac),
            "browserVersion": f"Android_{APP_VERSION}",
            "channelId": f"Android_{CHANNEL}",
            "channel": CHANNEL,
            "appName": APP_NAME,
            "resolution": "1080*1920",
            "deviceType": "android",
        }
        if self.token:
            headers["sucUserToken"] = self.token
        if self.user_id:
            headers["userId"] = encrypt_user_id(self.user_id)
        return headers

    def _raw_json(
        self,
        method: str,
        url: str,
        *,
        params: Optional[dict[str, Any]] = None,
        data: Optional[dict[str, Any]] = None,
        timeout: int = 30,
        need_token: bool = True,
    ) -> Any:
        if need_token and not self.token:
            raise AuthError("请先登录")
        query = {k: v for k, v in (params or {}).items() if v is not None and v != ""}
        form = {k: v for k, v in (data or {}).items() if v is not None and v != ""}
        if need_token:
            if method.upper() == "GET":
                query.setdefault("token", self.token)
            else:
                form.setdefault("token", self.token)
                query.setdefault("token", self.token)
        r = self.session.request(
            method.upper(),
            url,
            params=query or None,
            data=form if method.upper() != "GET" else None,
            headers=self._sign_headers(),
            timeout=timeout,
        )
        if r.status_code in (301, 302, 401, 403):
            raise AuthError("登录状态已失效，请重新登录")
        token_status = (r.headers.get("tokenstatus") or "").strip()
        body = r.text.strip()
        if token_status and token_status.lower() not in ("ok", "success", "0", "200"):
            if not body or not body.startswith("{") or token_status.lower() in ("timeout", "invalid", "error"):
                raise AuthError("登录状态已失效，请重新登录")
        if not r.ok:
            raise ZhixueError(f"请求失败（HTTP {r.status_code}）：{url}")
        if not body:
            hint = f"（tokenstatus={token_status}）" if token_status else ""
            raise ZhixueError(f"接口返回空响应{hint}：{url}")
        if not body.startswith("{") and not body.startswith("["):
            # An HTML login page or error page means the token was rejected.
            raise AuthError("登录状态已失效，请重新登录")
        try:
            return r.json()
        except ValueError:
            raise ZhixueError(f"接口返回了无法解析的内容：{body[:200]}")

    @staticmethod
    def _unwrap(payload: Any) -> Any:
        if isinstance(payload, list):
            return payload
        if not isinstance(payload, dict):
            raise ZhixueError(f"接口返回格式异常：{str(payload)[:200]}")
        code = payload.get("errorCode", payload.get("code"))
        if not is_ok_code(code) and str(code).strip() not in ("200", "000000"):
            msg = payload.get("errorInfo") or payload.get("info") or payload.get("message") or str(code)
            raise ZhixueError(f"接口返回错误：{msg}（code={code}）", code=code, payload=payload)
        result = payload.get("result")
        if result is None:
            return payload
        return result

    def _json(
        self,
        method: str,
        url: str,
        *,
        params: Optional[dict[str, Any]] = None,
        data: Optional[dict[str, Any]] = None,
        timeout: int = 30,
    ) -> Any:
        return self._unwrap(self._raw_json(method, url, params=params, data=data, timeout=timeout))

    @staticmethod
    def _as_dict(value: Any) -> dict[str, Any]:
        """Unwrap a ``result`` that may itself be a JSON string or a list."""
        if isinstance(value, dict):
            return value
        if isinstance(value, list):
            return {"_value": value}
        if isinstance(value, str):
            text = value.strip()
            if text.startswith("{") or text.startswith("["):
                try:
                    parsed = json.loads(text)
                except ValueError:
                    return {}
                if isinstance(parsed, dict):
                    return parsed
                if isinstance(parsed, list):
                    return {"_value": parsed}
        return {}

    # ------------------------------------------------------------------ account
    def _sso_identity(self) -> dict[str, str]:
        """Common identity fields every passport SSO call carries (device binding)."""
        return {
            "appId": SSO_APP_ID,
            "client": "android",
            "deviceId": self.device_id,
            "deviceName": SSO_DEVICE_NAME,
            "osType": "android",
            "userAgent": SSO_WEB_USER_AGENT,
            "networkState": "wifi",
            "userProxy": "false",
            "extInfo": json.dumps({"deviceId": self.device_id}, separators=(",", ":")),
        }

    def _sso_call(self, form: dict[str, Any], timeout: int = 25) -> dict[str, Any]:
        """POST to the passport SSO gateway; raises ``ZhixueError`` unless ``code == success``."""
        payload_form = {k: v for k, v in form.items() if v is not None}
        try:
            resp = self.session.post(SSO_URL, data=payload_form, timeout=timeout)
        except requests.RequestException as exc:
            raise ZhixueError(f"无法连接讯飞通行证登录服务：{exc}")
        try:
            payload = resp.json()
        except ValueError:
            raise ZhixueError(f"登录服务返回了无法解析的内容（HTTP {resp.status_code}）")
        if not isinstance(payload, dict):
            raise ZhixueError("登录服务返回格式异常")
        code = str(payload.get("code") or "")
        if code != "success":
            raw_msg = str(payload.get("message") or "")
            hint = SSO_ERROR_HINTS.get(code)
            if hint and raw_msg and raw_msg not in hint:
                message = f"{hint}（{raw_msg}）"
            elif hint:
                message = f"{hint}（{code}）"
            else:
                message = f"登录失败：{raw_msg or '未知错误'}（{code or '无错误码'}）"
            raise ZhixueError(message, code=code, payload=payload)
        data = payload.get("data")
        return data if isinstance(data, dict) else {}

    def get_login_captcha(self) -> dict[str, Any]:
        """Fetch a picture captcha for the password login (as a data URL for the desktop UI).

        Returns ``{"captchaId", "captchaType", "image"}`` where ``image`` is a
        ``data:image/...;base64,`` string ready for ``<img src>``.
        """
        data = self._sso_call(
            {**self._sso_identity(), "method": "sso.account.login.captcha", "captchaId": ""}
        )
        captcha_id = str(data.get("captchaId") or "")
        captcha_url = str(data.get("captchaUrl") or "")
        if not captcha_id or not captcha_url:
            raise ZhixueError("获取图形验证码失败：响应缺少 captchaId/captchaUrl")
        try:
            resp = self.session.get(captcha_url, timeout=20)
        except requests.RequestException as exc:
            raise ZhixueError(f"下载图形验证码失败：{exc}")
        if not resp.ok or not resp.content:
            raise ZhixueError(f"下载图形验证码失败（HTTP {resp.status_code}）")
        mime = (resp.headers.get("Content-Type") or "image/jpeg").split(";")[0].strip() or "image/jpeg"
        encoded = base64.b64encode(resp.content).decode("ascii")
        return {
            "captchaId": captcha_id,
            "captchaType": str(data.get("captchaType") or "pic"),
            "image": f"data:{mime};base64,{encoded}",
        }

    def login(
        self,
        login_name: str,
        password: str,
        captcha_id: str = "",
        captcha_code: str = "",
    ) -> dict[str, Any]:
        """Account-password login through the in-app passport flow (no browser, no cookie).

        ``captcha_id`` / ``captcha_code`` come from :meth:`get_login_captcha`.  Returns the
        ``casLogin`` result object (token / id / role / userInfo / childrens / ...) and stores
        ``token`` / ``user_id`` on the client.  Raises ``ZhixueError`` with a readable message
        when the passport or the Zhixue container rejects the credentials.
        """
        identity = self._sso_identity()
        if not captcha_id:
            raise ZhixueError("请先获取图形验证码（captchaId 为空）", code="missing.argument.captchaId")
        if not str(captcha_code or "").strip():
            raise ZhixueError("请填写图形验证码", code="missing.argument.captchaCode")
        grant = self._sso_call(
            {
                **identity,
                "encode": "true",
                "encodeType": "R2/P",
                "method": "sso.login.account.v2",
                "key": "auto",
                "username": login_name,
                "password": rsa_encrypt_password(password),
                "useAreaExamNo": "false",
                "needToken": "false",
                "ncetAppId": "",
                "captchaType": "pic",
                "captchaId": captcha_id,
                "captchaCode": str(captcha_code).strip(),
            }
        )
        tgt = str(grant.get("tgt") or "")
        grant_user_id = str(grant.get("userId") or "")
        if not tgt or not grant_user_id:
            raise ZhixueError("登录失败：通行证未返回凭据", payload=grant)
        # Exchange the passport ticket for one addressed to the Zhixue app container.  The
        # deviceId must match the one used above, otherwise the gateway answers
        # ``mismatched.argument.deviceId``.
        at = str(grant.get("at") or "")
        try:
            extended = self._sso_call({"tgt": tgt, "method": "sso.extend.tgt", **identity})
            at = str(extended.get("at") or at)
        except ZhixueError:
            # Falling back to the grant's own ``at`` keeps the login working when the extend
            # endpoint is temporarily unavailable.
            pass
        if not at:
            raise ZhixueError("登录失败：通行证未返回访问票据")
        payload = self._raw_json(
            "POST",
            BASE_URL + "/container/app/login/casLogin",
            data={"at": at, "userId": grant_user_id},
            need_token=False,
        )
        if not isinstance(payload, dict):
            raise ZhixueError("登录失败：接口返回格式异常")
        code = payload.get("errorCode", payload.get("code"))
        if not is_ok_code(code):
            raw_msg = str(payload.get("errorInfo") or payload.get("info") or "")
            hint = LOGIN_ERROR_HINTS.get(str(code))
            if hint and raw_msg and raw_msg not in hint:
                message = f"{hint}（{raw_msg}，code={code}）"
            elif hint:
                message = f"{hint}（code={code}）"
            else:
                message = f"登录失败：{raw_msg or '未知错误'}（code={code}）"
            raise ZhixueError(message, code=code, payload=payload)
        result = self._as_dict(payload.get("result"))
        token = str(result.get("token") or "")
        if not token:
            raise ZhixueError("登录失败：响应中没有 token", payload=payload)
        self.token = token
        self.user_id = str(result.get("id") or grant_user_id)
        return result

    def logoff(self) -> None:
        if not self.token:
            return
        try:
            self._json("POST", BASE_URL + "/container/app/login/logoff", data={"customConfig": ""}, timeout=15)
        except ZhixueError:
            pass
        finally:
            self.token = ""
            self.user_id = ""

    def get_user_info(self) -> dict[str, Any]:
        """Profile + current child selection (``curChildId``) of the logged-in account."""
        return self._as_dict(self._json("GET", BASE_URL + "/zhixuebao/base/common/getUserInfo"))

    # ------------------------------------------------------------------ exam / homework reports
    def get_recent_exam(self) -> dict[str, Any]:
        return self._as_dict(self._json("GET", BASE_URL + "/zhixuebao/stu/report/exam/getRecentExamInfo"))

    def get_page_reports(
        self,
        report_type: str = "exam",
        page_index: int = 1,
        page_size: int = 20,
        children_id: str = "",
        actual_position: int = 0,
        subject_code: str = "",
        exam_name: str = "",
    ) -> dict[str, Any]:
        data: dict[str, Any] = {
            "pageIndex": page_index,
            "pageSize": page_size,
            "actualPosition": actual_position,
            "reportType": report_type,
        }
        if children_id:
            data["childrenId"] = children_id
        if exam_name:
            data["examName"] = exam_name
        if report_type == "homework" and subject_code:
            data["subjectCode"] = subject_code
        result = self._json("POST", BASE_URL + "/zhixuebao/report/getPageAllExamList", data=data)
        return self._as_dict(result)

    def get_all_reports(
        self,
        report_type: str = "exam",
        children_id: str = "",
        page_size: int = 20,
        max_pages: int = 40,
    ) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        for page in range(1, max_pages + 1):
            result = self.get_page_reports(report_type, page, page_size, children_id)
            rows = None
            for key in ("wholeExamInfos", "examInfoList", "list"):
                if isinstance(result.get(key), list):
                    rows = result[key]
                    break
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

    def get_report_main(self, exam_id: str = "", children_id: str = "") -> dict[str, Any]:
        """Whole exam info (total + subjectScores) for one exam / homework."""
        data: dict[str, Any] = {"examId": exam_id}
        if children_id:
            data["childrenId"] = children_id
        return self._as_dict(
            self._json("POST", BASE_URL + "/zhixuebao/report/getRecentAllExamInfo", data=data)
        )

    def get_paper_analysis(self, paper_id: str, children_id: str = "", timeout: int = 45) -> dict[str, Any]:
        """Per-topic analysis of one paper.  ``result`` may be a JSON string."""
        params: dict[str, Any] = {"paperId": paper_id}
        if children_id:
            params["childrenId"] = children_id
        result = self._json("GET", BASE_URL + "/zhixuebao/report/getPaperAnalysis", params=params, timeout=timeout)
        return self._as_dict(result)

    def get_best_answer(
        self,
        exam_id: str,
        topic_id: str,
        paper_id: str,
        topic_number_list: str = "",
    ) -> Any:
        params: dict[str, Any] = {"examId": exam_id, "topicId": topic_id, "paperId": paper_id}
        if topic_number_list:
            params["topicNumberList"] = topic_number_list
        return self._json("GET", BASE_URL + "/zhixuebao/report/paper/getBestAnswer", params=params)

    def get_paper_url(self, tag: str = "STU_ZXB_PAPER") -> dict[str, Any]:
        """H5 entry list (答题卡 / 原卷) from the app's study menu."""
        return self._as_dict(self._json("GET", APP_BASE_URL + "/study/home/menu", params={"tag": tag}))

    # ------------------------------------------------------------------ study report extras
    def get_paper_score_rank(self, paper_id: str, children_id: str = "") -> Any:
        data: dict[str, Any] = {"paperId": paper_id}
        if children_id:
            data["childrenId"] = children_id
        return self._json("POST", APP_BASE_URL + "/study/report/paper/getScoreAndRank", data=data)

    def get_score_distribution(self, topic_set_id: str, children_id: str = "") -> Any:
        params: dict[str, Any] = {"topicSetId": topic_set_id}
        if children_id:
            params["childrenId"] = children_id
        return self._json("GET", APP_BASE_URL + "/study/newreport/paper/getScoreDistribution", params=params)

    def get_lost_topics(self, topic_set_id: str, children_id: str = "") -> Any:
        data: dict[str, Any] = {"topicSetId": topic_set_id}
        if children_id:
            data["childrenId"] = children_id
        return self._json("POST", APP_BASE_URL + "/study/newreport/paper/getLostTopics", data=data)

    def get_report_card(self, exam_id: str, children_id: str = "") -> Any:
        data: dict[str, Any] = {"examId": exam_id}
        if children_id:
            data["childrenId"] = children_id
        return self._json("POST", APP_BASE_URL + "/study/newreport/paper/getReportCard", data=data)

    def get_score_gap(self, exam_id: str, children_id: str = "") -> Any:
        data: dict[str, Any] = {"examId": exam_id}
        if children_id:
            data["childrenId"] = children_id
        return self._json("POST", APP_BASE_URL + "/study/newreport/paper/getScoreGap", data=data)

    def get_knowledge_category(self, paper_id: str, children_id: str = "") -> Any:
        params: dict[str, Any] = {"paperId": paper_id}
        if children_id:
            params["childrenId"] = children_id
        return self._json("GET", APP_BASE_URL + "/study/report/exam/getUserSubjectKnowledgeCategory", params=params)

    def get_knowledge_ratio(self, paper_id: str, knowledge_code: str, children_id: str = "") -> Any:
        params: dict[str, Any] = {"paperId": paper_id, "knowledgeCode": knowledge_code}
        if children_id:
            params["childrenId"] = children_id
        return self._json("GET", APP_BASE_URL + "/study/report/exam/getUserSubjectKnowledgeRatio", params=params)

    # ------------------------------------------------------------------ child switch + 学情报告 H5 (/zxbReport)
    def switch_child(self, child_id: str, wait_timeout: float = 12.0) -> dict[str, Any]:
        """Make ``child_id`` the server-side current child of a parent account.

        Parent accounts always receive the data of ``curChildId``: the ``childrenId``
        parameter sent to the report APIs is ignored by the server.  The App switches the
        current child (我的>绑定学生帐号) through this endpoint, so the desktop must do the
        same before loading the lists of another child.
        """
        child_id = str(child_id or "").strip()
        if not child_id:
            raise ZhixueError("缺少孩子 id")
        self._json("GET", BASE_URL + "/container/app/center/binds/setChangeChildren", params={"userId": child_id})
        deadline = time.time() + wait_timeout
        while True:
            try:
                info = self.get_user_info()
            except ZhixueError:
                info = {}
            if str(info.get("curChildId") or info.get("childId") or "") == child_id:
                # The report backend updates slightly after getUserInfo; give it a moment so
                # the very next report call already belongs to the new child.
                time.sleep(1.0)
                return info
            if time.time() >= deadline:
                raise ZhixueError("切换孩子失败或超时，请稍后重试")
            time.sleep(0.8)

    def _zxb_request(
        self,
        method: str,
        path: str,
        *,
        params: Optional[dict[str, Any]] = None,
        data: Optional[dict[str, Any]] = None,
        timeout: int = 30,
    ) -> dict[str, Any]:
        """Call one of the ``/zxbReport`` endpoints used by the 学情报告 H5 page."""
        if not self.token:
            raise AuthError("请先登录")
        headers = self._sign_headers()
        headers["token"] = self.token
        query = {k: v for k, v in (params or {}).items() if v is not None and v != ""}
        form = {k: v for k, v in (data or {}).items() if v is not None and v != ""}
        upper = method.upper()
        # The token must be sent once: in the form for POST, in the query for GET (sending it
        # twice makes endpoints like academicYear answer errorCode 3001 "Token过期").
        if upper == "GET":
            query["token"] = self.token
        else:
            form["token"] = self.token
        r = self.session.request(
            upper,
            BASE_URL + "/zxbReport" + path,
            params=query or None,
            data=form if upper != "GET" else None,
            headers=headers,
            timeout=timeout,
        )
        if r.status_code in (301, 302, 401, 403):
            raise AuthError("登录状态已失效，请重新登录")
        if not r.ok:
            raise ZhixueError(f"请求失败（HTTP {r.status_code}）：{BASE_URL}/zxbReport{path}")
        body = (r.text or "").strip()
        if not body:
            return {}
        try:
            parsed = r.json()
        except ValueError:
            raise ZhixueError(f"接口返回了无法解析的内容：{body[:200]}")
        if isinstance(parsed, dict):
            return parsed
        return {"result": parsed}

    def get_zxb_academic_years(self) -> list[dict[str, Any]]:
        payload = self._zxb_request("POST", "/base/common/academicYear")
        result = payload.get("result")
        if not isinstance(result, list):
            return []
        return [y for y in result if isinstance(y, dict)]

    def get_zxb_page_reports(
        self,
        report_type: str = "exam",
        page_index: int = 1,
        page_size: int = 20,
        actual_position: int = 0,
        start_school_year: str = "",
        end_school_year: str = "",
        subject_code: str = "",
        exam_name: str = "",
    ) -> dict[str, Any]:
        data: dict[str, Any] = {
            "pageIndex": page_index,
            "actualPosition": actual_position,
            "reportType": report_type,
            "pageSize": page_size,
        }
        if start_school_year:
            data["startSchoolYear"] = str(start_school_year)
        if end_school_year:
            data["endSchoolYear"] = str(end_school_year)
        if exam_name:
            data["examName"] = exam_name
        if report_type == "homework" and subject_code:
            data["subjectCode"] = subject_code
        payload = self._zxb_request("POST", "/report/getPageAllExamList", data=data)
        code = payload.get("errorCode")
        if str(code) == "40210":
            return {"examInfoList": [], "hasNextPage": False, "pagination": {"pageIndex": page_index, "actualPosition": actual_position}}
        if code not in (None, 0, "0"):
            msg = payload.get("errorInfo") or payload.get("message") or str(code)
            raise ZhixueError(f"接口返回错误：{msg}（code={code}）", code=code, payload=payload)
        result = payload.get("result")
        if isinstance(result, dict):
            return result
        if isinstance(result, list):
            return {"examInfoList": result, "hasNextPage": False}
        return {}

    def get_zxb_all_reports(
        self,
        report_type: str = "exam",
        subject_code: str = "",
        exam_name: str = "",
        page_size: int = 20,
        max_pages: int = 40,
    ) -> list[dict[str, Any]]:
        """All report rows of a report type across every school year (学情报告 list API)."""
        years: list[dict[str, Any]] = []
        try:
            years = self.get_zxb_academic_years()
        except AuthError:
            raise
        except ZhixueError:
            years = []
        ranges: list[tuple[str, str]] = []
        for year in years:
            begin = str(year.get("beginTime") or "")
            end = str(year.get("endTime") or "")
            if begin and end:
                ranges.append((begin, end))
        if not ranges:
            ranges = [("", "")]
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        for begin, end in ranges:
            page = 1
            actual = 0
            while page <= max_pages:
                result = self.get_zxb_page_reports(
                    report_type, page, page_size, actual, begin, end, subject_code, exam_name
                )
                rows = result.get("examInfoList")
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
                if has_next is False or (has_next is None and len(rows) < page_size):
                    break
                actual += len(rows)
                page += 1
        return items

    def get_zxb_report_main(self, exam_id: str) -> dict[str, Any]:
        """Score report of one exam (papers with userScore + totalScore) from the H5 API."""
        if not exam_id:
            return {}
        payload = self._zxb_request("GET", "/report/exam/getReportMain", params={"examId": exam_id})
        code = payload.get("errorCode")
        if not payload or code in (40201, 1111, "40201", "1111", 40210, "40210"):
            return {}
        if code not in (None, 0, "0"):
            msg = payload.get("errorInfo") or payload.get("message") or str(code)
            raise ZhixueError(f"接口返回错误：{msg}（code={code}）", code=code, payload=payload)
        result = payload.get("result")
        return result if isinstance(result, dict) else {}

    def get_zxb_homework_subjects(self) -> dict[str, Any]:
        """Whether the child supports 练习报告 (homework) and the subject codes to filter by."""
        payload = self._zxb_request("GET", "/report/getSupportHomeworkAndPriSubject")
        result = payload.get("result")
        return result if isinstance(result, dict) else {}

    # ------------------------------------------------------------------ 家长端 作业报告 H5 (htmHwReport)
    def _h5_headers(self, token: str, include_origin_key: bool = False) -> dict[str, str]:
        """Headers used by the parent report H5 (same auth salt as ``_sign_headers``).

        The report gateway picks the parent variant of an endpoint from
        ``sucOriginAppKey: zhixue_parent``; without it ``getExamResultEntrance`` keeps
        returning the legacy 成绩查询 (student) page.  The teacher-side report host
        ``gece.zhixue.com`` does not expect that key.
        """
        if not token:
            raise AuthError("请先登录")
        guid = str(uuid.uuid4())
        timestamp = str(int(time.time() * 1000))
        sig = hashlib.md5((guid + timestamp + AUTH_SALT).encode("utf-8")).hexdigest()
        headers = {
            "User-Agent": "Mozilla/5.0 (Linux; Android 14; wv) AppleWebKit/537.36 Mobile Safari/537.36",
            "Referer": PARENT_REPORT_REFERER,
            "Origin": BASE_URL,
            "token": token,
            "sucUserToken": token,
            "authbizcode": "0001",
            "authguid": guid,
            "authtimestamp": timestamp,
            "authtoken": sig,
        }
        if include_origin_key:
            headers["sucOriginAppKey"] = PARENT_ORIGIN_APP_KEY
        return headers

    def _h5_request(
        self,
        method: str,
        url: str,
        *,
        params: Optional[dict[str, Any]] = None,
        json_body: Optional[dict[str, Any]] = None,
        token: str = "",
        include_origin_key: bool = False,
        timeout: int = 30,
    ) -> dict[str, Any]:
        tok = token or self.token
        headers = self._h5_headers(tok, include_origin_key=include_origin_key)
        query = {k: v for k, v in (params or {}).items() if v is not None and v != ""}
        upper = method.upper()
        body: Optional[dict[str, Any]] = None
        if upper == "GET":
            query["token"] = tok
        else:
            headers["Content-Type"] = "application/json"
            body = {k: v for k, v in (json_body or {}).items() if v is not None and v != ""}
            body.setdefault("token", tok)
        r = self.session.request(
            upper,
            url,
            params=query or None,
            json=body if body is not None else None,
            headers=headers,
            timeout=timeout,
        )
        if r.status_code in (301, 302, 401, 403):
            raise AuthError("登录状态已失效，请重新登录")
        if not r.ok:
            raise ZhixueError(f"请求失败（HTTP {r.status_code}）：{url}")
        text = (r.text or "").strip()
        if not text:
            return {}
        try:
            parsed = r.json()
        except ValueError:
            raise ZhixueError(f"接口返回了无法解析的内容：{text[:200]}")
        if not isinstance(parsed, dict):
            return {"result": parsed}
        code = parsed.get("errorCode", parsed.get("code"))
        if code not in (None, 0, "0", "200", "200000"):
            msg = parsed.get("errorInfo") or parsed.get("info") or parsed.get("message") or str(code)
            if str(code) in ("3001", "3003", "40201", "1111", "0001"):
                raise AuthError(f"登录状态已失效，请重新登录（{msg}）")
            raise ZhixueError(f"接口返回错误：{msg}（code={code}）", code=code, payload=parsed)
        return parsed

    def get_report_user_info(self) -> dict[str, Any]:
        """Current child + school of the parent account for the 作业报告 H5."""
        payload = self._h5_request(
            "GET",
            BASE_URL + "/tfbreportService/api/ist/getUserInfo",
            include_origin_key=True,
        )
        result = payload.get("result")
        return result if isinstance(result, dict) else {}

    def get_parent_report_pkg(self) -> dict[str, Any]:
        """Package entitlement flags (``homeWorkPkgFlag`` / ``examPkgFlag``)."""
        payload = self._h5_request(
            "GET",
            PARENT_REPORT_BASE_URL + "/api-parentReport/report/common/queryUserPkg",
            include_origin_key=True,
        )
        result = payload.get("result")
        return result if isinstance(result, dict) else {}

    def get_report_student_token(self, student_id: str) -> str:
        """Exchange the parent token for the child's report token (gece backend)."""
        payload = self._h5_request(
            "POST",
            GECE_BASE_URL + "/api-school-book/api/platform/wow/getStuTokenById",
            json_body={"token": self.token, "studentId": student_id},
        )
        result = payload.get("result")
        if isinstance(result, dict):
            return str(result.get("token") or "")
        return ""

    def get_homework_report_subjects(
        self, student_id: str, school_id: str, student_token: str = ""
    ) -> list[dict[str, Any]]:
        payload = self._h5_request(
            "GET",
            GECE_BASE_URL + "/api-platform-report/api/platform/wow/getSupportSubject",
            params={"studentId": student_id, "schoolId": school_id},
            token=student_token,
        )
        result = payload.get("result")
        if not isinstance(result, list):
            return []
        return [row for row in result if isinstance(row, dict)]

    def get_homework_report_page(
        self,
        student_id: str,
        school_id: str,
        start_school_year: str = "",
        end_school_year: str = "",
        cur_page: int = 1,
        page_size: int = 20,
        subject_code: str = "",
        home_work_name: str = "",
    ) -> list[dict[str, Any]]:
        """One page of the 学情报告 → 作业报告 list (parent token)."""
        params: dict[str, Any] = {
            "studentId": student_id,
            "schoolId": school_id,
            "homeWorkName": home_work_name,
            "curPage": cur_page,
            "subjectCode": subject_code,
            "pageSize": page_size,
            "startSchoolYear": str(start_school_year or ""),
            "endSchoolYear": str(end_school_year or ""),
        }
        payload = self._h5_request(
            "GET",
            PARENT_REPORT_BASE_URL + "/api-parentReport/migrate/homework/getHomeworkList",
            params=params,
            include_origin_key=True,
        )
        result = payload.get("result")
        if not isinstance(result, list):
            return []
        return [row for row in result if isinstance(row, dict)]

    def get_homework_report_info(
        self, student_id: str, school_id: str, homework_id: str, student_token: str = ""
    ) -> dict[str, Any]:
        """Per-homework 作业报告 overview: mastery rate, submit time, knowledge points."""
        if not homework_id:
            return {}
        payload = self._h5_request(
            "GET",
            GECE_BASE_URL + "/api-platform-report/api/platform/wow/getHomeworkReportInfo",
            params={"studentId": student_id, "schoolId": school_id, "examId": homework_id},
            token=student_token,
        )
        result = payload.get("result")
        return result if isinstance(result, dict) else {}

    def get_homework_report_detail(
        self, student_id: str, school_id: str, homework_id: str, student_token: str = ""
    ) -> dict[str, Any]:
        """Per-homework 作业报告 detail: score, score rate and per-question results."""
        if not homework_id:
            return {}
        payload = self._h5_request(
            "GET",
            GECE_BASE_URL + "/api-platform-report/api/platform/wow/getHomeworkReportDetail",
            params={"studentId": student_id, "schoolId": school_id, "examId": homework_id},
            token=student_token,
        )
        result = payload.get("result")
        return result if isinstance(result, dict) else {}

    def get_ai_composition_topic(
        self, student_id: str, school_id: str, homework_id: str, clazz_id: str = ""
    ) -> dict[str, Any]:
        """AI composition topic info of a composition homework (parent H5 评批一体)."""
        if not homework_id:
            return {}
        payload = self._h5_request(
            "GET",
            PARENT_REPORT_BASE_URL + "/api-parentReport/migrate/homework/getAiCompositionTopic",
            params={
                "studentId": student_id,
                "schoolId": school_id,
                "examId": homework_id,
                "clazzId": clazz_id,
            },
            include_origin_key=True,
        )
        result = payload.get("result")
        return result if isinstance(result, dict) else {}

    def get_cn_composition_report(self, exam_id: str, clazz_id: str, topic_id: str) -> dict[str, Any]:
        """Chinese composition AI report (总评/全文润色/原文点评) for one homework topic."""
        if not exam_id or not topic_id:
            return {}
        payload = self._h5_request(
            "GET",
            PARENT_REPORT_BASE_URL + "/api-parentReport/migrate/homework/findStuReport",
            params={"examId": exam_id, "clazzId": clazz_id, "topicId": topic_id},
            include_origin_key=True,
        )
        result = payload.get("result")
        return result if isinstance(result, dict) else {}

    # ------------------------------------------------------------------ parent H5 modules (AI diagnose / plan / community / messages)
    def _parent_report_get(self, path: str, params: Optional[dict[str, Any]] = None, timeout: int = 20) -> dict[str, Any]:
        """GET one ``api-parentReport`` endpoint with the parent H5 token."""
        payload = self._h5_request(
            "GET",
            PARENT_REPORT_BASE_URL + "/api-parentReport/" + path.lstrip("/"),
            params=params or {},
            include_origin_key=True,
            timeout=timeout,
        )
        return payload if isinstance(payload, dict) else {}

    def get_ai_diagnosis_overview(self, student_id: str, school_id: str, subject_code: str) -> dict[str, Any]:
        payload = self._parent_report_get(
            "aiDiagnose/getRecentReportsBySubject",
            {"studentId": student_id, "schoolId": school_id, "subjectCode": subject_code},
        )
        result = payload.get("result")
        return result if isinstance(result, dict) else {}

    def get_ai_diagnosis_month(self, student_id: str, school_id: str, subject_code: str) -> dict[str, Any]:
        payload = self._parent_report_get(
            "aiDiagnose/getStuErrorQuestionSummaryBySubjectAndMonth",
            {"studentId": student_id, "schoolId": school_id, "subjectCode": subject_code},
        )
        result = payload.get("result")
        return result if isinstance(result, dict) else {}

    def get_ai_diagnosis_semester(self, student_id: str, school_id: str, subject_code: str) -> dict[str, Any]:
        payload = self._parent_report_get(
            "aiDiagnose/getStuErrorQuestionSummaryBySubjectAndSemester",
            {"studentId": student_id, "schoolId": school_id, "subjectCode": subject_code},
        )
        result = payload.get("result")
        return result if isinstance(result, dict) else {}

    def get_ai_plan_weeks(self, student_id: str, school_id: str) -> dict[str, Any]:
        payload = self._parent_report_get(
            "aiplanning/getCurrentStudyYearWeekList",
            {"studentId": student_id, "schoolId": school_id},
        )
        result = payload.get("result")
        return result if isinstance(result, dict) else {}

    def get_ai_plan_state(self, student_id: str, school_id: str, subject_code: str, week: str, term: str) -> dict[str, Any]:
        payload = self._parent_report_get(
            "aiplanning/getLearningSituationChangeState",
            {
                "studentId": student_id,
                "schoolId": school_id,
                "subjectId": subject_code,
                "natureWeek": week,
                "term": term,
            },
        )
        result = payload.get("result")
        return result if isinstance(result, dict) else {}

    def get_ai_plan_chapters(self, student_id: str, school_id: str, subject_code: str, week: str, term: str) -> list[dict[str, Any]]:
        payload = self._parent_report_get(
            "aiplanning/getSectionDimensionAndSavePlanContent",
            {
                "studentId": student_id,
                "schoolId": school_id,
                "subjectId": subject_code,
                "natureWeek": week,
                "term": term,
            },
        )
        result = payload.get("result")
        if not isinstance(result, list):
            return []
        return [row for row in result if isinstance(row, dict)]

    def get_community_feed(self, page: int = 1, page_size: int = 10) -> list[dict[str, Any]]:
        payload = self._raw_json(
            "GET",
            BASE_URL + "/container/app/sns/getHomeRCMD",
            params={"pageIndex": page, "pageSize": page_size},
            timeout=20,
        )
        if isinstance(payload, dict):
            result = payload.get("result")
            if isinstance(result, list):
                return [row for row in result if isinstance(row, dict)]
        return []

    def get_message_has_new(self) -> list[dict[str, Any]]:
        payload = self._raw_json("GET", BASE_URL + "/container/app/common/getMyHasNewMessages", timeout=20)
        result = payload.get("result") if isinstance(payload, dict) else None
        return [row for row in result if isinstance(row, dict)] if isinstance(result, list) else []

    def get_notice_messages(self) -> list[dict[str, Any]]:
        payload = self._raw_json("GET", BASE_URL + "/container/app/common/getMyNoticeMessageAll", timeout=20)
        result = payload.get("result") if isinstance(payload, dict) else None
        return [row for row in result if isinstance(row, dict)] if isinstance(result, list) else []

    def get_activity_messages(self, page: int = 1, page_size: int = 20) -> list[dict[str, Any]]:
        payload = self._raw_json(
            "GET",
            BASE_URL + "/container/app/common/getMyActivityMessagePager",
            params={"pageIndex": page, "pageSize": page_size},
            timeout=20,
        )
        result = payload.get("result") if isinstance(payload, dict) else None
        if isinstance(result, dict):
            result = result.get("list") or result.get("records") or result.get("items") or []
        return [row for row in result if isinstance(row, dict)] if isinstance(result, list) else []

    def get_sns_messages(self, page: int = 1, page_size: int = 20) -> list[dict[str, Any]]:
        payload = self._raw_json(
            "GET",
            BASE_URL + "/container/app/sns/getMyMsg",
            params={"pageIndex": page, "pageSize": page_size},
            timeout=20,
        )
        result = payload.get("result") if isinstance(payload, dict) else None
        if isinstance(result, dict):
            result = result.get("list") or result.get("records") or result.get("items") or []
        return [row for row in result if isinstance(row, dict)] if isinstance(result, list) else []

    def get_bind_users(self) -> list[dict[str, Any]]:
        payload = self._raw_json("GET", BASE_URL + "/container/app/center/getBindUsers", timeout=20)
        result = payload.get("result") if isinstance(payload, dict) else None
        return [row for row in result if isinstance(row, dict)] if isinstance(result, list) else []

    def get_vip_status(self, student_id: str, school_id: str) -> dict[str, Any]:
        payload = self._parent_report_get(
            "pkgManage/queryUserVipStatus",
            {"studentId": student_id, "schoolId": school_id},
        )
        result = payload.get("result")
        return result if isinstance(result, dict) else {}

    def _parent_errorbook_get(self, path: str, params: Optional[dict[str, Any]] = None, timeout: int = 20) -> dict[str, Any]:
        """GET one ``api-parentErrorBook`` endpoint with the parent H5 token."""
        payload = self._h5_request(
            "GET",
            PARENT_REPORT_BASE_URL + "/api-parentErrorBook/" + path.lstrip("/"),
            params=params or {},
            include_origin_key=True,
            timeout=timeout,
        )
        return payload if isinstance(payload, dict) else {}

    def get_phase_report(self, subject_code: str, student_id: str, school_id: str) -> dict[str, Any]:
        """学情报告 → 阶段成效报告 overview for one subject."""
        payload = self._parent_report_get(
            "report/phasePractice/getReport",
            {"subjectCode": subject_code, "studentId": student_id, "schoolId": school_id},
        )
        result = payload.get("result")
        return result if isinstance(result, dict) else {}

    def get_photo_correct_auth(self) -> list[dict[str, Any]]:
        """Available photo-correct record sources (作业任意批改 / AI 错题本)."""
        payload = self._parent_errorbook_get("any-homework-review/getPhotoCorrectAuth")
        result = payload.get("result")
        if not isinstance(result, list):
            return []
        return [row for row in result if isinstance(row, dict)]

    def get_parent_academic_years(self) -> list[dict[str, Any]]:
        """Academic years exposed to the parent H5 report pages."""
        payload = self._h5_request(
            "GET",
            PARENT_REPORT_BASE_URL + "/zxbReport/base/common/academicYear",
            include_origin_key=True,
            timeout=20,
        )
        result = payload.get("result")
        if not isinstance(result, list):
            return []
        return [row for row in result if isinstance(row, dict)]

    def get_ai_correct_records(
        self,
        student_id: str,
        subject_code: str,
        cur_page: int = 1,
        page_size: int = 20,
        begin_ms: str = "",
        end_ms: str = "",
    ) -> list[dict[str, Any]]:
        """AI 错题本 / 拍批记录 list (photoCorrectReport)."""
        payload = self._parent_report_get(
            "photoCorrectReport/getHomeworkList",
            {
                "studentId": student_id,
                "subjectCode": subject_code,
                "curPage": cur_page,
                "pageSize": page_size,
                "startSchoolYear": begin_ms,
                "endSchoolYear": end_ms,
            },
        )
        result = payload.get("result")
        if not isinstance(result, list):
            return []
        return [row for row in result if isinstance(row, dict)]

    def get_any_correct_records(
        self,
        student_id: str,
        subject_code: str,
        source_type: str,
        page: int = 1,
        page_size: int = 20,
        begin_sec: int = 0,
        end_sec: int = 0,
    ) -> dict[str, Any]:
        """任意批改 task list (any-homework-review/tasks/listTasks)."""
        payload = self._parent_errorbook_get(
            "any-homework-review/tasks/listTasks",
            {
                "studentId": student_id,
                "subjectCode": subject_code,
                "sourceType": source_type,
                "pageIndex": page,
                "pageSize": page_size,
                "beginTime": begin_sec,
                "endTime": end_sec,
            },
        )
        result = payload.get("result")
        return result if isinstance(result, dict) else {}

    def get_photo_history(self, student_id: str, page_index: int = 1, page_size: int = 10) -> list[dict[str, Any]]:
        """历史报告 list (photoCorrect/getStuHomeworkList, POST JSON)."""
        payload = self._h5_request(
            "POST",
            PARENT_REPORT_BASE_URL + "/api-parentReport/photoCorrect/getStuHomeworkList",
            json_body={"studentId": student_id, "pageIndex": page_index, "pageSize": page_size},
            include_origin_key=True,
            timeout=20,
        )
        result = payload.get("result")
        if isinstance(result, list):
            return [row for row in result if isinstance(row, dict)]
        return []

    def get_vocabulary_report(self, student_id: str, school_id: str) -> dict[str, Any]:
        """英语词汇精准练 report list."""
        payload = self._parent_report_get(
            "vocabulary/report/vocabularyPrecisionPracticeList",
            {"studentId": student_id, "schoolId": school_id},
            timeout=25,
        )
        result = payload.get("result")
        return result if isinstance(result, dict) else {}

    # ------------------------------------------------------------------ homework H5 endpoints (mhw.zhixue.com)
    def _mobile_headers(self) -> dict[str, str]:
        if not self.token:
            raise AuthError("请先登录")
        headers = dict(MOBILE_APP_HEADERS)
        headers["sucUserToken"] = self.token
        return headers

    @staticmethod
    def _mobile_unwrap(r: requests.Response, path: str) -> dict[str, Any]:
        if r.status_code in (301, 302, 401, 403):
            raise AuthError("登录状态已失效，请重新登录")
        if not r.ok:
            raise ZhixueError(f"作业接口请求失败（HTTP {r.status_code}）：{path}")
        body = r.text.strip()
        if not body:
            raise ZhixueError(f"作业接口返回空响应：{path}")
        if not body.startswith("{"):
            raise AuthError("登录状态已失效，请重新登录")
        try:
            payload = r.json()
        except ValueError:
            raise ZhixueError(f"作业接口返回了无法解析的内容：{body[:200]}")
        if not isinstance(payload, dict):
            raise ZhixueError(f"作业接口返回格式异常：{str(payload)[:200]}")
        code = payload.get("code", payload.get("errorCode"))
        if code is not None and str(code).lower() not in ("200", "0", "000000", "0000", "none", ""):
            msg = payload.get("info") or payload.get("message") or payload.get("errorInfo") or str(code)
            raise ZhixueError(f"作业接口返回错误：{msg}（code={code}）", code=code, payload=payload)
        result = payload.get("result")
        if isinstance(result, dict):
            return result
        if result is None:
            return payload
        return {"_value": result, "_payload": payload}

    def _mobile_get(self, path: str, params: Optional[dict[str, Any]] = None, timeout: int = 30) -> dict[str, Any]:
        query = {k: v for k, v in (params or {}).items() if v is not None}
        query["token"] = self.token
        r = self.session.get(MOBILE_BASE_URL + path, params=query, headers=self._mobile_headers(), timeout=timeout)
        return self._mobile_unwrap(r, path)

    def _mobile_post(self, path: str, params: dict[str, Any], timeout: int = 45) -> dict[str, Any]:
        headers = self._mobile_headers()
        headers.update({"Authorization": self.token, "Content-Type": "application/json"})
        body = {
            "base": {"appId": "APP", "extend": {}, "packageName": "", "sysType": "", "sysVersion": "", "udid": ""},
            "params": params,
        }
        r = self.session.post(
            MOBILE_BASE_URL + path,
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers=headers,
            timeout=timeout,
        )
        return self._mobile_unwrap(r, path)

    def mobile_homework_subjects(self) -> list[dict[str, Any]]:
        result = self._mobile_post("/hw/answer/homework/subjects", {})
        rows = result.get("_value") if "_value" in result else result.get("result")
        return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []

    def mobile_homework_page(
        self,
        complete_status: int = 0,
        subject_code: str = "-1",
        page_index: int = 1,
        page_size: int = 20,
        create_time: Optional[int] = None,
    ) -> dict[str, Any]:
        """Homework list page (``getStudentHomeWorkList``) from the app."""
        return self._mobile_get(
            "/homework_middle_service/stuapp/getStudentHomeWorkList",
            {
                "completeStatus": complete_status,
                "createTime": int(create_time if create_time is not None else time.time() * 1000),
                "pageIndex": page_index,
                "pageSize": page_size,
                "subjectCode": subject_code,
            },
        )

    def mobile_homework_report_summary(self, params: dict[str, Any]) -> dict[str, Any]:
        """Homework 学情报告总览: score, class averages, per-question result grid."""
        return self._mobile_post("/hwreport/student/studentReport", params, timeout=45)

    def mobile_homework_report_detail(self, params: dict[str, Any]) -> dict[str, Any]:
        """Homework 学情报告明细: per-question answers, scores and corrections."""
        return self._mobile_post("/hwreport/question/getStuReportDetail", params, timeout=45)
