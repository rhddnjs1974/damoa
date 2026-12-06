"""파일 업로드 → 저장 → 본문 추출 → 자동 분류 → M2 기록 (자체 구현).

- 실물은 storage_dir/uploads/<해시 앞 2자리>/<sha256><확장자>에 둔다. 같은 내용이면 실물은 하나만 두고
  files 행은 따로 만든다(9절: 올릴 때 묻지 않고 전부 저장, 중복은 나중에 별도 탭에서 정리).
- 분류 결과는 바로 파일에 적용한다(과목·학기·주차). 사용자가 고치면 correct_file()이 classification_events에
  확정값을 남기고, 그 차이가 "자동 분류 수정률"(멘토 제안 지표)이 된다.
- 분류를 못 한 파일도 이벤트를 남긴다(제안 = 없음). 사용자가 과목을 넣으면 수정으로 센다.
- 놓는 자리(11/19 4번 묶음, 후보 8): 과목 카드(course_id), 과목 화면 주차 칸(course_id + week_no),
  달력 날짜 칸(drop_date: 과목은 내용으로 자동 분류하고 주차는 그 날짜로). 앞의 둘은 사용자가 자리를 정한 것이라
  분류 기록을 남기지 않고(M2에서 빠짐), 날짜 칸은 과목을 자동으로 정하므로 기록을 남긴다(M2에 들어감, 방식 drop_date).
  놓은 날짜는 파일 하나의 학기 기간·마감 근처 근거와 주차에만 쓴다. 같이 올린 파일·이전 파일과 견주는 수정 시각 근거는
  실제 수정 시각으로 본다(검토에서 찾음: 모든 파일을 같은 정오로 보면 '수정 시각이 가까운 파일' 근거가 늘 켜졌다).
- 이미 정리된 폴더 올리기(11/28 팀 회의): 파일마다 assigned(사용자가 확인한 과목·주차, 과목 없음 = 분류 안 됨). 과목 카드처럼
  사용자가 정한 자리라 분류 기록을 남기지 않는다(M2에서 빠짐). 짝 맞추기는 services/folder_match.py.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path, PurePath

import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.domain.classify import (
    BatchFile,
    CourseCandidate,
    PriorFile,
    Suggestion,
    TfIdf,
    apply_batch_context,
    apply_prior_context,
    classify,
    classify_batch,
    load_candidates,
    load_prior_files,
    place_in_course,
)
from app.domain.classify.classifier import Ranked
from app.domain.classify.loader import term_windows
from app.domain.models import (
    ClassificationEvent,
    ClassificationMethod,
    Course,
    CourseModule,
    File,
    FileOrigin,
    FileText,
    ModuleItem,
    Source,
    Term,
    User,
    utcnow,
)
from app.domain.normalize.term import MAX_WEEK_NO, MIN_WEEK_NO
from app.domain.services.course_weeks import week_of_day
from app.domain.services.enrich import plan_on_upload
from app.domain.services.metrics import decide_classification, log_event, record_classification
from app.domain.services.similar_files import NewPair, PairHint, find_new_pairs_safely, hints_for
from app.domain.services.skip_rules import SKIP_LABEL, upload_skip_reason
from app.integrations.extract import extract_text

__all__ = [
    "MAX_FILES_PER_REQUEST",
    "MAX_UPLOAD_BYTES",
    "SORTED_FOLDER_EVENT",
    "Assigned",
    "Placement",
    "UploadInput",
    "UploadResult",
    "apply_correction",
    "confirm_file",
    "correct_file",
    "ensure_local_blob",
    "latest_event",
    "release_item_if_moved",
    "store_uploads",
]

MAX_UPLOAD_BYTES = 50 * 1024 * 1024
MAX_FILES_PER_REQUEST = 30
# 과목 화면에 놓은 파일이 내용으로는 다른 과목으로 보인다고 알릴 확신(정한 값). 판단 창의 '확인 필요'(0.5)보다 높게 잡아
# 직접 놓은 자리를 쉽게 의심하지 않는다
ELSEWHERE_CONFIDENCE = 0.6
_SAFE_SUFFIX = re.compile(r"^\.[a-z0-9]{1,10}$")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


LOCAL_FOLDER_TAG = "local_folder"  # 로컬 폴더 후보에서 승인해 올린 파일의 분류 기록(classification_events.experiment_tag)
DROP_DATE_TAG = "drop_date"  # 달력 날짜 칸에 놓아 올린 파일의 분류 기록(과목은 자동, 주차는 날짜로)
# 이미 정리된 폴더 올리기(11/28). 사용자가 정한 자리라 classification_events에 남기지 않고(M2에서 빠짐), 쓰임만 요청마다
# event_logs에 수로 남긴다(파일·폴더·과목 이름은 남기지 않음)
SORTED_FOLDER_EVENT = "upload.sorted_folder"
# 날짜 칸에 놓을 수 있는 날짜 범위(달력이 잘못된 값을 보내도 학기 계산이 엉뚱해지지 않게)
MIN_DROP_DATE = date(2000, 1, 1)
MAX_DROP_DATE = date(2100, 12, 31)


@dataclass(frozen=True)
class Placement:
    """로컬 폴더 후보 화면에서 사용자가 승인한 자리(11/16 결정: 후보만 보여 주고 적용은 사용자가).

    course_id·week_no: 사용자가 승인한(고쳤을 수도 있는) 자리. suggested_*: 후보 화면이 처음 보인 제안.
    둘을 분류 기록에 남겨 자동 분류 수정률(M2)에 들어가게 한다.
    """

    course_id: uuid.UUID | None
    week_no: int | None
    suggested_course_id: uuid.UUID | None
    suggested_week: int | None
    confidence: float | None = None


@dataclass(frozen=True)
class Assigned:
    """이미 정리된 폴더 올리기(11/28 팀 회의)에서 사용자가 확인한 자리. 사용자가 정한 자리라 분류 기록을 남기지 않는다.

    course_id: 폴더와 짝지은 과목(사용자가 확인·고친 것). None이면 '분류 안 됨으로 넣기'(과목 없이 저장).
    week_no: 주차 폴더에서 읽은 주차. 없으면 과목 카드에 놓을 때처럼 이름·날짜로 주차를 찾는다(프로젝트 과목은 주차 없음).
    """

    course_id: uuid.UUID | None
    week_no: int | None = None


@dataclass(frozen=True)
class UploadInput:
    filename: str
    content_type: str | None
    data: bytes
    modified_at: datetime | None = None  # 브라우저가 알려 준 파일 수정 시각
    relative_path: str | None = None  # 폴더를 끌어 놓았을 때 브라우저가 알려 준 상대 경로("proj01/report_images/a.png")
    placement: Placement | None = None  # 로컬 폴더 후보에서 승인한 자리. 있으면 다시 분류하지 않고 그 자리에 넣는다
    assigned: Assigned | None = None  # 이미 정리된 폴더 올리기에서 확인한 자리. 있으면 분류하지 않고 기록도 남기지 않는다


@dataclass
class UploadResult:
    file: File
    text_method: str
    text_chars: int
    event: ClassificationEvent | None  # 과목 카드에 직접 놓은 파일은 자동 분류가 아니라 기록하지 않는다(M2에서 뺌)
    suggestion: Suggestion
    duplicate_of: File | None
    # 달력 날짜 칸에 놓은 날짜. 과목을 못 찾았을 때 판단 창에서 과목을 고르면 이 날짜로 주차를 정한다(correct_file의 drop_date)
    drop_date: date | None = None
    # 이 파일로 새로 생긴 유사 쌍(11/19, 결정 5: 판단 창의 고르지 않아도 되는 한 줄). duplicate_of와 같은 쌍은 빼고
    # duplicate_pair_id로 옮긴다(같은 상대를 두 번 알리지 않게)
    similar: list[PairHint] = field(default_factory=list)
    duplicate_pair_id: uuid.UUID | None = None  # duplicate_of와의 '같은 내용' 쌍(정리함에서 보기 링크)


def clean_filename(name: str) -> str:
    """경로를 떼고(윈도우 \\ 포함) 제어 문자를 지운 표시용 이름."""
    base = re.split(r"[\\/]", name or "")[-1]
    # NFC: 맥 브라우저는 한글 이름을 자모로 푼 형태(NFD)로 줄 때가 있어 검색어와 글자가 달라진다(11/16 검색 검토)
    base = unicodedata.normalize("NFC", _CONTROL.sub("", base)).strip()
    return base[:255] or "(이름 없음)"


def _storage_key(sha256: str, filename: str) -> str:
    suffix = PurePath(filename).suffix.lower()
    if not _SAFE_SUFFIX.match(suffix):
        suffix = ""
    return f"uploads/{sha256[:2]}/{sha256}{suffix}"


def _write_blob(storage_dir: Path, key: str, data: bytes) -> None:
    # 같은 키(같은 내용)가 이미 있어도 다시 쓴다(11/19 검토 6번). 다만 이것만으로는 지우기와 겹칠 때를 다 막지 못한다:
    # 여기서 쓴 뒤 행을 넣기 전에 파일 지우기(app/api/files.py _remove_local)가 잠금을 잡고 지울 수 있다. 그래서 행을 넣은 뒤
    # ensure_local_blob으로 한 번 더 본다(11/20 재검토 1번)
    path = storage_dir / key
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".{uuid.uuid4().hex}.tmp")
    tmp.write_bytes(data)
    try:
        tmp.replace(path)
    except OSError:
        # Windows는 다른 요청이 읽고 있는 파일을 바꾸지 못한다. 그때 실물은 이미 있고 내용도 같다
        tmp.unlink(missing_ok=True)
        if not path.exists():
            raise


def ensure_local_blob(storage_dir: Path, key: str, data: bytes) -> None:
    """내 PC 저장: 이 키를 쓰는 files 행을 flush한 뒤에 부른다. 실물이 없으면 다시 쓴다(11/20 재검토 1번).

    내 PC 저장은 같은 내용을 사용자 구분 없이 실물 하나로 두므로, 지우는 요청 A(app/api/files.py _remove_local)와 올리는
    요청 B가 같은 키를 두고 겹칠 수 있다. A는 files 쓰기 잠금을 잡은 채 '이 키를 쓰는 행이 없음'을 보고 지운 뒤 commit한다.
    B의 행 INSERT(flush)는 그 잠금과 부딪혀 순서가 정해진다.
    - SQLite: A의 쓰기 문장과 B의 INSERT는 둘 다 RESERVED 잠금이 있어야 하고, 한 번에 한 연결만 가진다.
    - PostgreSQL: A의 LOCK TABLE files IN SHARE MODE와 B의 INSERT가 잡는 ROW EXCLUSIVE는 서로 막는다.
    그래서 B의 flush가 끝난 때는 (가) A가 이미 지우고 commit했거나(실물이 없을 수 있음) (나) A가 아직 잠금을 못 잡아 B가
    commit할 때까지 기다리고, 그 뒤 B의 행을 보고 지우지 않는다. 이 둘뿐이다. (가)이면 여기서 다시 쓰고, (나)이면 실물이 있다.
    B가 flush 전에 _write_blob만으로 끝내면 (가)에서 행만 남고 실물이 없었다
    (시험: tests/test_my_files.py test_local_blob_comes_back_when_delete_slips_between_write_and_row).
    """
    if not (storage_dir / key).is_file():
        _write_blob(storage_dir, key, data)


MAX_FOLDER_DEPTH = 10
MAX_FOLDER_NAME = 100


def folder_of(relative_path: str | None) -> str | None:
    """상대 경로에서 폴더 부분만 꺼낸다. 분류 근거로만 쓰고 저장하지 않는다.

    "proj01/report_images/a.png" → "proj01/report_images". 폴더가 없으면 None.
    ".", "..", 빈 이름, 제어 문자는 버리고, 깊으면 파일에 가까운 MAX_FOLDER_DEPTH개만 남긴다.
    """
    if not relative_path:
        return None
    parts = [_CONTROL.sub("", p).strip()[:MAX_FOLDER_NAME] for p in relative_path.replace("\\", "/").split("/")[:-1]]
    parts = [p for p in parts if p not in ("", ".", "..")][-MAX_FOLDER_DEPTH:]
    return "/".join(parts) or None


def _file_date(modified_at: datetime | None, now: datetime) -> datetime:
    """브라우저가 준 수정 시각이 그럴듯하면 쓰고, 아니면 지금."""
    if modified_at is None or modified_at.tzinfo is None:
        return now
    if datetime(2000, 1, 1, tzinfo=modified_at.tzinfo) <= modified_at <= now + timedelta(days=1):
        return modified_at
    return now


def store_uploads(
    session: Session,
    user: User,
    uploads: Sequence[UploadInput],
    storage_dir: Path,
    now: datetime | None = None,
    course_id: uuid.UUID | None = None,
    stored_keys: Sequence[str] | None = None,
    week_no: int | None = None,
    drop_date: date | None = None,
) -> list[UploadResult]:
    """여러 파일을 한 번에 저장·분류하고 commit한다. 후보(과목 프로필)는 한 번만 만든다.

    한 요청으로 온 파일은 사용자가 한 번에 끌어 놓은 묶음이므로 묶음으로 분류한다(classify_batch).
    course_id를 주면(홈의 과목 카드에 놓음) 그 과목에 넣고 주차만 찾는다. 자동 분류가 아니므로
    classification_events에 남기지 않는다(자동 분류 수정률 M2에 섞이지 않게).
    stored_keys: 실물이 이미 다른 곳(배포 서버의 Vercel Blob)에 있으면 그 키. 이때는 저장 폴더에 쓰지 않는다.
    week_no: course_id와 함께 주면(과목 화면 주차 칸에 놓음) 그 주차로 고정한다. 역시 기록하지 않는다.
    drop_date: 달력 날짜 칸에 놓았을 때 그 날짜(한국 날짜). 과목은 자동 분류로 정하고, 주차는 그 과목 학기의
    몇 주차인지로 정한다(학기 기간 밖이면 분류가 찾은 주차). 파일 하나의 날짜 근거(학기 기간·마감 근처)도 이 날짜로 본다.
    같이 올린 파일·이전 파일과 견주는 수정 시각 근거는 실제 수정 시각으로 본다. 파일의 modified_at도 바꾸지 않는다.
    자동 분류이므로 기록을 남긴다(experiment_tag=drop_date).
    course_id는 본인 과목이면 분류 후보에서 빠진 과목(기간이 지나 eClass가 id만 주는 과목)도 받는다. 학기 정보가
    없으므로 주차를 찾지 않고 주차 미정으로 넣는다(week_no를 함께 주면 그 주차).
    파일마다 assigned가 있으면(이미 정리된 폴더 올리기) 분류하지 않고 그 자리에 넣으며 분류 기록을 남기지 않는다.
    한 요청은 모두 assigned이거나 모두 아니어야 하고, course_id·week_no·drop_date·placement와 함께 줄 수 없다(_check_assigned).
    """
    if stored_keys is not None and len(stored_keys) != len(uploads):
        raise ValueError("stored_keys는 파일 수와 같아야 합니다")
    if len(uploads) > MAX_FILES_PER_REQUEST:
        raise ValueError(f"한 번에 {MAX_FILES_PER_REQUEST}개까지 올릴 수 있습니다")
    for item in uploads:
        if len(item.data) > MAX_UPLOAD_BYTES:
            raise ValueError(f"'{clean_filename(item.filename)}'이(가) {MAX_UPLOAD_BYTES // (1024 * 1024)}MB를 넘습니다")
        # 화면과 같은 건너뛰기 규칙(11/26, skip_rules.py). 화면이 이미 걸러 보내므로 여기 걸리는 것은 화면을 거치지 않은 요청이다
        skip = upload_skip_reason(item.filename, item.relative_path)
        if skip is not None:
            raise ValueError(f"'{clean_filename(item.filename)}'은(는) 올리지 않는 파일입니다({SKIP_LABEL[skip]})")
    now = now or utcnow()
    candidates, tfidf = load_candidates(session, user.id, now)
    courses = {c.id: c for c in session.scalars(sa.select(Course).where(Course.user_id == user.id)).all()}

    target = None
    bare = False  # 후보에서 빠진 과목(학기 정보 없음)에 놓았는가
    if week_no is not None and course_id is None:
        raise ValueError("주차를 정해 올리려면 과목도 정해야 합니다")
    if drop_date is not None:
        if course_id is not None:
            raise ValueError("과목을 정해 놓은 파일에는 날짜를 함께 줄 수 없습니다")
        if not MIN_DROP_DATE <= drop_date <= MAX_DROP_DATE:
            raise ValueError("놓은 날짜가 맞지 않습니다")
    _check_week(week_no)
    if course_id is not None:
        if course_id not in courses:
            raise ValueError("고른 과목이 없습니다")
        # 후보에서 빠진 본인 과목(기간이 지나 제한된 과목)도 그 과목 화면에서 놓을 수 있다(검토에서 찾음: 400이 났다)
        target = next((c for c in candidates if c.id == course_id), None)
        bare = target is None
        if target is None:
            target = _bare_candidate(courses[course_id])

    sorted_folder = _check_assigned(uploads, courses, placed=target is not None or drop_date is not None)
    for item in uploads:
        if item.placement is not None:
            if target is not None or drop_date is not None:
                raise ValueError("과목 카드·주차 칸·날짜 칸에 놓은 파일에는 승인한 자리를 함께 줄 수 없습니다")
            _check_week(item.placement.week_no)
            _check_week(item.placement.suggested_week)
            for cid in (item.placement.course_id, item.placement.suggested_course_id):
                if cid is not None and cid not in courses:
                    raise ValueError("고른 과목이 없습니다")

    filenames = [clean_filename(item.filename) for item in uploads]
    extractions = [extract_text(name, item.data) for name, item in zip(filenames, uploads, strict=True)]
    # 묶음의 파일 날짜는 실제 수정 시각이다. 날짜 칸의 날짜는 _classify_free(파일 하나씩 분류)와 _week_by_date에서만 쓴다
    batch = [
        BatchFile(name, extracted.text, _file_date(item.modified_at, now), folder_of(item.relative_path), len(item.data))
        for name, extracted, item in zip(filenames, extractions, uploads, strict=True)
    ]
    if sorted_folder:
        by_candidate = {c.id: c for c in candidates}
        suggestions = [_assigned_place(f, item.assigned, by_candidate, courses) for f, item in zip(batch, uploads, strict=True)]
    elif target is not None and week_no is not None:
        suggestions = [_in_week(target.id, target.name, week_no) for _ in batch]
    elif target is not None and bare:
        suggestions = [_in_course_unweeked(target.id, target.name) for _ in batch]
    elif target is not None:
        suggestions = [place_in_course(f.filename, f.file_date, target, f.folder) for f in batch]
    else:
        # 승인한 자리가 있는 파일은 다시 분류하지 않는다(후보 화면에서 사용자가 본 자리 그대로)
        free = [i for i, item in enumerate(uploads) if item.placement is None]
        free_batch = [batch[i] for i in free]
        # 같은 요청 밖, 이미 과목에 넣어 둔 내 파일(수정 시각이 가깝거나 이름 꼴이 같은 것)도 근거로 쓴다(11/19)
        prior = load_prior_files(session, user.id, free_batch)
        auto = _classify_free(free_batch, candidates, tfidf, prior, drop_date) if free else []
        by_index = dict(zip(free, auto, strict=True))
        suggestions = [by_index[i] if i in by_index else _placed(uploads[i].placement, courses) for i in range(len(uploads))]
        if drop_date is not None:
            by_id = {c.id: c for c in candidates}
            suggestions = [
                _week_by_date(s, by_id.get(s.course_id) if s.course_id is not None else None, drop_date) for s in suggestions
            ]

    if target is not None and not sorted_folder and candidates:
        # 12/6 박해용: 과목 화면에 잘못 끌어 놓아도 그 과목으로 들어갔다. 자리는 놓은 곳 그대로 두고, 내용으로 본 과목이
        # 다르고 확신이 높으면 판단 창이 그 과목을 함께 보여 준다(옮길지는 사용자가 고름)
        guesses = _classify_free(batch, candidates, tfidf, load_prior_files(session, user.id, batch), None)
        for s, g in zip(suggestions, guesses, strict=True):
            if g.course_id is not None and g.course_id != target.id and g.confidence >= ELSEWHERE_CONFIDENCE:
                s.elsewhere = Ranked(g.course_id, g.course_name or "", round(g.confidence, 3))
                s.elsewhere_week = g.week_no

    results: list[UploadResult] = []
    for index, (item, filename, extracted, suggestion) in enumerate(
        zip(uploads, filenames, extractions, suggestions, strict=True)
    ):
        sha = hashlib.sha256(item.data).hexdigest()
        if stored_keys is not None:
            key = stored_keys[index]
        else:
            key = _storage_key(sha, filename)
            _write_blob(storage_dir, key, item.data)
        duplicate = session.scalars(
            sa.select(File)
            .where(File.user_id == user.id, File.sha256 == sha, File.superseded_by_id.is_(None))
            .order_by(File.created_at)
            .limit(1)
        ).first()

        course = courses.get(suggestion.course_id) if suggestion.course_id is not None else None

        file = File(
            user_id=user.id,
            origin=FileOrigin.USER_UPLOAD,
            source=Source.MANUAL,
            filename=filename,
            content_type=(item.content_type or None) and item.content_type[:255],
            size_bytes=len(item.data),
            storage_key=key,
            sha256=sha,
            course_id=course.id if course is not None else None,
            term_id=course.term_id if course is not None else None,
            # 프로젝트 과목(11/26)·모음(11/29)에는 주차가 없다
            week_no=suggestion.week_no if course is not None and not course.is_user_made else None,
            # 유사 파일 정리함에서 어느 쪽이 최신인지 보여 준다. 믿기 어려운 값(2000년 이전·미래)은 버린다
            modified_at=item.modified_at if _file_date(item.modified_at, now) == item.modified_at else None,
        )
        session.add(file)
        session.flush()
        if stored_keys is None:
            # 행을 넣어 files 쓰기 잠금과 순서가 정해진 뒤 실물을 다시 본다(11/20 재검토 1번, ensure_local_blob 설명)
            ensure_local_blob(storage_dir, key, item.data)
        session.add(
            FileText(
                file_id=file.id,
                method=extracted.method,
                text=extracted.text,
                char_count=extracted.char_count,
                truncated=extracted.truncated,
                error=extracted.error,
                # 11/26 파일 처리 단계: 사진·스캔 PDF는 필기 인식 대상으로 표시해 둔다(실제 인식은 화면이 따로 부름)
                **plan_on_upload(filename, extracted.method, extracted.char_count, item.data),
            )
        )
        event = None
        if item.placement is not None:
            # 후보 화면의 제안과 사용자가 승인한 자리를 함께 남긴다(승인 = 확정, 고쳤으면 수정으로 셈)
            p = item.placement
            event = record_classification(
                session,
                user_id=user.id,
                method=ClassificationMethod.RULE_SIMILARITY,
                file_id=file.id,
                suggested_course_id=p.suggested_course_id,
                suggested_week=p.suggested_week if p.suggested_course_id is not None else None,
                confidence=p.confidence if p.suggested_course_id is not None else None,
                experiment_tag=LOCAL_FOLDER_TAG,
            )
            decide_classification(session, event, final_course_id=file.course_id, final_week=file.week_no, decided_at=now)
        elif item.assigned is not None:
            pass  # 이미 정리된 폴더: 사용자가 정한 자리라 분류 기록을 만들지 않는다(과목 카드에 놓은 파일과 같음, M2에서 빠짐)
        elif target is None:
            event = record_classification(
                session,
                user_id=user.id,
                method=ClassificationMethod.RULE_SIMILARITY,
                file_id=file.id,
                suggested_course_id=file.course_id,
                suggested_week=file.week_no,
                confidence=suggestion.confidence if course is not None else None,
                experiment_tag=DROP_DATE_TAG if drop_date is not None else None,
            )
        results.append(UploadResult(file, extracted.method, extracted.char_count, event, suggestion, duplicate, drop_date))
    if sorted_folder:
        placed_courses = {r.file.course_id for r in results if r.file.course_id is not None}
        log_event(session, SORTED_FOLDER_EVENT, user_id=user.id, props={
            "files": len(results),
            "courses": len(placed_courses),
            "unsorted": sum(1 for r in results if r.file.course_id is None),
            "with_week": sum(1 for item in uploads if item.assigned is not None and item.assigned.week_no is not None),
        })
    session.commit()
    # 9절: 올릴 때 묻지 않는다. 유사한 쌍만 정리함에 쌓아 두고, 실패해도 올리기는 그대로 둔다
    new_pairs = find_new_pairs_safely(session, user.id)
    _attach_hints(session, results, new_pairs)
    return results


def _attach_hints(session: Session, results: list[UploadResult], new_pairs: Sequence[NewPair]) -> None:
    """새 쌍을 결과마다 붙인다. duplicate_of와 같은 상대의 쌍은 similar에서 빼고 duplicate_pair_id로(겹쳐 알리지 않게)."""
    if not new_pairs:
        return
    hints = hints_for(session, new_pairs, [r.file.id for r in results])
    for r in results:
        mine = hints.get(r.file.id, [])
        if r.duplicate_of is not None:
            dup_id = r.duplicate_of.id
            r.duplicate_pair_id = next((h.pair_id for h in mine if h.file_id == dup_id), None)
            mine = [h for h in mine if h.file_id != dup_id]
        r.similar = mine


_KST = timezone(timedelta(hours=9))


def _noon_kst(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, 12, tzinfo=_KST)


def _classify_free(
    files: Sequence[BatchFile],
    candidates: Sequence[CourseCandidate],
    tfidf: TfIdf,
    prior: Sequence[PriorFile],
    drop_date: date | None,
) -> list[Suggestion]:
    """자리를 정하지 않은 파일 묶음의 자동 분류. 날짜 칸에 놓지 않았으면 classify_batch 그대로다.

    날짜 칸에 놓았으면 classify_batch와 같은 세 단계를 밟되, 파일 하나씩 분류할 때만 놓은 날(한국 정오)을 파일 날짜로 준다
    (학기 기간·마감 근처 근거). 같이 올린 파일·이전 파일 근거는 files의 실제 수정 시각으로 견준다. 모든 파일을 같은 정오로
    보면 '수정 시각이 가까운 파일' 근거가 늘 켜져 근거 없는 파일까지 한 과목에 들어갔다(검토에서 찾음).
    classify_batch의 단계가 바뀌면 여기도 같이 바꾼다.
    """
    if drop_date is None:
        return classify_batch(files, candidates, tfidf, prior)
    dropped_at = _noon_kst(drop_date)
    results = [classify(f.filename, f.text, dropped_at, candidates, tfidf, f.folder, f.size) for f in files]
    results = apply_batch_context(files, results, candidates)
    return apply_prior_context(files, results, candidates, prior) if prior else results


def _bare_candidate(course: Course) -> CourseCandidate:
    """분류 후보에서 빠진 본인 과목(기간이 지나 제한된 과목, 보관한 프로젝트)을 자리 정하기에만 쓰는 꼴. 학기 정보는 없다."""
    return CourseCandidate(id=course.id, name=course.name, base_name=course.name, term_name=None, term_start=None, term_end=None,
                           is_project=course.is_user_made)


def _in_course_unweeked(course_id: uuid.UUID, course_name: str) -> Suggestion:
    """분류 후보에서 빠진 과목(제한된 과목)에 놓은 파일. 학기 정보가 없어 주차를 찾지 않고 주차 미정으로 둔다."""
    return Suggestion(
        course_id=course_id,
        course_name=course_name,
        week_no=None,
        confidence=1.0,
        score=0.0,
        reasons=[f"{course_name}에 직접 놓았습니다"],
        week_reason=None,
        ranking=[],
    )


def _in_week(course_id: uuid.UUID, course_name: str, week_no: int) -> Suggestion:
    """과목 화면 주차 칸에 놓은 파일(사용자가 과목·주차를 정함). 화면은 '직접 놓았습니다'로 끝나는 근거를 보고 확신도를 숨긴다."""
    return Suggestion(
        course_id=course_id,
        course_name=course_name,
        week_no=week_no,
        confidence=1.0,
        score=0.0,
        reasons=[f"{course_name} {week_no}주차 칸에 직접 놓았습니다"],
        week_reason="놓은 주차 칸",
        ranking=[],
    )


def _week_by_date(s: Suggestion, course: CourseCandidate | None, day: date) -> Suggestion:
    """날짜 칸에 놓은 파일: 자동 분류가 정한 과목의 학기에서 그 날짜가 몇 주차인지로 주차를 바꾼다.

    그 과목 학기 기간 밖의 날짜이거나 학기 기준일을 모르면 분류가 찾은 주차를 그대로 둔다.
    """
    if course is None or course.is_project or not course.contains(_noon_kst(day)):
        return s
    week = week_of_day(course.week_start or course.term_start, day)
    if week is None or week > MAX_WEEK_NO:
        return s
    return replace(s, week_no=week, week_reason=f"놓은 날짜({day.isoformat()}) 기준 학기 {week}주차")


def _placed(placement: Placement | None, courses: dict[uuid.UUID, Course]) -> Suggestion:
    """승인한 자리를 응답용 제안 꼴로(점수는 없음)."""
    assert placement is not None
    course = courses.get(placement.course_id) if placement.course_id is not None else None
    return Suggestion(
        course_id=course.id if course is not None else None,
        course_name=course.name if course is not None else None,
        week_no=placement.week_no if course is not None else None,
        confidence=placement.confidence or 0.0,
        score=0.0,
        reasons=["로컬 폴더 후보에서 승인한 자리"],
        week_reason=None,
        ranking=[],
    )


def _check_assigned(uploads: Sequence[UploadInput], courses: dict[uuid.UUID, Course], *, placed: bool) -> bool:
    """이미 정리된 폴더 올리기(assigned)인 요청인지 보고 값을 확인한다. 한 요청은 모두 assigned이거나 모두 아니어야 한다.

    과목은 이 사용자의 과목이어야 한다(남의 과목 id면 '고른 과목이 없습니다'로 거절, 11/28 요구). 놓은 자리(과목 카드·주차 칸·
    날짜 칸)나 로컬 폴더 후보의 승인한 자리와 함께 줄 수 없다(어느 쪽이 정한 자리인지 섞이지 않게).
    """
    marked = [item.assigned is not None for item in uploads]
    if not any(marked):
        return False
    if not all(marked):
        raise ValueError("정리된 폴더로 넣는 파일과 자동 분류할 파일은 따로 보내야 합니다")
    if placed or any(item.placement is not None for item in uploads):
        raise ValueError("정리된 폴더로 넣는 파일에는 놓은 자리나 승인한 자리를 함께 줄 수 없습니다")
    for item in uploads:
        a = item.assigned
        assert a is not None
        _check_week(a.week_no)
        if a.course_id is None and a.week_no is not None:
            raise ValueError("과목 없이 주차만 정할 수 없습니다")
        if a.course_id is not None and a.course_id not in courses:
            raise ValueError("고른 과목이 없습니다")
    return True


def _assigned_place(
    f: BatchFile, assigned: Assigned | None, candidates: dict[uuid.UUID, CourseCandidate], courses: dict[uuid.UUID, Course]
) -> Suggestion:
    """정리된 폴더에서 확인한 자리를 응답용 제안 꼴로. 주차를 주지 않았으면 과목 카드처럼 이름·폴더·날짜로 찾는다.

    근거 문장은 '직접 놓았습니다'로 끝낸다(판단 창이 이 꼴을 보고 확신도를 숨긴다, DecisionPanel isManual).
    """
    assert assigned is not None
    if assigned.course_id is None:
        return Suggestion(None, None, None, 0.0, 0.0, ["정리된 폴더 올리기에서 분류 안 됨으로 직접 놓았습니다"], None, [])
    course = courses[assigned.course_id]
    reason = f"정리된 폴더를 {course.name}에 짝지어 직접 놓았습니다"
    if assigned.week_no is not None and not course.is_user_made:
        return Suggestion(course.id, course.name, assigned.week_no, 1.0, 0.0, [reason], "주차 폴더 이름", [])
    candidate = candidates.get(course.id)
    if candidate is None:
        # 후보에서 빠진 과목(기간이 지나 제한된 과목, 보관한 프로젝트): 학기 정보가 없어 주차 미정
        return Suggestion(course.id, course.name, None, 1.0, 0.0, [reason], None, [])
    placed = place_in_course(f.filename, f.file_date, candidate, f.folder)
    return replace(placed, reasons=[reason])


def latest_event(session: Session, file: File) -> ClassificationEvent | None:
    return session.scalars(
        sa.select(ClassificationEvent)
        .where(ClassificationEvent.file_id == file.id)
        .order_by(ClassificationEvent.created_at.desc())
        .limit(1)
    ).first()


def _check_week(week_no: int | None) -> None:
    if week_no is not None and not MIN_WEEK_NO <= week_no <= MAX_WEEK_NO:
        raise ValueError(f"주차는 {MIN_WEEK_NO}~{MAX_WEEK_NO} 사이여야 합니다")


def correct_file(
    session: Session,
    user: User,
    file: File,
    course_id: uuid.UUID | None,
    week_no: int | None,
    drop_date: date | None = None,
) -> ClassificationEvent | None:
    """사용자가 과목·주차를 정함(수락이든 수정이든). 제안과 다르면 accepted=False → 수정률에 들어간다.

    자동 분류 기록이 없는 파일(과목 카드에 직접 놓은 파일, 동기화로 받은 제출물)은 자리만 바꾸고
    기록을 만들지 않는다. 자동 분류 수정률(M2)은 자동 분류한 파일만 센다(검토에서 찾음).
    drop_date: 달력 날짜 칸에 놓은 날짜(올리기 응답의 suggestion.drop_date). 날짜 칸으로 올린 파일(기록 방식 drop_date)에
    과목만 정하고 주차를 비워 보내면, 그 과목 학기에서 이 날짜가 몇 주차인지로 주차를 채운다(학기 기간 밖이면 주차 미정).
    과목을 못 찾아 판단 창에서 과목만 고른 경우에도 놓은 날짜의 주차가 들어가게 한다(검토에서 찾음). 다른 파일에는 쓰지 않는다.
    """
    event = apply_correction(session, user, file, course_id, week_no, drop_date=drop_date)
    session.commit()
    return event


def apply_correction(
    session: Session,
    user: User,
    file: File,
    course_id: uuid.UUID | None,
    week_no: int | None,
    drop_date: date | None = None,
) -> ClassificationEvent | None:
    """correct_file과 같되 commit하지 않는다. 여러 파일을 한 트랜잭션으로 옮길 때 쓴다
    (분류 안 된 파일 묶음으로 새 프로젝트 만들기, services/group_suggest.py). commit은 부른 쪽이 한다."""
    if file.user_id != user.id:
        raise ValueError("다른 사용자의 파일입니다")
    _check_week(week_no)
    if drop_date is not None and not MIN_DROP_DATE <= drop_date <= MAX_DROP_DATE:
        raise ValueError("놓은 날짜가 맞지 않습니다")
    course = None
    if course_id is not None:
        course = session.get(Course, course_id)
        if course is None or course.user_id != user.id:
            raise ValueError("과목을 찾을 수 없습니다")
    if course is not None and course.is_user_made:
        week_no = None  # 프로젝트 과목(11/26)·모음(11/29)에는 주차가 없다
    event = latest_event(session, file)
    if drop_date is not None and week_no is None and course is not None and not course.is_user_made and event is not None:
        if event.experiment_tag == DROP_DATE_TAG:
            week_no = _week_of_course_on(session, course, drop_date)
    if event is None:
        file.course_id = course_id
        file.week_no = week_no
        if course_id is not None:
            course = session.get(Course, course_id)
            file.term_id = course.term_id if course is not None else None
        release_item_if_moved(session, file)
        session.flush()
        return None
    decide_classification(session, event, final_course_id=course_id, final_week=week_no)
    if event.method == ClassificationMethod.AI:  # AI 제안을 정함: 그 앞의 규칙 분류 기록도 같은 값으로(classify_ai.py)
        from app.domain.services.classify_ai import decide_rule_event

        decide_rule_event(session, event)
    if course_id is None:
        file.term_id = None
    release_item_if_moved(session, file)
    session.flush()
    return event


def _week_of_course_on(session: Session, course: Course, day: date) -> int | None:
    """과목 학기에서 day가 몇 주차인지(store_uploads의 _week_by_date와 같은 규칙). 학기 기간 밖이거나 모르면 None."""
    if course.term_id is None:
        return None
    terms = session.scalars(sa.select(Term).where(Term.user_id == course.user_id)).all()
    window = term_windows(list(terms)).get(course.term_id)
    if window is None:
        return None
    candidate = CourseCandidate(
        id=course.id,
        name=course.name,
        base_name=course.name,
        term_name=None,
        term_start=window.start,
        term_end=window.end,
        week_start=window.week_start,
    )
    empty = Suggestion(course.id, course.name, None, 0.0, 0.0, [], None, [])
    return _week_by_date(empty, candidate, day).week_no


def release_item_if_moved(session: Session, file: File) -> None:
    """파일이 강의안 항목의 과목을 떠났으면 그 항목 연결(files.module_item_id)을 푼다(11/19 4번 묶음).

    같은 과목 안에서 주차만 바꾸면 연결을 둔다(사용자가 고른 연결이라 주차가 달라도 그 항목 아래에 보인다).
    """
    if file.module_item_id is None:
        return
    item_course = session.scalar(
        sa.select(CourseModule.course_id)
        .join(ModuleItem, ModuleItem.module_id == CourseModule.id)
        .where(ModuleItem.id == file.module_item_id)
    )
    if item_course is None or item_course != file.course_id:
        file.module_item_id = None


def confirm_file(session: Session, user: User, file: File) -> ClassificationEvent | None:
    """지금 놓인 자리 그대로 확정("맞아요"). 아직 안 고쳤다면 = 제안 수락."""
    return correct_file(session, user, file, file.course_id, file.week_no)
