"""슬라이드별 해설. 이해 과목은 강의안 슬라이드를 한 장씩 띄우고, 그 밑에 그 쪽 해설·내 필기·녹음을 둔다.

- 강의안(덱): 노트가 읽는 과목 파일 중 강의 자료 종류이거나 eClass에서 받은 PDF. 주차·이름 순.
- 곁들일 글: 노트 근거와 같은 문단(course_notes.collect_evidence) 가운데 내 필기, 녹음 전사본, 녹음 출제 암시.
- 해설(12/9 최재원 '첫 슬라이드부터 마지막 슬라이드까지 파악하고 어떻게 설명할지 정한 뒤 슬라이드별로 나눠야 한다.
  넓게는 한 학기 전체를'). 보는 쪽마다 따로 쓰던 것(12/8~12/9 판 1·2)을 버리고 위에서 아래로 쓴다.
  1. 과목 지도(course_map): 과목 강의안 전부의 글로 학기 흐름과 강의안마다 맡은 부분·앞뒤 연결을 정리한다.
  2. 강의안 계획(plan): 그 강의안 모든 쪽의 글(그림 위주 쪽은 작은 그림도)과 그 주 녹음 강조·필기를 보고
     전체 흐름, 묶음(절), 쪽마다 설명할 것·깊이·앞뒤로 이을 말·교수님 강조를 정하고 쓰는 묶음(chunks)을 나눈다.
  3. 쪽 해설(write): 묶음마다 계획 전체와 그 묶음 슬라이드 그림·글을 보내 쓴다. 한 번 쓴 쪽은 다시 쓰지 않는다.
  화면이 강의안을 열면 이 순서로 미리 다 쓴다(넘길 때 쓰지 않음). 하루 횟수·한 달 예산은 노트와 같이 쓴다.
- 비용(12/9 최재원 '강의안 하나에 3.3달러는 현실적이지 않다'):
  - 같은 강의안은 수강생끼리 나눠 쓴다. 지도·계획·해설은 강의안 파일 내용(sha256)과 과목 이름만으로 쓰고
    (개인 녹음·필기를 넣지 않음), 강의안 묶음 내용이 같은 사람이 이미 쓴 것이 있으면 AI를 부르지 않고 복사한다.
  - 교수님 강조는 각자의 녹음에서 나오므로 따로 쓴다(build_emphasis, 작은 호출 하나). 계획을 복사할 때 남의 강조는 옮기지 않는다.
  - 쪽 해설 묶음들은 같은 앞부분(과목 흐름·계획·쓰는 법)을 제공사 캐시로 보낸다(두 번째 묶음부터 그 부분이 입력 단가의 5%).
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import logging
import uuid
from dataclasses import dataclass
from typing import Any

import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.domain.models import (
    Course,
    File,
    FileOrigin,
    MaterialKind,
    SlideCourseMap,
    SlideDeckPlan,
    SlideExplanation,
    User,
    utcnow,
)
from app.domain.services import course_notes as notes
from app.domain.services.ai_usage import call_llm
from app.domain.services.enrich import _llm_message
from app.domain.services.text_export import _describe
from app.integrations.llm.base import LlmAttachment, LlmClient, LlmError

logger = logging.getLogger(__name__)

FEATURE = "note.slide"
VERSION = 3  # 쓰는 방식 판. 3: 과목 지도·강의안 계획을 따라 묶음으로 씀. 옛 판(1·2) 해설은 없는 것으로 보고 다시 쓴다
MAX_COMPANIONS = 800  # 화면에 보내는 곁들일 글 수 상한

# 과목 지도
MAP_CHARS = 150_000  # 과목 지도에 보내는 강의안 글 전체 상한(정한 값)
MAP_DECK_CHARS = 6_000  # 강의안 하나에서 보내는 글 상한(정한 값)
MAP_OUTPUT = 12_000

# 강의안 계획
PLAN_PAGE_CHARS = 1_500  # 계획에 보내는 쪽 글 하나의 상한
PLAN_CHARS = 90_000  # 계획에 보내는 쪽 글 전체 상한
PLAN_IMAGES = 40  # 계획에 함께 보내는 작은 그림 수 상한(글이 적은 쪽, 화면이 고름)
WEEK_CHARS = 8_000  # 그 주 녹음 강조·필기를 보내는 글자 수 상한
PLAN_OUTPUT = 20_000
# 12/9 cg04(59쪽) 실측: 계획 출력 15,049토큰(쪽마다 약 255), 120초. 이대로면 78쪽쯤에서 PLAN_OUTPUT을 넘는다.
# 쪽이 이보다 많으면 points를 짧게 쓰게 해 한 번에 계획한다(쪽마다 약 130토큰이면 150쪽까지)
PLAN_SHORT_PAGES = 65  # 65쪽 × 255토큰 ≈ 16,600(상한 안)

# 쪽 해설
PAGE_CHARS = 2_500  # 쓰기에 보내는 쪽 글 하나의 상한
BLANK_CHARS = 15  # 이보다 글이 적고 그림도 없는 쪽은 부르지 않는다
CHUNK_PAGES = 8  # 한 번에 쓰는 쪽 수 상한
CHUNK_WEIGHT = 12  # 한 번에 쓰는 무게 상한(짧게 1, 보통 2, 깊게 4)
WEIGHT = {"brief": 1, "normal": 2, "deep": 4}
TEXT_CHARS = 8_000  # 해설 한 쪽 글자 수 상한
MAX_TERMS = 3
WRITE_OUTPUT = 32_000

# 교수님 강조(사람마다)
EMPHASIS_OUTPUT = 6_000

MAX_IMAGE_BYTES = 600_000
IMAGE_CHARS = 6_000  # 호출 전 비용 예약에서 그림 한 장을 글자 수로 친 값(정한 값, 약 1,500토큰)
ROLES = ("title", "agenda", "concept", "diagram", "formula", "code", "example", "summary", "exercise", "other")


@dataclass
class PageIn:
    page: int
    text: str
    image: str | None = None  # 화면이 그린 슬라이드(JPEG, base64)


def is_pdf(f: File) -> bool:
    return (f.filename or "").lower().endswith(".pdf") or (f.content_type or "") == "application/pdf"


def _deck_items(session: Session, user: User, course: Course) -> list[Any]:
    items, kinds = notes._note_items(session, user, course)
    out = []
    for it in items:
        f = it.file
        kind = kinds[f.id].kind if f.id in kinds else None
        if is_pdf(f) and (f.origin == FileOrigin.LMS_MATERIAL or kind == MaterialKind.LECTURE):
            out.append(it)
    out.sort(key=lambda it: (it.week_no is None, it.week_no or 0, it.file.filename.lower()))
    return out


def decks(session: Session, user: User, course: Course) -> list[dict[str, Any]]:
    return [{"file_id": it.file.id, "filename": it.file.filename, "week_no": it.week_no}
            for it in _deck_items(session, user, course)]


def companions(session: Session, user: User, course: Course) -> list[dict[str, Any]]:
    """슬라이드 밑에 붙일 내 필기·녹음 문단. kind: note | transcript | highlight."""
    evidence, _ = notes.collect_evidence(session, user, course)
    out: list[dict[str, Any]] = []
    for e in evidence:
        if e.kind == "recording":
            kind = "highlight"
        elif e.kind == "note":
            kind = "note"
        elif e.kind == "lecture" and e.time is not None:
            kind = "transcript"  # 녹음 전사본 문단(시각이 붙은 것만. 강의안 문단은 슬라이드 자체라 뺀다)
        else:
            continue
        out.append({"kind": kind, "file_id": e.file_id, "filename": e.filename, "week": e.week, "text": e.text,
                    "time": e.time, "importance": e.importance, "page": e.page, "emphasis": e.emphasis})
        if len(out) >= MAX_COMPANIONS:
            break
    return out


def explanations(session: Session, file: File) -> list[SlideExplanation]:
    return list(session.scalars(sa.select(SlideExplanation).where(SlideExplanation.file_id == file.id)
                                .order_by(SlideExplanation.page)).all())


def current(rows: list[SlideExplanation]) -> list[SlideExplanation]:
    return [r for r in rows if (r.version or 1) >= VERSION]


def get_plan(session: Session, file: File) -> SlideDeckPlan | None:
    return session.scalar(sa.select(SlideDeckPlan).where(SlideDeckPlan.file_id == file.id))


def get_map(session: Session, user: User, course: Course) -> SlideCourseMap | None:
    return session.scalar(sa.select(SlideCourseMap).where(SlideCourseMap.user_id == user.id,
                                                          SlideCourseMap.course_id == course.id))


def decks_key(items: list[Any]) -> str:
    raw = "|".join(f"{it.file.id}:{it.ft.char_count if it.ft is not None else 0}" for it in items)
    return hashlib.sha256(raw.encode()).hexdigest()[:32]


def map_ready(session: Session, user: User, course: Course) -> bool:
    m = get_map(session, user, course)
    return m is not None and m.decks_key == decks_key(_deck_items(session, user, course))


# ---------------------------------------------------------------------------------------------------------------
# 수강생끼리 나눠 쓰기. 지도·계획·해설은 강의안 파일 내용과 과목 이름만 보고 쓰므로, 같은 강의안 묶음을 가진 사람끼리 같다.

def _key(*parts: str) -> str:
    return hashlib.sha256("\x1f".join(parts).encode()).hexdigest()


def map_share_key(course: Course, items: list[Any]) -> str | None:
    """과목 이름과 강의안 파일 내용(sha256) 묶음. 내용을 모르는 파일이 하나라도 있으면 나누지 않는다(None)."""
    shas = [it.file.sha256 for it in items]
    if not shas or any(not s for s in shas):
        return None
    return _key("map", str(VERSION), course.name, *sorted(shas))


def plan_share_key(course: Course, items: list[Any], file: File) -> str | None:
    mk = map_share_key(course, items)
    if mk is None or not file.sha256 or all(it.file.id != file.id for it in items):
        return None
    return _key("plan", mk, file.sha256)


def _copy_map(session: Session, user: User, course: Course, items: list[Any], key: str) -> SlideCourseMap | None:
    """같은 강의안 묶음으로 다른 사람이 쓴 과목 지도를 내 파일 id로 바꿔 옮긴다. 없으면 None."""
    donor = session.scalar(sa.select(SlideCourseMap).where(SlideCourseMap.share_key == key,
                                                           SlideCourseMap.user_id != user.id)
                           .order_by(SlideCourseMap.updated_at.desc()).limit(1))
    if donor is None:
        return None
    theirs = [uuid.UUID(k) for k in ((donor.data or {}).get("decks") or {})]
    sha_of = dict(session.execute(sa.select(File.id, File.sha256).where(File.id.in_(theirs))).all()) if theirs else {}
    mine = {it.file.sha256: str(it.file.id) for it in reversed(items)}
    ids = {str(fid): mine[sha] for fid, sha in sha_of.items() if sha in mine}
    data = donor.data or {}
    decks_out: dict[str, Any] = {}
    for fid, d in (data.get("decks") or {}).items():
        if fid in ids:
            decks_out[ids[fid]] = {**d, "builds_on": [ids[x] for x in d.get("builds_on") or [] if x in ids],
                                   "leads_to": [ids[x] for x in d.get("leads_to") or [] if x in ids]}
    return SlideCourseMap(user_id=user.id, course_id=course.id, data={"overview": data.get("overview", ""),
                                                                       "decks": decks_out}, model=donor.model)


_PERSONAL = ("emphasis", "emphasis_key")  # 계획 data 가운데 그 사람 녹음에서 나온 것(옮기지 않음)


def _donor_plans(session: Session, file: File, key: str) -> list[SlideDeckPlan]:
    return list(session.scalars(sa.select(SlideDeckPlan).where(SlideDeckPlan.share_key == key,
                                                               SlideDeckPlan.file_id != file.id)
                                .order_by(SlideDeckPlan.created_at)).all())


def _copy_explanations(session: Session, user: User, file: File, plan: SlideDeckPlan, pages: set[int],
                       have: dict[int, SlideExplanation]) -> set[int]:
    """같은 계획(origin)을 따른 다른 사람의 해설 가운데 pages에 든 쪽을 옮긴다(커밋은 부른 쪽). 옮긴 쪽 번호."""
    origin = (plan.data or {}).get("origin")
    if not plan.share_key or not origin or not pages:
        return set()
    files = [d.file_id for d in _donor_plans(session, file, plan.share_key) if (d.data or {}).get("origin") == origin]
    if not files:
        return set()
    rows = session.scalars(sa.select(SlideExplanation).where(SlideExplanation.file_id.in_(files),
                                                             SlideExplanation.page.in_(pages),
                                                             SlideExplanation.version >= VERSION)).all()
    done: set[int] = set()
    for src in rows:
        if src.page in done:
            continue
        row = have.get(src.page)
        if row is None:
            row = SlideExplanation(user_id=user.id, file_id=file.id, page=src.page)
            session.add(row)
            have[src.page] = row
        row.text, row.summary, row.terms, row.model, row.version = (
            src.text, src.summary, list(src.terms or []), src.model, src.version)
        done.add(src.page)
    return done


# ---------------------------------------------------------------------------------------------------------------
# 공통

_TUTOR = (
    "너는 이 대학 과목을 오래 가르쳐 온 친절하고 실력 있는 과외 선생님이다. 학생은 강의 슬라이드를 한 장씩 넘기며 시험 공부를 하고, "
    "너는 학생이 슬라이드를 들고 와 '이거 설명해 줘'라고 물었을 때처럼 깊이 있고 알아듣기 쉽게 가르친다. "
    "슬라이드에 적힌 내용은 정확히 따르고, 이해에 필요한 배경·원리·예시·직관은 전공 지식으로 보충한다. "
    "확실하지 않은 사실은 지어내지 않는다. 한국어로 쓰고, 전공 용어는 처음 나올 때 원어를 괄호로 남긴다. "
    "글 안에서 너 자신이나 AI, 이 글이 어떻게 만들어졌는지, 슬라이드 파일·이미지 첨부에 대해서는 말하지 않는다."
)


def _image(data_b64: str | None) -> LlmAttachment | None:
    if not data_b64:
        return None
    try:
        data = base64.b64decode(data_b64, validate=True)
    except (ValueError, binascii.Error):
        return None
    if not data or len(data) > MAX_IMAGE_BYTES or not data.startswith(b"\xff\xd8"):
        return None
    return LlmAttachment(kind="image", media_type="image/jpeg", data=data)


def _call(session: Session, user: User, client: LlmClient, limits: notes.NoteLimits, *, prompt: str,
          schema: dict[str, Any], max_output: int, attachments: list[LlmAttachment],
          cache_prefix: str | None = None) -> tuple[dict[str, Any], str]:
    chars = len(prompt) + len(cache_prefix or "") + len(_TUTOR) + IMAGE_CHARS * len(attachments)
    row = notes._reserve(session, user, client, FEATURE, chars, limits)
    try:
        result = call_llm(session, client, feature=FEATURE, user_id=user.id, prompt=prompt, system=_TUTOR,
                          max_output_tokens=max_output, json_schema=schema, effort="medium", attachments=attachments,
                          cache_prefix=cache_prefix)
    except LlmError as exc:
        notes._release(session, row)
        raise notes.NoteError(_llm_message(exc)[:200], 502) from None
    notes._release(session, row)
    try:
        got = json.loads(result.text)
    except ValueError:
        got = None
    if not isinstance(got, dict):
        raise notes.NoteError("해설을 읽지 못했습니다. 잠시 뒤 다시 시도해 주세요", 502)
    return got, result.model


def _s(value: Any, n: int) -> str:
    return notes._clean(value, n)


def _deck_label(it: Any) -> str:
    return f"{it.week_no}주차 {it.file.filename}" if it.week_no is not None else it.file.filename


# ---------------------------------------------------------------------------------------------------------------
# 1. 과목 지도

_MAP_SCHEMA = {
    "type": "object",
    "properties": {
        "overview": {"type": "string"},
        "decks": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "deck": {"type": "string"},
                "title": {"type": "string"},
                "summary": {"type": "string"},
                "concepts": {"type": "array", "items": {"type": "string"}},
                "builds_on": {"type": "array", "items": {"type": "string"}},
                "leads_to": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["deck", "title", "summary", "concepts", "builds_on", "leads_to"],
            "additionalProperties": False,
        }},
    },
    "required": ["overview", "decks"],
    "additionalProperties": False,
}

_MAP_GUIDE = """아래는 이 과목 한 학기 강의안 전부의 글이다(강의안마다 D번호, 주차 순). 학생을 한 학기 동안 가르치기 전에
과목 전체를 머릿속에 그리는 단계다. 아래를 써라.
- overview: 이 과목이 한 학기 동안 무엇을 어떤 순서로 쌓아 가는지 5~8문장. 큰 줄기(단원)와 그 사이 연결을 중심으로.
- decks: 강의안마다 하나씩(D번호를 deck에 그대로).
  - title: 그 강의의 실제 주제를 짧게(파일 이름이 아니라 내용으로).
  - summary: 그 강의가 학기 흐름에서 맡은 부분과 핵심 내용 2~3문장.
  - concepts: 그 강의의 핵심 개념 3~8개.
  - builds_on: 이 강의를 이해하는 데 필요한 앞 강의의 D번호(없으면 빈 목록).
  - leads_to: 이 강의 내용을 이어받는 뒤 강의의 D번호(없으면 빈 목록)."""


def build_map(session: Session, user: User, course: Course, client: LlmClient, limits: notes.NoteLimits) -> SlideCourseMap:
    """과목 지도를 쓴다(이미 지금 강의안 목록으로 쓴 것이 있으면 그대로)."""
    items = _deck_items(session, user, course)
    key = decks_key(items)
    old = get_map(session, user, course)
    if old is not None and old.decks_key == key:
        return old
    if not items:
        raise notes.NoteError("강의안이 없습니다", 422)
    share = map_share_key(course, items)
    copied = _copy_map(session, user, course, items, share) if share else None
    if copied is not None:
        row = old or copied
        row.decks_key, row.share_key, row.data, row.model, row.updated_at = key, share, copied.data, copied.model, utcnow()
        if old is None:
            session.add(row)
        try:
            session.commit()
        except IntegrityError:
            session.rollback()
            return get_map(session, user, course) or row
        return row
    for it in items:
        _describe(it)
    per = max(800, min(MAP_DECK_CHARS, MAP_CHARS // len(items)))
    lines = [f"과목: {course.name}", "", _MAP_GUIDE, ""]
    ids: dict[str, str] = {}
    for n, it in enumerate(items, 1):
        ids[f"D{n}"] = str(it.file.id)
        body = " ".join((it.body or "").split())[:per] or "(글을 뽑지 못한 강의안)"
        lines += [f"[D{n}] {_deck_label(it)}", body, ""]
    got, model = _call(session, user, client, limits, prompt="\n".join(lines), schema=_MAP_SCHEMA,
                       max_output=MAP_OUTPUT, attachments=[])
    out: dict[str, Any] = {"overview": _s(got.get("overview"), 2_000), "decks": {}}
    for d in got.get("decks") or []:
        if not isinstance(d, dict) or d.get("deck") not in ids:
            continue
        refs = lambda xs: [ids[x] for x in (xs or []) if isinstance(x, str) and x in ids]  # noqa: E731
        out["decks"][ids[d["deck"]]] = {
            "title": _s(d.get("title"), 120), "summary": _s(d.get("summary"), 800),
            "concepts": [_s(c, 80) for c in (d.get("concepts") or [])[:8] if _s(c, 80)],
            "builds_on": refs(d.get("builds_on")), "leads_to": refs(d.get("leads_to")),
        }
    row = old or SlideCourseMap(user_id=user.id, course_id=course.id)
    row.decks_key, row.share_key, row.data, row.model, row.updated_at = key, share, out, model, utcnow()
    if old is None:
        session.add(row)
    try:
        session.commit()
    except IntegrityError:  # 다른 탭이 먼저 썼다
        session.rollback()
        return get_map(session, user, course) or row
    return row


def _deck_context(m: SlideCourseMap | None, file: File, items: list[Any]) -> list[str]:
    """과목 지도에서 이 강의안 자리와 앞뒤 강의를 프롬프트 줄로."""
    if m is None:
        return []
    data = m.data or {}
    decks_ = data.get("decks") or {}
    label = {str(it.file.id): _deck_label(it) for it in items}
    me = decks_.get(str(file.id)) or {}

    def name(fid: str) -> str:
        d = decks_.get(fid) or {}
        return f"{label.get(fid, '')} ({d.get('title', '')})"

    lines = ["[과목 전체 흐름]", data.get("overview", ""), "", "[강의 순서]"]
    for it in items:
        fid = str(it.file.id)
        mark = " ← 지금 강의" if fid == str(file.id) else ""
        lines.append(f"- {label[fid]}: {(decks_.get(fid) or {}).get('title', '')}{mark}")
    if me:
        lines += ["", "[이 강의가 맡은 부분]", me.get("summary", ""), f"핵심 개념: {', '.join(me.get('concepts') or [])}"]
        if me.get("builds_on"):
            lines.append("앞에서 배운 것: " + "; ".join(name(x) for x in me["builds_on"]))
        if me.get("leads_to"):
            lines.append("뒤에서 이어지는 것: " + "; ".join(name(x) for x in me["leads_to"]))
    return lines + [""]


# ---------------------------------------------------------------------------------------------------------------
# 2. 강의안 계획

_PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "overview": {"type": "string"},
        "sections": {"type": "array", "items": {
            "type": "object",
            "properties": {"title": {"type": "string"}, "start": {"type": "integer"}, "end": {"type": "integer"},
                           "goal": {"type": "string"}},
            "required": ["title", "start", "end", "goal"],
            "additionalProperties": False,
        }},
        "pages": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "page": {"type": "integer"},
                "role": {"type": "string", "enum": list(ROLES)},
                "depth": {"type": "string", "enum": ["brief", "normal", "deep"]},
                "points": {"type": "array", "items": {"type": "string"}},
                "connect": {"type": "string"},
            },
            "required": ["page", "role", "depth", "points", "connect"],
            "additionalProperties": False,
        }},
    },
    "required": ["overview", "sections", "pages"],
    "additionalProperties": False,
}

_PLAN_GUIDE = """지금 강의안을 첫 쪽부터 마지막 쪽까지 다 읽고, 학생에게 한 장씩 설명하기 전에 수업 계획을 세우는 단계다.
쪽마다 따로 보지 말고 강의 전체의 흐름 안에서 각 쪽이 어떤 역할인지 정하라.
- overview: 이 강의가 무엇을 어떤 순서로 가르치는지 4~6문장. 앞 강의와 어떻게 이어지는지도.
- sections: 내용이 이어지는 쪽 묶음(절). 3~10개. title은 내용으로, start·end는 쪽 번호, goal은 그 묶음을 마치면 알아야 할 것 한 문장.
- pages: 모든 쪽에 하나씩.
  - role: title(표지)·agenda(목차·개요)·concept·diagram·formula·code·example·summary·exercise·other 중 하나.
  - depth: brief(표지·목차·인사·앞 쪽을 조금 바꾼 쪽·단순 나열), normal, deep(핵심 개념·도식·수식·코드·시험에 나올 쪽).
    억지로 길게 쓰지 않게 정직하게 고른다.
  - points: 그 쪽에서 학생이 꼭 이해해야 할 것 1~4개(brief는 0~1개). 앞 쪽에서 이미 설명한 것은 넣지 않는다.
  - connect: 앞뒤 쪽이나 다른 강의와 이어 줄 말 한 문장(예: '7쪽에서 본 정점 처리가 여기서 셰이더로 바뀐다'). 없으면 빈 글."""


def _week_lines(session: Session, user: User, course: Course, week: int | None,
                kinds: tuple[str, ...] = ("recording", "note")) -> list[str]:
    """그 주 녹음 출제 암시와 내 필기(강조 표시가 있는 것 먼저)."""
    evidence, _ = notes.collect_evidence(session, user, course)
    picked = [e for e in evidence if e.kind in kinds and (week is None or e.week in (None, week))]
    picked.sort(key=lambda e: (e.kind != "recording", e.importance not in ("high", "mid"), not e.emphasis))
    lines: list[str] = []
    used = 0
    for e in picked:
        tag = "녹음" + (f" {e.time}" if e.time else "") if e.kind == "recording" else "필기"
        if e.importance in ("high", "mid"):
            tag += f", 중요도 {notes.IMPORTANCE[e.importance]}"
        line = f"- ({tag}) {' '.join(notes._MARKS.sub('', e.text).split())[:400]}"
        if used + len(line) > WEEK_CHARS:
            break
        lines.append(line)
        used += len(line)
    return lines


def _chunks(pages: dict[int, dict[str, Any]], page_count: int) -> list[list[int]]:
    out: list[list[int]] = []
    cur: list[int] = []
    weight = 0
    for p in range(1, page_count + 1):
        w = WEIGHT.get((pages.get(p) or {}).get("depth", "normal"), 2)
        if cur and (len(cur) >= CHUNK_PAGES or weight + w > CHUNK_WEIGHT):
            out.append(cur)
            cur, weight = [], 0
        cur.append(p)
        weight += w
    if cur:
        out.append(cur)
    return out


def build_plan(session: Session, user: User, course: Course, file: File, pages: list[PageIn], client: LlmClient,
               limits: notes.NoteLimits) -> SlideDeckPlan:
    """강의안 계획을 쓴다(이미 있으면 그대로). pages는 모든 쪽의 글(그림 위주 쪽은 작은 그림도)."""
    old = get_plan(session, file)
    if old is not None:
        return old
    if not pages:
        raise notes.NoteError("강의안 쪽 글이 없습니다", 422)
    items = _deck_items(session, user, course)
    me = next((it for it in items if it.file.id == file.id), None)
    pages = sorted({p.page: p for p in pages}.values(), key=lambda p: p.page)
    page_count = pages[-1].page
    share = plan_share_key(course, items, file)
    donor = next((d for d in _donor_plans(session, file, share) if d.page_count == page_count), None) if share else None
    if donor is not None:  # 같은 강의안을 다른 수강생이 이미 계획했다: 그 사람 강조만 빼고 옮긴다
        data = {k: v for k, v in (donor.data or {}).items() if k not in _PERSONAL}
        row = SlideDeckPlan(user_id=user.id, file_id=file.id, page_count=page_count, data=data, model=donor.model,
                            share_key=share)
        session.add(row)
        try:
            session.flush()
            _copy_explanations(session, user, file, row, set(range(1, page_count + 1)), {})
            session.commit()
        except IntegrityError:
            session.rollback()
            return get_plan(session, file) or row
        return row
    images = [(p.page, a) for p in pages if (a := _image(p.image)) is not None][:PLAN_IMAGES]
    per = max(300, min(PLAN_PAGE_CHARS, PLAN_CHARS // max(1, len(pages))))
    lines = [f"과목: {course.name}", f"지금 강의: {_deck_label(me) if me else file.filename} (전체 {page_count}쪽)", ""]
    lines += _deck_context(get_map(session, user, course), file, items)
    if images:
        lines += [f"첨부한 이미지는 순서대로 {', '.join(f'{n}쪽' for n, _ in images)} 슬라이드다(글이 적은 쪽).", ""]
    lines += [_PLAN_GUIDE]
    if page_count > PLAN_SHORT_PAGES:
        lines.append(f"- 쪽이 {page_count}쪽으로 많다. points는 쪽마다 1~2개, 각각 짧은 한 문장으로 쓴다(brief는 비워도 된다). connect도 짧게.")
    lines += ["", "[쪽 글]"]
    for p in pages:
        lines.append(f"[{p.page}쪽] {' '.join(p.text.split())[:per] or '(글 없음)'}")
    got, model = _call(session, user, client, limits, prompt="\n".join(lines), schema=_PLAN_SCHEMA,
                       max_output=PLAN_OUTPUT, attachments=[a for _, a in images])
    by_page: dict[int, dict[str, Any]] = {}
    for item in got.get("pages") or []:
        if not isinstance(item, dict) or not isinstance(item.get("page"), int) or not 1 <= item["page"] <= page_count:
            continue
        by_page[item["page"]] = {
            "role": item.get("role") if item.get("role") in ROLES else "other",
            "depth": item.get("depth") if item.get("depth") in WEIGHT else "normal",
            "points": [_s(x, 200) for x in (item.get("points") or [])[:4] if _s(x, 200)],
            "connect": _s(item.get("connect"), 300),
        }
    if not by_page:
        raise notes.NoteError("강의 흐름을 정리하지 못했습니다. 잠시 뒤 다시 시도해 주세요", 502)
    sections = []
    for s in got.get("sections") or []:
        if isinstance(s, dict) and isinstance(s.get("start"), int) and isinstance(s.get("end"), int):
            a, b = max(1, s["start"]), min(page_count, s["end"])
            if a <= b and _s(s.get("title"), 80):
                sections.append({"title": _s(s.get("title"), 80), "start": a, "end": b, "goal": _s(s.get("goal"), 300)})
    sections.sort(key=lambda s: s["start"])
    data = {"overview": _s(got.get("overview"), 1_500), "sections": sections,
            "pages": {str(k): v for k, v in sorted(by_page.items())}, "chunks": _chunks(by_page, page_count),
            "origin": uuid.uuid4().hex}  # origin: 같은 계획을 따른 해설끼리만 나눠 쓴다
    row = SlideDeckPlan(user_id=user.id, file_id=file.id, page_count=page_count, data=data, model=model, share_key=share)
    session.add(row)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        return get_plan(session, file) or row
    return row


# ---------------------------------------------------------------------------------------------------------------
# 3. 쪽 해설

_WRITE_SCHEMA = {
    "type": "object",
    "properties": {"pages": {"type": "array", "items": {
        "type": "object",
        "properties": {
            "page": {"type": "integer"},
            "summary": {"type": "string"},
            "text": {"type": "string"},
            "terms": {"type": "array", "items": {"type": "object", "properties": {
                "name": {"type": "string"}, "text": {"type": "string"}}, "required": ["name", "text"],
                "additionalProperties": False}},
        },
        "required": ["page", "summary", "text", "terms"],
        "additionalProperties": False,
    }}},
    "required": ["pages"],
    "additionalProperties": False,
}

_WRITE_GUIDE = """위 수업 계획을 따라, 아래 쪽들의 해설을 써라. 강의 전체 흐름 안에서 이어지는 설명이 되게 한다.
앞 쪽에서 이미 설명한 것은 되풀이하지 말고 '앞에서 본 ○○' 정도로 짚고 넘어간다. 쪽마다 '이 슬라이드는'으로 시작하지 않는다.
- summary: 그 쪽 핵심 한 문장. brief 쪽은 빈 글로 둬도 된다.
- text: 마크다운. 깊이(depth)에 맞춰 쓴다.
  - brief: 소제목 없이 1~3문장. 이 쪽이 강의 흐름에서 무엇을 하는지만.
  - normal: 두세 문단이나 짧은 목록으로 핵심을 풀어 설명한다. 필요할 때만 '### 시험 포인트'.
  - deep: 차근차근 깊게. 내용을 항목마다 무엇이고 왜 그런지 풀고, 도식·그림은 흐름을 순서대로 읽어 주고,
    수식·코드는 기호와 줄마다 뜻을 풀고, 이해를 돕는 예나 비유를 하나 들고, 끝에 '### 시험 포인트'(1~3개).
  - 계획의 connect는 자연스럽게 녹여 쓴다.
  - 소제목은 '###', 목록은 '- '나 '1. ', 강조는 '**굵게**', 수식·코드는 '`…`'만 쓴다. 표·그림 문법은 쓰지 않는다.
- terms: 그 쪽에서 처음 나오는 꼭 알아야 할 용어 0~3개(name: 용어, text: 한두 문장 뜻). 앞 쪽에서 이미 낸 용어는 다시 내지 않는다."""

DEPTH_LABEL = {"brief": "짧게", "normal": "보통", "deep": "깊게"}


def _plan_lines(plan: SlideDeckPlan) -> list[str]:
    data = plan.data or {}
    lines = ["[이 강의 흐름]", data.get("overview", ""), "", "[절]"]
    for s in data.get("sections") or []:
        lines.append(f"- {s['start']}~{s['end']}쪽 {s['title']}: {s.get('goal', '')}")
    lines += ["", "[쪽마다 계획]"]
    for k, v in (data.get("pages") or {}).items():
        extra = f" / 이을 말: {v['connect']}" if v.get("connect") else ""
        lines.append(f"{k}쪽 ({v.get('role')}, {DEPTH_LABEL.get(v.get('depth'), '보통')}): "
                     f"{'; '.join(v.get('points') or []) or '-'}{extra}")
    return lines + [""]


def write(session: Session, user: User, course: Course, file: File, pages: list[PageIn], client: LlmClient,
          limits: notes.NoteLimits) -> list[SlideExplanation]:
    """계획을 따라 아직 없는 쪽(지금 판)의 해설을 쓴다. 계획이 없으면 409. 상한·AI 오류는 NoteError."""
    plan = get_plan(session, file)
    if plan is None:
        raise notes.NoteError("강의 흐름을 먼저 정리해야 합니다", 409)
    old = {e.page: e for e in explanations(session, file)}
    todo = [p for p in sorted({p.page: p for p in pages}.values(), key=lambda p: p.page)
            if 1 <= p.page <= plan.page_count and (p.page not in old or (old[p.page].version or 1) < VERSION)]
    todo = todo[:CHUNK_PAGES]
    if not todo:
        return current(explanations(session, file))
    copied = _copy_explanations(session, user, file, plan, {p.page for p in todo}, old)
    if copied:  # 같은 강의안을 다른 수강생이 이미 쓴 쪽은 AI를 부르지 않고 옮긴다
        session.commit()
        todo = [p for p in todo if p.page not in copied]
        if not todo:
            return current(explanations(session, file))
    images = {p.page: _image(p.image) for p in todo}
    plan_pages = (plan.data or {}).get("pages") or {}
    blank = [p for p in todo if len(p.text.strip()) < BLANK_CHARS and images[p.page] is None]
    ask = [p for p in todo if p not in blank]
    made: dict[int, dict[str, Any]] = {p.page: {"text": "", "summary": "", "terms": [], "model": None} for p in blank}
    if ask:
        attachments = [a for p in ask if (a := images[p.page]) is not None]
        with_images = len(attachments) == len(ask)
        items = _deck_items(session, user, course)
        me = next((it for it in items if it.file.id == file.id), None)
        # 앞부분(묶음마다 같음)은 캐시로 보낸다. 그림과 이 묶음 쪽 글은 그 뒤에
        shared = [f"과목: {course.name}", f"지금 강의: {_deck_label(me) if me else file.filename} (전체 {plan.page_count}쪽)", ""]
        shared += _deck_context(get_map(session, user, course), file, items)
        shared += _plan_lines(plan)
        shared += [_WRITE_GUIDE]
        lines: list[str] = []
        if with_images:
            lines += [f"앞에 첨부한 이미지는 순서대로 {', '.join(f'{p.page}쪽' for p in ask)} 슬라이드다.", ""]
        lines += ["[쓸 쪽]"]
        sections = (plan.data or {}).get("sections") or []
        for p in ask:
            v = plan_pages.get(str(p.page)) or {}
            sec = next((s for s in sections if s["start"] <= p.page <= s["end"]), None)
            head = f"[{p.page}쪽] 깊이: {v.get('depth', 'normal')}"
            if sec:
                head += f" / 절: {sec['title']}"
            lines += [head, p.text[:PAGE_CHARS] or "(글 없음, 그림을 봐라)", ""]
        got, model = _call(session, user, client, limits, prompt="\n".join(lines), schema=_WRITE_SCHEMA,
                           max_output=WRITE_OUTPUT, attachments=attachments if with_images else [],
                           cache_prefix="\n".join(shared))
        wanted = {p.page for p in ask}
        seen_terms = {t["name"].lower() for e in old.values() if (e.version or 1) >= VERSION for t in (e.terms or [])}
        for item in got.get("pages") or []:
            if not isinstance(item, dict) or item.get("page") not in wanted:
                continue
            wanted.discard(item["page"])
            terms: list[dict[str, str]] = []
            for t in item.get("terms") or []:
                name = _s(t.get("name"), 60) if isinstance(t, dict) else ""
                if name and name.lower() not in seen_terms and len(terms) < MAX_TERMS:
                    terms.append({"name": name, "text": _s(t.get("text"), 300)})
                    seen_terms.add(name.lower())
            made[int(item["page"])] = {"text": _clean_md(item.get("text"), TEXT_CHARS), "summary": _s(item.get("summary"), 300),
                                       "terms": terms, "model": model}
        if wanted:
            logger.warning("slide write missing pages %s", sorted(wanted))
    for page, v in made.items():
        try:
            with session.begin_nested():
                row_ = old.get(page)
                if row_ is None:
                    row_ = SlideExplanation(user_id=user.id, file_id=file.id, page=page)
                    session.add(row_)
                row_.text, row_.summary, row_.terms, row_.model, row_.version = (
                    v["text"], v["summary"], v["terms"], v["model"], VERSION)
        except IntegrityError:
            pass  # 다른 탭이 같은 쪽을 먼저 썼다
    session.commit()
    return current(explanations(session, file))


def _clean_md(text: Any, n: int) -> str:
    """마크다운 줄바꿈은 두고, 줄마다 끝 공백과 이어진 빈 줄만 정리한다."""
    out: list[str] = []
    for line in str(text or "").replace("\r", "").split("\n"):
        line = line.rstrip()
        if not line and out and not out[-1]:
            continue
        out.append(line)
    return "\n".join(out).strip()[:n]


# ---------------------------------------------------------------------------------------------------------------
# 4. 교수님 강조(사람마다). 그 주 내 녹음에서 교수님이 강조한 것을 쪽에 짝지어 한두 문장으로.

_EMPHASIS_SCHEMA = {
    "type": "object",
    "properties": {"pages": {"type": "array", "items": {
        "type": "object",
        "properties": {"page": {"type": "integer"}, "emphasis": {"type": "string"}},
        "required": ["page", "emphasis"],
        "additionalProperties": False,
    }}},
    "required": ["pages"],
    "additionalProperties": False,
}

_EMPHASIS_GUIDE = """아래 '그 주 녹음'은 이 강의 시간에 녹음한 것 가운데 교수님이 강조하거나 시험에 낸다고 한 부분이다.
그 강조가 강의안의 어느 쪽 내용인지 찾아, 그 쪽마다 emphasis를 써라.
- emphasis: 수업에서 그 쪽 내용을 어떻게 짚었는지와 왜 중요한지 한두 문장. 녹음에 있는 것만 쓰고 지어내지 않는다.
  '교수님이 강조하셨다', '시험에 나온다'는 녹음에 그 말이 그대로 있을 때만 쓴다.
- 강조가 어느 쪽인지 분명하지 않으면 넣지 않는다. 해당하는 쪽이 없으면 빈 목록."""


def _emphasis_lines(session: Session, user: User, course: Course, file: File) -> list[str]:
    items = _deck_items(session, user, course)
    me = next((it for it in items if it.file.id == file.id), None)
    return _week_lines(session, user, course, me.week_no if me else None, kinds=("recording",))


def _emphasis_key(lines: list[str]) -> str:
    return _key(*lines)[:32] if lines else ""


def needs_emphasis(session: Session, user: User, course: Course, file: File, plan: SlideDeckPlan | None) -> bool:
    if plan is None:
        return False
    lines = _emphasis_lines(session, user, course, file)
    return bool(lines) and (plan.data or {}).get("emphasis_key") != _emphasis_key(lines)


def build_emphasis(session: Session, user: User, course: Course, file: File, client: LlmClient,
                   limits: notes.NoteLimits) -> SlideDeckPlan:
    """그 주 내 녹음의 교수님 강조를 쪽에 짝짓는다(녹음이 바뀌었을 때만 다시). 계획이 없으면 409."""
    plan = get_plan(session, file)
    if plan is None:
        raise notes.NoteError("강의 흐름을 먼저 정리해야 합니다", 409)
    lines = _emphasis_lines(session, user, course, file)
    key = _emphasis_key(lines)
    data = dict(plan.data or {})
    if data.get("emphasis_key") == key and "emphasis" in data:
        return plan
    out: dict[str, str] = {}
    if lines:
        prompt = [f"과목: {course.name}", f"강의안: {file.filename} (전체 {plan.page_count}쪽)", "", "[쪽마다 내용]"]
        for k, v in (data.get("pages") or {}).items():
            prompt.append(f"{k}쪽: {'; '.join(v.get('points') or []) or v.get('role', '')}")
        prompt += ["", "[그 주 녹음]", *lines, "", _EMPHASIS_GUIDE]
        got, _ = _call(session, user, client, limits, prompt="\n".join(prompt), schema=_EMPHASIS_SCHEMA,
                       max_output=EMPHASIS_OUTPUT, attachments=[])
        for item in got.get("pages") or []:
            if (isinstance(item, dict) and isinstance(item.get("page"), int) and 1 <= item["page"] <= plan.page_count
                    and _s(item.get("emphasis"), 400)):
                out[str(item["page"])] = _s(item.get("emphasis"), 400)
    data["emphasis"], data["emphasis_key"] = out, key
    plan.data = data
    session.commit()
    return plan


def plan_out(plan: SlideDeckPlan | None, m: SlideCourseMap | None, file: File,
             pending_emphasis: bool = False) -> dict[str, Any] | None:
    """화면에 보내는 계획(흐름·절·쓰는 묶음·이 강의 제목·내 녹음의 교수님 강조). 쪽마다 계획(내부 지시)은 보내지 않는다."""
    if plan is None:
        return None
    data = plan.data or {}
    me = ((m.data or {}).get("decks") or {}).get(str(file.id)) if m is not None else None
    return {"page_count": plan.page_count, "title": (me or {}).get("title", ""), "overview": data.get("overview", ""),
            "sections": data.get("sections") or [], "chunks": data.get("chunks") or [],
            "emphasis": data.get("emphasis") or {}, "needs_emphasis": pending_emphasis}
