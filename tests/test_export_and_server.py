import io
import json
import urllib.request

import pytest
from openpyxl import load_workbook

from zhixue_scores.exporter import export_csv, export_xlsx
from zhixue_scores.server import start_server
from test_service import make_service

EXAMS = [
    {
        "id": "e1",
        "name": "期中考试",
        "date": "2026-11-02 10:00",
        "timestamp": 1790000000000,
        "score": 238,
        "standardScore": 270,
        "rate": 88.1,
        "classRank": 5,
        "gradeRank": 30,
        "subjects": [
            {"subject": "语文", "score": 108, "standardScore": 120, "rate": 90.0, "classRank": 3},
            {"subject": "数学", "score": 130, "standardScore": 150, "rate": 86.7, "classRank": 9},
        ],
    }
]
HOMEWORKS = [
    {
        "id": "h1",
        "name": "数学作业 3",
        "date": "2026-11-05 18:00",
        "subject": "数学",
        "typeName": "自由出题",
        "score": 90,
        "standardScore": 100,
        "rate": 90.0,
        "subjects": [{"subject": "数学", "score": 90, "standardScore": 100, "rate": 90.0}],
    }
]


def test_export_xlsx_contains_expected_sheets_and_values():
    data = export_xlsx(EXAMS, HOMEWORKS)
    wb = load_workbook(io.BytesIO(data))
    assert wb.sheetnames == ["考试各科成绩", "作业成绩", "考试总分"]
    scores = wb["考试各科成绩"]
    rows = list(scores.iter_rows(values_only=True))
    assert rows[0][0] == "考试名称"
    assert rows[1][:6] == ("期中考试", "2026-11-02 10:00", "总分", 238, 270, "88.1%")
    assert rows[2][2:6] == ("语文", 108, 120, "90.0%")
    hw = wb["作业成绩"]
    assert list(hw.iter_rows(values_only=True))[1][0] == "数学作业 3"


def test_export_csv_has_bom_and_rows():
    data = export_csv("exams", EXAMS, HOMEWORKS)
    assert data.startswith(b"\xef\xbb\xbf")
    text = data.decode("utf-8-sig")
    lines = text.strip().splitlines()
    assert lines[0].startswith("考试名称,")
    assert any("期中考试" in line and "数学" in line for line in lines)


@pytest.fixture()
def running_server(tmp_path):
    service = make_service(tmp_path)
    server, port = start_server(service, 0)
    yield service, f"http://127.0.0.1:{port}"
    server.shutdown()


def get_json(url, method="GET", payload=None):
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=10) as resp:
        return json.loads(resp.read().decode("utf-8"))


def test_server_status_and_static(running_server):
    _service, base = running_server
    status = get_json(base + "/api/status")
    assert status["ok"] is True
    assert status["data"]["loggedIn"] is True
    assert status["data"]["user"]["name"] == "测试同学"
    with urllib.request.urlopen(base + "/", timeout=10) as resp:
        html = resp.read().decode("utf-8")
    assert "智学网成绩助手" in html


def test_server_exam_trends_and_export(running_server):
    _service, base = running_server
    exams = get_json(base + "/api/exams")
    assert exams["ok"] is True
    assert exams["data"]["items"][0]["score"] == 238
    trends = get_json(base + "/api/trends")
    assert trends["data"]["exams"][-1]["score"] == 238

    result = get_json(base + "/api/export", method="POST", payload={"kind": "all", "format": "xlsx"})
    assert result["ok"] is True
    path = result["data"]["path"]
    assert path.endswith(".xlsx")
    with open(path, "rb") as fh:
        assert fh.read(2) == b"PK"

    csv_result = get_json(base + "/api/export", method="POST", payload={"kind": "homeworks", "format": "csv"})
    assert csv_result["ok"] is True
    with open(csv_result["data"]["path"], "rb") as fh:
        assert "数学作业 3" in fh.read().decode("utf-8-sig")

def test_server_login_captcha_and_password_flow(running_server, monkeypatch):
    import urllib.error

    import zhixue_scores.service as service_mod
    from test_service import StubClient

    service, base = running_server
    StubClient.created = []
    monkeypatch.setattr(service_mod, "ZhixueClient", StubClient)
    service.logout()

    captcha = get_json(
        base + "/api/login/captcha", method="POST", payload={"username": "13800000000", "password": "secret"}
    )
    assert captcha["ok"] is True
    assert captcha["data"]["captchaId"] == "cid-1"
    assert captcha["data"]["image"].startswith("data:image/jpeg;base64,")

    try:
        get_json(base + "/api/login/password", method="POST", payload={"username": "13800000000", "password": "secret"})
        raise AssertionError("expected 502")
    except urllib.error.HTTPError as exc:
        body = json.loads(exc.read().decode("utf-8"))
        assert exc.code == 502 and "图形验证码" in body["error"]

    try:
        get_json(
            base + "/api/login/password",
            method="POST",
            payload={"username": "13800000000", "password": "secret", "captchaId": "cid-1", "captchaCode": "zzzz"},
        )
        raise AssertionError("expected 502")
    except urllib.error.HTTPError as exc:
        body = json.loads(exc.read().decode("utf-8"))
        assert exc.code == 502 and "图形验证码错误" in body["error"]
    assert service.status()["loggedIn"] is False

    ok = get_json(
        base + "/api/login/password",
        method="POST",
        payload={"username": "13800000000", "password": "secret", "captchaId": "cid-1", "captchaCode": "ab12"},
    )
    assert ok["ok"] is True and ok["data"]["user"]["name"] == "小明"
    assert service.status()["loggedIn"] is True
    html = urllib.request.urlopen(base + "/", timeout=10).read().decode("utf-8")
    assert 'id="loginCaptchaImg"' in html and 'id="loginCaptcha"' in html


def test_server_switch_child(running_server):
    service, base = running_server
    service.user = {
        "role": "parent", "name": "小明", "username": "tester", "school": "测试中学",
        "gradeName": "初中", "className": "初三(1)班", "childId": "s1", "studentId": "",
        "children": [
            {"id": "s1", "name": "小明", "className": "初三(1)班", "gradeName": "初中", "school": "测试中学"},
            {"id": "s2", "name": "小红", "className": "高一(2)班", "gradeName": "高中", "school": "测试中学"},
        ],
    }
    switched = []
    service.client.switch_child = lambda child_id, wait_timeout=12.0: switched.append(child_id) or {"curChildId": child_id}
    res = get_json(base + "/api/child", method="POST", payload={"childId": "s2"})
    assert res["ok"] is True
    assert switched == ["s2"]
    assert res["data"]["user"]["childId"] == "s2" and res["data"]["user"]["name"] == "小红"
    assert service.user["className"] == "高一(2)班"
    try:
        get_json(base + "/api/child", method="POST", payload={"childId": ""})
        raise AssertionError("expected 400")
    except urllib.error.HTTPError as exc:
        body = json.loads(exc.read().decode("utf-8"))
        assert exc.code == 400 and "childId" in body["error"]
    html = urllib.request.urlopen(base + "/", timeout=10).read().decode("utf-8")
    assert 'id="childSelect"' in html
