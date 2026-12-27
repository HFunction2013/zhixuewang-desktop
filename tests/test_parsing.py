import json

from zhixue_scores.api_client import _to_number, parse_cookie_string
from zhixue_scores.service import (
    normalize_error_book,
    normalize_report_detail,
    normalize_report_item,
    parse_sheet_images,
    parse_sheet_topics,
)


def test_parse_cookie_string_handles_common_formats():
    text = "loginUserName=student1; _token=abc=def; JSESSIONID=xyz\nfoo=bar"
    cookies = parse_cookie_string(text)
    assert cookies["loginUserName"] == "student1"
    assert cookies["_token"] == "abc=def"
    assert cookies["JSESSIONID"] == "xyz"
    assert cookies["foo"] == "bar"


def test_parse_cookie_string_strips_prefix_and_accepts_json():
    assert parse_cookie_string("Cookie: a=1; b=2") == {"a": "1", "b": "2"}
    assert parse_cookie_string('{"a": "1", "b": 2}') == {"a": "1", "b": "2"}
    assert parse_cookie_string("   ") == {}


def test_to_number():
    assert _to_number("82.5") == 82.5
    assert _to_number("") is None
    assert _to_number("--") is None
    assert _to_number(None) is None
    assert _to_number(True) is None


def test_normalize_report_item_maps_fields():
    item = {
        "examId": "e1",
        "examName": "2026学年第一学期期中考试",
        "examType": "exam",
        "score": 520,
        "standardScore": 750,
        "examCreateDateTime": 1790000000000,
    }
    out = normalize_report_item(item, "exam")
    assert out["id"] == "e1"
    assert out["name"] == "2026学年第一学期期中考试"
    assert out["score"] == 520
    assert out["standardScore"] == 750
    assert out["rate"] == 69.3
    assert out["date"].startswith("2026-")


def test_normalize_report_item_accepts_total_dict_and_subject_name():
    item = {"examId": "h1", "examName": "数学作业 3", "subjectName": "数学", "totalScore": {"userScore": 90, "standardScore": 100}, "createTime": 1790000000}
    out = normalize_report_item(item, "homework")
    assert out["score"] == 90
    assert out["standardScore"] == 100
    assert out["subject"] == "数学"
    assert out["rate"] == 90.0


def test_normalize_report_detail_with_total_and_subjects():
    detail = {
        "paperList": [
            {"paperId": "p1", "subjectName": "语文", "subjectCode": "01", "userScore": 110, "standardScore": 150, "classRank": 8},
            {"paperId": "p2", "subjectName": "数学", "subjectCode": "02", "userScore": 140, "standardScore": 150},
            {"paperId": "", "subjectName": "总分", "subjectCode": "99", "userScore": 250, "standardScore": 300},
        ]
    }
    out = normalize_report_detail(detail)
    assert [s["subject"] for s in out["subjects"]] == ["语文", "数学"]
    assert out["subjects"][0]["classRank"] == 8
    assert out["subjects"][1]["classRank"] is None
    assert out["total"]["score"] == 250
    assert out["total"]["standardScore"] == 300
    assert out["total"]["rate"] == 83.3


def test_normalize_report_detail_computes_total_when_missing():
    detail = {
        "paperList": [
            {"paperId": "p1", "subjectName": "语文", "userScore": "100", "standardScore": "150"},
            {"paperId": "p2", "subjectName": "英语", "userScore": 120, "standardScore": 150},
        ]
    }
    out = normalize_report_detail(detail)
    assert out["total"]["score"] == 220
    assert out["total"]["standardScore"] == 300
    assert out["total"]["rate"] == 73.3


def test_normalize_report_detail_reads_total_score_object():
    detail = {
        "paperList": [{"paperId": "p1", "subjectName": "物理", "userScore": 80, "standardScore": 100}],
        "totalScore": {"subjectName": "总分", "userScore": 80, "standardScore": 100},
    }
    out = normalize_report_detail(detail)
    assert out["total"]["score"] == 80
    assert out["subjects"][0]["subject"] == "物理"


def test_parse_sheet_topics_from_answer_records():
    sheet = {
        "sheetDatas": json.dumps(
            {
                "userAnswerRecordDTO": {
                    "answerRecordDetails": [
                        {
                            "dispTitle": "1",
                            "score": 3,
                            "standardScore": 3,
                        },
                        {
                            "dispTitle": "16",
                            "score": 8,
                            "standardScore": 12,
                            "subTopics": [
                                {"score": 4, "stepStandardScore": 6},
                                {"score": 4, "standardScore": 6},
                            ],
                        },
                    ]
                }
            },
            ensure_ascii=False,
        )
    }
    topics = parse_sheet_topics(sheet)
    assert len(topics) == 2
    assert topics[0] == {"title": "1", "score": 3.0, "standardScore": 3.0, "subtopics": []}
    assert topics[1]["title"] == "16"
    assert topics[1]["subtopics"][0] == {"score": 4.0, "standardScore": 6.0}


def test_parse_sheet_topics_falls_back_to_step_datas():
    sheet = {"sheetDatas": "", "stepDatas": json.dumps([{"stepName": "第1题", "score": 2, "standardScore": 4}])}
    topics = parse_sheet_topics(sheet)
    assert topics == [{"title": "第1题", "score": 2.0, "standardScore": 4.0, "subtopics": []}]


def test_parse_sheet_images():
    sheet = {"sheetImages": json.dumps(["https://example.com/a.jpg", "not-a-url", 3])}
    assert parse_sheet_images(sheet) == ["https://example.com/a.jpg"]
    assert parse_sheet_images({"sheetImages": ["https://example.com/b.jpg"]}) == ["https://example.com/b.jpg"]
    assert parse_sheet_images({}) == []


def test_normalize_error_book():
    result = {
        "wrongTopicAnalysis": {
            "topicList": [
                {
                    "disTitleNumber": "14",
                    "contentHtml": "<p>题目</p>",
                    "answerHtml": "<p>我的答案</p>",
                    "analysisHtml": "<p>解析</p>",
                    "score": 2,
                    "standardScore": 5,
                    "beCorrect": False,
                    "imageAnswer": '["https://example.com/ans.jpg"]',
                }
            ]
        }
    }
    items = normalize_error_book(result)
    assert len(items) == 1
    assert items[0]["title"] == "14"
    assert items[0]["score"] == 2.0
    assert items[0]["imageAnswer"] == ["https://example.com/ans.jpg"]
    assert items[0]["contentHtml"] == "<p>题目</p>"
    assert normalize_error_book({}) == []

def test_normalize_report_item_reads_homework_type_dict():
    item = {"examId": "h2", "examName": "英语作业", "homeWorkTypeDTO": {"typeName": "自由出题", "typeCode": 105}}
    out = normalize_report_item(item, "homework")
    assert out["typeName"] == "自由出题"
    item2 = {"examId": "h3", "examName": "语文作业", "examType": {"typeName": "题库练习"}}
    assert normalize_report_item(item2, "homework")["typeName"] == "题库练习"
