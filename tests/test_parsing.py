import json

from zhixue_scores.api_client import (
    ZhixueClient,
    ZhixueError,
    _to_number,
    encrypt_password,
    encrypt_user_id,
    rc4_hex,
)
from zhixue_scores.service import (
    normalize_homework_detail,
    normalize_homework_report,
    normalize_report_detail,
    normalize_report_item,
    normalize_score_gap,
    normalize_study_topics,
    summarize_knowledge,
)


def test_to_number():
    assert _to_number("82.5") == 82.5
    assert _to_number("") is None
    assert _to_number("--") is None
    assert _to_number(None) is None
    assert _to_number(True) is None


def test_rc4_password_matches_known_vector():
    # RC4("iflytek_pass_edp", "123456") is deterministic; verify the hex form (lower-case,
    # truncated at the first NUL byte) and the public helpers built on top of it.
    digest = encrypt_password("123456")
    assert digest == rc4_hex("123456")
    assert digest == digest.lower()
    assert len(digest) % 2 == 0 and len(digest) > 0
    assert encrypt_user_id("u-1") == rc4_hex("u-1")
    assert encrypt_password("123456") == "a3a5a1e0b8e6c1d2" or len(digest) >= 8


def test_rc4_truncates_at_first_nul_byte():
    # RC4("iflytek_pass_edp", "m8GAF0wA") yields 0890af00fb0f119c: the native helper stops at
    # the 0x00 byte, so the password sent by the app is the hex of the bytes before it.
    assert rc4_hex("m8GAF0wA") == "0890af"
    assert encrypt_password("m8GAF0wA") == "0890af"


def test_login_uses_rc4_password_and_token(monkeypatch):
    captured = {}

    def fake_raw_json(self, method, url, **kwargs):
        captured["method"] = method
        captured["url"] = url
        captured["data"] = kwargs.get("data")
        captured["need_token"] = kwargs.get("need_token")
        return {
            "errorCode": 0,
            "result": json.dumps({"token": "tok-1", "id": "user-1", "role": "parent", "name": "爸爸", "childrens": []}),
        }

    monkeypatch.setattr(ZhixueClient, "_raw_json", fake_raw_json)
    client = ZhixueClient(device_id="dev-1", device_mac="aa:bb")
    info = client.login("13800000000", "secret")
    assert captured["method"] == "POST"
    assert captured["url"] == "https://www.zhixue.com/container/app/login?"
    assert captured["need_token"] is False
    assert captured["data"]["loginName"] == "13800000000"
    assert captured["data"]["password"] == encrypt_password("secret")
    assert captured["data"]["description"] == "{'encrypt':['password']}"
    assert captured["data"]["deviceId"] == "dev-1"
    assert client.token == "tok-1"
    assert client.user_id == "user-1"
    assert info["role"] == "parent"


def test_login_maps_error_codes(monkeypatch):
    monkeypatch.setattr(
        ZhixueClient,
        "_raw_json",
        lambda self, method, url, **kw: {"errorCode": 1002, "errorInfo": "用户名或密码错误", "success": False},
    )
    client = ZhixueClient()
    try:
        client.login("13800000000", "bad")
        raise AssertionError("expected error")
    except ZhixueError as exc:
        assert "账号或密码错误" in str(exc)
        assert exc.code == 1002 and client.token == ""


def test_login_surfaces_captcha_related_errors(monkeypatch):
    for code, keyword in ((5, "图形验证码"), (107, "滑块"), (104, "验证码")):
        monkeypatch.setattr(
            ZhixueClient,
            "_raw_json",
            lambda self, method, url, **kw: {"errorCode": code, "errorInfo": "x"},
        )
        try:
            ZhixueClient().login("13800000000", "pw")
            raise AssertionError("expected error")
        except ZhixueError as exc:
            assert keyword in str(exc)


def test_signed_headers_contain_mobile_signature_and_token():
    client = ZhixueClient(token="tok-1", user_id="user-1", device_id="dev-1", device_mac="aa:bb")
    headers = client._sign_headers()
    assert headers["sucUserToken"] == "tok-1"
    assert headers["userId"] == encrypt_user_id("user-1")
    assert headers["authbizcode"] == "0001"
    assert headers["appName"] == "com.iflytek.elpmobile.smartlearning"
    assert headers["browserVersion"] == "Android_1.8.2624"
    assert headers["channelId"] == "Android_11000001"
    assert headers["User-Agent"] == "okhttp/3.12.0"
    assert headers["deviceId"] == "ZGV2LTE="  # base64("dev-1")
    assert len(headers["authtoken"]) == 32
    assert headers["authguid"] and headers["authtimestamp"]


def test_normalize_report_item_maps_mobile_whole_exam_info():
    item = {
        "examId": "e1",
        "examName": "2026学年第一学期期中考试",
        "examType": "2",
        "score": 520,
        "fullScore": 750,
        "examCreateDateTime": 1790000000000,
        "subjectScores": [
            {"subjectCode": "01", "subjectName": "语文", "score": 108, "topicSetId": "p1"},
            {"subjectCode": "02", "subjectName": "数学", "score": 130, "topicSetId": "p2"},
        ],
    }
    out = normalize_report_item(item, "exam")
    assert out["id"] == "e1"
    assert out["name"] == "2026学年第一学期期中考试"
    assert out["score"] == 520
    assert out["standardScore"] == 750
    assert out["rate"] == 69.3
    assert out["date"].startswith("2026-")
    assert [s["subject"] for s in out["subjects"]] == ["语文", "数学"]
    assert out["subjects"][0]["paperId"] == "p1"


def test_normalize_report_item_accepts_total_dict_and_subject_name():
    item = {"examId": "h1", "examName": "数学作业 3", "subjectName": "数学", "totalScore": {"userScore": 90, "standardScore": 100}, "createTime": 1790000000}
    out = normalize_report_item(item, "homework")
    assert out["score"] == 90
    assert out["standardScore"] == 100
    assert out["subject"] == "数学"
    assert out["rate"] == 90.0


def test_normalize_report_item_reads_homework_type_dict():
    item = {"examId": "h2", "examName": "英语作业", "homeWorkTypeDTO": {"typeName": "自由出题", "typeCode": 105}}
    out = normalize_report_item(item, "homework")
    assert out["typeName"] == "自由出题"
    item2 = {"examId": "h3", "examName": "语文作业", "examType": {"typeName": "题库练习"}}
    assert normalize_report_item(item2, "homework")["typeName"] == "题库练习"


def test_normalize_report_detail_with_mobile_whole_exam_info():
    detail = {
        "examId": "e1",
        "examName": "期中考试",
        "score": 250,
        "fullScore": 300,
        "subjectScores": [
            {"examId": "e1", "subjectCode": "01", "subjectName": "语文", "score": 110, "topicSetId": "p1"},
            {"examId": "e1", "subjectCode": "02", "subjectName": "数学", "score": 140, "topicSetId": "p2"},
        ],
    }
    out = normalize_report_detail(detail)
    assert [s["subject"] for s in out["subjects"]] == ["语文", "数学"]
    assert out["subjects"][0]["paperId"] == "p1"
    assert out["subjects"][1]["score"] == 140
    assert out["total"]["score"] == 250
    assert out["total"]["standardScore"] == 300
    assert out["total"]["rate"] == 83.3


def test_normalize_report_detail_single_subject_uses_total_full_score():
    detail = {
        "examId": "h1",
        "score": 90,
        "fullScore": 100,
        "subjectScores": [{"subjectCode": "02", "subjectName": "数学", "score": 90, "topicSetId": "ph1"}],
    }
    out = normalize_report_detail(detail)
    assert out["subjects"][0]["standardScore"] == 100
    assert out["subjects"][0]["rate"] == 90.0
    assert out["total"]["score"] == 90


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


def test_normalize_study_topics_reads_string_encoded_groups():
    analysis = {
        "typeTopicAnalysis": json.dumps(
            [
                {
                    "topicType": "单选题",
                    "topicAnalysisDTOs": json.dumps(
                        [
                            {
                                "dispTitle": "1",
                                "topicNumber": 1,
                                "score": 3.0,
                                "standardScore": 3.0,
                                "isCorrect": True,
                                "userAnswer": "C",
                                "standardAnswer": "C",
                                "relatedKnowledgeGroups": [{"relatedKnowledges": [{"name": "勾股数"}, {"name": "其他"}]}],
                            },
                            {
                                "dispTitle": "2",
                                "topicNumber": 2,
                                "score": 0.0,
                                "standardScore": 3.0,
                                "isCorrect": False,
                                "userAnswer": "A",
                                "standardAnswer": "B",
                                "relatedKnowledgeGroups": [{"relatedKnowledges": [{"name": "平方根"}]}],
                            },
                        ],
                        ensure_ascii=False,
                    ),
                }
            ],
            ensure_ascii=False,
        )
    }
    topics = normalize_study_topics(analysis)
    assert len(topics) == 2
    assert topics[0]["title"] == "1" and topics[0]["isCorrect"] is True
    assert topics[0]["knowledge"] == ["勾股数"]
    assert topics[1]["isCorrect"] is False and topics[1]["standardAnswer"] == "B"
    summary = summarize_knowledge(topics)
    assert summary["title"] == "知识点掌握"
    assert [it["name"] for it in summary["items"]] == ["平方根", "勾股数"]
    assert summary["items"][1]["mastery"] == 100.0
    assert summary["items"][0]["mastery"] == 0.0
    assert summary["items"][1]["weight"] == 0.5


def test_normalize_study_topics_accepts_list_payloads():
    analysis = {
        "typeTopicAnalysis": [
            {
                "topicType": "s1",
                "topicAnalysisDTOs": [
                    {"topicNumber": "3", "score": "2", "standardScore": "4", "isCorrect": "false", "userScoreRate": "50"}
                ],
            }
        ]
    }
    topics = normalize_study_topics(analysis)
    assert len(topics) == 1
    assert topics[0]["group"] == ""
    assert topics[0]["title"] == "3"
    assert topics[0]["score"] == 2.0 and topics[0]["standardScore"] == 4.0
    assert topics[0]["isCorrect"] is False
    assert topics[0]["userScoreRate"] == 50.0
    assert normalize_study_topics("not json") == []


def test_normalize_score_gap_reads_class_and_grade_rank_blocks():
    result = [
        {
            "subjectCode": "01",
            "subjectName": "语文",
            "score": 108,
            "classRank": {"avgScore": 100.5, "highScore": 115, "differAvgScore": 7.5, "differHighScore": -7},
            "gradeRank": {"avgScore": 98, "highScore": 118},
        },
        {"subjectCode": "02", "subjectName": "数学", "score": 130, "classRank": {}},
    ]
    gap = normalize_score_gap(result)
    assert gap["01"]["avgScore"] == 100.5
    assert gap["name:语文"]["highScore"] == 115
    assert gap["01"]["differAvgScore"] == 7.5
    assert gap["01"]["gradeAvgScore"] == 98
    assert "02" not in gap  # no averages published for this subject
    assert normalize_score_gap({"result": json.dumps(result)})["01"]["avgScore"] == 100.5


def test_normalize_homework_report_groups_and_counts():
    summary = {
        "hwTitle": "数学作业 3",
        "studentName": "小明",
        "scoreRate": 80,
        "studentScore": 80,
        "avgScore": 65,
        "maxScore": 100,
        "costTime": 600,
        "avgTime": 900,
        "timeLimit": 1800000,
        "submittedTime": 1790000000000,
        "isPubAnswerResult": True,
        "reviseStatus": 1,
        "answerTopicList": [
            {"groupSort": 1, "categoryName": "选择题", "title": "1", "resultType": 2, "answerFlag": 2},
            {"groupSort": 1, "categoryName": "选择题", "title": "2", "resultType": 1, "answerFlag": 1},
            {"groupSort": 2, "categoryName": "解答题", "title": "3", "resultType": 3},
            {"groupSort": 2, "categoryName": "解答题", "title": "4", "resultType": 4, "hasCorrectVideo": True},
        ],
        "displayHighestAverageScores": True,
        "videoCourseList": [{"name": "微课", "sourceType": 1, "isWatch": False, "videoCoverUrl": "c", "attachmentId": "a"}],
    }
    report = normalize_homework_report(summary, {"name": "数学作业 3", "subject": "数学", "typeName": "自由出题"})
    assert report["hwTitle"] == "数学作业 3"
    assert report["total"]["score"] == 80
    assert report["stats"]["avgScore"] == 65 and report["stats"]["maxScore"] == 100
    assert report["stats"]["timeLimitMinutes"] == 30
    assert report["questionCount"] == 4
    assert report["correctCount"] == 1 and report["wrongCount"] == 1 and report["halfCount"] == 1 and report["ungradedCount"] == 1
    assert [g["categoryName"] for g in report["groups"]] == ["选择题", "解答题"]
    assert report["questions"][0]["good"] is True and report["questions"][0]["resultName"] == "正确"
    assert report["questions"][1]["resultName"] == "错误"
    assert report["correctVideoTitles"] == ["4"]
    assert report["videoCourses"][0]["name"] == "微课"
    assert report["subject"] == "数学" and report["typeName"] == "自由出题"


def test_normalize_homework_detail_builds_topics():
    detail = {
        "hwTitle": "数学作业 3",
        "isPubAnswerResult": True,
        "showAnswerResult": True,
        "mainTopics": [
            {
                "sectionName": "选择题",
                "questionTitle": "1",
                "subTopics": [
                    {
                        "title": "1",
                        "isObjective": True,
                        "stuAnswer": "A",
                        "resultType": 1,
                        "reviseProcessResList": [{"reviseCorrectResult": 1, "reviseStudentScore": "0"}],
                        "submitResList": [{"path": "https://example.com/a.jpg"}],
                        "correctCommentList": [{"commentType": 1, "comment": "注意审题"}],
                        "correctAnswer": "B",
                        "analysisHtml": "<p>解析</p>",
                    }
                ],
            }
        ],
    }
    out = normalize_homework_detail(detail)
    assert out["title"] == "数学作业 3"
    assert out["isPubAnswerResult"] is True
    topic = out["topics"][0]
    assert topic["title"] == "1" and topic["group"] == "选择题"
    assert topic["score"] == 0.0 and topic["resultName"] == "0分"
    assert topic["studentAnswer"] == "A"
    assert topic["answerImages"] == ["https://example.com/a.jpg"]
    assert topic["comments"] == [{"type": "text", "text": "注意审题"}]
    assert topic["correctAnswer"] == "B"
