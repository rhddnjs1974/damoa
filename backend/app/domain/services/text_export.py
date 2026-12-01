"""외부 AI에 넣을 자료 글 내보내기(11/28 팀 회의 결정, docs/text-export.md).

AI 학습 도구는 뺐지만, 다모아가 올린 파일에서 뽑아 둔 글(문서 본문, 손글씨 필기 인식, 강의 녹음 전사본과 AI 교정본,
출제 암시 카드)을 사용자가 ChatGPT·Claude 같은 외부 AI에 바로 넣을 수 있게 Markdown 한 파일로 묶는다.

- 범위: 과목 하나(수업 과목·프로젝트 과목)의 내 파일 전부, 또는 그중 고른 파일. 과목 화면에 보이는 파일과 같다
  (주차 칸·강의안 항목에 붙인 필기·주차 미정·과제에 낸 파일과 붙인 파일, 프로젝트는 다른 과목에서 연결한 자료까지).
  옛 판(superseded)과 지금 제출본에 붙지 않은 eClass 제출 파일은 뺀다. 지운 파일은 행이 없으므로 들어갈 수 없다.
- 이미 저장된 글만 읽는다. AI를 새로 부르지 않는다(비용 0). 서버에 새 데이터를 만들지 않는다(사용 기록 한 줄은 API가 남김).
- 부 나누기: 한 부가 PART_CHARS자를 넘지 않게 나눈다. 1부 맨 위 목차에 파일마다 몇 부에 들었는지, 넣지 못했는지 적는다.
  파일 하나가 한 부보다 길면 줄 단위로 끊어 다음 부에 이어 적고 그렇다고 표시한다.
- 개인정보: 계정 이메일·이름·사용자 번호·파일 번호·eClass 주소를 넣지 않는다. 본문·이름에 든 이메일 주소는 지운다.

자체 구현. 새 의존성 없음.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import PurePath

import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.domain.classify.loader import KST, term_windows
from app.domain.enrich.transcript import format_time
from app.domain.models import (
    Assignment,
    AssignmentFile,
    Course,
    CollectionType,
    CourseKind,
    CourseModule,
    File,
    FileOrigin,
    FileText,
    LectureHighlight,
    ModuleItem,
    Project,
    ProjectFile,
    Submission,
    SubmissionFile,
    Term,
    User,
)
from app.domain.models.enums import COLLECTION_TYPE_LABEL
from app.domain.services.course_weeks import week_of_moment, week_range, week_start_of
from app.domain.services.timeline import term_label
from app.integrations.extract import MAX_CHARS

__all__ = ["PART_CHARS", "MAX_PARTS", "Export", "ExportError", "build_export"]

# 한 부(내려받는 .md 파일 하나)의 글자 상한. 정한 값.
# 외부 AI 대화창에 붙여 넣거나 파일로 올려 한 번에 읽히기 좋은 크기로 10만 자를 골랐다.
# 한국어 10만 자가 몇 토큰인지는 AI마다 달라 재지 않았다(추정으로만 수만 토큰대).
PART_CHARS = 100_000
# 부 수 상한. 정한 값(20부, 200만 자). 넘는 파일은 목차에 '넣지 못함'으로 남긴다
MAX_PARTS = 20
# 파일마다 붙이는 출제 암시 카드 수. 정한 값(짧게 붙이기)
CARDS_PER_FILE = 8
# 한 부의 남은 자리가 이보다 적으면 그 파일 본문을 끊어 넣지 않고 다음 부에서 시작한다. 정한 값
MIN_PIECE = 2_000
# 과제 마감 주차를 파일 주차로 쓸 때의 상한. 과목 화면과 같은 값(app/api/courses.py MAX_ASSIGNMENT_WEEK)
MAX_ASSIGNMENT_WEEK = 20

EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}")
EMAIL_MASK = "[이메일 지움]"

METHOD_LABEL = {"pdf": "PDF", "pptx": "PowerPoint", "docx": "Word", "hwpx": "한글", "hwp": "한글", "text": "글자 파일"}
TYPE_LABEL = {
    ".pdf": "PDF", ".ppt": "PowerPoint", ".pptx": "PowerPoint", ".doc": "Word", ".docx": "Word", ".hwp": "한글",
    ".hwpx": "한글", ".txt": "글자 파일", ".md": "글자 파일", ".csv": "표(CSV)", ".xlsx": "Excel", ".xls": "Excel",
    ".jpg": "사진", ".jpeg": "사진", ".png": "사진", ".webp": "사진", ".gif": "사진", ".heic": "사진", ".heif": "사진",
    ".zip": "압축 파일", ".7z": "압축 파일", ".rar": "압축 파일",
}
IMPORTANCE = {"high": "높음", "mid": "중간", "low": "낮음"}
GUIDE = (
    "아래는 다모아에 올린 파일에서 뽑은 글입니다. 손글씨 인식과 녹음 받아 적기 결과는 틀린 곳이 있을 수 있습니다.\n"
    "본문 표시: ⟦손글씨: …⟧는 손으로 쓴 글, ⟦빈칸⟧은 비어 있던 빈칸, ⟦판독 불가⟧는 읽지 못한 곳, "
    "⟦강조: …⟧는 필기에서 형광펜·밑줄·별표·동그라미 등으로 강조한 곳, [그림: …]은 그림 자리의 설명입니다. "
    f"이메일 주소는 {EMAIL_MASK}으로 바꿨습니다."
)


class ExportError(Exception):
    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status = status


@dataclass
class _Item:
    file: File
    ft: FileText | None
    week_no: int | None
    context: str | None  # 어디에 붙은 파일인지(과제·강의안 항목·다른 과목에서 연결)
    no: int = 0  # 목차 번호(1부터)
    label: str = ""  # 어느 글인지(문서 본문, 필기 인식 결과, 전사본…). 글이 없으면 '글 없음'
    body: str | None = None
    notes: list[str] = field(default_factory=list)
    cards: list[str] = field(default_factory=list)
    parts: list[int] = field(default_factory=list)  # 들어간 부(1부터)
    cut: bool = False  # 부 수 상한 때문에 뒷부분을 넣지 못함


@dataclass(frozen=True)
class Export:
    markdown: str
    part: int
    parts: int
    files: int  # 내보낸 파일 수(글 없는 파일 포함)
    with_text: int  # 본문을 넣은 파일 수
    omitted: int  # 부 수 상한 때문에 전부 또는 일부를 넣지 못한 파일 수
    ignored: int  # 고른 파일 중 이 과목에 없거나(지움·옛 판·다른 사람 파일) 찾지 못해 뺀 수
    chars: int  # 이 부의 글자 수
    scope: str  # course | selected
    title: str  # 내려받을 파일 이름의 바탕(과목 이름)


def mask(text: str) -> str:
    return EMAIL.sub(EMAIL_MASK, text)


def _aware(when: datetime) -> datetime:
    return when.replace(tzinfo=UTC) if when.tzinfo is None else when


def _kst_day(when: datetime) -> date:
    return _aware(when).astimezone(KST).date()


def _file_type(name: str) -> str:
    suffix = PurePath(name).suffix.lower()
    return TYPE_LABEL.get(suffix) or (suffix[1:].upper() if suffix else "형식 모름")


def _clean(text: str) -> str:
    """줄 끝 공백을 지우고 빈 줄이 셋 이상 이어지면 둘로 줄인다(글자 수 아끼기). 이메일은 지운다."""
    lines = [ln.rstrip() for ln in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    out = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip("\n")
    return mask(out)


def _describe(item: _Item) -> None:
    """어느 글을 쓸지 정한다. file_texts.text는 늘 '가장 좋은 본문'이라(docs/enrich.md) 그 글을 쓰고, 무엇인지 이름을 붙인다.

    전사본: AI 교정본 > 과목 낱말 교정본 > 받아 적은 그대로. 필기 인식이 끝났으면 인식 결과, 아니면 문서 본문.
    """
    f, ft = item.file, item.ft
    is_image = _file_type(f.filename) == "사진"
    if ft is None:
        item.label = "글 없음"
        if f.storage_key is None:
            item.notes.append("원본이 다모아에 없는 파일입니다(eClass 제출 정보만 가져온 것 등).")
        else:
            item.notes.append("다모아가 이 파일에서 글을 뽑지 않았습니다.")
        return
    text = (ft.text or "").strip()
    kind, status = ft.enrich_kind, ft.enrich_status
    if kind == "transcript" and text:
        corrections = ft.corrections or []
        if status == "done":
            if ft.enrich_model is not None or any(c.get("by") == "ai" for c in corrections if isinstance(c, dict)):
                item.label = "강의 녹음 전사본(AI 교정본)"
            elif corrections:
                item.label = "강의 녹음 전사본(과목 낱말 교정본)"
            else:
                item.label = "강의 녹음 전사본(받아 적은 그대로)"
        elif status == "failed":
            item.label = "강의 녹음 전사본(AI 교정 실패, 교정 전 글)"
        else:
            item.label = "강의 녹음 전사본(AI 교정이 아직 끝나지 않아 교정 전 글)"
        if ft.media_seconds:
            item.notes.append(f"녹음 길이 {format_time(ft.media_seconds)}.")
        item.body = _clean(text)
    elif kind == "handwriting" and status == "done" and text:
        item.label = "손글씨 필기 인식 결과(인쇄 글자와 손글씨를 합친 글)"
        item.body = _clean(text)
    else:
        pending = {
            "pending": "손글씨·글자 인식을 아직 하지 않았습니다",
            "running": f"손글씨·글자 인식이 끝나지 않았습니다({ft.enrich_pages_done or 0}/{ft.enrich_pages_total or '?'}쪽)",
            "failed": "손글씨·글자 인식에 실패했습니다",
            "skipped": "형식이나 크기 때문에 손글씨·글자 인식을 하지 않았습니다",
        }.get(status or "") if kind == "handwriting" else None
        if text:
            item.label = f"문서 본문({METHOD_LABEL.get(ft.method, ft.method)})"
            item.body = _clean(text)
            if pending:
                item.notes.append(f"{pending}. 아래는 인식 전 문서에서 뽑은 글입니다.")
        else:
            item.label = "글 없음"
            if pending:
                item.notes.append(f"{pending}. 다모아 파일 화면에서 인식을 마치면 글이 들어갑니다.")
            elif ft.error:
                item.notes.append("본문을 읽다가 실패했습니다.")
            elif is_image:
                item.notes.append("사진인데 글자 인식을 하지 않았습니다.")
            elif _file_type(f.filename) == "압축 파일":
                item.notes.append("압축 파일이라 글을 뽑지 않습니다.")
            else:
                item.notes.append("글을 뽑을 수 없는 형식이거나 글자가 없는 파일입니다.")
    if item.body is not None and ft.truncated:
        item.notes.append(f"다모아가 본문을 저장할 때 앞 {MAX_CHARS:,}자까지만 남겼습니다.")


def _collect(session: Session, user: User, course: Course) -> list[_Item]:
    """과목 화면(app/api/courses.py course_detail)에 보이는 내 파일과 같은 범위. 같은 파일은 한 번만."""
    is_project = course.kind == CourseKind.PROJECT
    user_made = course.is_user_made  # 프로젝트 과목·모음(11/29): 주차 없음
    term = session.get(Term, course.term_id) if course.term_id is not None else None
    first_week = None
    if term is not None:
        terms = list(session.scalars(sa.select(Term).where(Term.user_id == user.id)).all())
        first_week = week_start_of(term_windows(terms).get(term.id))

    items: dict[uuid.UUID, _Item] = {}

    def put(f: File, week: int | None, context: str | None) -> None:
        if f.id not in items:
            items[f.id] = _Item(file=f, ft=None, week_no=None if user_made else week, context=context)
        elif items[f.id].context is None:
            items[f.id].context = context  # 주차 칸에도 있고 과제에도 붙인 파일

    # 강의안 항목(내 필기를 붙인 곳)의 주차와 제목
    item_rows = session.execute(
        sa.select(ModuleItem.id, ModuleItem.title, ModuleItem.week_no, CourseModule.week_no)
        .join(CourseModule, CourseModule.id == ModuleItem.module_id)
        .where(CourseModule.course_id == course.id)
    ).all()
    module_items = {iid: (title, iw if iw is not None else mw) for iid, title, iw, mw in item_rows}

    assignments = session.scalars(sa.select(Assignment).where(Assignment.course_id == course.id)).all()
    due_week: dict[uuid.UUID, int | None] = {}
    for a in assignments:
        w = week_of_moment(first_week, a.due_at)
        due_week[a.id] = w if w is not None and w <= MAX_ASSIGNMENT_WEEK else None
    titles = {a.id: a.title for a in assignments}

    # 과목의 내 파일. 지금 제출본에 붙지 않은 eClass 제출 파일(다시 내기 전 파일)은 과목 화면처럼 뺀다
    files = session.scalars(
        sa.select(File)
        .where(File.user_id == user.id, File.course_id == course.id, File.superseded_by_id.is_(None))
        .order_by(File.created_at)
    ).all()
    linked_to_sub = set(session.scalars(sa.select(SubmissionFile.file_id).where(SubmissionFile.file_id.in_([f.id for f in files]))).all()) if files else set()
    sub_files: dict[uuid.UUID, uuid.UUID] = {}  # 파일 → 과제
    if assignments:
        rows = session.execute(
            sa.select(SubmissionFile.file_id, Submission.assignment_id)
            .join(Submission, Submission.id == SubmissionFile.submission_id)
            .where(Submission.user_id == user.id, Submission.assignment_id.in_([a.id for a in assignments]))
        ).all()
        sub_files = {fid: aid for fid, aid in rows}
    for f in files:
        if f.origin == FileOrigin.LMS_SUBMISSION and f.id not in linked_to_sub:
            continue
        if f.id in sub_files:
            aid = sub_files[f.id]
            put(f, f.week_no if f.week_no is not None else due_week.get(aid), f"과제 '{titles[aid]}'에 낸 파일(eClass 제출)")
        elif f.module_item_id is not None and f.module_item_id in module_items:
            title, week = module_items[f.module_item_id]
            put(f, week if week is not None else f.week_no, f"강의안 항목 '{title}'에 붙인 내 필기")
        else:
            put(f, f.week_no, None)

    # 이 과목 과제에 낸 파일 중 다른 과목에 놓인 것, 과제에 내가 붙인 파일
    if sub_files:
        rest = [fid for fid in sub_files if fid not in items]
        if rest:
            for f in session.scalars(sa.select(File).where(File.id.in_(rest), File.user_id == user.id,
                                                           File.superseded_by_id.is_(None))).all():
                aid = sub_files[f.id]
                put(f, due_week.get(aid), f"과제 '{titles[aid]}'에 낸 파일(eClass 제출)")
    if assignments:
        rows = session.execute(
            sa.select(AssignmentFile.assignment_id, File)
            .join(File, File.id == AssignmentFile.file_id)
            .where(AssignmentFile.assignment_id.in_([a.id for a in assignments]), AssignmentFile.user_id == user.id,
                   File.user_id == user.id, File.superseded_by_id.is_(None))
            .order_by(File.created_at)
        ).all()
        for aid, f in rows:
            week = f.week_no if f.course_id == course.id and f.week_no is not None else due_week.get(aid)
            put(f, week, f"과제 '{titles[aid]}'에 붙인 파일")

    # 프로젝트 과목: 다른 과목에서 이 프로젝트에 연결한 자료(11/28 '여러 곳에 속하게')
    if is_project:
        project_id = session.scalar(sa.select(Project.id).where(Project.course_id == course.id, Project.user_id == user.id))
        if project_id is not None:
            rows = session.execute(
                sa.select(File, Course.name).join(ProjectFile, ProjectFile.file_id == File.id)
                .outerjoin(Course, Course.id == File.course_id)
                .where(ProjectFile.project_id == project_id, File.user_id == user.id, File.superseded_by_id.is_(None),
                       sa.or_(File.course_id.is_(None), File.course_id != course.id))
                .order_by(ProjectFile.position, File.created_at)
            ).all()
            for f, origin_name in rows:
                put(f, None, f"다른 과목 '{origin_name}'에서 연결한 자료" if origin_name else "다른 곳에서 연결한 자료")

    if items:
        for ft in session.scalars(sa.select(FileText).where(FileText.file_id.in_(list(items)))).all():
            items[ft.file_id].ft = ft
    out = list(items.values())
    # 주차 순(주차 없는 것은 끝), 같은 주차는 올린 순서
    out.sort(key=lambda it: (it.week_no is None, it.week_no or 0, _aware(it.file.created_at), it.file.filename))
    return out


def _attach_cards(session: Session, items: Sequence[_Item]) -> None:
    ids = [it.file.id for it in items if it.ft is not None and it.ft.enrich_kind == "transcript"]
    if not ids:
        return
    rank = {"high": 0, "mid": 1, "low": 2}
    by_file: dict[uuid.UUID, list[LectureHighlight]] = {}
    for h in session.scalars(sa.select(LectureHighlight).where(LectureHighlight.file_id.in_(ids))).all():
        if h.verdict == "disagree":
            continue  # 사용자가 '아니에요'라고 한 카드는 넣지 않는다
        by_file.setdefault(h.file_id, []).append(h)
    for it in items:
        cards = sorted(by_file.get(it.file.id, []), key=lambda h: (rank.get(h.importance, 3), h.position))
        for h in cards[:CARDS_PER_FILE]:
            when = format_time(h.start_sec)
            sentence = " ".join((h.corrected or h.quote).split())
            concept = f" (개념: {h.concept})" if h.concept else ""
            it.cards.append(mask(f"- {IMPORTANCE.get(h.importance, h.importance)}{f' [{when}]' if when else ''} {sentence}{concept}"))
        if len(cards) > CARDS_PER_FILE:
            it.cards.append(f"- (카드 {len(cards)}개 중 중요한 {CARDS_PER_FILE}개만 적었습니다)")


def _week_title(week: int | None, first_week: datetime | None, is_project: bool) -> str:
    if is_project:
        return "프로젝트 자료"
    if week is None:
        return "주차 없음"
    span = week_range(first_week, week)
    return f"{week}주차 ({span.start.month}/{span.start.day}~{span.end.month}/{span.end.day})" if span else f"{week}주차"


def _fence(body: str) -> str:
    longest = max((len(m.group(0)) for m in re.finditer(r"`+", body)), default=0)
    return "`" * max(3, longest + 1)


def _head(it: _Item, *, cont: bool, is_project: bool) -> str:
    name = mask(it.file.filename)
    if cont:
        return f"### {it.no}. {name} (앞 부에서 이어짐)\n\n"
    week = "주차 없음" if it.week_no is None else f"{it.week_no}주차"
    meta = [f"올린 날 {_kst_day(it.file.created_at).isoformat()}", f"파일 종류 {_file_type(it.file.filename)}", f"글: {it.label}"]
    if not is_project:
        meta.insert(0, week)
    lines = [f"### {it.no}. {name}", "", "- " + " · ".join(meta)]
    if it.context:
        lines.append(f"- {mask(it.context)}")
    lines += [f"- {n}" for n in it.notes]
    if it.cards:
        lines += ["", "출제 암시 카드(다모아가 녹음에서 고른 문장, 틀릴 수 있음):", *it.cards]
    return "\n".join(lines) + "\n\n"


def _block(body: str, fence: str, *, more: bool) -> str:
    tail = "\n\n(이 파일은 다음 부에 이어집니다)\n\n" if more else "\n\n"
    return f"{fence}text\n{body}\n{fence}{tail}"


def _toc_line(it: _Item, is_project: bool) -> str:
    where = "넣지 못함(부 수 상한)" if not it.parts else ", ".join(f"{p}부" for p in it.parts)
    if it.cut and it.parts:
        where += "(뒷부분은 부 수 상한으로 넣지 못함)"
    what = f"{it.label} · {len(it.body):,}자" if it.body is not None else it.label
    week = "" if is_project else (" · 주차 없음" if it.week_no is None else f" · {it.week_no}주차")
    return f"{it.no}. {mask(it.file.filename)}{week} · {what} · {where}"


def build_export(
    session: Session,
    user: User,
    course: Course,
    file_ids: Sequence[uuid.UUID] | None = None,
    *,
    part: int = 1,
    part_chars: int = PART_CHARS,
    max_parts: int = MAX_PARTS,
    today: date | None = None,
) -> Export:
    """과목(또는 고른 파일)의 글을 Markdown으로. part는 1부터. part_chars·max_parts는 시험에서 작게 줄여 쓴다."""
    if course.user_id != user.id:
        raise ExportError("과목이 없습니다", 404)
    is_project = course.is_user_made  # 주차 없이 늘어놓는 꼴(프로젝트 과목, 11/29 모음)
    items = _collect(session, user, course)
    ignored = 0
    scope = "course"
    if file_ids is not None:
        wanted = set(file_ids)
        if not wanted:
            raise ExportError("고른 파일이 없습니다", 422)
        present = {it.file.id for it in items}
        ignored = len(wanted - present)
        items = [it for it in items if it.file.id in wanted]
        scope = "selected"
    for i, it in enumerate(items, start=1):
        it.no = i
        _describe(it)
    _attach_cards(session, items)

    term = session.get(Term, course.term_id) if course.term_id is not None else None
    first_week = None
    if term is not None:
        terms = list(session.scalars(sa.select(Term).where(Term.user_id == user.id)).all())
        first_week = week_start_of(term_windows(terms).get(term.id))
    today = today or _kst_day(datetime.now(UTC))
    course_name = mask(course.name)
    with_text = sum(it.body is not None for it in items)

    omitted = 0  # 머리 크기를 어림할 때는 0, 나눈 뒤 실제 수

    def header(k: int, total: int, toc: list[str] | None, here: list[str]) -> str:
        kind = (
            "프로젝트 과목" if course.kind == CourseKind.PROJECT
            else f"모음, {COLLECTION_TYPE_LABEL[course.collection_type or CollectionType.OTHER]}" if course.is_user_made
            else "수업 과목"
        )
        files_line = f"{len(items)}개(글 있음 {with_text}개, 글 없음 {len(items) - with_text}개)"
        if scope == "selected":
            files_line = f"고른 파일 {files_line}"
        lines = [
            f"# {course_name} 자료 글",
            "",
            f"- 과목: {course_name} ({kind})",
            f"- 학기: {('없음(프로젝트)' if course.kind == CourseKind.PROJECT else '없음(모음)') if is_project and term is None else term_label(term)}",
            f"- 내보낸 날: {today.isoformat()}",
            f"- 파일: {files_line}",
            f"- 이 파일: 전체 {total}부 중 {k}부(부마다 {part_chars:,}자까지)",
        ]
        if ignored:
            lines.append(f"- 고른 파일 중 {ignored}개는 이 과목에 없거나 지웠거나 옛 판이라 뺐습니다.")
        if omitted:
            lines.append(f"- 부 수 상한({max_parts}부)을 넘어 파일 {omitted}개는 전부 또는 뒷부분을 넣지 못했습니다(목차의 '넣지 못함'). "
                         "과목 화면에서 파일을 골라 따로 내보내 주세요.")
        lines += ["", GUIDE, ""]
        if toc is not None:
            lines += ["## 목차", "", "번호 · 파일 이름 · 주차 · 들어 있는 글 · 글자 수 · 들어간 부", "", *toc, ""]
        else:
            lines += [f"전체 목차는 1부 맨 위에 있습니다. 이 부에 든 파일: {', '.join(here) or '없음'}", ""]
        return "\n".join(lines) + "\n"

    # 1부의 머리(전체 목차)는 부 번호가 정해지기 전에 크기를 어림해 자리를 잡아 둔다(번호 자리는 넉넉히 '99부')
    for it in items:
        it.parts = [99, 99, 99]
    first_reserve = len(header(99, 99, [_toc_line(it, is_project) for it in items], [])) + 400
    other_reserve = len(header(99, 99, None, [])) + 400
    for it in items:
        it.parts = []

    parts: list[list[str]] = [[]]
    sizes = [first_reserve]
    group_of_part: list[str | None] = [None]  # 그 부에서 마지막으로 연 주차 제목

    def room() -> int:
        return part_chars - sizes[-1]

    def add(text: str) -> None:
        parts[-1].append(text)
        sizes[-1] += len(text)

    def new_part() -> bool:
        if len(parts) >= max_parts:
            return False
        parts.append([])
        sizes.append(other_reserve)
        group_of_part.append(None)
        return True

    full = False
    for it in items:
        if full:
            break
        title = _week_title(it.week_no, first_week, is_project)
        remaining = it.body
        fence = _fence(remaining) if remaining is not None else ""
        cont = False
        while True:
            heading = "" if group_of_part[-1] == title else f"## {title}{' (이어짐)' if cont else ''}\n\n"
            head = heading + _head(it, cont=cont, is_project=is_project)
            here_cost = len(str(it.no)) + 2 if len(parts) > 1 else 0  # 2부부터 머리에 '이 부에 든 파일' 번호
            overhead = len(head) + here_cost + (len(fence) * 2 + 40 if remaining is not None else 0)
            need = overhead + (min(len(remaining), MIN_PIECE) if remaining is not None else 0)
            if need > room() and parts[-1]:
                if not new_part():
                    it.cut = bool(it.parts)
                    full = True
                    break
                continue
            group_of_part[-1] = title
            if not it.parts or it.parts[-1] != len(parts):
                it.parts.append(len(parts))
            if remaining is None:
                add(head)
                break
            avail = max(room() - overhead, 1)
            if len(remaining) <= avail:
                add(head + _block(remaining, fence, more=False))
                break
            cut = remaining.rfind("\n", 0, avail)
            if cut < avail // 2:
                cut = avail
            add(head + _block(remaining[:cut].rstrip("\n"), fence, more=True))
            remaining = remaining[cut:].lstrip("\n")
            cont = True
            if not new_part():
                it.cut = True
                full = True
                break
    omitted = sum(1 for it in items if not it.parts or it.cut)

    total = len(parts)
    if part < 1 or part > total:
        raise ExportError(f"전체 {total}부 중에 {part}부는 없습니다", 422)
    toc = [_toc_line(it, is_project) for it in items] if part == 1 else None
    here = [str(it.no) for it in items if part in it.parts]
    body = "".join(parts[part - 1])
    if part == 1 and not items:
        body = "내보낼 파일이 없습니다.\n"
    markdown = header(part, total, toc, here) + body
    return Export(
        markdown=markdown, part=part, parts=total, files=len(items), with_text=with_text, omitted=omitted,
        ignored=ignored, chars=len(markdown), scope=scope, title=course.name,
    )
