"""경계 규칙을 코드로 검사한다(사람이 기억해야 하는 규칙을 테스트로 강제).

1. domain/은 외부 HTTP 라이브러리와 구체 어댑터(canvas/·moodle/·registry)를 import하지 않는다.
   integrations/에서는 우리가 정의한 인터페이스·순수 함수 모듈만 쓴다(허용 목록).
2. LLM 호출(.complete())은 domain/services/ai_usage.py의 call_llm()만 한다.
   그래야 모든 AI 호출이 ai_usage_logs에 남는다(인수인계 7절 M4 "AI 호출마다 토큰·비용 기록").

반대 방향(integrations/는 DB·domain을 import하지 않음)은 tests/integrations/test_lms_registry_and_moodle.py와
tests/test_ai_usage.py에서 검사한다.
"""

from __future__ import annotations

import ast
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent / "app"
DOMAIN_DIR = APP_DIR / "domain"

# domain/이 import해도 되는 integrations 모듈(인터페이스·DTO·순수 계산). 새로 필요하면 이유와 함께 추가한다.
DOMAIN_ALLOWED_INTEGRATIONS = {
    "app.integrations.lms.base",  # LmsAdapter 인터페이스·DTO·오류
    "app.integrations.llm.base",  # LlmClient 인터페이스·LlmResult
    "app.integrations.llm.usage",  # 단가표·비용 계산(순수 함수)
    "app.integrations.extract",  # 파일 본문 추출(바이트 → 글자, 순수 함수). pypdf 경계
}
# 외부 HTTP 라이브러리(최상위 패키지 이름)
HTTP_LIBRARIES = {"httpx", "requests", "urllib3", "aiohttp", "http"}

# .complete()를 불러도 되는 곳: 기록 통로(call_llm)와 LLM 클라이언트 구현 자체
LLM_CALL_ALLOWED = {
    APP_DIR / "domain" / "services" / "ai_usage.py",
}
LLM_PACKAGE = APP_DIR / "integrations" / "llm"


def _relative(path: Path) -> str:
    return path.relative_to(APP_DIR.parent).as_posix()


def _imported_modules(tree: ast.AST) -> list[tuple[int, str]]:
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found += [(node.lineno, alias.name) for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            found.append((node.lineno, node.module))
            # "from app.integrations.lms import canvas" 같은 형태도 잡는다
            found += [(node.lineno, f"{node.module}.{alias.name}") for alias in node.names]
    return found


def _domain_violation(name: str) -> str | None:
    """domain/에서 import하면 안 되는 이름이면 이유, 괜찮으면 None."""
    if name.split(".")[0] in HTTP_LIBRARIES:
        return "외부 HTTP 라이브러리"
    if not (name == "app.integrations" or name.startswith("app.integrations.")):
        return None
    for allowed in DOMAIN_ALLOWED_INTEGRATIONS:
        # 허용 모듈 자체·그 안의 이름(base.LmsAdapter), 또는 허용 모듈의 상위 패키지(from app.integrations.lms import base)
        if name == allowed or name.startswith(allowed + ".") or allowed.startswith(name + "."):
            return None
    return "인터페이스가 아닌 integrations 모듈(canvas/·moodle/·registry 등)"


def _domain_offenders(path: Path, source: str) -> list[str]:
    return [
        f"{_relative(path)}:{lineno} {name} ({reason})"
        for lineno, name in _imported_modules(ast.parse(source))
        if (reason := _domain_violation(name)) is not None
    ]


def test_domain_does_not_import_http_libraries_or_concrete_adapters() -> None:
    offenders: list[str] = []
    for path in sorted(DOMAIN_DIR.rglob("*.py")):
        offenders += _domain_offenders(path, path.read_text(encoding="utf-8"))
    assert offenders == [], "domain/ 경계 규칙 위반:\n" + "\n".join(offenders)


def test_domain_boundary_check_catches_violations() -> None:
    """검사 자체가 동작하는지(위반 예시를 넣으면 잡히고, 허용된 import는 통과하는지) 확인."""
    sample = (
        "import httpx\n"
        "from app.integrations.lms.canvas.adapter import CanvasAdapter\n"
        "from app.integrations.lms import registry\n"
        "import app.integrations.lms.moodle\n"
        "from app.integrations.lms.base import LmsAdapter\n"
        "from app.integrations.lms import base\n"
        "from app.integrations.llm.usage import estimate_cost\n"
    )
    offenders = _domain_offenders(DOMAIN_DIR / "sample.py", sample)
    assert [line.split()[1] for line in offenders] == [
        "httpx",
        "app.integrations.lms.canvas.adapter",
        "app.integrations.lms.canvas.adapter.CanvasAdapter",
        "app.integrations.lms.registry",
        "app.integrations.lms.moodle",
    ]


def _complete_calls(tree: ast.AST) -> list[int]:
    return [
        node.lineno
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "complete"
    ]


def test_llm_complete_is_called_only_through_call_llm() -> None:
    """LLM 클라이언트의 complete()를 직접 부르면 ai_usage_logs 기록이 빠진다 → call_llm()만 허용."""
    offenders: list[str] = []
    for path in sorted(APP_DIR.rglob("*.py")):
        if path in LLM_CALL_ALLOWED or LLM_PACKAGE in path.parents:
            continue
        for lineno in _complete_calls(ast.parse(path.read_text(encoding="utf-8"))):
            offenders.append(f"{_relative(path)}:{lineno}")
    assert offenders == [], (
        "client.complete()를 직접 부르지 말고 app.domain.services.ai_usage.call_llm()을 쓰세요 "
        "(M4 기록 누락 방지):\n" + "\n".join(offenders)
    )
    # 허용된 통로에는 실제로 호출이 있어야 한다(검사가 헛돌지 않는지)
    assert _complete_calls(ast.parse((APP_DIR / "domain" / "services" / "ai_usage.py").read_text(encoding="utf-8")))
