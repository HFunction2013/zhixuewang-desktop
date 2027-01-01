"""Parent H5 作业报告 (学情报告 → 作业报告) list / report / detail flows."""

import json
import urllib.request

import pytest

from zhixue_scores.server import start_server
from zhixue_scores.service import ZhixueService


PARENT_USER = {
    "name": "parent",
    "role": "parent",
    "children": [
        {"userId": "stu8", "userName": "韩赋", "schoolId": "school1", "schoolName": "英华学校", "currentChild": True},
    ],
}


class ParentHomeworkClient:
    """Fake client speaking the modern parent H5 report API."""

    def __init__(self):
        self.token = "ptok"
        self.user_id = "parent1"
        self.list_calls = []

    def get_report_user_info(self):
        return {
            "childrenDTOS": [
                {"userId": "stu8", "userName": "韩赋", "currentChild": True},
                {"userId": "stu7", "userName": "韩赋", "currentChild": False},
            ],
            "schoolId": "school1",
            "schoolName": "英华学校",
            "userId": "parent1",
        }

    def get_parent_report_pkg(self):
        return {"examPkgFlag": True, "homeWorkPkgFlag": True}

    def get_report_student_token(self, student_id):
        return "stoken-" + student_id

    def get_homework_report_subjects(self, student_id, school_id, student_token=""):
        return [{"code": "05", "name": "物理"}, {"code": "02", "name": "数学"}]

    def get_zxb_academic_years(self):
        return [{"name": "2026-2027", "beginTime": "1786636800000", "endTime": "1801756799000"}]

    def get_homework_report_page(self, student_id, school_id, start_school_year="", end_school_year="",
                                 cur_page=1, page_size=20, subject_code="", home_work_name=""):
        self.list_calls.append((student_id, school_id, start_school_year, end_school_year, cur_page))
        if cur_page != 1:
            return []
        return [
            {
                "homeworkId": "hw-phy", "homeworkName": "【第18周】八年级物理晚练--【周三】12月30日",
                "generateTime": "2026-12-30", "subjectCode": "05", "hwType": 102, "typeName": "作业",
            },
            {
                "homeworkId": "hw-math", "homeworkName": "八年级晚练1229",
                "generateTime": "2026-12-29", "subjectCode": "02", "hwType": 102, "typeName": "作业",
            },
        ]

    def get_homework_report_info(self, student_id, school_id, homework_id, student_token=""):
        return {
            "title": "【第18周】八年级物理晚练--【周三】12月30日",
            "myMasterRate": "90.5",
            "submitTime": "12-30 21:55",
            "avgMasterRate": "80.0",
            "maxMasterRate": "100.0",
            "description": "同学们要认真作答",
            "knowledgePointDetailList": [
                {"knowledgePointName": "声音的产生", "knowledgePointMasterRate": "100"},
                {"knowledgePointName": "音调与频率的关系", "knowledgePointMasterRate": "80"},
            ],
        }

    def get_homework_report_detail(self, student_id, school_id, homework_id, student_token=""):
        return {
            "score": 19.0,
            "scoreRate": 90.5,
            "userHomeworkTopicDetailList": [
                {
                    "questionId": "q1", "topicNo": "1", "myAnswer": "振动;音调;不是",
                    "studentScore": 3.0, "standardScore": 3.0, "correctStatus": 2,
                    "topicDTO": {
                        "categoryName": "填空题", "answer": "振动,音调,不是",
                        "topicAnalysis": "<p>解析1</p>", "knowledgeNameList": ["声音的产生"],
                    },
                },
                {
                    "questionId": "q2", "topicNo": "2", "myAnswer": "快",
                    "studentScore": 7.0, "standardScore": 9.0, "correctStatus": 3,
                    "topicDTO": {"categoryName": "实验探究题", "topicAnalysis": "<p>解析2</p>"},
                },
            ],
            "answerSheetImageList": [],
        }


def make_parent_service(tmp_path):
    service = ZhixueService(tmp_path)
    service.client = ParentHomeworkClient()
    service.user = PARENT_USER
    return service


def test_homework_list_prefers_parent_report_and_maps_subjects(tmp_path):
    service = make_parent_service(tmp_path)
    res = service.get_homeworks()
    assert res["source"] == "parent_report"
    items = res["items"]
    assert [it["id"] for it in items] == ["hw-phy", "hw-math"]
    first = items[0]
    assert first["name"] == "【第18周】八年级物理晚练--【周三】12月30日"
    assert first["subject"] == "物理"
    assert first["typeName"] == "作业"
    assert first["date"] == "2026-12-30"
    assert first["source"] == "parent_report"
    assert first["score"] is None and first["standardScore"] is None
    assert items[1]["subject"] == "数学"


def test_parent_homework_report_and_detail(tmp_path):
    service = make_parent_service(tmp_path)
    service.get_homeworks()
    report = service.get_study_report("hw-phy", "homework")
    assert report["source"] == "parent_report"
    assert report["title"] == "【第18周】八年级物理晚练--【周三】12月30日"
    assert report["subject"] == "物理"
    assert report["masteryRate"] == 90.5
    assert report["total"]["score"] == 19.0
    assert report["total"]["standardScore"] == 12.0  # topic scores sum (3 + 9)
    assert report["total"]["rate"] == 90.5
    assert report["description"] == "同学们要认真作答"
    assert report["stats"]["submittedTime"] == "12-30 21:55"
    assert report["stats"]["avgMasterRate"] == 80.0
    assert report["stats"]["maxMasterRate"] == 100.0
    assert [kp["name"] for kp in report["knowledgePoints"]] == ["声音的产生", "音调与频率的关系"]
    assert report["knowledgePoints"][1]["rate"] == 80.0
    assert [g["categoryName"] for g in report["groups"]] == ["填空题", "实验探究题"]
    assert report["questionCount"] == 2
    assert report["correctCount"] == 1 and report["halfCount"] == 1
    assert report["wrongCount"] == 0 and report["ungradedCount"] == 0
    assert report["isPubAnswerResult"] is True

    detail = service.get_homework_detail("hw-phy", force=True)
    assert len(detail["topics"]) == 2
    first = detail["topics"][0]
    assert first["title"] == "1" and first["group"] == "填空题"
    assert first["studentAnswer"] == "振动;音调;不是"
    assert first["resultType"] == 2 and first["resultName"] == "正确"
    assert first["score"] == 3.0 and first["standardScore"] == 3.0
    assert "<p>解析1</p>" in first["analysisHtml"]
    assert detail["description"] == "同学们要认真作答"
    assert detail["isPubAnswerResult"] is True


def test_parent_homework_report_falls_back_to_old_list_when_empty(tmp_path):
    class EmptyParentClient(ParentHomeworkClient):
        def get_homework_report_page(self, *args, **kwargs):
            return []

        def get_zxb_all_reports(self, report_type):
            return [
                {
                    "examId": "old1", "examName": "旧限时练习", "isHomeWork": True,
                    "score": 80, "fullScore": 100, "examCreateDateTime": 1791000000000,
                    "subjectScores": [{"subjectCode": "02", "subjectName": "数学", "score": 80}],
                }
            ]

        def get_all_reports(self, *args, **kwargs):
            return []

        def mobile_homework_page(self, *args, **kwargs):
            return {"list": []}

    service = ZhixueService(tmp_path)
    service.client = EmptyParentClient()
    service.user = PARENT_USER
    res = service.get_homeworks()
    assert res["source"] != "parent_report"
    assert [it["id"] for it in res["items"]] == ["old1"]


@pytest.fixture()
def parent_server(tmp_path):
    service = make_parent_service(tmp_path)
    server, port = start_server(service, 0)
    yield f"http://127.0.0.1:{port}"
    server.shutdown()


def get_json(url):
    with urllib.request.urlopen(url, timeout=10) as resp:
        return json.loads(resp.read().decode("utf-8"))


def test_parent_homework_endpoints_through_server(parent_server):
    homeworks = get_json(parent_server + "/api/homeworks")["data"]
    assert homeworks["source"] == "parent_report"
    assert homeworks["items"][0]["name"] == "【第18周】八年级物理晚练--【周三】12月30日"

    report = get_json(parent_server + "/api/study-report?examId=hw-phy&reportType=homework")["data"]
    assert report["masteryRate"] == 90.5
    assert report["knowledgePoints"][0]["name"] == "声音的产生"

    detail = get_json(parent_server + "/api/homework-detail?examId=hw-phy")["data"]
    assert detail["topics"][0]["title"] == "1"
