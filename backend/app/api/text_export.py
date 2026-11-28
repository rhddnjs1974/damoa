"""외부 AI에 넣을 자료 글 내보내기 API(11/28 팀 회의 결정, docs/text-export.md).

POST /api/courses/{course_id}/text-export   {file_ids?: [...], part?: 1}
  과목(수업 과목·프로젝트 과목) 하나의 내 파일 글, 또는 고른 파일의 글을 Markdown으로 돌려준다.
  길면 여러 부로 나누고 part로 몇 부를 받을지 고른다(응답의 parts가 전체 부 수).
  이미 뽑아 둔 글만 읽고 AI를 부르지 않는다. 서버에 남기는 것은 사용 기록(event_logs) 한 줄의 개수뿐이다.
  남의 과목·없는 과목은 404. 고른 파일 중 이 과목에 없는 것(남의 파일, 지운 파일, 옛 판)은 빼고 그 수만 알린다.
"""

from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_session
from app.domain.models import Course, User
from app.domain.services.metrics import log_event
from app.domain.services.text_export import PART_CHARS, ExportError, build_export

router = APIRouter(tags=["text-export"])
logger = logging.getLogger(__name__)

EVENT_TEXT_EXPORT = "files.text_exported"


class TextExportIn(BaseModel):
    file_ids: list[uuid.UUID] | None = Field(default=None, max_length=2000)  # 없으면 과목 전체
    part: int = Field(default=1, ge=1, le=1000)


class TextExportOut(BaseModel):
    markdown: str
    part: int
    parts: int
    files: int
    with_text: int
    omitted: int
    ignored: int
    chars: int
    part_chars: int
    scope: str
    title: str


@router.post("/courses/{course_id}/text-export", response_model=TextExportOut)
def export_course_text(
    course_id: uuid.UUID,
    body: TextExportIn,
    session: Session = Depends(get_session),
    user: User = Depends(get_current_user),
) -> TextExportOut:
    course = session.get(Course, course_id)
    if course is None or course.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"message": "과목이 없습니다"})
    try:
        result = build_export(session, user, course, body.file_ids, part=body.part)
    except ExportError as exc:
        raise HTTPException(status_code=exc.status, detail={"message": exc.message}) from None
    try:
        # 개수만 남긴다(본문·파일 이름·과목 이름은 남기지 않음, docs/privacy.md)
        log_event(session, EVENT_TEXT_EXPORT, user_id=user.id, props={
            "scope": result.scope, "part": result.part, "parts": result.parts, "files": result.files,
            "with_text": result.with_text, "chars": result.chars,
        })
        session.commit()
    except Exception:  # noqa: BLE001  기록 실패로 내보내기를 망치지 않는다
        session.rollback()
        logger.warning("자료 글 내보내기 기록을 남기지 못함")
    return TextExportOut(
        markdown=result.markdown, part=result.part, parts=result.parts, files=result.files, with_text=result.with_text,
        omitted=result.omitted, ignored=result.ignored, chars=result.chars, part_chars=PART_CHARS, scope=result.scope,
        title=result.title,
    )
