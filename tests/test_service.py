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