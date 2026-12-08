"""공통 데이터 모델에서 쓰는 열거형(Enum).

- DB에는 각 멤버의 "값"(문자열)이 저장된다. 예: Source.CANVAS → "canvas", Season.FALL → "FALL".
- DB 쪽은 VARCHAR(32)이고 CHECK 제약이 없다 → 값을 추가할 때는 이 파일만 고치면 된다(마이그레이션 불필요).
  값의 이름을 바꾸거나 지울 때는 기존 행을 고치는 마이그레이션이 필요하다.
- SQLAlchemy를 import하지 않는 순수 파이썬 모듈이다(정규화 함수에서도 가져다 쓴다).
"""

from enum import StrEnum


# ---------- 출처 ----------


class Source(StrEnum):
    """행이 어디서 왔는가. (소유 범위, source, external_id) 조합으로 중복을 막는다."""

    CANVAS = "canvas"
    MOODLE = "moodle"
    MANUAL = "manual"  # 사용자가 다모아에서 직접 입력·업로드


class LmsProvider(StrEnum):
    """연동하는 LMS 종류. 값은 Source와 같은 문자열을 쓴다."""

    CANVAS = "canvas"
    MOODLE = "moodle"


class ConnectionStatus(StrEnum):
    ACTIVE = "ACTIVE"
    ERROR = "ERROR"  # 마지막 동기화가 인증·권한 오류 등으로 실패
    DISCONNECTED = "DISCONNECTED"  # 사용자가 연동 해제


# ---------- 학사 ----------


class Season(StrEnum):
    """학기 구분. 정렬 순서는 SPRING(1학기) < SUMMER(여름) < FALL(2학기) < WINTER(겨울) < OTHER."""

    SPRING = "SPRING"  # 1학기
    SUMMER = "SUMMER"  # 여름·하계 계절학기
    FALL = "FALL"  # 2학기
    WINTER = "WINTER"  # 겨울·동계 계절학기
    OTHER = "OTHER"  # "기본 학기", "Default Term" 등 해석 불가


class CourseKind(StrEnum):
    """과목 종류(11/26 최재원 결정: 프로젝트를 과목과 같은 급으로, courses 표에 합침).

    LECTURE: 수업 과목(eClass에서 온 과목, 기존 행 전부). PROJECT: 사용자가 직접 만든 프로젝트 과목.
    프로젝트의 포트폴리오 내용(템플릿 칸·역할·기간·상태·링크·공개)은 projects 표가 이 과목을 가리키며 들고 있다.
    """

    LECTURE = "LECTURE"
    PROJECT = "PROJECT"
    # 11/29 모음(11/28 팀 회의 '과목·프로젝트 말고도 여러 가지를 담기', 최재원 선택 '종류 몇 개 + 자유 모음 둘 다').
    # 사용자가 이름을 짓는 자료 칸. 프로젝트와 달리 포트폴리오 내용(projects 행)·기간·상태가 없고, 종류(collection_type)만 있다
    COLLECTION = "COLLECTION"


class CollectionType(StrEnum):
    """모음의 종류(11/29, 정한 값). 화면에서 묶어 보이고 아이콘을 다르게 할 뿐 분류·과목 화면 처리는 같다.

    OTHER는 종류를 정하지 않은 자유 모음(이름만)."""

    STUDY = "STUDY"  # 개인 공부
    EXAM = "EXAM"  # 자격증·시험
    CLUB = "CLUB"  # 동아리
    ACTIVITY = "ACTIVITY"  # 대외활동
    CAREER = "CAREER"  # 취업 준비
    OTHER = "OTHER"  # 기타(자유 모음)


# 화면·내보내기에 쓰는 모음 종류 이름(이 순서가 사이드바·목록 순서)
COLLECTION_TYPE_LABEL: dict[CollectionType, str] = {
    CollectionType.STUDY: "개인 공부",
    CollectionType.EXAM: "자격증·시험",
    CollectionType.CLUB: "동아리",
    CollectionType.ACTIVITY: "대외활동",
    CollectionType.CAREER: "취업 준비",
    CollectionType.OTHER: "기타",
}


class ProjectScope(StrEnum):
    """프로젝트 과목의 학교 안·밖 구분(11/26). 화면에서 나눠 보일 뿐 분류·과목 화면·검색 처리는 같다."""

    SCHOOL = "SCHOOL"  # 학교 프로젝트(수업 팀플, 교내 동아리·학과 활동)
    EXTERNAL = "EXTERNAL"  # 학교 밖 활동(대외활동, 공모전, 개인 프로젝트)


class ModuleItemKind(StrEnum):
    """주차 모듈 안의 항목 종류. Canvas의 type 값을 LMS 중립 이름으로 옮긴 것."""

    FILE = "FILE"
    PAGE = "PAGE"
    ASSIGNMENT = "ASSIGNMENT"
    QUIZ = "QUIZ"
    DISCUSSION = "DISCUSSION"
    EXTERNAL_TOOL = "EXTERNAL_TOOL"  # 중앙대는 대부분 이것(LearningX 강의자료)
    EXTERNAL_URL = "EXTERNAL_URL"
    SUBHEADER = "SUBHEADER"
    OTHER = "OTHER"


class SubmissionState(StrEnum):
    UNSUBMITTED = "UNSUBMITTED"
    SUBMITTED = "SUBMITTED"
    GRADED = "GRADED"
    PENDING_REVIEW = "PENDING_REVIEW"
    OTHER = "OTHER"


class RelationType(StrEnum):
    """과목 간 관계(우선순위 낮음)."""

    PREREQUISITE = "PREREQUISITE"  # 선수과목
    OVERLAP = "OVERLAP"  # 내용이 겹침
    RELATED = "RELATED"


class RelationSource(StrEnum):
    MANUAL = "manual"
    CATALOG = "catalog"  # 학교 교육과정표
    AI = "ai"


# ---------- 파일·산출물 ----------


class FileOrigin(StrEnum):
    LMS_SUBMISSION = "LMS_SUBMISSION"  # LMS 과제 제출물 첨부
    USER_UPLOAD = "USER_UPLOAD"  # 사용자가 올린 학습 자료(필기 등)
    PROFILE_EVIDENCE = "PROFILE_EVIDENCE"  # 자격증·수상 증빙
    PROJECT = "PROJECT"  # 프로젝트·대외활동 자료
    LMS_MATERIAL = "LMS_MATERIAL"  # eClass 주차 항목(LearningX)에서 받은 강의 자료 원본(12/6). external_id = "lx:<원본 번호>"


class ArtifactKind(StrEnum):
    """산출물 도구 종류. 새 도구를 추가하면 여기에 값을 더한다."""

    VOCAB = "VOCAB"  # 단어장(카드는 vocab_cards)
    FLOWCHART = "FLOWCHART"  # 순서도·플로우차트
    MINDMAP = "MINDMAP"
    SUMMARY = "SUMMARY"  # 단권화 요약본(11/16)
    QUIZ = "QUIZ"  # 빈칸·예상문제(문제 풀이 포함, 11/16)
    COMPARE = "COMPARE"  # 강의안-필기 교차분석(11/16)
    OTHER = "OTHER"


class QuizMethod(StrEnum):
    """퀴즈 문제를 만든 방법."""

    RULE = "rule"  # 카드에서 규칙으로 생성(비용 0)
    AI = "ai"  # LLM 생성(ai_usage_logs에 비용 기록)


# ---------- 프로젝트·프로필 ----------


class ProjectKind(StrEnum):
    TEAM_PROJECT = "TEAM_PROJECT"
    PERSONAL_PROJECT = "PERSONAL_PROJECT"
    EXTRACURRICULAR = "EXTRACURRICULAR"  # 대외활동
    CONTEST = "CONTEST"  # 공모전
    # 12/8 모음을 프로젝트로 합침(최재원 선택 '모음을 프로젝트로 옮김'). 예전 모음 종류(대외활동은 위 EXTRACURRICULAR)
    STUDY = "STUDY"  # 개인 공부
    EXAM = "EXAM"  # 자격증·시험
    CLUB = "CLUB"  # 동아리
    CAREER = "CAREER"  # 취업 준비
    OTHER = "OTHER"  # 기타


class ProjectStatus(StrEnum):
    PLANNED = "PLANNED"
    IN_PROGRESS = "IN_PROGRESS"
    COMPLETED = "COMPLETED"
    ARCHIVED = "ARCHIVED"  # 대시보드에서 숨김


class ProfileItemKind(StrEnum):
    AWARD = "AWARD"  # 수상
    CERTIFICATION = "CERTIFICATION"  # 자격증
    LANGUAGE_SCORE = "LANGUAGE_SCORE"  # 어학 점수


# ---------- 지표 로그 ----------


class SyncStatus(StrEnum):
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    PARTIAL = "PARTIAL"  # 일부 과목 실패(errors에 기록)
    FAILED = "FAILED"


class ClassificationMethod(StrEnum):
    """업로드 파일의 과목·주차를 제안한 방법(M2)."""

    RULE = "rule"  # 파일명·날짜 규칙
    RULE_SIMILARITY = "rule_similarity"  # 규칙 + 내용 유사도(자체 구현, app/domain/classify)
    AI = "ai"  # LLM


class SearchResultKind(StrEnum):
    """검색 결과로 클릭할 수 있는 대상의 종류(M3)."""

    COURSE = "COURSE"
    ASSIGNMENT = "ASSIGNMENT"
    SUBMISSION = "SUBMISSION"
    FILE = "FILE"
    MODULE_ITEM = "MODULE_ITEM"  # 11/16 검색: eClass 주차 항목(강의 자료)
    ARTIFACT = "ARTIFACT"
    PROJECT = "PROJECT"
    PROFILE_ITEM = "PROFILE_ITEM"
    OTHER = "OTHER"


# ---------- 유사 파일 정리함(11/16, 인수인계 9절 중복·버전 처리) ----------


class SimilarKind(StrEnum):
    """두 파일이 왜 유사 파일로 묶였는가(app/domain/similar/detect.py)."""

    SAME = "same"  # 내용이 바이트까지 같다
    SIMILAR = "similar"  # 본문이 많이 겹친다(같은 문서의 다른 판)
    NAME = "name"  # 본문이 없는 파일인데 이름이 같다


class SimilarStatus(StrEnum):
    OPEN = "open"  # 정리함에 보인다
    RESOLVED = "resolved"  # 사용자가 처리했다


class SimilarResolution(StrEnum):
    """11/4 회의 선택지. 합치기는 11/16 최재원 결정으로 '버전으로 묶기'."""

    OVERWRITE = "overwrite"  # 한쪽만 남기고 다른 쪽은 백업본으로
    KEEP_BOTH = "keep_both"  # 둘 다 남김(이름을 바꿀 수 있음)
    MERGE = "merge"  # 한 파일의 버전으로 묶음(최신 하나만 목록에 보임)
    NOT_SIMILAR = "not_similar"  # 11/19: 비슷하지 않음(잘못 묶인 쌍). 파일은 그대로 두고 다시 제안하지 않는다


class SupersedeKind(StrEnum):
    """목록에서 빠진 파일이 어떤 상태인가. 유사 파일 정리는 지우지 않는다(인수인계 9절 '삭제하지 않고 백업본으로 둠').
    사용자가 대표 파일을 직접 지우면 그 옛 판도 함께 지운다(11/19 결정 11, services/my_files.py)."""

    BACKUP = "backup"  # 덮어쓰기로 밀려난 백업본(백업함에서 되살릴 수 있음)
    VERSION = "version"  # 버전으로 묶인 이전 판(최신 파일에서 볼 수 있음)


class MaterialKind(StrEnum):
    """과목 안 자료 종류(12/2 최재원 선택 '종류 세 구역'). 과목 화면을 강의 자료 / 과제물과 필기물 / 출제 암시로 나눈다.
    files.material_kind에는 사용자가 직접 고른 값만 저장하고, 비어 있으면 services/material_kind.py가 추론한다."""

    LECTURE = "LECTURE"  # 강의 자료: 교수님 강의안, 강의 녹음 전사본
    NOTE = "NOTE"  # 내 필기·정리
    ASSIGNMENT = "ASSIGNMENT"  # 과제물·보고서
    OTHER = "OTHER"  # 그 밖
    SUMMARY = "SUMMARY"  # 내 요약: Notion·Google Docs·GoodNotes에서 만든 시험 요약을 올린 것(12/7 시험 대비 화면 '요약 추가')


# ---------- 홈 달력(11/19, 결정 4) ----------


class CalendarKind(StrEnum):
    """달력 일정 종류. 앞의 넷은 사용자가 직접 넣고, 뒤의 둘은 eClass 동기화가 넣는다(제목·시각·링크만)."""

    PERSONAL = "personal"  # 개인
    TEAM = "team"  # 팀플
    EXAM = "exam"  # 시험
    CLASS = "class"  # 수업(보통 매주 반복)
    LMS_EVENT = "lms_event"  # eClass 일정(Canvas calendar_events, type=event)
    LMS_ANNOUNCEMENT = "lms_announcement"  # eClass 공지(올린 시각에 표시)


# 사용자가 직접 넣을 수 있는 종류
MANUAL_CALENDAR_KINDS = frozenset({CalendarKind.PERSONAL, CalendarKind.TEAM, CalendarKind.EXAM, CalendarKind.CLASS})


# ---------- 파일럿 운영(11/20, 6번 묶음, 결정 11) ----------


class UserCohort(StrEnum):
    """사용자 구분. 지표를 '파일럿만'으로 셀 때 PILOT만 넣는다(팀·시연·시험 계정은 뺀다).

    가입 코드로 정한다(SIGNUP_CODE는 TEAM, PILOT_SIGNUP_CODE는 PILOT). 시연 합성 데이터 스크립트는 DEMO,
    시험 자동화 계정은 TEST로 둔다. 기존 사용자는 마이그레이션 d1e2f3a4b5c6에서 TEAM(시연 표시가 있으면 DEMO)이 됐다.
    """

    TEAM = "team"  # 팀원(개발·리허설 기록이 섞임)
    PILOT = "pilot"  # 파일럿 참가자
    DEMO = "demo"  # 시연 합성 데이터 계정(scripts/seed_demo.py)
    TEST = "test"  # 시험 자동화 계정
