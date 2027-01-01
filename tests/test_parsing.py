import json

import pytest

from zhixue_scores.api_client import (
    LOGIN_RSA_MODULUS,
    ZhixueClient,
    ZhixueError,
    _to_number,
    encrypt_user_id,
    rc4_hex,
    rsa_encrypt_password,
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


def test_rc4_helper_matches_native_routine():
    assert encrypt_user_id("u-1") == rc4_hex("u-1")
    # RC4("iflytek_pass_edp", "m8GAF0wA") yields 0890af00fb0f119c: the native helper stops at
    # the 0x00 byte, so the value sent by the app is the hex of the bytes before it.
    assert rc4_hex("m8GAF0wA") == "0890af"


def test_rsa_password_matches_pkcs1_block_layout():
    size = (LOGIN_RSA_MODULUS.bit_length() + 7) // 8
    digest = rsa_encrypt_password("secret")
    assert len(digest) == size * 2
    assert digest == digest.lower()
    int(digest, 16)  # pure hex
    # PKCS#1 v1.5 type-2 padding uses random non-zero bytes, so every call differs.
    assert rsa_encrypt_password("secret") != digest
    with pytest.raises(ZhixueError):
        rsa_encrypt_password("x" * 300)


def test_rsa_password_roundtrips_with_a_local_keypair(monkeypatch):
    # Generate a small RSA keypair and verify the wire format: RSA/ECB/PKCS1Padding over the
    # reversed password (what com.iflytek.oauth.commonlogin.c.a() produces).
    import zhixue_scores.api_client as api_mod

    p, q = (1 << 61) - 1, (1 << 89) - 1  # Mersenne primes -> ~150-bit modulus
    n = p * q
    e = 65537
    d = pow(e, -1, (p - 1) * (q - 1))
    monkeypatch.setattr(api_mod, "LOGIN_RSA_MODULUS", n)
    monkeypatch.setattr(api_mod, "LOGIN_RSA_EXPONENT", e)
    hexed = rsa_encrypt_password("sec")
    decrypted = pow(int(hexed, 16), d, n).to_bytes((n.bit_length() + 7) // 8, "big")
    assert decrypted[:2] == b"\x00\x02"
    assert decrypted.endswith(b"\x00ces")  # reversed "sec"
    pad = decrypted[2:-4]
    assert all(b != 0 for b in pad)


class FakeResponse:
    def __init__(self, payload=None, content=b"", headers=None, status=200):
        self._payload = payload
        self.content = content
        self.headers = headers or {}
        self.status_code = status
        self.ok = 200 <= status < 300
        self.text = json.dumps(payload) if payload is not None else ""

    def json(self):
        if self._payload is None:
            raise ValueError("no json")
        return self._payload


class FakeSession:
    """Stubs requests.Session for the passport SSO + casLogin calls only."""

    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def post(self, url, data=None, timeout=None, **kwargs):
        self.calls.append(("POST", url, dict(data or {}), kwargs.get("headers") or {}))
        handler = self.routes[url]
        return handler(dict(data or {}))

    def get(self, url, timeout=None, **kwargs):
        self.calls.append(("GET", url, {}, {}))
        handler = self.routes[url]
        return handler()

    def request(self, method, url, **kwargs):
        data = dict(kwargs.get("data") or {})
        self.calls.append((method, url, data, kwargs.get("headers") or {}))
        handler = self.routes.get(url)
        if handler is not None:
            return handler(data)
        return FakeResponse({"errorCode": 0, "result": "{}"})


def _sso(payload):
    return lambda form: FakeResponse(payload)


def test_login_captcha_fetches_picture_and_encodes_data_url(monkeypatch):
    import zhixue_scores.api_client as api_mod

    def sso(form):
        assert form["method"] == "sso.account.login.captcha"
        assert form["captchaId"] == ""
        assert form["appId"] == "zhixue_parent" and form["client"] == "android"
        assert json.loads(form["extInfo"])["deviceId"] == "dev-1"
        return FakeResponse(
            {
                "code": "success",
                "data": {
                    "captchaId": "cid-1",
                    "captchaType": "pic",
                    "captchaUrl": "https://open.changyan.com/sso/loginCaptcha?captchaId=cid-1",
                },
            }
        )

    session = FakeSession({api_mod.SSO_URL: sso})
    session.routes["https://open.changyan.com/sso/loginCaptcha?captchaId=cid-1"] = lambda: FakeResponse(
        content=b"\xff\xd8JPEG", headers={"Content-Type": "image/jpeg;charset=UTF-8"}
    )
    client = ZhixueClient(device_id="dev-1", device_mac="aa:bb")
    client.session = session
    captcha = client.get_login_captcha()
    assert captcha["captchaId"] == "cid-1" and captcha["captchaType"] == "pic"
    assert captcha["image"].startswith("data:image/jpeg;base64,")
    import base64

    assert base64.b64decode(captcha["image"].split(",", 1)[1]) == b"\xff\xd8JPEG"


def test_login_uses_passport_v2_extend_and_caslogin(monkeypatch):
    import zhixue_scores.api_client as api_mod

    def sso(form):
        method = form["method"]
        if method == "sso.login.account.v2":
            assert form["username"] == "13800000000"
            assert form["captchaType"] == "pic" and form["captchaId"] == "cid-1" and form["captchaCode"] == "ab12"
            assert form["encode"] == "true" and form["encodeType"] == "R2/P"
            key_hex_len = ((LOGIN_RSA_MODULUS.bit_length() + 7) // 8) * 2
            assert len(form["password"]) == key_hex_len
            assert all(c in "0123456789abcdef" for c in form["password"])
            assert json.loads(form["extInfo"])["deviceId"] == "dev-1"
            return FakeResponse(
                {
                    "code": "success",
                    "data": {"tgt": "TGT-1", "at": "AT-RAW", "userId": "u-9", "loginType": "mobile"},
                }
            )
        if method == "sso.extend.tgt":
            assert form["tgt"] == "TGT-1" and form["deviceId"] == "dev-1" and form["appId"] == "zhixue_parent"
            return FakeResponse({"code": "success", "data": {"at": "AT-EXT"}})
        raise AssertionError(method)

    def cas(form):
        assert form == {"at": "AT-EXT", "userId": "u-9"}
        return FakeResponse(
            {
                "errorCode": 0,
                "result": json.dumps({"token": "tok-1", "id": "u-9", "role": "parent", "userInfo": {"name": "爸爸"}}),
            }
        )

    session = FakeSession({api_mod.SSO_URL: sso, api_mod.BASE_URL + "/container/app/login/casLogin": cas})
    client = ZhixueClient(device_id="dev-1", device_mac="aa:bb")
    client.session = session
    info = client.login("13800000000", "secret", "cid-1", "ab12")
    assert info["role"] == "parent"
    assert client.token == "tok-1" and client.user_id == "u-9"
    # The casLogin call must not carry a (stale) token header.
    cas_call = [c for c in session.calls if c[1].endswith("/casLogin")][0]
    assert "sucUserToken" not in cas_call[3]
    assert [c[1].split("/")[-1].split("?")[0] for c in session.calls] == [
        "api", "api", "casLogin",
    ]


def test_login_requires_captcha_before_calling_network():
    client = ZhixueClient()
    with pytest.raises(ZhixueError) as info:
        client.login("13800000000", "pw")
    assert "图形验证码" in str(info.value)
    with pytest.raises(ZhixueError) as info:
        client.login("13800000000", "pw", "cid-1", "")
    assert "图形验证码" in str(info.value)


def test_login_maps_passport_error_codes(monkeypatch):
    import zhixue_scores.api_client as api_mod

    for code, message, keyword in (
        ("mismatched.argument.captcha", "验证码验证失败", "图形验证码错误"),
        ("error.credentials.bad", "bad credentials", "账号或密码错误"),
        ("error.credentials.user.not.exist", "no user", "账号或密码错误"),
        ("error.credentials.user.forbidden", "forbidden", "限制登录"),
        ("error.credentials.bad.multi", "too many", "次数过多"),
        ("password.is.weak", "weak", "密码强度不足"),
    ):
        session = FakeSession(
            {api_mod.SSO_URL: _sso({"code": code, "message": message, "data": {}})}
        )
        client = ZhixueClient(device_id="dev-1")
        client.session = session
        with pytest.raises(ZhixueError) as info:
            client.login("13800000000", "pw", "cid-1", "ab12")
        assert keyword in str(info.value)
        assert info.value.code == code and client.token == ""


def test_login_reports_caslogin_errors(monkeypatch):
    import zhixue_scores.api_client as api_mod

    def sso(form):
        if form["method"] == "sso.login.account.v2":
            return FakeResponse({"code": "success", "data": {"tgt": "T", "at": "A", "userId": "u-9"}})
        return FakeResponse({"code": "success", "data": {"at": "A2"}})

    session = FakeSession(
        {
            api_mod.SSO_URL: sso,
            api_mod.BASE_URL + "/container/app/login/casLogin": lambda form: FakeResponse(
                {"errorCode": 50011, "errorInfo": "invalid"}
            ),
        }
    )
    client = ZhixueClient(device_id="dev-1")
    client.session = session
    with pytest.raises(ZhixueError) as info:
        client.login("13800000000", "pw", "cid-1", "ab12")
    assert "50011" in str(info.value) and client.token == ""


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
