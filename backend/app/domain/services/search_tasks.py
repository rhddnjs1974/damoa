"""파일럿 탐색 실험(11/20 6번 묶음, 후보 4). 참가자 '자료 찾기 실험'과 구글 드라이브 비교 입력.

참가자 과제(experiment_tag='m3-task')
- 시작하면 서버가 그 사용자 자신의 파일 가운데 본문이 있는 파일을 무작위로 고른다. 올린 지 하루 이상 지난 것,
  예전 과제에 쓰지 않은 것을 먼저 고른다. 한 번에 TASKS_PER_BATCH(3, 정한 값)개.
- 힌트: 파일 이름이 아닌 본문 속 구절(30~80자, 한두 문장)과 과목·주차. 숫자 3자리 이상, 이메일·주소, 전화번호처럼
  보이는 문장은 고르지 않는다(개인정보가 힌트로 화면에 뜨지 않게).
- 성공: 그 파일을 연다(원본 열기·미리 보기, 또는 검색 결과에서 그 파일을 누름). 실패: '못 찾겠어요'.
  시간 초과: 시작부터 TASK_LIMIT(10분, 정한 값)이 지남. 시간 초과는 다음에 상태를 읽을 때 마감 시각으로 기록한다.
- 지표 기록: 과제를 시작하면 search_events에 시작 행(검색어 빈칸, filters.task='start')을 만들고, 끝나면 그 행을
  finish_search로 채운다(성공은 '찾을 자료(target)를 열었는가'). 과제 동안의 검색(app/api/search.py)은 같은
  session_key·experiment_tag·target으로 묶여 한 찾기 시도가 된다. 과제가 끝나면 아직 누르지 않은 그 검색 행도 같은
  끝 시각에 '누르지 않음'으로 닫는다. 그래서 포기·시간 초과 뒤 화면에 남은 결과에서 정답을 눌러도(검색 결과 클릭은 끝난
  행을 다시 채우지 않음) 성공으로 바뀌지 않는다. 한 번 끝난 시작 행은 다시 채우지 않는다.
- 찾을 파일이 지워져 취소된 과제는 시작 행을 지우고(지표에서 뺌) 힌트(그 파일 본문 속 구절)도 비운다.

구글 드라이브 비교(experiment_tag='m3-gdrive')
- 관찰자(관리자)가 잰 값(과제마다 성공 여부와 걸린 초)을 넣는다. 사람 이름 없이, 참가자 구분(파일럿·팀)만.
  search_events 행의 user_id는 입력한 관리자다(행에 사람 번호가 꼭 있어야 해서). 범위는 filters.cohort로 가른다.
"""

from __future__ import annotations

import logging
import random
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.domain.models import (
    File,
    FileOrigin,
    FileText,
    SearchEvent,
    SearchResultKind,
    SearchTask,
    SearchTaskStatus,
    User,
    utcnow,
)
from app.domain.services.metrics import finish_search, start_search

log = logging.getLogger(__name__)

TASK_TAG = "m3-task"
GDRIVE_TAG = "m3-gdrive"
TASKS_PER_BATCH = 3  # 정한 값
TASK_LIMIT = timedelta(minutes=10)  # 정한 값
FRESH_FOR = timedelta(days=1)  # 이보다 최근에 올린 파일은 뒤로 미룬다(방금 올린 파일은 기억으로 찾기 쉬움)
HINT_MIN = 30
HINT_MAX = 80
WRAP_MIN = 20  # 이보다 짧고 문장 부호로 끝나지 않는 줄은 제목·목록으로 보고 다음 줄과 잇지 않는다
MAX_TEXT_TRIES = 2000  # 힌트를 만들려고 본문을 읽어 볼 파일 수 상한(정한 값, 11/20 e2e: 40·200이면 구절 없는 파일이 많은 계정에서 과제를 못 만듦)
TEXT_BATCH = 100  # 본문을 한 번에 읽는 파일 수
TEXT_READ_CHARS = 20_000  # 파일 하나에서 구절을 찾을 때 읽는 앞부분 길이
GDRIVE_MAX_TASKS = 20  # 한 번에 넣는 과제 수 상한
GDRIVE_MAX_SECONDS = 3600
GDRIVE_COHORTS = ("pilot", "team")

_OPEN = (SearchTaskStatus.WAITING, SearchTaskStatus.ACTIVE)
_SPACES = re.compile(r"\s+")
_SENTENCE_END = re.compile(r"(?<=[.!?。])\s+")
# 개인정보처럼 보이는 문장: 숫자 3자리 이상(학번·전화·날짜), 숫자 묶음 사이 하이픈·점(전화번호), 이메일·주소, 연락처 낱말
_PRIVATE = re.compile(
    r"\d{3,}|\d+\s*[-.)]\s*\d+\s*[-.]\s*\d+|@|https?:|www\.|\.com|\.kr|"
    r"학번|전화|연락처|휴대폰|핸드폰|이메일|e-?mail|주민|계좌|비밀번호|password",
    re.IGNORECASE,
)
_LETTER = re.compile(r"[가-힣A-Za-z]")
_CODE = re.compile(r"[{};=<>\\|`$#]")


class SearchTaskError(Exception):
    """화면에 보일 수 있는 문장을 담는다(라우터가 409로 바꾼다)."""


# ---------------------------------------------------------------------------
# 힌트 구절
# ---------------------------------------------------------------------------


def _clean(text: str) -> str:
    return _SPACES.sub(" ", text).strip()


def _looks_ok(sentence: str, filename_stem: str) -> bool:
    if not HINT_MIN <= len(sentence) <= HINT_MAX:
        return False
    if _PRIVATE.search(sentence) or _CODE.search(sentence):
        return False
    visible = sentence.replace(" ", "")
    if len(_LETTER.findall(visible)) < 0.6 * len(visible):
        return False  # 기호·숫자가 많은 줄(표, 수식, 목차)
    if len(sentence.split(" ")) < 3:
        return False  # 낱말이 너무 적으면 눈에 띄는 문장이 아니다
    return not (len(filename_stem) >= 4 and filename_stem.lower() in sentence.lower())


def _paragraphs(text: str) -> list[str]:
    """줄을 문단으로 잇는다. PDF에서 뽑은 글은 문장 중간에서 줄이 바뀌므로, 문장 부호로 끝나지 않는 긴 줄
    (WRAP_MIN자 이상)은 다음 줄과 잇는다. 짧은 줄(제목·목록)은 따로 둔다(제목이 다음 문장에 붙지 않게)."""
    out: list[str] = []
    current: list[str] = []
    for line in text[:TEXT_READ_CHARS].splitlines():
        cleaned = _clean(line)
        if not cleaned:
            if current:
                out.append(" ".join(current))
                current = []
            continue
        current.append(cleaned)
        if cleaned[-1] in ".!?。" or len(cleaned) < WRAP_MIN:
            out.append(" ".join(current))
            current = []
    if current:
        out.append(" ".join(current))
    return out


def hint_candidates(text: str, filename: str = "") -> list[str]:
    """본문에서 힌트로 쓸 만한 구절(한 문장 또는 같은 문단의 이어진 두 문장, 30~80자)."""
    stem = filename.rsplit(".", 1)[0].strip()
    found: list[str] = []
    seen: set[str] = set()
    for paragraph in _paragraphs(text):
        sentences = [s for s in (_clean(p) for p in _SENTENCE_END.split(paragraph)) if s]
        for i, s in enumerate(sentences):
            options = [s]
            if i + 1 < len(sentences) and len(s) < HINT_MIN:
                options.append(f"{s} {sentences[i + 1]}")
            for option in options:
                if option not in seen and _looks_ok(option, stem):
                    seen.add(option)
                    found.append(option)
    return found


# ---------------------------------------------------------------------------
# 과제 고르기
# ---------------------------------------------------------------------------


def _eligible(session: Session, user_id: uuid.UUID) -> sa.Select[tuple[uuid.UUID, datetime]]:
    """검색으로도 찾을 수 있는 내 파일(검색과 같은 범위: 올린 파일·eClass 제출물, 백업본·이전 버전 제외) 중 본문이 있는 것.
    올린 파일은 실물이 있어야 열 수 있다. eClass 제출물은 미리 보기로 연다."""
    return (
        sa.select(File.id, File.created_at)
        .join(FileText, FileText.file_id == File.id)
        .where(
            File.user_id == user_id,
            File.superseded_by_id.is_(None),
            FileText.char_count >= HINT_MIN,
            sa.or_(
                sa.and_(File.origin.in_([FileOrigin.USER_UPLOAD, FileOrigin.LMS_MATERIAL]), File.storage_key.is_not(None)),
                File.origin == FileOrigin.LMS_SUBMISSION,
            ),
        )
    )


def eligible_file_count(session: Session, user_id: uuid.UUID) -> int:
    return int(session.scalar(sa.select(sa.func.count()).select_from(_eligible(session, user_id).subquery())) or 0)


@dataclass
class _Pick:
    file: File
    hint: str


def _pick_files(session: Session, user: User, count: int, now: datetime, rng: random.Random) -> list[_Pick]:
    rows = session.execute(_eligible(session, user.id)).all()
    used = set(
        session.scalars(
            sa.select(SearchTask.file_id).where(SearchTask.user_id == user.id, SearchTask.file_id.is_not(None))
        )
    )
    # 예전 과제에 쓰지 않은 것, 올린 지 하루 이상 지난 것 먼저. 같은 무리 안에서는 무작위
    order = sorted(rows, key=lambda r: (r[0] in used, r[1] > now - FRESH_FOR, rng.random()))
    picks: list[_Pick] = []
    # 본문은 100개씩 한 번에 읽는다. 구절 없는 짧은 파일이 많은 계정에서도 뒤쪽 파일까지 보게(11/20 e2e: 200개 상한으로도 못 찾음)
    ids = [r[0] for r in order[:MAX_TEXT_TRIES]]
    for start in range(0, len(ids), TEXT_BATCH):
        chunk = ids[start:start + TEXT_BATCH]
        texts = dict(session.execute(
            sa.select(FileText.file_id, sa.func.substr(FileText.text, 1, TEXT_READ_CHARS)).where(FileText.file_id.in_(chunk))
        ).all())
        for file_id in chunk:
            text = texts.get(file_id)
            if not text:
                continue
            file = session.get(File, file_id)
            if file is None:
                continue
            options = hint_candidates(text, file.filename)
            if options:
                picks.append(_Pick(file, rng.choice(options)))
                if len(picks) >= count:
                    return picks
    return picks


# ---------------------------------------------------------------------------
# 과제 진행
# ---------------------------------------------------------------------------


def _begin(session: Session, task: SearchTask, user: User, now: datetime) -> None:
    task.status = SearchTaskStatus.ACTIVE
    task.started_at = now
    task.deadline_at = now + TASK_LIMIT
    # 시작 행. filters에 참가자 구분을 남겨 두어, 나중에 사람 번호가 비어도 '파일럿만' 범위로 셀 수 있게 한다
    event = start_search(
        session, user_id=user.id, query="", result_count=0,
        filters={"task": "start", "position": task.position, "cohort": str(user.cohort)},
        session_key=task.session_key, target_kind=SearchResultKind.FILE, target_id=task.file_id,
        experiment_tag=TASK_TAG, started_at=now,
    )
    task.search_event_id = event.id


def _close_searches(session: Session, task: SearchTask, ended_at: datetime) -> None:
    """과제 동안의 검색 가운데 아직 누르지 않은 행을 과제 끝 시각에 '누르지 않음'으로 닫는다.
    검색 결과 클릭(app/api/search.py click_result)은 끝난 행을 다시 채우지 않으므로, 과제가 끝난 뒤 누른 정답이
    그 검색을 성공으로 바꾸지 못한다."""
    rows = session.scalars(
        sa.select(SearchEvent).where(
            SearchEvent.session_key == task.session_key, SearchEvent.experiment_tag == TASK_TAG,
            SearchEvent.ended_at.is_(None),
        )
    ).all()
    for row in rows:
        if row.id != task.search_event_id:  # 시작 행은 _finish가 과제 결과로 채운다
            finish_search(session, row, ended_at=max(ended_at, row.started_at))


def _finish(session: Session, task: SearchTask, status: SearchTaskStatus, ended_at: datetime) -> None:
    task.status = status
    task.ended_at = ended_at
    if status == SearchTaskStatus.CANCELLED and task.file_id is None:
        task.hint = ""  # 찾을 파일이 지워졌으니 그 본문에서 뽑은 구절도 남기지 않는다
    if task.session_key and status != SearchTaskStatus.CANCELLED:
        _close_searches(session, task, ended_at)
    event = session.get(SearchEvent, task.search_event_id) if task.search_event_id else None
    if event is None:
        return
    if status == SearchTaskStatus.CANCELLED:
        session.delete(event)  # 찾을 파일이 지워진 과제는 지표에서 뺀다
        task.search_event_id = None
        return
    if event.ended_at is None:
        if status == SearchTaskStatus.FOUND:
            finish_search(session, event, clicked_kind=SearchResultKind.FILE, clicked_id=task.file_id, ended_at=ended_at)
        else:
            finish_search(session, event, ended_at=ended_at)
    event.filters = {**(event.filters or {}), "outcome": status.value}


def sweep(session: Session, user_id: uuid.UUID | None = None, now: datetime | None = None) -> int:
    """마감이 지난 과제는 시간 초과(끝 시각 = 마감), 찾을 파일이 지워진 과제는 취소하고 힌트를 비운다.
    user_id가 없으면 모든 사용자. 바꾼 과제 수."""
    now = now or utcnow()
    query = sa.select(SearchTask).where(SearchTask.status.in_(_OPEN))
    if user_id is not None:
        query = query.where(SearchTask.user_id == user_id)
    changed = 0
    for task in session.scalars(query).all():
        if task.file_id is None:
            _finish(session, task, SearchTaskStatus.CANCELLED, now)
            changed += 1
        elif task.status == SearchTaskStatus.ACTIVE and task.deadline_at is not None and task.deadline_at <= now:
            _finish(session, task, SearchTaskStatus.TIMEOUT, task.deadline_at)
            changed += 1
    # 이미 끝난 과제도 찾을 파일이 지워졌으면 그 본문에서 뽑은 힌트를 남기지 않는다
    stale = sa.select(SearchTask).where(SearchTask.file_id.is_(None), SearchTask.hint != "")
    if user_id is not None:
        stale = stale.where(SearchTask.user_id == user_id)
    for task in session.scalars(stale).all():
        task.hint = ""
        changed += 1
    if changed:
        session.flush()
    return changed


def user_tasks(session: Session, user_id: uuid.UUID, now: datetime | None = None) -> list[SearchTask]:
    """가장 최근 묶음의 과제들(순서대로). 읽기 전에 마감이 지난 과제를 정리한다."""
    sweep(session, user_id, now)
    latest = session.scalar(
        sa.select(SearchTask.batch_id).where(SearchTask.user_id == user_id)
        .order_by(SearchTask.created_at.desc(), SearchTask.position.desc()).limit(1)
    )
    if latest is None:
        return []
    return list(session.scalars(
        sa.select(SearchTask).where(SearchTask.user_id == user_id, SearchTask.batch_id == latest)
        .order_by(SearchTask.position)
    ))


def active_task(session: Session, user_id: uuid.UUID, now: datetime | None = None) -> SearchTask | None:
    sweep(session, user_id, now)
    return session.scalars(
        sa.select(SearchTask).where(SearchTask.user_id == user_id, SearchTask.status == SearchTaskStatus.ACTIVE)
    ).first()


def start_batch(session: Session, user: User, now: datetime | None = None, rng: random.Random | None = None) -> list[SearchTask]:
    """새 묶음(최대 3개)을 만들고 첫 과제를 시작한다. 끝나지 않은 과제가 있으면 거절."""
    now = now or utcnow()
    sweep(session, user.id, now)
    pending = session.scalar(
        sa.select(sa.func.count()).select_from(SearchTask)
        .where(SearchTask.user_id == user.id, SearchTask.status.in_(_OPEN))
    )
    if pending:
        raise SearchTaskError("끝나지 않은 과제가 있습니다. 그 과제를 마치거나 그만둔 뒤 새로 받아 주세요")
    picks = _pick_files(session, user, TASKS_PER_BATCH, now, rng or random.Random())
    if not picks:
        raise SearchTaskError("본문 글자를 읽을 수 있는 내 파일이 없어 과제를 만들지 못했습니다. PDF·PPT·한글 같은 파일을 올린 뒤 다시 해 주세요")
    batch = uuid.uuid4()
    tasks = []
    for i, pick in enumerate(picks, start=1):
        task = SearchTask(
            user_id=user.id, batch_id=batch, position=i, file_id=pick.file.id, course_id=pick.file.course_id,
            week_no=pick.file.week_no, hint=pick.hint, status=SearchTaskStatus.WAITING,
            session_key=f"m3-task-{uuid.uuid4().hex}",
        )
        session.add(task)
        tasks.append(task)
    session.flush()
    _begin(session, tasks[0], user, now)
    session.flush()
    return tasks


def _own_task(session: Session, user: User, task_id: uuid.UUID) -> SearchTask | None:
    task = session.get(SearchTask, task_id)
    return task if task is not None and task.user_id == user.id else None


def start_next(session: Session, user: User, task_id: uuid.UUID, now: datetime | None = None) -> SearchTask | None:
    """묶음의 다음 과제를 시작한다. 다른 과제가 진행 중이면 거절. 없는 과제면 None."""
    now = now or utcnow()
    sweep(session, user.id, now)
    task = _own_task(session, user, task_id)
    if task is None:
        return None
    if task.status != SearchTaskStatus.WAITING:
        raise SearchTaskError("이미 시작했거나 끝난 과제입니다")
    if active_task(session, user.id, now) is not None:
        raise SearchTaskError("진행 중인 과제를 먼저 마쳐 주세요")
    _begin(session, task, user, now)
    session.flush()
    return task


def give_up(session: Session, user: User, task_id: uuid.UUID, now: datetime | None = None) -> SearchTask | None:
    now = now or utcnow()
    sweep(session, user.id, now)
    task = _own_task(session, user, task_id)
    if task is None:
        return None
    if task.status != SearchTaskStatus.ACTIVE:
        raise SearchTaskError("진행 중인 과제가 아닙니다")
    _finish(session, task, SearchTaskStatus.GAVE_UP, now)
    session.flush()
    return task


def stop_all(session: Session, user: User, now: datetime | None = None) -> int:
    """그만하기: 진행 중인 과제는 포기, 시작하지 않은 과제는 취소(지표에 넣지 않음)."""
    now = now or utcnow()
    sweep(session, user.id, now)
    tasks = session.scalars(
        sa.select(SearchTask).where(SearchTask.user_id == user.id, SearchTask.status.in_(_OPEN))
    ).all()
    for task in tasks:
        status = SearchTaskStatus.GAVE_UP if task.status == SearchTaskStatus.ACTIVE else SearchTaskStatus.CANCELLED
        _finish(session, task, status, now)
    session.flush()
    return len(tasks)


def note_file_opened(session: Session, user_id: uuid.UUID, file_id: uuid.UUID, now: datetime | None = None) -> bool:
    """사용자가 파일을 열었다(원본 열기·미리 보기·검색 결과 클릭). 진행 중인 과제의 파일이면 성공으로 끝내고 commit.

    파일 열기 요청을 막지 않도록 실패는 기록만 하고 넘어간다(rollback). 바뀐 것이 있으면 True.
    """
    try:
        now = now or utcnow()
        changed = sweep(session, user_id, now)  # 마감이 지난 과제는 먼저 시간 초과로
        task = session.scalars(
            sa.select(SearchTask).where(SearchTask.user_id == user_id, SearchTask.status == SearchTaskStatus.ACTIVE)
        ).first()
        found = task is not None and task.file_id == file_id
        if found:
            assert task is not None
            _finish(session, task, SearchTaskStatus.FOUND, now)
            session.flush()
        if changed or found:
            session.commit()
        return found
    except Exception:  # noqa: BLE001  (실험 기록 때문에 파일 열기가 실패하지 않게)
        log.exception("실험 과제 성공 기록 실패")
        session.rollback()
        return False


def search_tags(session: Session, user_id: uuid.UUID, session_key: str | None) -> dict[str, object]:
    """검색 기록(start_search)에 넣을 값. 실험 과제가 진행 중이면 그 과제의 session_key·태그·찾을 자료로 묶는다."""
    task = active_task(session, user_id)
    if task is None:
        return {"session_key": session_key}
    return {
        "session_key": task.session_key,
        "experiment_tag": TASK_TAG,
        "target_kind": SearchResultKind.FILE,
        "target_id": task.file_id,
    }


# ---------------------------------------------------------------------------
# 구글 드라이브 비교 입력(관리자)
# ---------------------------------------------------------------------------


@dataclass
class GdriveTask:
    success: bool
    seconds: float


def add_gdrive(session: Session, admin: User, cohort: str, tasks: list[GdriveTask], now: datetime | None = None) -> uuid.UUID:
    """관찰자가 잰 구글 드라이브 탐색 결과를 넣는다. 과제마다 한 행(session_key 없음 = 행 하나가 한 시도)."""
    if cohort not in GDRIVE_COHORTS:
        raise ValueError("참가자 구분은 pilot 또는 team입니다")
    if not 1 <= len(tasks) <= GDRIVE_MAX_TASKS:
        raise ValueError(f"과제는 1~{GDRIVE_MAX_TASKS}개입니다")
    now = now or utcnow()
    batch = uuid.uuid4()
    for i, t in enumerate(tasks, start=1):
        if not 0 < t.seconds <= GDRIVE_MAX_SECONDS:
            raise ValueError(f"걸린 시간은 0초보다 크고 {GDRIVE_MAX_SECONDS}초 이하입니다")
        ms = round(t.seconds * 1000)
        session.add(SearchEvent(
            user_id=admin.id, query="", result_count=0,
            filters={"observed": True, "cohort": cohort, "batch": str(batch), "position": i},
            started_at=now - timedelta(milliseconds=ms), ended_at=now, elapsed_ms=ms, success=t.success,
            experiment_tag=GDRIVE_TAG,
        ))
    session.flush()
    return batch


@dataclass
class GdriveBatch:
    batch: str
    entered_at: datetime
    cohort: str
    tasks: int
    successes: int


def gdrive_batches(session: Session, limit: int = 50) -> list[GdriveBatch]:
    """입력 묶음 목록(최근 것 먼저). 사람 이름은 원래 없다."""
    rows = session.scalars(sa.select(SearchEvent).where(SearchEvent.experiment_tag == GDRIVE_TAG)).all()
    by: dict[str, GdriveBatch] = {}
    for r in rows:
        key = str((r.filters or {}).get("batch") or r.id)
        b = by.get(key)
        if b is None:
            b = by[key] = GdriveBatch(key, r.ended_at or r.started_at, str((r.filters or {}).get("cohort") or "pilot"), 0, 0)
        b.tasks += 1
        b.successes += bool(r.success)
    return sorted(by.values(), key=lambda b: b.entered_at, reverse=True)[:limit]


def delete_gdrive(session: Session, batch: str) -> int:
    """잘못 넣은 묶음을 지운다. 지운 행 수."""
    rows = [
        r for r in session.scalars(sa.select(SearchEvent).where(SearchEvent.experiment_tag == GDRIVE_TAG)).all()
        if str((r.filters or {}).get("batch") or r.id) == batch
    ]
    for r in rows:
        session.delete(r)
    session.flush()
    return len(rows)
