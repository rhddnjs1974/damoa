"""테스트·시연용 가짜 LLM 클라이언트. 네트워크·과금 없음.

토큰 수를 직접 정하지 않으면 공백으로 나눈 단어 수를 토큰 수처럼 돌려준다(실제 토크나이저 아님).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from app.integrations.llm.base import LlmResult


@dataclass
class FakeLlmClient:
    provider: str = "fake"
    model: str = "fake-model"
    reply: str = "가짜 응답입니다."
    input_tokens: int | None = None  # None이면 프롬프트 단어 수
    output_tokens: int | None = None  # None이면 reply 단어 수
    request_id: str | None = "fake-request"
    error: Exception | None = None  # 넣으면 complete()가 이 예외를 던진다
    attempts: tuple[Any, ...] = ()  # 넣으면 결과에 그대로(대체 모델 시험용)
    calls: list[dict[str, object]] = field(default_factory=list)  # 받은 호출(테스트 확인용)

    def complete(
        self,
        prompt: str,
        *,
        system: str | None = None,
        max_output_tokens: int | None = None,
        json_schema: dict[str, Any] | None = None,
        effort: str | None = None,
        attachments: Sequence[Any] = (),
        cache_prefix: str | None = None,
    ) -> LlmResult:
        self.calls.append({"prompt": prompt, "system": system, "max_output_tokens": max_output_tokens,
                           "json_schema": json_schema, "effort": effort, "attachments": list(attachments),
                           "cache_prefix": cache_prefix})
        if self.error is not None:
            raise self.error
        input_tokens = self.input_tokens
        if input_tokens is None:
            input_tokens = len(prompt.split()) + len((system or "").split())
        output_tokens = self.output_tokens if self.output_tokens is not None else len(self.reply.split())
        return LlmResult(
            text=self.reply,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            model=self.model,
            request_id=self.request_id,
            attempts=tuple(self.attempts),
        )


# 내 PC 화면 시험용(LLM_PROVIDER=fake, 배포 서버에서는 쓰지 않음): 요청한 결과 꼴에 맞는 고정 예시를 돌려준다(과금 없음)
_SCRIPTED: dict[str, dict[str, Any]] = {
    "cards": {"cards": [
        {"term": "행렬 곱", "definition": "앞 행렬의 행과 뒤 행렬의 열을 곱해 더한 값으로 새 행렬을 만드는 연산", "example": "A와 B의 곱"},
        {"term": "결합법칙", "definition": "(AB)C = A(BC)가 성립하는 성질", "example": ""},
        {"term": "단위행렬", "definition": "대각선이 1이고 나머지가 0인 정사각행렬", "example": "I"},
        {"term": "전치행렬", "definition": "행과 열을 바꾼 행렬", "example": "Aᵀ"},
    ], "note": "시험용 예시 결과"},
    "steps": {"title": "행렬 곱 계산 순서", "steps": [
        {"text": "두 행렬을 받는다", "kind": "start", "no": ""},
        {"text": "앞 행렬의 열 수와 뒤 행렬의 행 수가 같은가?", "kind": "decision", "no": "곱할 수 없다고 알리고 끝낸다"},
        {"text": "각 칸을 행·열 곱의 합으로 채운다", "kind": "process", "no": ""},
        {"text": "결과 행렬을 돌려준다", "kind": "end", "no": ""},
    ], "note": "시험용 예시 결과"},
    "nodes": {"title": "행렬", "nodes": [
        {"id": 1, "parent": 0, "text": "연산"}, {"id": 2, "parent": 1, "text": "곱"}, {"id": 3, "parent": 1, "text": "전치"},
        {"id": 4, "parent": 0, "text": "성질"}, {"id": 5, "parent": 4, "text": "결합법칙"},
    ], "note": "시험용 예시 결과"},
    "sections": {"title": "행렬 요약", "sections": [
        {"heading": "행렬 곱", "points": ["앞 행렬의 열 수와 뒤 행렬의 행 수가 같아야 한다", "교환법칙은 성립하지 않는다"]},
        {"heading": "성질", "points": ["결합법칙이 성립한다"]},
    ], "key_terms": ["행렬 곱", "결합법칙"], "note": "시험용 예시 결과"},
    "blanks": {"blanks": [{"sentence": "행렬 곱에서는 ____법칙이 성립한다", "answer": "결합", "explanation": "(AB)C = A(BC)"}],
               "questions": [{"question": "행렬 곱에서 일반적으로 성립하지 않는 것은?", "choices": ["결합법칙", "교환법칙", "분배법칙", "단위원"],
                              "answer_index": 1, "explanation": "AB와 BA는 보통 다르다"}], "note": "시험용 예시 결과"},
    "missing": {"missing": [{"concept": "전치행렬", "lecture_point": "강의안 3쪽", "why": "시험 범위"}],
                "covered": [{"concept": "행렬 곱", "note": "예시까지 정리됨"}], "emphasis": [{"point": "교환법칙 불성립", "evidence": "강의안에서 두 번 강조"}],
                "mismatches": [], "note": "시험용 예시 결과"},
    # 11/26 필기 인식(파일 처리 단계): 고정 예시 한 쪽. 12/2부터 덩어리·주제·강조·그림 자리(사진일 때만 쓰임)까지
    "pages": {"pages": [{"page": 1, "blocks": [
        {"text": "(시험용 예시) 스택은 ⟦손글씨: ⟦강조: 후입선출⟧⟧ 구조이다.", "topic": "스택"},
        {"text": "큐는 ⟦강조: 선입선출⟧ 구조이다.\n[그림 1: 큐에 넣고 빼는 그림]", "topic": "큐"},
        {"text": "push와 pop의 시간 복잡도는 ⟦빈칸⟧", "topic": "스택"},
    ], "figures": [{"n": 1, "caption": "큐에 넣고 빼는 그림", "x": 0.1, "y": 0.4, "w": 0.6, "h": 0.3}]}]},
    # AI 과목 찾기(6번 묶음): 과목 키는 요청마다 달라 고정 예시로는 '모름'만 돌려준다
    "evidence": {"course": "모름", "week": 0, "evidence": ""},
}


def _scripted_note(prompt: str) -> dict[str, Any]:
    """통합 노트: 프롬프트의 근거 줄(E…)을 셋씩 묶어 단원 하나로, 근거마다 문단 하나(근거 앞부분을 그대로).
    12/5: 단원을 다시 쓰는 지시문('쓸 단원: …')이면 그 이름으로 쓰고, 단원마다 단어장 하나와 수식(근거에 '='가 있으면) 하나."""
    import json

    targets: list[tuple[str, list[dict[str, Any]]]] = []
    evs: list[dict[str, Any]] = []
    for line in prompt.splitlines():
        if line.startswith("쓸 단원: "):
            title = json.loads(line[len("쓸 단원: "):].split(" (새 단원)")[0])
            targets.append((title, []))
            continue
        if not line.startswith("{"):
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if str(row.get("id") or "").startswith("E"):
            (targets[-1][1] if targets else evs).append(row)
    chunks = targets or [(f"(시험용) {str(c[0].get('file') or '자료').rsplit('.', 1)[0][:14]}", c)
                         for c in (evs[i:i + 3] for i in range(0, len(evs), 3))]
    sections: list[dict[str, Any]] = []
    for title, chunk in chunks:
        if not chunk:
            continue
        first = sections[0]["title"] if sections else None
        blocks = [{"text": f"(시험용 예시) {str(e.get('text') or '')[:160]}", "sources": [e["id"]],
                   "builds_on": [first] if j == 0 and first else []} for j, e in enumerate(chunk)]
        e0 = chunk[0]
        terms = [{"name": title.replace("(시험용) ", "")[:20], "text": f"(시험용 예시) {str(e0.get('text') or '')[:60]}",
                  "sources": [e0["id"]]}]
        eq = next((e for e in chunk if "=" in str(e.get("text") or "")), None)
        formulas = [{"name": "(시험용) 수식", "expr": str(eq.get("text"))[:80], "text": "(시험용 예시) 근거의 수식",
                     "sources": [eq["id"]]}] if eq else []
        sections.append({"title": title, "blocks": blocks, "terms": terms, "formulas": formulas})
    return {"sections": sections}


def _scripted_route(prompt: str) -> dict[str, Any]:
    """12/5 자료 더하기 단원 고르기: 새 근거를 모두 첫 단원(S1)에 넣는다. 단원이 없으면 새 단원 하나."""
    import json

    has_s1 = '"id": "S1"' in prompt
    assign = []
    for line in prompt.splitlines():
        if line.startswith("{"):
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if str(row.get("id") or "").startswith("E"):
                assign.append({"id": row["id"], "section": "S1" if has_s1 else "", "new_title": "" if has_s1 else "(시험용) 새 단원"})
    return {"assign": assign}


@dataclass
class ScriptedFakeLlmClient:
    provider: str = "fake"
    model: str = "fake-model"

    def complete(self, prompt: str, *, system: str | None = None, max_output_tokens: int | None = None,
                 json_schema: dict[str, Any] | None = None, effort: str | None = None,
                 attachments: Sequence[Any] = (), cache_prefix: str | None = None) -> LlmResult:
        import json

        if cache_prefix:  # 캐시로 보내는 앞부분도 한 글로 읽는다
            prompt = cache_prefix + "\n" + prompt

        props = set((json_schema or {}).get("properties", {}))
        note_items = ((json_schema or {}).get("properties", {}).get("sections") or {}).get("items") or {}
        if "blocks" in (note_items.get("properties") or {}):
            reply = _scripted_note(prompt)
        elif "assign" in props:
            reply = _scripted_route(prompt)
        elif props == {"overview", "decks"}:  # 슬라이드 해설 1단계: 과목 지도
            import re

            found = re.findall(r"^\[(D\d+)\] (.+)$", prompt, re.M)
            reply = {"overview": "(시험용 예시) 이 과목은 강의안 순서대로 개념을 쌓아 갑니다.", "decks": [
                {"deck": d, "title": f"(시험용 예시) {label}", "summary": f"(시험용 예시) {label}에서 다루는 내용",
                 "concepts": ["개념 하나", "개념 둘"], "builds_on": [found[i - 1][0]] if i > 0 else [],
                 "leads_to": [found[i + 1][0]] if i + 1 < len(found) else []}
                for i, (d, label) in enumerate(found)]}
        elif props == {"overview", "sections", "pages"}:  # 2단계: 강의안 계획
            import re

            nums = [int(n) for n in re.findall(r"^\[(\d+)쪽\] ", prompt.split("[쪽 글]", 1)[-1], re.M)]
            last = max(nums) if nums else 1
            reply = {"overview": "(시험용 예시) 이 강의는 앞 강의에 이어 핵심 개념을 차례로 설명합니다.",
                     "sections": [{"title": "(시험용 예시) 첫 묶음", "start": 1, "end": last, "goal": "흐름 이해"}],
                     "pages": [{"page": n, "role": "title" if n == 1 else "concept",
                                "depth": "brief" if n == 1 else ("deep" if n % 3 == 0 else "normal"),
                                "points": [] if n == 1 else [f"{n}쪽 핵심"], "connect": ""} for n in nums]}
        elif "[그 주 녹음]" in prompt and props == {"pages"}:  # 4단계: 내 녹음의 교수님 강조를 쪽에 짝짓기
            reply = {"pages": [{"page": 2, "emphasis": "(시험용 예시) 교수님이 이 내용을 시험에 낸다고 했습니다."}]}
        elif props == {"pages"}:  # 3단계: 계획을 따라 묶음으로 쪽 해설
            import re

            part = prompt.split("[쓸 쪽]", 1)[-1]
            reply = {"pages": [
                {"page": int(n), "summary": "" if depth == "brief" else f"(시험용 예시) {n}쪽 한 줄 요약",
                 "text": (f"(시험용 예시) {n}쪽은 '{' '.join(body.split())[:90]}' 내용을 다룹니다."
                          + ("" if depth == "brief" else "\n\n### 시험 포인트\n- **예시** 항목 `code`")),
                 "terms": [{"name": w, "text": "(시험용 예시) 이 슬라이드의 용어"} for w in re.findall(r"[A-Za-z]{6,}", body)[:2]]}
                for n, depth, body in re.findall(r"^\[(\d+)쪽\] 깊이: (\w+)[^\n]*\n(.*?)(?=\n\[\d+쪽\] 깊이|\Z)", part, re.S | re.M)
            ]}
        elif props == {"reply", "proposal"}:
            raw = prompt.split("문단: ", 1)[-1].splitlines()[0]
            try:
                para = str(json.loads(raw))
            except ValueError:
                para = raw.strip('"')
            reply = {"reply": "(시험용 예시) 고른 부분을 근거에 맞춰 풀어 썼습니다.",
                     "proposal": "(시험용 예시) 고친 문단입니다. " + para[:400]}
        else:
            reply = next((v for k, v in _SCRIPTED.items() if k in props), {"note": ""})
        text = json.dumps(reply, ensure_ascii=False)
        return LlmResult(text=text, input_tokens=len(prompt) // 2, output_tokens=len(text) // 2, model=self.model,
                         request_id="fake-scripted")
