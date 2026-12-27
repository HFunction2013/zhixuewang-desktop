import json

from zhixue_scores.api_client import ZhixueError
from zhixue_scores.service import ZhixueService


class FakeClient:
    def __init__(self):
        self.exam_rows = [
            {"examId": "e2", "examName": "期中考试", "score": 0, "examCreateDateTime": 1790000000000},
            {"examId": "e1", "examName": "第一次月考", "score": 0, "examCreateDateTime": 1780000000000},
        ]
        self.homework_rows = [
            {"examId": "h1", "examName": "数学作业 3", "subjectName": "数学", "score": 90, "standardScore": 100, "createTime": 1791000000},
        ]
        self.details = {
            "e2": {
                "paperList": [
                    {"paperId": "p21", "subjectName": "语文", "subjectCode": "01", "userScore": 108, "standardScore": 120},
                    {"paperId": "p22", "subjectName": "数学", "subjectCode": "02", "userScore": 130, "standardScore": 150},
                    {"paperId": "", "subjectName": "总分", "subjectCode": "99", "userScore": 238, "standardScore": 270},
                ]
            },
            "e1": {
                "paperList": [
                    {"paperId": "p11", "subjectName": "语文", "subjectCode": "01", "userScore": 100, "standardScore": 120},
                    {"paperId": "p12", "subjectName": "数学", "subjectCode": "02", "userScore": 120, "standardScore": 150},
                ]
            },
            "h1": {"paperList": [{"paperId": "ph1", "subjectName": "数学", "subjectCode": "02", "userScore": 90, "standardScore": 100}]},
        }
        self.sheets = {
            ("e2", "p21"): {
                "score": 108,
                "standardScore": 120,
                "sheetImages": json.dumps(["https://example.com/1.jpg"]),
                "sheetDatas": json.dumps(
                    {"userAnswerRecordDTO": {"answerRecordDetails": [{"dispTitle": "1", "score": 3, "standardScore": 3}]}},
                    ensure_ascii=False,
                ),
            }
        }

    def get_all_reports(self, report_type, page_size=20, max_pages=40):
        if report_type == "exam":
            return list(self.exam_rows)
        return list(self.homework_rows)

    def get_report_main(self, exam_id):
        return self.details[exam_id]

    def get_check_sheet(self, exam_id, paper_id):
        if (exam_id, paper_id) not in self.sheets:
            raise ZhixueError("no sheet")
        return self.sheets[(exam_id, paper_id)]

    def legacy_check_sheet(self, exam_id, paper_id):
        raise ZhixueError("legacy sheet unavailable")

    def legacy_error_book(self, exam_id, paper_id):
        return {
            "wrongTopicAnalysis": {
                "topicList": [{"disTitleNumber": "2", "contentHtml": "<p>q</p>", "score": 1, "standardScore": 3}]
            }
        }

    def snapshot_cookies(self):
        return {"loginUserName": "tester"}

    # -- study report endpoints (学情报告) --
    def get_subject_diagnosis(self, exam_id):
        return {
            "chartName": "发挥水平学科诊断",
            "tips": "数学发挥不错",
            "subTips": "继续保持",
            "list": [
                {"subjectCode": "01", "subjectName": "语文", "myRank": 50, "avgRank": 50, "rationalRank": 50},
                {"subjectCode": "02", "subjectName": "数学", "myRank": 16.7, "avgRank": 50, "rationalRank": 16.7,
                 "tag": {"code": "3", "name": "很赞"}},
            ],
        }

    def get_exam_level_trend(self, exam_id, page_size=10):
        return {
            "chartName": "近五次成绩变化",
            "levelList": [{"name": "A等", "lowBound": 85, "upperBound": 100}, {"name": "B等", "lowBound": 70, "upperBound": 85}],
            "list": [
                {
                    "title": "本次整体学情等级为B等",
                    "tag": {"code": "clazz", "name": "班级"},
                    "totalNum": 42,
                    "statTotalNum": 42,
                    "dataList": [
                        {"id": "e2", "name": "期中考试", "dateDisp": "10.18", "dateTime": 1790000000000,
                         "level": "B等", "improveBar": {"levelScale": "B等", "offset": 12, "tag": {"code": "steady"}}}
                    ],
                }
            ],
        }

    def get_paper_analysis(self, exam_id, paper_id):
        return {
            "typeTopicAnalysis": [
                {
                    "topicType": "单选题",
                    "topicAnalysisDTOs": [
                        {
                            "dispTitle": "1", "topicNumber": 1, "score": 3.0, "standardScore": 3.0,
                            "isCorrect": True, "userAnswer": "C", "standardAnswer": "C", "answerType": "s01Text",
                            "analysisHtml": "<p>解析1</p>", "answerHtml": "<p>答案1</p>",
                            "relatedKnowledgeGroups": [{"relatedKnowledges": [{"name": "勾股数"}, {"name": "其他"}]}],
                        },
                        {
                            "dispTitle": "2", "topicNumber": 2, "score": 0.0, "standardScore": 3.0,
                            "isCorrect": False, "userAnswer": "A", "standardAnswer": "B", "answerType": "s01Text",
                            "analysisHtml": "学校没有制作解析，无法查看", "answerHtml": "",
                            "relatedKnowledgeGroups": [{"relatedKnowledges": [{"name": "平方根"}]}],
                        },
                    ],
                }
            ]
        }

    def get_exam_points(self, exam_id, paper_id):
        return {
            "title": "本次学情诊断",
            "tip": "掌握情况较好",
            "subtitle": "请针对性巩固练习",
            "columnNames": {"firstColumnName": "知识点", "secondColumnName": "知识点权重", "thirdColumnName": "我的掌握程度"},
            "dataList": [{"id": "k1", "name": "勾股数", "score": "0.13", "myScoreAbility": 100.0, "color": {"name": "blue"}}],
        }

    def get_paper_level_trend(self, exam_id, paper_id, page_size=10):
        return {"chartName": "近五次成绩变化", "levelList": [], "list": []}

    def legacy_report_base_info(self):
        return {"isSupportHomework": True, "hwReportBaseInfo": {"subjectList": [{"code": "", "name": "全科"}]}}

    def legacy_homework_page(self, page_index=1, page_size=10, subject_code=""):
        return {"examList": [], "hasNextPage": False}


def make_service(tmp_path):
    service = ZhixueService(tmp_path / "data")
    service.client = FakeClient()
    service.user = {"name": "测试同学", "role": "student"}
    return service


def test_get_exams_merges_detail_and_sorts_desc(tmp_path):
    service = make_service(tmp_path)
    result = service.get_exams()
    items = result["items"]
    assert [it["id"] for it in items] == ["e2", "e1"]
    assert items[0]["name"] == "期中考试"
    assert items[0]["score"] == 238
    assert items[0]["standardScore"] == 270
    assert items[0]["rate"] == 88.1
    assert [s["subject"] for s in items[0]["subjects"]] == ["语文", "数学"]
    assert items[1]["score"] == 220
    assert items[1]["standardScore"] == 270
    assert items[1]["subjects"][0]["paperId"] == "p11"


def test_get_homeworks_keeps_list_score_and_subject(tmp_path):
    service = make_service(tmp_path)
    result = service.get_homeworks()
    items = result["items"]
    assert len(items) == 1
    assert items[0]["id"] == "h1"
    assert items[0]["subject"] == "数学"
    assert items[0]["score"] == 90
    assert items[0]["rate"] == 90.0


def test_trends_builds_total_and_subject_series(tmp_path):
    service = make_service(tmp_path)
    trends = service.get_trends()
    assert [e["date"][:4] for e in trends["exams"]] == ["2026", "2026"]
    assert trends["exams"][0]["name"] == "第一次月考"
    assert trends["exams"][1]["rate"] == 88.1
    assert [p["score"] for p in trends["subjects"]["数学"]] == [120.0, 130.0]
    assert [p["score"] for p in trends["subjects"]["语文"]] == [100.0, 108.0]


def test_paper_detail_combines_sheet_and_error_book(tmp_path):
    service = make_service(tmp_path)
    detail = service.get_paper_detail("e2", "p21")
    assert detail["score"] == 108
    assert detail["topics"][0]["title"] == "1"
    assert detail["sheetImages"] == ["https://example.com/1.jpg"]
    assert detail["errorbook"][0]["title"] == "2"
    assert any("legacy" in w or "获取答题卡失败" in w for w in detail["warnings"]) is False

    fallback = service.get_paper_detail("e2", "p22")
    assert fallback["topics"] == []
    assert fallback["errorbook"][0]["score"] == 1.0
    assert any("获取答题卡失败" in w for w in fallback["warnings"])