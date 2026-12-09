"""eClass 강의 자료(강의안) 직접 가져오기. 12/6 최재원 결정(학교 라이선스 확인, docs/eclass-materials.md).

- 받는 것: 과목 주차 항목의 외부 도구(LearningX) 안에 있는 PDF와 파일(PPT·한글 등). 영상은 받지 않는다(저장 한도).
- 언제: 동기화가 끝난 뒤 이번 학기 과목(app/api/sync.py, 아직 받은 것이 적은 과목부터), 과목 화면을 열 때 저절로(지난 학기
  과목도, 12/8 최재원 '강의안을 왜 아직도 올리는 형태인가'). 사용자가 강의안을 직접 올리거나 붙이는 길은 없다.
- 저장: files 행 하나(origin LMS_MATERIAL, source = 연동 종류, external_id "lx:<원본 번호>"). 과목·학기·주차(eClass 주차)와
  그 주차 항목(module_item_id)을 붙인다. 실물은 내가 올린 파일과 같은 곳(배포 서버 Blob, 내 PC 저장 폴더)에 두고 1인 저장
  상한에 든다. 본문을 뽑아 분류·검색·통합 노트가 쓴다.
- 다시 받지 않기: 같은 원본 번호의 행이 있으면 건너뛴다. 사용자가 지운 강의 자료와 이미 올린 파일과 내용이 똑같아 받지 않은
  원본은 event_logs에 `lecture_material.skip`(원본 번호와 이유)로 남겨 다음에도 받지 않는다(새 칸을 만들지 않음, 12/6 최재원 결정).
- 상한: 한 번에 MAX_FILES_PER_RUN개, 시간 예산 안에서만. 남은 것은 다음 동기화나 버튼으로 이어 받는다
  (배포 서버는 동기화를 요청 안에서 최대 300초 돌림).
"""

from __future__ import annotations

import hashlib
import mimetypes
import re
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.domain.models import (
    Course,
    CourseModule,
    EventLog,
    File,
    FileOrigin,
    FileText,
    ModuleItem,
    ModuleItemKind,
    Source,
    User,
)
from app.domain.services.enrich import plan_on_upload
from app.domain.services.metrics import log_event
from app.domain.services.my_files import LECTURE_SKIP_EVENT, MyFileError, check_room
from app.domain.services.similar_files import find_new_pairs_safely
from app.domain.services.uploads import MAX_UPLOAD_BYTES, _storage_key, _write_blob, clean_filename, ensure_local_blob
from app.integrations.extract import extract_text
from app.integrations.lms.base import (
    DOWNLOADABLE_MATERIALS,
    LmsAdapter,
    LmsAuthError,
    LmsCapability,
    LmsError,
    LmsPermissionError,
    lecture_item_id,
    lecture_tool_url,
)

SKIP_EVENT = LECTURE_SKIP_EVENT
IMPORT_EVENT = "lecture_material.import"
MAX_FILES_PER_RUN = 30  # 정한 값. 이번 학기 8과목 첫 가져오기도 몇 번에 나눠 끝난다
SYNC_SECONDS = 120.0  # 동기화 뒤에 쓰는 시간(정한 값). 동기화 자체는 이번 학기 2.6초(11/14 실측)
BUTTON_SECONDS = 150.0  # 과목 화면 버튼 한 번(정한 값, 배포 서버 요청 300초 안)
MAX_MATERIAL_BYTES = MAX_UPLOAD_BYTES  # 직접 올리기와 같은 50MB
# 12/7 최재원 결정: 묶음 파일(실습 코드 ZIP 등)은 받지 않는다. 본문을 읽지 못해 노트·검색에 쓰이지 않고 저장 상한을 많이 쓴다
# (12/6 실측: 받은 60개 중 ZIP 9개가 96,719,603바이트, 약 62%). 주차의 eClass 항목 링크는 그대로 남는다
ARCHIVE_SUFFIXES = (".zip", ".7z", ".rar", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".alz", ".egg", ".jar")


@dataclass
class ImportReport:
    courses: int = 0  # 강의 자료 목록을 받은 과목 수
    imported: int = 0
    same: int = 0  # 이미 올린 파일과 내용이 같아 받지 않음
    videos: int = 0  # 영상이라 받지 않음(목록에만 있음)
    archives: int = 0  # 묶음 파일(ZIP 등)이라 받지 않음
    remaining: int = 0  # 개수·시간 상한, 저장 공간 부족으로 다음에
    failed: int = 0
    no_room: bool = False
    errors: list[str] = field(default_factory=list)
    file_ids: list[uuid.UUID] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {"courses": self.courses, "imported": self.imported, "same": self.same, "videos": self.videos, "archives": self.archives,
                "remaining": self.remaining, "failed": self.failed, "no_room": self.no_room, "errors": self.errors[:10]}


def key_of(content_id: str) -> str:
    return f"lx:{content_id}"


def lecture_tools(session: Session, course: Course) -> list[ModuleItem]:
    """과목 주차 항목 중 LearningX 강의 항목(런치에 쓸 도구 id와 주소가 있는 것), 주차·항목 순서대로."""
    rows = session.scalars(
        sa.select(ModuleItem)
        .join(CourseModule, CourseModule.id == ModuleItem.module_id)
        .where(CourseModule.course_id == course.id, ModuleItem.kind == ModuleItemKind.EXTERNAL_TOOL,
               ModuleItem.content_external_id.is_not(None))
        .order_by(CourseModule.position.nulls_last(), ModuleItem.position.nulls_last())
    ).all()
    return [r for r in rows if lecture_tool_url(r.external_url)]


def has_lecture_tools(session: Session, course: Course) -> bool:
    return bool(lecture_tools(session, course))


def fewest_first(session: Session, user: User, courses: list[Course]) -> list[Course]:
    """받은 강의 자료가 적은 과목부터(같으면 이름순). 한 번에 받는 수에 상한이 있어, 이름 앞쪽 과목만 받고 뒤쪽 과목은
    늘 비어 있던 일을 막는다(12/8 컴퓨터그래픽스 과목에 강의 자료가 하나도 없어 노트도 시작되지 않음)."""
    if not courses:
        return []
    counts: dict[uuid.UUID | None, int] = {cid: int(n) for cid, n in session.execute(
        sa.select(File.course_id, sa.func.count()).where(File.user_id == user.id, File.origin == FileOrigin.LMS_MATERIAL,
                                                         File.course_id.in_([c.id for c in courses]))
        .group_by(File.course_id)
    ).all()}
    return sorted(courses, key=lambda c: (counts.get(c.id, 0), c.name or ""))


def _known_keys(session: Session, user: User) -> set[str]:
    have = set(session.scalars(
        sa.select(File.external_id).where(File.user_id == user.id, File.origin == FileOrigin.LMS_MATERIAL,
                                          File.external_id.is_not(None))
    ).all())
    for props in session.scalars(sa.select(EventLog.props).where(EventLog.user_id == user.id, EventLog.name == SKIP_EVENT)):
        if isinstance(props, dict) and props.get("key"):
            have.add(str(props["key"]))
    return have


def is_archive(name: str | None) -> bool:
    return bool(name) and (name or "").strip().lower().endswith(ARCHIVE_SUFFIXES)


def _modified(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None and 2000 <= parsed.year <= 2100 else None


def _name(name: str, content_type: str) -> str:
    out = clean_filename(name)
    if content_type == "pdf" and not out.lower().endswith(".pdf"):
        out = (out + ".pdf")[-255:]
    return out


# 배포 서버의 Blob에 올리는 함수(경로, 내용, 종류 → storage_key). API가 blob_store.server_uploader()를 넘긴다
Uploader = Callable[[str, bytes, str | None], str]


_BLOB_UNSAFE = re.compile(r"[^\w.\-가-힣]")


def _blob_name(name: str) -> str:
    """저장소 경로에 쓰는 이름. 화면 이름은 그대로 두고 경로만 브라우저 올리기(api/client.ts uploadViaBlob)와 같은 글자로 줄인다(12/10)."""
    return _BLOB_UNSAFE.sub("_", name)[-120:] or "file"


def _store(storage_dir: Path, upload: Uploader | None, user: User, name: str, data: bytes, sha: str) -> tuple[str, bool]:
    """실물을 두고 (storage_key, 내 PC 저장인지). 배포 서버는 Blob(사용자 경로 아래 고유 경로), 내 PC는 저장 폴더."""
    if upload is not None:
        return upload(f"u/{user.id}/{uuid.uuid4().hex}/{_blob_name(name)}", data, mimetypes.guess_type(name)[0]), False
    key = _storage_key(sha, name)
    _write_blob(storage_dir, key, data)
    return key, True


def import_materials(
    session: Session,
    user: User,
    adapter: LmsAdapter,
    courses: list[Course],
    storage_dir: Path,
    storage_limit: int,
    *,
    seconds: float,
    max_files: int = MAX_FILES_PER_RUN,
    upload: Uploader | None = None,
) -> ImportReport:
    """과목들의 eClass 강의 자료 중 아직 없는 것을 받는다. 파일마다 commit한다. eClass 인증 실패는 LmsAuthError로 올린다."""
    report = ImportReport()
    if not adapter.supports(LmsCapability.LECTURE_MATERIALS):
        return report
    deadline = time.monotonic() + seconds
    known = _known_keys(session, user)
    source = Source(str(adapter.provider))
    lx: Any = None
    try:
        for course in courses:
            tools = lecture_tools(session, course)
            if not tools or not course.external_id:
                continue
            if report.courses > 0 and time.monotonic() > deadline:
                # 한 과목 이상 본 뒤 시간이 다 되면 남은 과목은 목록도 받지 않는다(다음 동기화나 과목 화면에서 이어 받음)
                report.remaining += 1
                continue
            first = tools[0]
            try:
                if lx is None:
                    lx = adapter.open_lecture_materials(course.external_id, first.content_external_id or "", first.external_url or "")
                try:
                    materials = lx.list_materials(course.external_id)
                except LmsPermissionError:
                    # 앞 과목에서 연 접속이 이 과목에 통하지 않으면 이 과목 항목으로 한 번 더 연다(12/6 실측에서는 같은 접속으로 열림)
                    lx.close()
                    lx = adapter.open_lecture_materials(course.external_id, first.content_external_id or "", first.external_url or "")
                    materials = lx.list_materials(course.external_id)
            except LmsAuthError:
                raise
            except LmsError as exc:
                report.failed += 1
                report.errors.append(f"{course.name}: {exc}"[:200])
                continue
            report.courses += 1
            by_item = {lecture_item_id(t.external_url): t for t in tools}
            _save_attendance(lx, course, tools, by_item, materials)
            session.commit()
            for m in materials:
                if m.content_type not in DOWNLOADABLE_MATERIALS:
                    report.videos += m.content_type in VIDEO_TYPES
                    continue
                if is_archive(m.file_name or m.title):  # 목록의 이름으로 내려받기 전에 거른다
                    report.archives += 1
                    continue
                if not m.downloadable or key_of(m.content_id or "") in known:
                    continue
                if report.no_room or report.imported >= max_files or time.monotonic() > deadline:
                    report.remaining += 1
                    continue
                if _import_one(session, user, course, source, lx, m, by_item.get(m.item_id), storage_dir, upload,
                               storage_limit, known, report):
                    try:
                        session.commit()
                    except IntegrityError:
                        # 동기화와 과목 화면이 같은 자료를 함께 받은 경우. 먼저 넣은 쪽을 두고 이 행은 버린다
                        session.rollback()
                        known.add(key_of(m.content_id or ""))
                        if report.file_ids:
                            report.file_ids.pop()
                            report.imported -= 1
    finally:
        if lx is not None:
            lx.close()
    if report.imported or report.same or report.failed:
        log_event(session, IMPORT_EVENT, user_id=user.id, props=report.as_dict())
        session.commit()
    if report.imported:
        find_new_pairs_safely(session, user.id)
    return report


def refetch(session: Session, user: User, adapter: LmsAdapter, file: File, storage_dir: Path,
            upload: Uploader | None = None) -> bytes:
    """저장해 둔 실물을 읽지 못하는 eClass 강의 자료를 eClass에서 다시 받아 저장하고 storage_key를 바꾼다(12/10).

    12/10 운영에서 이산수학 강의안 내려받기가 모두 404였다(슬라이드별 보기가 열리지 않음). 실물이 없으면 그 자리에서 다시 받는다.
    받지 못하면 LmsError(인증 만료는 LmsAuthError).
    """
    course = session.get(Course, file.course_id) if file.course_id is not None else None
    if (file.origin != FileOrigin.LMS_MATERIAL or course is None or course.user_id != user.id or not course.external_id
            or not (file.external_id or "").startswith("lx:")):
        raise LmsError("다시 받을 eClass 강의 자료가 아닙니다")
    tools = lecture_tools(session, course)
    if not tools:
        raise LmsError("이 과목에는 eClass 강의 자료 항목이 없습니다")
    first = tools[0]
    lx = adapter.open_lecture_materials(course.external_id, first.content_external_id or "", first.external_url or "")
    try:
        m = next((x for x in lx.list_materials(course.external_id) if key_of(x.content_id or "") == file.external_id), None)
        if m is None or not m.downloadable:
            raise LmsError("eClass에서 이 자료를 찾지 못했습니다")
        data, _raw = lx.download(m, MAX_MATERIAL_BYTES)
    finally:
        lx.close()
    sha = hashlib.sha256(data).hexdigest()
    try:
        storage_key, local = _store(storage_dir, upload, user, file.filename, data, sha)
    except OSError:
        # 12/10 운영: 저장소가 정지돼 쓰기도 막혔다. 저장은 못 해도 받은 실물은 그대로 돌려준다(다음에 열면 다시 받음)
        return data
    if local:
        ensure_local_blob(storage_dir, storage_key, data)
    file.storage_key = storage_key
    session.commit()
    return data


VIDEO_TYPES = frozenset({"mp4", "movie", "everlec", "screenlecture"})  # 12/8 실측 영상 종류


def _save_attendance(lx: Any, course: Course, tools: list[ModuleItem], by_item: dict[str | None, ModuleItem],
                     materials: list[Any]) -> None:
    """12/8 강의 항목마다 내용 종류·출석 상태·기간을 주차 항목(module_items.attendance)에 남긴다.

    항목 번호는 주차 항목 주소(…/items/view/{번호})로 잇고, 주소에 번호가 없으면 제목이 같은 항목으로 잇는다(12/8 실측: 25과목
    모두 제목이 1:1로 맞음). 출석 상태를 받지 못해도 종류·기간은 남긴다."""
    try:
        statuses = lx.attendance_statuses(course.external_id or "")
    except LmsAuthError:
        raise
    except LmsError:
        statuses = {}
    by_title: dict[str, ModuleItem] = {}
    for t in tools:
        by_title.setdefault(" ".join((t.title or "").split()), t)
    for m in materials:
        item = by_item.get(m.item_id) or by_title.get(" ".join((m.title or "").split()))
        if item is None:
            continue
        value: dict[str, Any] = {"type": m.content_type or None, "status": statuses.get(m.item_id), "due_at": m.due_at,
                                 "late_at": m.late_at, "unlock_at": m.unlock_at, "lock_at": m.lock_at,
                                 "duration": m.duration, "use_attendance": m.use_attendance}
        value = {k: v for k, v in value.items() if v is not None}
        if item.attendance != value:
            item.attendance = value


def _import_one(
    session: Session, user: User, course: Course, source: Source, lx: Any, m: Any, item: ModuleItem | None,
    storage_dir: Path, upload: Uploader | None, storage_limit: int, known: set[str], report: ImportReport,
) -> bool:
    key = key_of(m.content_id)
    try:
        data, raw_name = lx.download(m, MAX_MATERIAL_BYTES)
    except LmsAuthError:
        raise
    except LmsError as exc:
        report.failed += 1
        report.errors.append(f"{m.title}: {exc}"[:200])
        return False
    if is_archive(raw_name):
        # 목록에 이름이 없어 받아 보고서야 묶음 파일임을 안 경우. 다음에는 내려받지도 않게 남긴다
        log_event(session, SKIP_EVENT, user_id=user.id, props={"key": key, "reason": "archive"})
        known.add(key)
        report.archives += 1
        return True
    name = _name(raw_name, m.content_type)
    sha = hashlib.sha256(data).hexdigest()
    same = session.scalars(
        sa.select(File.id).where(File.user_id == user.id, File.sha256 == sha, File.superseded_by_id.is_(None)).limit(1)
    ).first()
    if same is not None:
        # 사용자가 이미 올린 강의안과 똑같다. 두 벌로 두면 노트·검색에 같은 글이 두 번 들어가므로 받지 않는다
        log_event(session, SKIP_EVENT, user_id=user.id, props={"key": key, "reason": "same", "file_id": str(same)})
        known.add(key)
        report.same += 1
        return True
    try:
        check_room(session, user.id, len(data), storage_limit)
    except MyFileError:
        report.no_room = True
        report.remaining += 1
        return False
    try:
        storage_key, local = _store(storage_dir, upload, user, name, data, sha)
    except OSError as exc:
        report.failed += 1
        report.errors.append(f"{m.title}: 저장 실패({type(exc).__name__})")
        return False
    file = File(
        user_id=user.id, origin=FileOrigin.LMS_MATERIAL, source=source, external_id=key, filename=name,
        content_type=mimetypes.guess_type(name)[0], size_bytes=len(data), storage_key=storage_key, sha256=sha,
        course_id=course.id, term_id=course.term_id, week_no=None if course.is_user_made else m.week_no,
        module_item_id=item.id if item is not None else None, modified_at=_modified(m.updated_at),
    )
    session.add(file)
    session.flush()
    if local:
        ensure_local_blob(storage_dir, storage_key, data)
    extracted = extract_text(name, data)
    session.add(FileText(
        file_id=file.id, method=extracted.method, text=extracted.text, char_count=extracted.char_count,
        truncated=extracted.truncated, error=extracted.error,
        **plan_on_upload(name, extracted.method, extracted.char_count, data),
    ))
    known.add(key)
    report.imported += 1
    report.file_ids.append(file.id)
    return True
