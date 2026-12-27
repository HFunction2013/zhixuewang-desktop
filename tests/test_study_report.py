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