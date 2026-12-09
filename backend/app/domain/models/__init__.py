"""공통 데이터 모델(ORM). 설계 설명은 docs/data-model.md.

여기서 모든 모델 모듈을 import해야 Base.metadata에 테이블이 빠짐없이 등록된다
(alembic/env.py와 tests/conftest.py가 이 패키지를 import한다). 새 모듈을 만들면 아래에 추가할 것.
"""

from app.domain.models.academic import (
    Assignment,
    Course,
    CourseModule,
    CourseRelation,
    ModuleItem,
    Submission,
    Term,
)
from app.domain.models.artifacts import Artifact, QuizAttempt, VocabCard
from app.domain.models.base import UTCDateTime, enum_type, utcnow
from app.domain.models.enums import (
    ArtifactKind,
    ClassificationMethod,
    ConnectionStatus,
    FileOrigin,
    LmsProvider,
    ModuleItemKind,
    ProfileItemKind,
    ProjectKind,
    ProjectStatus,
    QuizMethod,
    RelationSource,
    RelationType,
    SearchResultKind,
    Season,
    SimilarKind,
    SimilarResolution,
    SimilarStatus,
    Source,
    SubmissionState,
    SupersedeKind,
    SyncStatus,
)
from app.domain.models.files import AssignmentFile, CollectionFile, File, FileText, SimilarPair, SubmissionFile
from app.domain.models.metrics import (
    AiUsageLog,
    ClassificationEvent,
    EventLog,
    SearchEvent,
    SyncRun,
)
from app.domain.models.profile import ProfileItem, PublicProfile
from app.domain.models.projects import Project, ProjectFile, ProjectLink
from app.domain.models.users import LmsConnection, User

__all__ = [
    # 모델
    "User",
    "LmsConnection",
    "Term",
    "Course",
    "CourseModule",
    "ModuleItem",
    "Assignment",
    "Submission",
    "CourseRelation",
    "File",
    "SimilarPair",
    "FileText",
    "SubmissionFile",
    "AssignmentFile",
    "Artifact",
    "VocabCard",
    "QuizAttempt",
    "Project",
    "ProjectFile",
    "ProjectLink",
    "ProfileItem",
    "PublicProfile",
    "SyncRun",
    "ClassificationEvent",
    "SearchEvent",
    "AiUsageLog",
    "EventLog",
    # 열거형
    "Source",
    "LmsProvider",
    "ConnectionStatus",
    "Season",
    "SimilarKind",
    "SimilarResolution",
    "SimilarStatus",
    "ModuleItemKind",
    "SubmissionState",
    "RelationType",
    "RelationSource",
    "FileOrigin",
    "ArtifactKind",
    "QuizMethod",
    "ProjectKind",
    "ProjectStatus",
    "ProfileItemKind",
    "SupersedeKind",
    "SyncStatus",
    "ClassificationMethod",
    "SearchResultKind",
    # 도우미
    "UTCDateTime",
    "enum_type",
    "utcnow",
]

# 11/19 홈 달력(4번 묶음). 다른 갈래와 겹치지 않게 끝에 덧붙인다
from app.domain.models.calendar import CalendarEvent  # noqa: E402
from app.domain.models.enums import MANUAL_CALENDAR_KINDS, CalendarKind  # noqa: E402

__all__ += ["CalendarEvent", "CalendarKind", "MANUAL_CALENDAR_KINDS"]

from app.domain.models.enums import UserCohort  # noqa: E402  (11/20 6번 묶음)

__all__ += ["UserCohort"]

from app.domain.models.feedback import Feedback, FeedbackKind, FeedbackStatus  # noqa: E402  (11/20 6번 묶음 의견 보내기)

__all__ += ["Feedback", "FeedbackKind", "FeedbackStatus"]
# 11/20 6번 묶음 파일럿 탐색 실험 과제(후보 4). 다른 갈래와 겹치지 않게 끝에 덧붙인다
from app.domain.models.search_tasks import SearchTask, SearchTaskStatus  # noqa: E402

__all__ += ["SearchTask", "SearchTaskStatus"]
from app.domain.models.verification import AiItemGrade, ItemGrade, PairLabel, SimilarLabel  # noqa: E402  (11/20 사람 검증)

__all__ += ["SimilarLabel", "AiItemGrade", "PairLabel", "ItemGrade"]
from app.domain.models.highlights import LectureHighlight  # noqa: E402  (11/26 출제 암시)

__all__ += ["LectureHighlight"]
# 11/26 프로젝트를 과목과 동급으로(courses.kind, courses.project_scope). 다른 갈래와 겹치지 않게 끝에 덧붙인다
from app.domain.models.enums import CollectionType, CourseKind, MaterialKind, ProjectScope  # noqa: E402

__all__ += ["CollectionType", "CourseKind", "ProjectScope"]
# 12/2 자료 종류와 모음에도 넣기
__all__ += ["MaterialKind", "CollectionFile"]
from app.domain.models.notes import CourseNote, NoteBlock, NoteSection  # noqa: E402  (12/4 통합 노트)

__all__ += ["CourseNote", "NoteSection", "NoteBlock"]
from app.domain.models.study import CourseCard, CourseExam  # noqa: E402  (12/7 시험 대비 화면)

__all__ += ["CourseExam", "CourseCard"]
from app.domain.models.slides import SlideCourseMap, SlideDeckPlan, SlideExplanation  # noqa: E402  (슬라이드별 해설)

__all__ += ["SlideCourseMap", "SlideDeckPlan", "SlideExplanation"]
