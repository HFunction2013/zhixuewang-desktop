"""Parent H5 mobile-parity modules: AI diagnosis, AI plan, community, messages, profile."""

import json
import urllib.request

from zhixue_scores.server import start_server
from zhixue_scores.service import ZhixueService


USER = {
    "name": "parent",
    "role": "parent",
    "childId": "stu8",
    "school": "英华学校",
    "gradeName": "八年级",
    "className": "8班",
    "children": [
        {"id": "stu8", "name": "韩赋", "school": "英华学校", "gradeName": "八年级", "className": "8班"},
        {"id": "stu7", "name": "小韩", "school": "佛山一中", "gradeName": "高一", "className": "1班"},
    ],
}


class ModulesClient:
    def __init__(self):
        self.token = "ptok"
        self.user_id = "parent1"

    def get_report_user_info(self):
        return {"childrenDTOS": [{"userId": "stu8", "currentChild": True}], "schoolId": "school1"}

    def get_report_student_token(self, student_id):
        return "stoken"

    def get_homework_report_subjects(self, student_id, school_id, student_token=""):
        return [{"code": "02", "name": "数学"}, {"code": "05", "name": "物理"}]

    def get_ai_diagnosis_overview(self, student_id, school_id, subject_code):
        return {
            "examNum": 2, "hwNum": 30, "examPointNum": 120,
            "incErrorTopicNum": 3, "incErrorTopicExamPointNum": 2,
            "term": "秋季学期", "stuRegion": "佛山市", "timeStamp": "2026-12-31",
            "hfExamPointList": ["有理数"],
            "examList": [{"examId": "e1", "examName": "期中考试", "examTime": "2026-11-10", "type": "exam"}],
        }

    def get_ai_diagnosis_month(self, student_id, school_id, subject_code):
        return {"errorTopicList": [{
            "month": "2026-12",
            "errorTopicOneMonth": {
                "errorTopicTotalCount": 12, "topicTotalCount": 80,
                "levelCode": "good", "levelAvgCode": "average",
                "weakExamPointList": [{"key": "一次函数", "value": 0.35}],
                "errorTopicCountList": [{"timePeriod": "第1周", "errTopicCount": 4, "levelAvgErrTopicCount": 6}],
            },
        }]}

    def get_ai_diagnosis_semester(self, student_id, school_id, subject_code):
        return {
            "semester": "2026-2027 秋季学期", "studentName": "韩赋",
            "errorTopicList": {
                "errorTopicTotalCount": 97, "topicTotalCount": 900,
                "levelCode": "good", "weakExamPointList": [{"key": "二次根式", "value": 0.5}],
                "errorTopicCountList": [{"timePeriod": "9月", "errTopicCount": 20, "levelAvgErrTopicCount": 18}],
            },
        }

    def get_ai_plan_weeks(self, student_id, school_id):
        return {
            "beginTime": "2026-08-14", "endTime": "2027-02-04", "currentTerm": "01",
            "weekList": [
                {"weekStart": "2026-12-28", "weekEnd": "2027-01-03", "weekDays": 7, "monthWeek": "12月第5周"},
                {"weekStart": "2027-01-04", "weekEnd": "2027-01-10", "weekDays": 7, "monthWeek": "1月第1周"},
            ],
        }

    def get_ai_plan_state(self, student_id, school_id, subject_code, week, term):
        return {"studyStatus": True, "currentStudyStatus": "studying"}

    def get_ai_plan_chapters(self, student_id, school_id, subject_code, week, term):
        return [{
            "resourceId": "r1", "sourceId": "s1", "resourceName": "一次函数复习",
            "estimatedStudyDuration": "30分钟",
            "knowledgeList": [{"knowledgeId": "k1", "knowledgeName": "一次函数图象", "studyStatus": "1", "hasKnowledgeResource": True}],
        }]

    def get_community_feed(self, page=1, page_size=10):
        return [{
            "id": "p1", "title": "开学攻略", "createTime": 1630000000000,
            "likeCount": 3, "viewCount": 20, "commentCount": 1,
            "user": {"userName": "智学网"},
            "content": json.dumps({"content": "正文内容", "images": ["https://img/a.png"]}, ensure_ascii=False),
        }]

    def get_message_has_new(self):
        return [{"name": "noticeMessage", "hasNewMessage": True}]

    def get_notice_messages(self):
        return [{"id": "m1", "title": "系统升级通知", "content": "今晚升级", "createTime": 1630000000000}]

    def get_activity_messages(self, page=1, page_size=20):
        return [{"id": "m2", "messageTitle": "活动消息", "messageContent": "欢迎参加", "pushTime": 1630000000}]

    def get_sns_messages(self, page=1, page_size=20):
        return []

    def get_vip_status(self, student_id, school_id):
        return {"pkgExpireFlag": True, "pkgName": "优学计划", "pkgRemainingDay": 30, "pkgEndTime": "2027-02-01"}

    def get_phase_report(self, subject_code, student_id, school_id):
        return {
            "istPurchased": False, "homeworkCount": 12, "examCount": 2,
            "stuPracticeCount": 4, "classPracticeCount": 6, "weakKnowledgeCount": 3,
            "conqueredCount": 5, "toConquerCount": 2, "suggestPracticeCount": 1,
            "conqueredKnowledges": [{"knowledgeName": "一元二次方程"}],
            "toConquerKnowledges": [{"knowledgeName": "二次函数"}],
            "expectEffectKnowledges": [],
        }

    def get_photo_correct_auth(self):
        return [{"id": "HOLIDAY_ASSIGNMENT", "title": "任意作业"},
                {"id": "PHOTO_GRADING_ERROR_BOOK", "title": "AI错题本"}]

    def get_parent_academic_years(self):
        return [{"name": "2026-2027学年", "code": "2026-2027", "beginTime": "1786636800000", "endTime": "1801756799000"}]

    def get_ai_correct_records(self, student_id, subject_code, cur_page=1, page_size=20, begin_ms="", end_ms=""):
        return [{"homeworkId": "hw1", "homeworkName": "物理晚练", "generateTime": "2026-12-30",
                 "subjectCode": "05", "status": "finished", "wrongNum": 2}]

    def get_any_correct_records(self, student_id, subject_code, source_type, page=1, page_size=20, begin_sec=0, end_sec=0):
        return {"totalCount": 1, "list": [{"taskId": "t1", "homeworkName": "任意作业", "createdAt": "2026-12-29",
                                           "subjectCode": subject_code, "status": 2, "wrongNum": 1}]}

    def get_photo_history(self, student_id, page_index=1, page_size=10):
        return [{"homeworkId": "h1", "title": "历史作业", "wrongNum": 1, "rightNum": 9, "createdAt": "2026-12-28"}]

    def get_vocabulary_report(self, student_id, school_id):
        return {"unSubmittedHomeworkCount": 2, "monthList": [{"month": "2026-12", "list": [{"name": "词汇练习1", "score": 90}]}]}


def make_service(tmp_path):
    service = ZhixueService(tmp_path)
    service.client = ModulesClient()
    service.user = dict(USER)
    return service


def test_ai_diagnosis_normalizes_overview_semester_and_months(tmp_path):
    data = make_service(tmp_path).get_ai_diagnosis("02")
    assert data["subjectCode"] == "02" and data["subjectName"] == "数学"
    assert data["overview"]["hwNum"] == 30 and data["overview"]["recentExams"][0]["typeName"] == "考试"
    assert data["semester"]["trend"]["total"] == 97 and data["semester"]["trend"]["levelLabel"] == "良好"
    assert data["months"][0]["month"] == "2026-12" and data["months"][0]["trend"]["counts"][0]["count"] == 4
    assert data["months"][0]["trend"]["weakPoints"][0]["name"] == "一次函数"


def test_ai_plan_weeks_and_chapter_detail(tmp_path):
    service = make_service(tmp_path)
    plan = service.get_ai_plan()
    assert plan["currentTerm"] == "01" and len(plan["weeks"]) == 2
    detail = service.get_ai_plan_detail("02", "2026-12-28")
    assert detail["subjectName"] == "数学" and detail["state"]["currentStudyStatus"] == "studying"
    assert detail["chapters"][0]["resourceName"] == "一次函数复习"
    assert detail["chapters"][0]["points"][0]["knowledgeName"] == "一次函数图象"


def test_community_messages_and_profile(tmp_path):
    service = make_service(tmp_path)
    feed = service.get_community_feed()
    assert feed["items"][0]["title"] == "开学攻略" and feed["items"][0]["images"] == ["https://img/a.png"]
    msgs = service.get_messages()
    assert msgs["summary"]["noticeMessage"] is True
    assert msgs["notice"][0]["title"] == "系统升级通知" and msgs["activity"][0]["title"] == "活动消息"
    extra = service.get_profile_extra()
    assert extra["vip"]["active"] is True and extra["vip"]["pkgName"] == "优学计划"
    assert [c["current"] for c in extra["children"]] == [True, False]


def test_mobile_module_routes_served(tmp_path):
    service = make_service(tmp_path)
    server, port = start_server(service, 0)
    try:
        for path, key in [
            ("/api/ai-diagnosis?subjectCode=02", "semester"),
            ("/api/ai-plan", "weeks"),
            ("/api/ai-plan/detail?subjectCode=02&week=2026-12-28", "chapters"),
            ("/api/community", "items"),
            ("/api/messages", "notice"),
            ("/api/profile-extra", "vip"),
        ]:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
            assert key in payload["data"], path
    finally:
        server.shutdown()


def test_phase_photo_vocabulary_modules(tmp_path):
    service = make_service(tmp_path)
    phase = service.get_phase_report("02")
    assert phase["subjectName"] == "数学" and phase["homeworkCount"] == 12
    assert phase["weakPoints"] == ["二次函数"] and phase["masteredPoints"] == ["一元二次方程"]
    any_rec = service.get_photo_records("HOLIDAY_ASSIGNMENT", "02")
    assert any_rec["sourceType"] == "HOLIDAY_ASSIGNMENT" and any_rec["items"][0]["title"] == "任意作业"
    ai_rec = service.get_photo_records("PHOTO_GRADING_ERROR_BOOK", "05")
    assert ai_rec["items"][0]["title"] == "物理晚练" and ai_rec["items"][0]["wrongCount"] == 2
    hist = service.get_photo_history()
    assert hist["items"][0]["rightCount"] == 9 and hist["items"][0]["wrongCount"] == 1
    vocab = service.get_vocabulary()
    assert vocab["unSubmittedCount"] == 2 and vocab["months"][0]["month"] == "2026-12"
