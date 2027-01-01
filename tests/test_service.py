import json
import logging

import pytest

from zhixue_scores.api_client import AuthError, ZhixueError
from zhixue_scores.service import ZhixueService

ANALYSES = {
    "p21": {
        "typeTopicAnalysis": [
            {
                "topicType": "现代文阅读",
                "topicAnalysisDTOs": [
                    {
                        "dispTitle": "1", "topicNumber": 1, "score": 60.0, "standardScore": 60.0,
                        "isCorrect": True, "userAnswer": "C", "standardAnswer": "C",
                        "analysisHtml": "<p>解析1</p>",
                        "relatedKnowledgeGroups": [{"relatedKnowledges": [{"name": "文言文"}, {"name": "其他"}]}],
                    },
                    {
                        "dispTitle": "2", "topicNumber": 2, "score": 48.0, "standardScore": 60.0,
                        "isCorrect": False, "userAnswer": "A", "standardAnswer": "B",
                        "relatedKnowledgeGroups": [{"relatedKnowledges": [{"name": "病句"}]}],
                    },
                ],
            }
        ]
    },
    "p22": {
        "typeTopicAnalysis": [
            {
                "topicType": "单选题",
                "topicAnalysisDTOs": [
                    {"dispTitle": "1", "topicNumber": 1, "score": 130.0, "standardScore": 150.0,
                     "isCorrect": True, "userAnswer": "C", "standardAnswer": "C"}
                ],
            }
        ]
    },
    "p11": {
        "typeTopicAnalysis": [
            {
                "topicType": "单选题",
                "topicAnalysisDTOs": [
                    {"dispTitle": "1", "score": 50.0, "standardScore": 60.0, "isCorrect": True},
                    {"dispTitle": "2", "score": 50.0, "standardScore": 60.0, "isCorrect": True},
                ],
            }
        ]
    },
    "p12": {
        "typeTopicAnalysis": [
            {
                "topicType": "单选题",
                "topicAnalysisDTOs": [{"dispTitle": "1", "score": 120.0, "standardScore": 150.0, "isCorrect": True}],
            }
        ]
    },
    "ph1": {
        "typeTopicAnalysis": [
            {
                "topicType": "单选题",
                "topicAnalysisDTOs": [{"dispTitle": "1", "score": 90.0, "standardScore": 100.0, "isCorrect": True}],
            }
        ]
    },
}


class FakeClient:
    """Stand-in for ZhixueClient speaking the shape of the mobile protocol."""

    def __init__(self):
        self.token = "tok"
        self.user_id = "u1"
        self.exam_rows = [
            {
                "examId": "e2", "examName": "期中考试", "examCreateDateTime": 1790000000000,
                "score": 238, "fullScore": 270,
                "subjectScores": [
                    {"examId": "e2", "subjectCode": "01", "subjectName": "语文", "score": 108, "topicSetId": "p21"},
                    {"examId": "e2", "subjectCode": "02", "subjectName": "数学", "score": 130, "topicSetId": "p22"},
                ],
            },
            {
                "examId": "e1", "examName": "第一次月考", "examCreateDateTime": 1780000000000,
                "score": 220, "fullScore": 270,
                "subjectScores": [
                    {"examId": "e1", "subjectCode": "01", "subjectName": "语文", "score": 100, "topicSetId": "p11"},
                    {"examId": "e1", "subjectCode": "02", "subjectName": "数学", "score": 120, "topicSetId": "p12"},
                ],
            },
        ]
        self.details = {
            "e3": {
                "examId": "e3", "examName": "单元测验", "score": 150, "fullScore": 200,
                "examCreateDateTime": 1792000000000,
                "subjectScores": [
                    {"subjectCode": "01", "subjectName": "语文", "score": 80, "topicSetId": "p31"},
                    {"subjectCode": "02", "subjectName": "数学", "score": 70, "topicSetId": "p32"},
                ],
            }
        }
        self.homework_rows = [
            {
                "examId": "h1", "examName": "数学作业 3", "isHomeWork": True,
                "score": 90, "fullScore": 100, "examCreateDateTime": 1791000000000,
                "subjectScores": [{"subjectCode": "02", "subjectName": "数学", "score": 90, "topicSetId": "ph1"}],
            },
            {
                "examId": "h2", "examName": "语文作业 1", "isHomeWork": True,
                "score": 80, "fullScore": 100, "examCreateDateTime": 1790500000000,
                "subjectScores": [{"subjectCode": "01", "subjectName": "语文", "score": 80, "topicSetId": "ph2"}],
            },
        ]
        self.analyses = dict(ANALYSES)
        self.gaps = {
            "e2": [
                {
                    "subjectCode": "01", "subjectName": "语文", "score": 108,
                    "classRank": {"avgScore": 100.5, "highScore": 115, "differAvgScore": 7.5, "differHighScore": -7},
                    "gradeRank": {"avgScore": 98, "highScore": 118},
                },
                {
                    "subjectCode": "02", "subjectName": "数学", "score": 130,
                    "classRank": {"avgScore": 120, "highScore": 145, "differAvgScore": 10, "differHighScore": -15},
                },
            ]
        }
        self.gap_error = None
        self.h5_rows = [
            {
                "hwId": "h1", "classId": "c1", "hwType": "1", "stuHwId": "sh1", "hwTitle": "数学作业 3",
                "createTime": 1791000000000, "subjectName": "数学", "homeWorkTypeDTO": {"typeName": "自由出题", "typeCode": 105},
            }
        ]
        self.hw_summary = {
            "hwTitle": "数学作业 3",
            "studentName": "测试同学",
            "studentScore": 90,
            "scoreRate": 90,
            "avgScore": 75,
            "maxScore": 100,
            "isPubAnswerResult": True,
            "reviseStatus": 1,
            "answerTopicList": [
                {"groupSort": 1, "categoryName": "选择题", "title": "1", "resultType": 2, "answerFlag": 2},
                {"groupSort": 1, "categoryName": "选择题", "title": "2", "resultType": 1, "answerFlag": 1},
            ],
        }
        self.hw_detail = {
            "hwTitle": "数学作业 3",
            "isPubAnswerResult": True,
            "showAnswerResult": True,
            "mainTopics": [
                {
                    "sectionName": "选择题",
                    "questionTitle": "1",
                    "subTopics": [
                        {
                            "title": "1", "isObjective": True, "stuAnswer": "A", "resultType": 1,
                            "reviseProcessResList": [{"reviseCorrectResult": 1, "reviseStudentScore": "0"}],
                            "correctCommentList": [{"commentType": 1, "comment": "注意审题"}],
                            "correctAnswer": "B",
                        }
                    ],
                }
            ],
        }
        self.calls = []
        self.logoff_called = False
        self.auth_error = False
        self.fail_analysis = set()

    # -- mobile report endpoints --
    def get_all_reports(self, report_type, children_id="", page_size=20, max_pages=40):
        self.calls.append(("get_all_reports", report_type, children_id))
        if self.auth_error:
            raise AuthError("登录状态已失效，请重新登录")
        return list(self.exam_rows if report_type == "exam" else self.homework_rows)

    def get_report_main(self, exam_id="", children_id=""):
        self.calls.append(("get_report_main", exam_id))
        if exam_id in self.details:
            return self.details[exam_id]
        for row in self.exam_rows + self.homework_rows:
            if str(row.get("examId")) == str(exam_id):
                return row
        raise ZhixueError("报告不存在")

    def get_paper_analysis(self, paper_id, children_id="", timeout=45):
        self.calls.append(("get_paper_analysis", paper_id))
        if paper_id in self.fail_analysis:
            raise ZhixueError("解析未公开")
        if paper_id not in self.analyses:
            raise ZhixueError("解析未公开")
        return self.analyses[paper_id]

    def get_score_gap(self, exam_id, children_id=""):
        self.calls.append(("get_score_gap", exam_id))
        if self.gap_error is not None:
            raise self.gap_error
        return self.gaps.get(exam_id, [])

    def get_report_card(self, exam_id, children_id=""):
        return []

    def get_user_info(self):
        return {"curChildId": "s1"}

    def logoff(self):
        self.logoff_called = True
        self.token = ""

    # -- homework H5 endpoints --
    def mobile_homework_page(self, complete_status=0, subject_code="-1", page_index=1, page_size=20, create_time=None):
        self.calls.append(("mobile_homework_page", complete_status, page_index))
        if self.auth_error:
            raise AuthError("登录状态已失效，请重新登录")
        return {"list": list(self.h5_rows) if complete_status == 0 and page_index == 1 else []}

    def mobile_homework_report_summary(self, params):
        self.calls.append(("mobile_homework_report_summary", dict(params)))
        return dict(self.hw_summary)

    def mobile_homework_report_detail(self, params):
        self.calls.append(("mobile_homework_report_detail", dict(params)))
        return dict(self.hw_detail)


def student_user():
    return {
        "role": "student", "name": "测试同学", "username": "tester", "school": "测试中学",
        "gradeName": "高一", "className": "1班", "childId": "", "studentId": "s1", "children": [],
    }


def make_service(tmp_path, client=None, user=None):
    service = ZhixueService(tmp_path, log=logging.getLogger("test"))
    client = client if client is not None else FakeClient()
    service.client = client
    service.user = user if user is not None else student_user()
    service._children_id_cache = ""
    service._student_id_cache = str(service.user.get("studentId") or "")
    return service


# --------------------------------------------------------------------------- lists
def test_get_exams_sorted_and_reads_subjects_from_row(tmp_path):
    service = make_service(tmp_path)
    exams = service.get_exams()
    items = exams["items"]
    assert [e["id"] for e in items] == ["e2", "e1"]
    e2 = items[0]
    assert e2["name"] == "期中考试"
    assert e2["score"] == 238 and e2["standardScore"] == 270 and e2["rate"] == 88.1
    assert [s["subject"] for s in e2["subjects"]] == ["语文", "数学"]
    assert e2["subjects"][0]["paperId"] == "p21"
    # list rows already carry subjects -> no extra detail requests
    assert ("get_report_main", "e2") not in service.client.calls


def test_get_exams_fetches_detail_when_row_has_no_subjects(tmp_path):
    client = FakeClient()
    client.exam_rows = [{"examId": "e3", "examName": "单元测验", "examCreateDateTime": 1792000000000}]
    service = make_service(tmp_path, client)
    exams = service.get_exams()["items"]
    assert len(exams) == 1
    exam = exams[0]
    assert exam["score"] == 150 and exam["standardScore"] == 200 and exam["rate"] == 75.0
    assert [s["subject"] for s in exam["subjects"]] == ["语文", "数学"]
    assert ("get_report_main", "e3") in client.calls


def test_get_exams_uses_cache_until_forced(tmp_path):
    service = make_service(tmp_path)
    first = service.get_exams()
    assert service.get_exams() is first
    service.get_exams(force=True)
    assert service.client.calls.count(("get_all_reports", "exam", "")) == 2


def test_auth_error_propagates_from_list(tmp_path):
    client = FakeClient()
    client.auth_error = True
    service = make_service(tmp_path, client)
    with pytest.raises(AuthError):
        service.get_exams()


def test_get_homeworks_with_h5_enrichment(tmp_path):
    service = make_service(tmp_path)
    homeworks = service.get_homeworks()["items"]
    by_id = {h["id"]: h for h in homeworks}
    assert [h["id"] for h in homeworks] == ["h1", "h2"]
    h1 = by_id["h1"]
    assert h1["score"] == 90 and h1["standardScore"] == 100 and h1["rate"] == 90.0
    assert h1["subject"] == "数学"
    h2 = by_id["h2"]
    assert h2["subject"] == "语文"
    assert h2["subjects"][0]["standardScore"] == 100
    assert h2["rate"] == 80.0


def test_get_homeworks_uses_h5_list_when_mobile_list_empty(tmp_path):
    client = FakeClient()
    client.homework_rows = []
    service = make_service(tmp_path, client)
    homeworks = service.get_homeworks()["items"]
    assert len(homeworks) == 1
    hw = homeworks[0]
    assert hw["id"] == "h1" and hw["name"] == "数学作业 3"
    assert hw["score"] == 90 and hw["standardScore"] == 100
    assert hw["questionCount"] == 2 and hw["correctCount"] == 1
    assert hw["classAvgScore"] == 75 and hw["classMaxScore"] == 100


def test_trends_build_subject_series(tmp_path):
    service = make_service(tmp_path)
    service.get_exams()
    trends = service.get_trends()
    assert [e["id"] for e in trends["exams"]] == ["e1", "e2"]
    assert set(trends["subjects"].keys()) == {"语文", "数学"}
    yuwen = trends["subjects"]["语文"]
    assert [p["score"] for p in yuwen] == [100, 108]
    assert [p["id"] for p in yuwen] == ["e1", "e2"]


def test_parent_account_sends_children_id(tmp_path):
    client = FakeClient()
    user = student_user()
    user.update({"role": "parent", "name": "小明", "childId": "s1", "studentId": "s1"})
    service = make_service(tmp_path, client, user)
    service._children_id_cache = "s1"
    service.get_exams()
    assert ("get_all_reports", "exam", "s1") in client.calls


# --------------------------------------------------------------------------- paper detail / study report
def test_paper_detail_reads_analysis_topics(tmp_path):
    service = make_service(tmp_path)
    detail = service.get_paper_detail("e2", "p21")
    assert detail["score"] == 108.0 and detail["standardScore"] == 120.0
    topics = detail["topics"]
    assert [t["title"] for t in topics] == ["1", "2"]
    assert topics[0]["score"] == 60.0 and topics[1]["isCorrect"] is False
    # cached
    again = service.get_paper_detail("e2", "p21")
    assert again is detail

    missing = service.get_paper_detail("e2", "p-missing")
    assert missing["topics"] == [] and missing["warnings"]


def test_study_report_enriches_subjects_with_full_scores_and_gap(tmp_path):
    service = make_service(tmp_path)
    service.get_exams()
    report = service.get_study_report("e2", "exam")
    assert report["examName"] == "期中考试"
    assert report["total"]["score"] == 238 and report["total"]["standardScore"] == 270
    assert report["total"]["rate"] == 88.1
    subjects = {s["subject"]: s for s in report["subjects"]}
    yuwen = subjects["语文"]
    assert yuwen["score"] == 108 and yuwen["standardScore"] == 120 and yuwen["rate"] == 90.0
    assert yuwen["topicCount"] == 2 and yuwen["lostCount"] == 1
    assert yuwen["avgScore"] == 100.5 and yuwen["highScore"] == 115
    assert yuwen["differAvgScore"] == 7.5
    assert subjects["数学"]["standardScore"] == 150 and subjects["数学"]["topicCount"] == 1
    assert report["warnings"] == []
    # enriched rates were written back to the cached exam list (used by subject trends)
    cached = service.get_exams()["items"][0]
    assert cached["subjects"][0]["standardScore"] == 120 and cached["subjects"][0]["rate"] == 90.0
    # cached report
    assert service.get_study_report("e2", "exam") is report


def test_study_report_without_gap_warns(tmp_path):
    client = FakeClient()
    client.gap_error = ZhixueError("暂无班级对比数据")
    service = make_service(tmp_path, client)
    report = service.get_study_report("e2", "exam")
    assert report["warnings"] and "班级" in report["warnings"][0]
    assert report["subjects"][0]["avgScore"] is None
    assert report["subjects"][0]["standardScore"] == 120


def test_study_report_homework_uses_mobile_h5_report(tmp_path):
    service = make_service(tmp_path)
    service.get_homeworks()
    report = service.get_study_report("h1", "homework")
    assert report["reportType"] == "homework" and report["source"] == "mobile"
    assert report["groups"] and report["total"]["score"] == 90
    assert report["questionCount"] == 2 and report["correctCount"] == 1
    summary_calls = [c for c in service.client.calls if c[0] == "mobile_homework_report_summary"]
    assert summary_calls and summary_calls[0][1]["classId"] == "c1"
    assert summary_calls[0][1]["hwId"] == "h1" and summary_calls[0][1]["stuHwId"] == "sh1"
    assert summary_calls[0][1]["studentId"] == "s1"


def test_study_report_homework_falls_back_to_exam_style(tmp_path):
    client = FakeClient()
    client.h5_rows = []
    service = make_service(tmp_path, client)
    service.get_homeworks()
    report = service.get_study_report("h1", "homework")
    assert "groups" not in report
    assert report["reportType"] == "homework"
    assert report["total"]["score"] == 90 and report["total"]["standardScore"] == 100
    assert report["subjects"][0]["subject"] == "数学"
    assert report["subjects"][0]["standardScore"] == 100
    assert report["subjects"][0]["rate"] == 90.0


def test_homework_detail_uses_h5_params(tmp_path):
    service = make_service(tmp_path)
    service.get_homeworks()
    detail = service.get_homework_detail("h1")
    assert detail["title"] == "数学作业 3"
    assert detail["topics"][0]["title"] == "1" and detail["topics"][0]["resultName"] == "0分"
    assert detail["topics"][0]["comments"][0]["text"] == "注意审题"


def test_homework_detail_without_h5_params_raises(tmp_path):
    client = FakeClient()
    client.h5_rows = []
    service = make_service(tmp_path, client)
    service.get_homeworks()
    with pytest.raises(ZhixueError):
        service.get_homework_detail("h1")


def test_study_paper_points_topics_and_trend(tmp_path):
    service = make_service(tmp_path)
    service.get_exams()
    service.get_study_report("e2", "exam")
    paper = service.get_study_paper("e2", "p21")
    assert paper["score"] == 108.0 and paper["standardScore"] == 120.0 and paper["rate"] == 90.0
    assert len(paper["topics"]) == 2
    names = [it["name"] for it in paper["points"]["items"]]
    assert names == ["病句", "文言文"]
    assert paper["points"]["items"][1]["mastery"] == 100.0
    trend = paper["trend"]
    assert trend["name"] == "语文"
    e2_point = next(p for p in trend["points"] if p["id"] == "e2")
    assert e2_point["rate"] == 90.0 and e2_point["score"] == 108


def test_study_paper_warns_when_analysis_missing(tmp_path):
    client = FakeClient()
    client.fail_analysis.add("p21")
    service = make_service(tmp_path, client)
    paper = service.get_study_paper("e2", "p21")
    assert paper["topics"] == [] and paper["warnings"]
    assert paper["points"]["items"] == []


# --------------------------------------------------------------------------- login / logout
class StubClient:
    created = []

    def __init__(self, token="", user_id="", device_id="", device_mac=""):
        self.token = token
        self.user_id = user_id
        self.device_id = device_id
        self.device_mac = device_mac
        self.logoff_called = False
        StubClient.created.append(self)

    def get_login_captcha(self):
        return {"captchaId": "cid-1", "captchaType": "pic", "image": "data:image/jpeg;base64,AAAA"}

    def login(self, login_name, password, captcha_id="", captcha_code="", **kwargs):
        if not captcha_id or not captcha_code:
            raise ZhixueError("请填写图形验证码")
        if captcha_code != "ab12":
            raise ZhixueError("图形验证码错误或已过期，请重新输入（mismatched.argument.captcha）")
        if password != "secret":
            raise ZhixueError("账号或密码错误", code="error.credentials.bad")
        self.token = "tok-login"
        self.user_id = "parent-1"
        return {
            "token": "tok-login",
            "id": "parent-1",
            "role": "parent",
            "name": "家长",
            "userInfo": {"loginName": login_name, "name": "家长"},
            "childrens": [
                {
                    "id": "rel-1",
                    "isChange": False,
                    "clazzInfo": {"name": "高一(2)班", "phaseName": "高中"},
                    "userInfo": {"id": "stu-2", "name": "小红", "school": {"schoolName": "第二中学"}},
                },
                {
                    "id": "rel-2",
                    "isChange": True,
                    "clazzInfo": {"name": "初三(1)班", "phaseName": "初中"},
                    "userInfo": {"id": "stu-1", "name": "小明", "school": {"schoolName": "第一中学"}},
                },
            ],
        }

    def get_user_info(self):
        return {"curChildId": "stu-1"}

    def logoff(self):
        self.logoff_called = True
        self.token = ""


def test_login_password_builds_parent_profile_and_session(tmp_path, monkeypatch):
    import zhixue_scores.service as service_mod

    StubClient.created = []
    monkeypatch.setattr(service_mod, "ZhixueClient", StubClient)
    service = ZhixueService(tmp_path, log=logging.getLogger("test"))
    user = service.login_password("13800000000", "secret", "cid-1", "ab12")
    assert user["role"] == "parent"
    assert user["name"] == "小明"
    assert user["className"] == "初三(1)班" and user["school"] == "第一中学"
    assert user["childId"] == "stu-1"
    assert [c["name"] for c in user["children"]] == ["小红", "小明"]
    status = service.status()
    assert status["loggedIn"] is True and status["user"]["name"] == "小明"
    saved = json.loads((tmp_path / "session.json").read_text(encoding="utf-8"))
    assert saved["token"] == "tok-login" and saved["userId"] == "parent-1"
    assert saved["childrenId"] == "stu-1" and saved["user"]["role"] == "parent"
    assert service._children_id_cache == "stu-1"


def test_login_password_error_keeps_logged_out(tmp_path, monkeypatch):
    import zhixue_scores.service as service_mod

    StubClient.created = []
    monkeypatch.setattr(service_mod, "ZhixueClient", StubClient)
    service = ZhixueService(tmp_path, log=logging.getLogger("test"))
    with pytest.raises(ZhixueError) as info:
        service.login_password("13800000000", "bad", "cid-1", "ab12")
    assert "账号或密码错误" in str(info.value)
    assert service.status()["loggedIn"] is False
    assert not (tmp_path / "session.json").exists()


def test_login_password_requires_captcha_fields(tmp_path, monkeypatch):
    import zhixue_scores.service as service_mod

    StubClient.created = []
    monkeypatch.setattr(service_mod, "ZhixueClient", StubClient)
    service = ZhixueService(tmp_path, log=logging.getLogger("test"))
    with pytest.raises(ZhixueError) as info:
        service.login_password("13800000000", "secret")
    assert "图形验证码" in str(info.value)
    with pytest.raises(ZhixueError) as info:
        service.login_password("13800000000", "secret", "cid-1", "  ")
    assert "请输入图形验证码" in str(info.value)
    with pytest.raises(ZhixueError) as info:
        service.login_password("13800000000", "secret", "cid-1", "zzzz")
    assert "图形验证码错误" in str(info.value)
    assert not (tmp_path / "session.json").exists()


def test_login_captcha_returns_picture_from_client(tmp_path, monkeypatch):
    import zhixue_scores.service as service_mod

    StubClient.created = []
    monkeypatch.setattr(service_mod, "ZhixueClient", StubClient)
    service = ZhixueService(tmp_path, log=logging.getLogger("test"))
    captcha = service.login_captcha("13800000000", "secret")
    assert captcha["captchaId"] == "cid-1"
    assert captcha["image"].startswith("data:image/jpeg;base64,")
    assert service.status()["loggedIn"] is False


def test_logout_calls_logoff_and_clears_session(tmp_path, monkeypatch):
    import zhixue_scores.service as service_mod

    StubClient.created = []
    monkeypatch.setattr(service_mod, "ZhixueClient", StubClient)
    service = ZhixueService(tmp_path, log=logging.getLogger("test"))
    service.login_password("13800000000", "secret", "cid-1", "ab12")
    service.logout()
    assert StubClient.created[0].logoff_called is True
    assert service.status()["loggedIn"] is False
    assert not (tmp_path / "session.json").exists()


def test_session_is_restored_on_startup(tmp_path, monkeypatch):
    import zhixue_scores.service as service_mod

    StubClient.created = []
    monkeypatch.setattr(service_mod, "ZhixueClient", StubClient)
    service = ZhixueService(tmp_path, log=logging.getLogger("test"))
    service.login_password("13800000000", "secret", "cid-1", "ab12")
    restored = ZhixueService(tmp_path, log=logging.getLogger("test"))
    status = restored.status()
    assert status["loggedIn"] is True
    assert status["user"]["name"] == "小明"
    assert restored.client.token == "tok-login"
    assert restored.client.user_id == "parent-1"
    assert restored._children_id_cache == "stu-1"


def test_homework_report_works_from_cached_list_after_restart(tmp_path):
    service = make_service(tmp_path)
    service.get_homeworks()
    cached = service._homeworks["items"][0]
    assert cached["hwParams"]["hwId"] == "h1" and cached["hwParams"]["classId"] == "c1"

    client = FakeClient()
    client.h5_rows = []  # H5 list unavailable after restart
    restarted = make_service(tmp_path, client)
    report = restarted.get_study_report("h1", "homework")
    assert report.get("source") == "mobile" and report["groups"]
    assert client.calls[-1][0] == "mobile_homework_report_summary"


def test_homeworks_empty_when_h5_list_answers_zero(tmp_path):
    client = FakeClient()
    client.h5_rows = []  # mhw list answered, but zero homework rows

    def fail_homework(*args, **kwargs):
        raise ZhixueError("接口返回错误：未获取到考试数据（code=40210）", code=40210)

    client.get_all_reports = fail_homework
    service = make_service(tmp_path, client)
    result = service.get_homeworks()
    assert result["items"] == []
    assert result["source"] == "mobile_hw"


# --------------------------------------------------------------------------- zxbReport (学情报告 H5)
class ZxbClient(FakeClient):
    """FakeClient with the 学情报告 H5 endpoints used by newer clients."""

    def __init__(self):
        super().__init__()
        self.zxb_rows = {
            "exam": [
                {"examId": "z1", "examName": "期中素养调查", "examCreateDateTime": 1792252800000,
                 "examType": "midtermExam", "score": 0.0, "standardTotalScore": 0}
            ],
            "homework": [],
        }
        self.zxb_detail = {
            "title": "学情报告",
            "paperList": [
                {"paperId": "zp1", "subjectName": "语文", "subjectCode": "01", "userScore": 97.5, "standardScore": 120},
                {"paperId": "zp2", "subjectName": "数学", "subjectCode": "02", "userScore": 103, "standardScore": 120},
            ],
            "totalScore": {"examId": "z1", "examName": "期中素养调查", "userScore": 743.7, "standardScore": 860, "title": "总分"},
        }
        self.switched = []

    def get_zxb_academic_years(self):
        self.calls.append(("get_zxb_academic_years",))
        return [{"name": "2026-2027学年", "beginTime": "1785168000000", "endTime": "1801756799000"}]

    def get_zxb_all_reports(self, report_type="exam", subject_code="", exam_name="", page_size=20, max_pages=40):
        self.calls.append(("get_zxb_all_reports", report_type))
        return list(self.zxb_rows.get(report_type, []))

    def get_zxb_report_main(self, exam_id):
        self.calls.append(("get_zxb_report_main", exam_id))
        if exam_id == "z1":
            return dict(self.zxb_detail)
        return {}

    def switch_child(self, child_id, wait_timeout=12.0):
        self.calls.append(("switch_child", child_id))
        self.switched.append(child_id)
        return {"curChildId": child_id}


def parent_user():
    user = student_user()
    user.update(
        {
            "role": "parent", "name": "小明", "childId": "s1", "studentId": "",
            "school": "测试中学", "className": "初三(1)班", "gradeName": "初中",
            "children": [
                {"id": "s1", "name": "小明", "className": "初三(1)班", "gradeName": "初中", "school": "测试中学"},
                {"id": "s2", "name": "小红", "className": "高一(2)班", "gradeName": "高中", "school": "测试中学"},
            ],
        }
    )
    return user


def test_zxb_list_and_report_main_preferred(tmp_path):
    client = ZxbClient()
    service = make_service(tmp_path, client, parent_user())
    service._child_synced = True
    exams = service.get_exams()["items"]
    assert [e["id"] for e in exams] == ["z1"]
    assert ("get_zxb_all_reports", "exam") in client.calls
    assert ("get_all_reports", "exam", "s1") not in client.calls
    assert ("get_zxb_report_main", "z1") in client.calls
    exam = exams[0]
    assert exam["score"] == 743.7 and exam["standardScore"] == 860
    assert [s["subject"] for s in exam["subjects"]] == ["语文", "数学"]
    assert exam["subjects"][0]["score"] == 97.5 and exam["subjects"][0]["standardScore"] == 120
    assert exam["name"] == "期中素养调查" and exam["typeName"] == "midtermExam"


def test_zxb_homework_placeholder_scores_shown_empty(tmp_path):
    client = ZxbClient()
    client.zxb_rows["homework"] = [
        {"examId": "zh1", "examName": "数学测试-20261116", "examCreateDateTime": 1794758400000,
         "examType": "limitedTimeWork", "score": 0.0, "standardTotalScore": 0, "hasExamReport": False}
    ]
    client.details["zh1"] = {}
    service = make_service(tmp_path, client, parent_user())
    service._child_synced = True
    homeworks = service.get_homeworks()["items"]
    assert [h["id"] for h in homeworks] == ["zh1"]
    assert homeworks[0]["name"] == "数学测试-20261116"
    assert homeworks[0]["score"] is None and homeworks[0]["standardScore"] is None
    with pytest.raises(ZhixueError):
        service.get_homework_detail("zh1")


def test_zxb_report_main_empty_falls_back_to_old_detail(tmp_path):
    client = ZxbClient()
    client.zxb_rows["exam"] = [{"examId": "e3", "examName": "单元测验", "examCreateDateTime": 1792000000000}]
    service = make_service(tmp_path, client, parent_user())
    service._child_synced = True
    exams = service.get_exams()["items"]
    assert exams[0]["score"] == 150 and exams[0]["standardScore"] == 200
    assert ("get_zxb_report_main", "e3") in client.calls
    assert ("get_report_main", "e3") in client.calls


def test_select_child_switches_and_clears_cache(tmp_path):
    client = ZxbClient()
    service = make_service(tmp_path, client, parent_user())
    service._child_synced = True
    service.get_exams()
    assert service._exams is not None
    user = service.select_child("s2")
    assert client.switched == ["s2"]
    assert user["childId"] == "s2" and user["name"] == "小红"
    assert user["className"] == "高一(2)班"
    assert service.user["childId"] == "s2"
    assert service._exams is None and service._homeworks is None
    service.get_exams()
    assert client.calls.count(("get_zxb_all_reports", "exam")) == 2
    with pytest.raises(ZhixueError):
        service.select_child("unknown")


def test_ensure_current_child_switches_when_server_differs(tmp_path):
    client = ZxbClient()
    client.get_user_info = lambda: {"curChildId": "s1"}
    service = make_service(tmp_path, client, parent_user())
    service.user = dict(service.user, childId="s2")
    service._child_synced = False
    service.get_exams()
    assert client.switched == ["s2"]
    assert service._child_synced is True
    # Only once per service instance.
    service.get_exams(force=True)
    assert client.switched == ["s2"]
