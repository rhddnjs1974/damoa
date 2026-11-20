"""검색 API(11/16). 로직은 app/domain/services/search.py, 기록은 search_events(M3).

- GET  /api/search?q=...&kind=file&term_id=...&session_key=...   결과와 기록 id(event_id)
- POST /api/search/{event_id}/click   결과를 눌렀다(소요 시간·성공을 남김). 첫 클릭만 센다

M3 정의(docs/data-model.md): 검색 1회 = 한 행. 결과를 누르면 성공, 누르지 않고 끝나면 실패(빈 칸으로 남음).
session_key는 화면이 한 번의 찾기 시도(검색어를 몇 번 바꿔도) 동안 같은 값을 보낸다.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import get_lms
from app.db import get_session
from app.domain.models import LmsConnection, SearchEvent, SearchResultKind, User
from app.domain.services import search as svc
from app.domain.services.metrics import finish_search, start_search
from app.domain.services.search_tasks import TASK_TAG, note_file_opened, search_tags

router = APIRouter(tags=["search"])

Kind = Literal["file", "assignment", "module_item", "course"]

KIND_TO_LOG = {
    "file": SearchResultKind.FILE,
    "assignment": SearchResultKind.ASSIGNMENT,
    "module_item": SearchResultKind.MODULE_ITEM,
    "course": SearchResultKind.COURSE,
}


class HitOut(BaseModel):
    kind: Kind
    id: uuid.UUID
    title: str
    snippet: str | None
    course_id: uuid.UUID | None
    course_name: str | None
    term_name: str | None
    week_no: int | None
    when: datetime | None
    has_content: bool
    origin: str | None
    url: str | None


class SearchOut(BaseModel):
    event_id: uuid.UUID | None  # 검색어가 비면 기록하지 않아 None
    total: int
    results: list[HitOut]


class ClickIn(BaseModel):
    kind: Kind
    id: uuid.UUID
    rank: int = Field(ge=1, le=1000)


@router.get("/search", response_model=SearchOut)
def run_search(
    q: str = Query(default="", max_length=svc.MAX_QUERY_CHARS),
    kind: Kind | None = None,
    term_id: uuid.UUID | None = None,
    session_key: str | None = Query(default=None, max_length=64),
    session: Session = Depends(get_session),
    lms: tuple[User, LmsConnection] = Depends(get_lms),
) -> SearchOut:
    user, _ = lms
    if not svc.terms_of(q):
        return SearchOut(event_id=None, total=0, results=[])
    kinds = (kind,) if kind else svc.KINDS
    hits, total = svc.search(session, user.id, q, kinds=kinds, term_id=term_id)
    filters: dict[str, str] = {}
    if kind:
        filters["kind"] = kind
    if term_id:
        filters["term_id"] = str(term_id)
    # 파일럿 탐색 실험 과제가 진행 중이면 그 과제의 시도로 묶는다(session_key·태그·찾을 자료, services/search_tasks.py)
    event = start_search(
        session, user_id=user.id, query=q.strip(), result_count=total, filters=filters,
        **search_tags(session, user.id, session_key),  # type: ignore[arg-type]
    )
    session.commit()
    return SearchOut(
        event_id=event.id,
        total=total,
        results=[
            HitOut(
                kind=h.kind,  # type: ignore[arg-type]
                id=h.id,
                title=h.title,
                snippet=h.snippet,
                course_id=h.course_id,
                course_name=h.course_name,
                term_name=h.term_name,
                week_no=h.week_no,
                when=h.when,
                has_content=h.has_content,
                origin=h.origin,
                url=h.url,
            )
            for h in hits
        ],
    )


@router.post("/search/{event_id}/click", status_code=status.HTTP_204_NO_CONTENT)
def click_result(
    event_id: uuid.UUID,
    body: ClickIn,
    session: Session = Depends(get_session),
    lms: tuple[User, LmsConnection] = Depends(get_lms),
) -> None:
    user, _ = lms
    event = session.get(SearchEvent, event_id)
    if event is None or event.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "검색 기록이 없습니다"})
    if event.ended_at is not None:
        return  # 같은 검색에서 두 번째 클릭부터는 세지 않는다(첫 클릭까지의 시간이 탐색 시간)
    finish_search(session, event, clicked_kind=KIND_TO_LOG[body.kind], clicked_id=body.id, clicked_rank=body.rank)
    session.commit()
    if event.experiment_tag == TASK_TAG and event.success:
        note_file_opened(session, user.id, body.id)  # 실험 과제의 파일을 검색 결과에서 눌렀다(eClass 제출물은 과목 화면으로 감)
