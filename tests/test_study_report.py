"""Study report / paper flows through the local HTTP server (mobile protocol data)."""

import json
import urllib.request

import pytest

from zhixue_scores.server import start_server
from test_service import FakeClient, make_service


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


def test_study_report_endpoint_for_exam(running_server):
    service, base = running_server
    service.get_exams()
    res = get_json(base + "/api/study-report?examId=e2&reportType=exam")
    assert res["ok"] is True
    report = res["data"]
    assert report["total"]["score"] == 238 and report["total"]["standardScore"] == 270
    subjects = {s["subject"]: s for s in report["subjects"]}
    assert subjects["语文"]["standardScore"] == 120
    assert subjects["语文"]["avgScore"] == 100.5
    assert subjects["数学"]["rate"] == 86.7


def test_study_paper_endpoint_returns_points_topics_and_trend(running_server):
    service, base = running_server
    service.get_exams()
    res = get_json(base + "/api/study-paper?examId=e2&paperId=p21")
    assert res["ok"] is True
    data = res["data"]
    assert data["score"] == 108.0 and data["standardScore"] == 120.0
    assert [t["title"] for t in data["topics"]] == ["1", "2"]
    assert data["topics"][1]["standardAnswer"] == "B"
    assert [it["name"] for it in data["points"]["items"]] == ["病句", "文言文"]
    assert data["trend"]["name"] == "语文"
    assert any(p["id"] == "e2" for p in data["trend"]["points"])


def test_paper_endpoint_returns_topic_scores(running_server):
    _service, base = running_server
    res = get_json(base + "/api/paper?examId=e2&paperId=p22")
    assert res["ok"] is True
    data = res["data"]
    assert data["score"] == 130.0 and data["standardScore"] == 150.0
    assert data["topics"][0]["score"] == 130.0 and data["topics"][0]["standardScore"] == 150.0


def test_homework_report_and_detail_endpoints(running_server):
    service, base = running_server
    service.get_homeworks()
    report = get_json(base + "/api/study-report?examId=h1&reportType=homework")["data"]
    assert report["reportType"] == "homework" and report["groups"]
    assert report["total"]["score"] == 90
    assert report["correctCount"] == 1 and report["wrongCount"] == 1

    detail = get_json(base + "/api/homework-detail?examId=h1")["data"]
    assert detail["topics"][0]["title"] == "1"
    assert detail["topics"][0]["studentAnswer"] == "A"
    assert detail["topics"][0]["comments"][0]["text"] == "注意审题"


def test_homework_report_falls_back_without_h5_ids(tmp_path):
    class NoH5Client(FakeClient):
        def mobile_homework_page(self, *args, **kwargs):
            return {"list": []}

    service = make_service(tmp_path, NoH5Client())
    service.get_homeworks()
    report = service.get_study_report("h1", "homework")
    assert report["subjects"] and report["total"]["standardScore"] == 100


def test_auth_error_maps_to_401(tmp_path):
    client = FakeClient()
    service = make_service(tmp_path, client)
    server, port = start_server(service, 0)
    try:
        client.auth_error = True
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/exams")
        with pytest.raises(urllib.error.HTTPError) as info:
            urllib.request.urlopen(req, timeout=10)
        assert info.value.code == 401
        body = json.loads(info.value.read().decode("utf-8"))
        assert body["auth"] is True and body["ok"] is False
    finally:
        server.shutdown()
