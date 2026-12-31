import json
import urllib.request

import pytest

from zhixue_scores.api_client import ZhixueError
from zhixue_scores.server import start_server
from zhixue_scores.service import (
    normalize_diagnosis,
    normalize_level_trend,
    normalize_points,
    normalize_study_topics,
    ZhixueService,
)
from test_service import FakeClient, make_service


def test_normalize_diagnosis_maps_rank_fields_and_tag():
    data = normalize_diagnosis(
        {
            "chartName": "发挥水平学科诊断",
            "tips": "tip",
            "subTips": "sub",
            "list": [{"subjectCode": "05", "subjectName": "物理", "myRank": 16.7, "avgRank": 50.0, "rationalRank": 16.7,
                      "tag": {"code": "3", "name": "很赞"}}],
        }
    )
    assert data["title"] == "发挥水平学科诊断"
    assert data["tips"] == "tip" and data["subTips"] == "sub"
    row = data["items"][0]
    assert row["subject"] == "物理"
    assert row["myRank"] == 16.7 and row["avgRank"] == 50.0
    assert row["tag"] == {"code": "3", "name": "很赞"}


def test_normalize_points_maps_mastery_and_weight():
    data = normalize_points(
        {
            "title": "本次学情诊断",
            "tip": "掌握情况较好",
            "columnNames": {"firstColumnName": "知识点", "secondColumnName": "知识点权重", "thirdColumnName": "我的掌握程度"},
            "dataList": [{"name": "勾股数", "score": "0.13", "myScoreAbility": 100.0, "color": {"name": "blue"}}],
        }
    )
    assert data["columns"]["name"] == "知识点"
    assert data["items"][0] == {"name": "勾股数", "weight": 0.13, "mastery": 100.0, "color": "blue"}


def test_normalize_level_trend_groups_and_points():
    data = normalize_level_trend(
        {
            "chartName": "近五次成绩变化",
            "levelList": [{"name": "A等", "lowBound": 85, "upperBound": 100}],
            "list": [
                {
                    "title": "本次整体学情等级为A等",
                    "tag": {"code": "clazz", "name": "班级"},
                    "dataList": [{"id": "e1", "name": "期中", "dateDisp": "10.18", "dateTime": 1790000000000,
                                  "level": "A等", "improveBar": {"levelScale": "A等", "offset": 9, "tag": {"code": "steady", "name": "相对稳定"}}}],
                }
            ],
        }
    )
    assert data["levels"][0]["name"] == "A等"
    group = data["groups"][0]
    assert group["groupName"] == "班级"
    point = group["points"][0]
    assert point["date"] == "10.18" and point["level"] == "A等" and point["trendTag"] == "相对稳定"


def test_normalize_study_topics_merges_sheet_and_analysis():
    sheet = {
        "sheetDatas": json.dumps(
            {
                "userAnswerRecordDTO": {
                    "answerRecordDetails": [
                        {"dispTitle": "1", "topicNumber": "1", "score": "3.0", "standardScore": "3.0", "isCorrect": "True", "answer": "C", "answerType": "s01Text"},
                        {"dispTitle": "2", "topicNumber": "2", "score": "0.0", "standardScore": "3.0", "isCorrect": "False", "answer": "A", "answerType": "s01Text"},
                    ]
                }
            }
        )
    }
    analysis = {
        "typeTopicAnalysis": [
            {
                "topicType": "单选题",
                "topicAnalysisDTOs": [
                    {"dispTitle": "1", "topicNumber": 1, "score": 3.0, "standardScore": 3.0, "isCorrect": True, "userAnswer": "C",
                     "standardAnswer": "C", "answerType": "s01Text", "analysisHtml": "<p>解析</p>",
                     "relatedKnowledgeGroups": [{"relatedKnowledges": [{"name": "勾股数"}, {"name": "其他"}]}]},
                    {"dispTitle": "2", "topicNumber": 2, "score": 0.0, "standardScore": 3.0, "isCorrect": False, "userAnswer": "A",
                     "standardAnswer": "B", "answerType": "s01Text", "analysisHtml": "学校没有制作解析，无法查看",
                     "relatedKnowledgeGroups": []},
                ],
            }
        ]
    }
    topics = normalize_study_topics(sheet, analysis)
    assert len(topics) == 2
    first, second = topics
    assert first["title"] == "1" and first["group"] == "单选题"
    assert first["standardAnswer"] == "C" and first["userAnswer"] == "C"
    assert first["knowledge"] == ["勾股数"]
    assert first["isCorrect"] is True
    assert second["standardAnswer"] == "B" and second["isCorrect"] is False
    assert second["knowledge"] == []


def test_normalize_study_topics_falls_back_to_sheet_without_analysis():
    sheet = {
        "sheetDatas": json.dumps(
            {"userAnswerRecordDTO": {"answerRecordDetails": [{"dispTitle": "7", "score": 2, "standardScore": 4, "isCorrect": "False", "answer": "D"}]}}
        )
    }
    topics = normalize_study_topics(sheet, {})
    assert len(topics) == 1
    assert topics[0]["title"] == "7" and topics[0]["userAnswer"] == "D"
    assert topics[0]["isCorrect"] is False


def test_study_report_aggregates_subjects_diagnosis_and_trend(tmp_path):
    service = make_service(tmp_path)
    report = service.get_study_report("e2", "exam")
    assert report["title"] == "学情报告" or report["examId"] == "e2"
    assert report["total"]["score"] == 238
    assert report["total"]["rate"] == 88.1
    math = next(s for s in report["subjects"] if s["subject"] == "数学")
    assert math["tag"] == {"code": "3", "name": "很赞"}
    assert math["myRank"] == 16.7
    assert report["diagnosis"]["tips"] == "数学发挥不错"
    assert report["trend"]["groups"][0]["groupName"] == "班级"


def test_study_paper_returns_topics_points_and_images(tmp_path):
    service = make_service(tmp_path)
    paper = service.get_study_paper("e2", "p21")
    assert paper["score"] == 108
    assert paper["sheetImages"] == ["https://example.com/1.jpg"]
    assert len(paper["topics"]) == 2
    assert paper["topics"][0]["standardAnswer"] == "C"
    assert paper["points"]["items"][0]["name"] == "勾股数"
    assert paper["trend"]["groups"] == []


def test_homework_list_falls_back_to_legacy_when_zxb_report_fails(tmp_path):
    service = make_service(tmp_path)

    class ParentClient(FakeClient):
        def get_all_reports(self, report_type, page_size=20, max_pages=40):
            if report_type == "homework":
                raise ZhixueError("未获取到考试数据", code="40210")
            return super().get_all_reports(report_type, page_size, max_pages)

        def legacy_homework_page(self, page_index=1, page_size=10, subject_code=""):
            return {
                "examList": [
                    {"examId": "h9", "examName": "物理作业 2", "subjectName": "物理", "score": 80,
                     "standardScore": 100, "createTime": 1790000000},
                ],
                "hasNextPage": False,
            }

        def get_report_main(self, exam_id):
            return {"paperList": [{"paperId": "ph9", "subjectName": "物理", "subjectCode": "05", "userScore": 80, "standardScore": 100}]}

    service.client = ParentClient()
    result = service.get_homeworks()
    assert result["source"] == "legacy"
    assert [it["id"] for it in result["items"]] == ["h9"]
    assert result["items"][0]["score"] == 80


@pytest.fixture()
def study_server(tmp_path):
    service = make_service(tmp_path)
    server, port = start_server(service, 0)
    yield f"http://127.0.0.1:{port}"
    server.shutdown()


def get_json(url):
    with urllib.request.urlopen(url, timeout=10) as resp:
        return json.loads(resp.read().decode("utf-8"))


def test_server_study_report_and_paper_endpoints(study_server):
    report = get_json(study_server + "/api/study-report?examId=e2&reportType=exam")
    assert report["ok"] is True
    assert report["data"]["examId"] == "e2"
    assert any(s["subject"] == "数学" for s in report["data"]["subjects"])

    paper = get_json(study_server + "/api/study-paper?examId=e2&paperId=p21")
    assert paper["ok"] is True
    assert paper["data"]["topics"][0]["standardAnswer"] == "C"
    assert paper["data"]["points"]["items"][0]["name"] == "勾股数"

# --------------------------------------------------------------------------- mobile homework APIs
from zhixue_scores.service import normalize_homework_detail, normalize_homework_report  # noqa: E402


class MobileHomeworkClient(FakeClient):
    """Parent account: zxbReport refuses homework, the mobile app endpoints carry the data."""

    def get_all_reports(self, report_type, page_size=20, max_pages=40):
        if report_type == "homework":
            raise ZhixueError("未获取到考试数据", code="40210")
        return super().get_all_reports(report_type, page_size, max_pages)

    def get_app_user_info(self):
        return {"curChildId": "child-1"}

    def mobile_homework_page(self, complete_status=0, subject_code="-1", page_index=1, page_size=20, create_time=None):
        assert subject_code == "-1"
        if complete_status == 0:
            return {"list": [], "totalCount": 0}
        return {
            "list": [
                {
                    "hwId": "hw1", "stuHwId": "shw1", "classId": "cls1", "hwType": 1,
                    "hwTitle": "数学作业 3", "subjectCode": "02", "subjectName": "数学",
                    "homeWorkTypeDTO": {"typeCode": 1, "typeName": "课前预习"}, "createTime": 1791000000000,
                }
            ],
            "totalCount": 1,
        }

    def mobile_homework_report_summary(self, params):
        self.last_summary_params = params
        return {
            "hwTitle": "数学作业 3", "studentName": "测试同学", "subjectCode": "02",
            "studentScore": 88, "scoreRate": 88, "avgScore": 80.5, "maxScore": 96,
            "costTime": 600, "avgTime": 750, "correctUserName": "王老师",
            "submittedTime": 1791003600000, "timeLimit": 1800000, "isPubAnswerResult": True,
            "answerTopicList": [
                {"groupSort": 1, "categoryName": "选择题", "title": "1", "resultType": 2, "answerFlag": 2},
                {"groupSort": 1, "categoryName": "选择题", "title": "2", "resultType": 1, "comment": "多练习"},
                {"groupSort": 2, "categoryName": "解答题", "title": "3", "resultType": 3, "hasCorrectVideo": True},
            ],
            "videoCourseList": [],
        }

    def mobile_homework_report_detail(self, params):
        self.last_detail_params = params
        return {
            "hwTitle": "数学作业 3", "hwDescription": "完成课本第 12 页", "isPubAnswerResult": True, "showAnswerResult": True,
            "mainTopics": [
                {
                    "sectionName": "一、选择题", "questionTitle": "1", "isObjective": True, "stuScore": 4,
                    "subTopics": [
                        {"title": "1", "stuAnswer": "B", "resultType": 2, "isObjective": True, "stuScore": 4,
                         "reviseProcessResList": [{"reviseCorrectResult": 2, "reviseStudentScore": 4}]}
                    ],
                },
                {
                    "sectionName": "二、解答题", "questionTitle": "3", "isObjective": False, "stuScore": 6,
                    "subTopics": [
                        {"title": "3", "resultType": 3, "isObjective": False, "stuScore": 6,
                         "submitResList": [{"path": "https://example.com/a.jpg"}],
                         "correctCommentList": [{"commentType": 1, "comment": "步骤写得不完整"}],
                         "reviseProcessResList": [{"reviseCorrectResult": 3, "reviseStudentScore": 6}]}
                    ],
                },
            ],
        }


def test_normalize_homework_report_groups_and_counts():
    report = normalize_homework_report(MobileHomeworkClient().mobile_homework_report_summary({}), {"subject": "数学", "typeName": "课前预习"})
    assert report["hwTitle"] == "数学作业 3"
    assert report["total"]["score"] == 88.0 and report["total"]["rate"] == 88.0
    assert report["stats"]["avgScore"] == 80.5 and report["stats"]["maxScore"] == 96.0
    assert report["stats"]["costTime"] == 600 and report["stats"]["avgTime"] == 750
    assert report["stats"]["timeLimitMinutes"] == 30
    assert [g["categoryName"] for g in report["groups"]] == ["选择题", "解答题"]
    assert [q["title"] for q in report["groups"][0]["questions"]] == ["1", "2"]
    assert report["questionCount"] == 3
    assert (report["correctCount"], report["wrongCount"], report["halfCount"], report["ungradedCount"]) == (1, 1, 1, 0)
    assert report["correctVideoTitles"] == ["3"]
    assert report["groups"][0]["questions"][0]["good"] is True
    assert report["groups"][0]["questions"][1]["hasComment"] is True


def test_normalize_homework_detail_maps_answers_and_comments():
    detail = normalize_homework_detail(MobileHomeworkClient().mobile_homework_report_detail({}))
    assert detail["title"] == "数学作业 3"
    assert detail["isPubAnswerResult"] is True
    topics = detail["topics"]
    assert len(topics) == 2
    first, second = topics
    assert first["title"] == "1" and first["resultType"] == 2 and first["resultName"] == "正确"
    assert first["score"] == 4.0 and first["group"] == "一、选择题"
    assert second["title"] == "3" and second["group"] == "二、解答题"
    assert second["resultType"] == 3 and second["resultName"] == "部分得分"
    assert second["answerImages"] == ["https://example.com/a.jpg"]
    assert second["comments"] == [{"type": "text", "text": "步骤写得不完整"}]


def test_mobile_homework_list_and_study_report(tmp_path):
    service = make_service(tmp_path)
    service.client = MobileHomeworkClient()
    service.user = {"name": "测试同学", "role": "parent"}

    result = service.get_homeworks()
    assert result["source"] == "mobile"
    assert [it["id"] for it in result["items"]] == ["hw1"]
    item = result["items"][0]
    assert item["name"] == "数学作业 3" and item["subject"] == "数学" and item["typeName"] == "课前预习"
    assert item["score"] == 88.0 and item["rate"] == 88.0
    assert item["questionCount"] == 3 and item["correctCount"] == 1

    report = service.get_study_report("hw1", "homework")
    assert report["reportType"] == "homework" and report["source"] == "mobile"
    assert report["total"]["score"] == 88.0
    assert [g["categoryName"] for g in report["groups"]] == ["选择题", "解答题"]
    assert report["isPubAnswerResult"] is True

    detail = service.get_homework_detail("hw1")
    assert detail["hwId"] == "hw1" and len(detail["topics"]) == 2
    assert service.client.last_summary_params == {"classId": "cls1", "hwId": "hw1", "hwType": "1", "stuHwId": "shw1", "studentId": "child-1"}
    assert service.client.last_detail_params["studentId"] == "child-1"


def test_server_homework_detail_endpoint(tmp_path):
    service = make_service(tmp_path)
    service.client = MobileHomeworkClient()
    service.user = {"name": "测试同学", "role": "parent"}
    service.get_homeworks()
    server, port = start_server(service, 0)
    try:
        report = get_json(f"http://127.0.0.1:{port}/api/study-report?examId=hw1&reportType=homework")
        assert report["ok"] is True
        assert report["data"]["reportType"] == "homework"
        assert report["data"]["groups"][0]["categoryName"] == "选择题"
        payload = get_json(f"http://127.0.0.1:{port}/api/homework-detail?examId=hw1")
        assert payload["ok"] is True
        assert payload["data"]["topics"][1]["comments"][0]["text"] == "步骤写得不完整"
    finally:
        server.shutdown()
