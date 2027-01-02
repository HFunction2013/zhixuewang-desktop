"""Parent H5 作业报告 (学情报告 → 作业报告) list / report / detail flows."""

import json
import urllib.request

import pytest

from zhixue_scores.api_client import ZhixueError
from zhixue_scores.server import start_server
from zhixue_scores.service import ZhixueService, normalize_parent_homework_score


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
        return [{"code": "05", "name": "物理"}, {"code": "02", "name": "数学"}, {"code": "01", "name": "语文"}]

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
    assert first["score"] == 19.0 and first["standardScore"] == 21.0 and first["rate"] == 90.5
    assert first["error"] is None
    assert items[1]["subject"] == "数学"


def test_parent_homework_score_uses_topic_standard_score_or_rate_fallback():
    detail = {
        "score": 19.0, "scoreRate": "90.5",
        "userHomeworkTopicDetailList": [
            {"studentScore": "10.0", "standardScore": "11.0"},
            {"studentScore": "9.0", "standardScore": "10.0"},
        ],
    }
    assert normalize_parent_homework_score({}, detail) == (19.0, 21.0, 90.5)
    derived = {"score": 42.0, "scoreRate": "84.0", "userHomeworkTopicDetailList": [{"studentScore": "42.0"}]}
    assert normalize_parent_homework_score({}, derived) == (42.0, 50.0, 84.0)
    from_info = {"score": 26.0, "userHomeworkTopicDetailList": []}
    assert normalize_parent_homework_score({"myMasterRate": "100.0"}, from_info) == (26.0, 26.0, 100.0)


def test_parent_homework_list_stays_usable_when_score_detail_fails(tmp_path):
    class DetailErrorClient(ParentHomeworkClient):
        def get_homework_report_detail(self, *args, **kwargs):
            raise ZhixueError("detail unavailable")

    service = ZhixueService(tmp_path)
    service.client = DetailErrorClient()
    service.user = PARENT_USER
    res = service.get_homeworks()
    assert res["source"] == "parent_report"
    assert [it["id"] for it in res["items"]] == ["hw-phy", "hw-math"]
    assert res["items"][0]["score"] is None and res["items"][0].get("error") is None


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


class CompositionHomeworkClient(ParentHomeworkClient):
    def get_homework_report_page(self, student_id, school_id, start_school_year="", end_school_year="",
                                 cur_page=1, page_size=20, subject_code="", home_work_name=""):
        if cur_page != 1:
            return []
        return [
            {
                "homeworkId": "hw-comp", "homeworkName": "命题作文专题：审题、立意、结构训练",
                "generateTime": "2026-12-30", "subjectCode": "01", "hwType": 102, "typeName": "作业",
                "hwQueryType": "ai_hw_composition", "isPyjCnComposition": True,
            }
        ]

    def get_homework_report_info(self, student_id, school_id, homework_id, student_token=""):
        return {
            "title": "命题作文专题：审题、立意、结构训练", "clazzId": "cls1",
            "myMasterRate": "84", "description": "",
        }

    def get_homework_report_detail(self, student_id, school_id, homework_id, student_token=""):
        return {
            "score": 42.0, "scoreRate": 84.0,
            "userHomeworkTopicDetailList": [
                {"questionId": "q1", "topicNo": "1", "questionType": "作文", "studentScore": 42.0,
                 "topicDTO": {"categoryName": "作文", "topicContent": "<p>题目</p>"}},
            ],
        }

    def get_ai_composition_topic(self, student_id, school_id, homework_id, clazz_id=""):
        assert clazz_id == "cls1"
        return {"ppyt": True, "compositionTopicInfoList": [{"topicId": "topic1"}]}

    def get_cn_composition_report(self, exam_id, clazz_id, topic_id):
        assert (exam_id, clazz_id, topic_id) == ("hw-comp", "cls1", "topic1")
        return {
            "businessId": "hw-comp", "businessName": "命题作文专题：审题、立意、结构训练",
            "topicId": "topic1", "score": 42.0, "standScore": 50.0, "level": "二类", "scoreRate": 0.84,
            "student": {
                "studentName": "韩赋", "score": 42.0, "standardScore": 50.0, "scoreRate": 0.84,
                "scoreGrade": 2, "cutImageAnswer": json.dumps(["https://img/1.jpg", "https://img/2.jpg"]),
            },
            "school": {"grade": {"phaseCode": "04", "gradeName": "八年级", "clazz": {"clazzName": "8班"}}},
            "ppytSelfAnalysis": {
                "protocolVersion": "v2",
                "article": {"paragraphs": [{"id": 0, "content": "值得"}, {"id": 1, "content": "第一段甲。"}]},
                "overallResult": {
                    "totalComment": "文章围绕“值得”这一核心展开论述。",
                    "totalSuggestion": "继续加油！",
                    "writeComment": [{"name": "中心", "score": 4, "comment": "立意较好"}],
                },
                "overallSuggestion": {
                    "center": {"title": "扣题-中心明确", "comment": "中心明确", "suggestionAndInstances": []},
                    "header": {"comment": "开头不错", "suggestion": "建议补充过渡句",
                               "top2Instances": [], "suggestionAndInstances": []},
                },
                "contextPolish": [
                    {"oriPara": "第一段甲。", "oriBeg": 0, "oriEnd": 5,
                     "polishResults": [{"from": "甲", "to": None, "operation": "replace"}]},
                    {"oriPara": "第二段。", "oriBeg": 5, "oriEnd": 9, "polishResults": []},
                    {"polishPara": "第一段乙。", "polishBeg": 0, "polishEnd": 5,
                     "polishResults": [{"from": None, "to": "乙", "operation": "replace"}]},
                    {"polishPara": "第二段。", "polishBeg": 5, "polishEnd": 9, "polishResults": []},
                ],
                "fragmentCommentList": [
                    {"graphIndex": 1, "wordInGraphIndex": 0, "fragmentContent": "第一段甲。", "commentDetailList": [
                        {"labelCode": "开头", "comment": "开篇点题", "suggestion": ""},
                        {"labelCode": "佳句", "comment": "对比论证严密", "briefComment": "对比严密", "suggestion": ""},
                    ]},
                ],
                "wordsCorrectResultList": [{"from": "甲", "to": "乙", "type": "replace"}],
            },
        }


def make_composition_service(tmp_path, client_cls=CompositionHomeworkClient):
    service = ZhixueService(tmp_path)
    service.client = client_cls()
    service.user = PARENT_USER
    return service


def test_composition_homework_list_flags_and_report(tmp_path):
    service = make_composition_service(tmp_path)
    res = service.get_homeworks()
    assert res["source"] == "parent_report"
    item = res["items"][0]
    assert item["isComposition"] is True and item["subject"] == "语文"
    assert item["score"] == 42.0 and item["standardScore"] == 50.0 and item["rate"] == 84.0

    report = service.get_study_report("hw-comp", "homework")
    assert report["compositionError"] == ""
    assert report["total"] == {"title": "得分", "score": 42.0, "standardScore": 50.0, "rate": 84.0}
    assert report["masteryRate"] == 84.0
    comp = report["compositionReport"]
    assert comp["studentName"] == "韩赋" and comp["className"] == "八年级 8班"
    assert comp["score"] == 42.0 and comp["standardScore"] == 50.0 and comp["rate"] == 84.0
    assert comp["level"] == "二类"
    assert comp["totalComment"] == "文章围绕“值得”这一核心展开论述。"
    assert comp["totalSuggestion"] == "继续加油！"
    assert comp["dimensions"] == [{"name": "中心", "score": 4.0, "comment": "立意较好"}]
    assert [s["key"] for s in comp["suggestionSections"]] == ["center", "header"]
    assert comp["suggestionSections"][0]["subTitle"] == "扣题-中心明确"
    assert comp["suggestionSections"][1]["suggestion"] == "补充过渡句"
    assert len(comp["polishParagraphs"]) == 2
    first, second = comp["polishParagraphs"]
    assert first["original"] == "第一段甲。" and first["polished"] == "第一段乙。"
    assert first["changed"] is True and first["changes"] == [{"from": "甲", "to": "乙", "operation": "replace"}]
    assert second["changed"] is False
    assert len(comp["annotations"]) == 2
    assert comp["annotations"][0]["special"] is True and comp["annotations"][0]["label"] == "开头"
    assert comp["annotations"][1]["fragment"] == "第一段甲。"
    assert comp["annotations"][1]["notes"][0]["brief"] == "对比严密"
    assert comp["annotations"][1]["notes"][0]["label"] == "佳句"
    assert comp["corrections"] == [{"from": "甲", "to": "乙", "type": "replace"}]
    assert comp["originalImages"] == ["https://img/1.jpg", "https://img/2.jpg"]


def test_composition_report_failure_keeps_base_report(tmp_path):
    from zhixue_scores.api_client import ZhixueError

    class FailingCompClient(CompositionHomeworkClient):
        def get_cn_composition_report(self, exam_id, clazz_id, topic_id):
            raise ZhixueError("作文报告暂未生成")

    service = make_composition_service(tmp_path, FailingCompClient)
    service.get_homeworks()
    report = service.get_study_report("hw-comp", "homework")
    assert report["compositionReport"] is None
    assert report["compositionError"] == "作文报告暂未生成"
    assert report["total"]["score"] == 42.0


def test_composition_report_endpoint(tmp_path):
    service = make_composition_service(tmp_path)
    server, port = start_server(service, 0)
    try:
        base = f"http://127.0.0.1:{port}"
        report = get_json(base + "/api/study-report?examId=hw-comp&reportType=homework")["data"]
        assert report["compositionReport"]["level"] == "二类"
        assert report["compositionReport"]["polishParagraphs"][0]["changes"][0]["to"] == "乙"
    finally:
        server.shutdown()
