"""파일 본문 글자 추출(바이트 → 글자). 순수 함수만 둔다(DB·네트워크 없음)."""

from app.integrations.extract.text import MAX_CHARS, ExtractedText, extract_text

__all__ = ["MAX_CHARS", "ExtractedText", "extract_text"]
