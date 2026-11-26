"""올리지 않는 파일·폴더 규칙(11/26). 화면(frontend/src/upload/skip.ts, skip-rules.json)과 같은 목록·순서다.

화면이 먼저 걸러 보내지 않지만, 화면을 거치지 않은 요청이나 옛 화면도 같은 규칙을 지키도록 서버도 본다(store_uploads가 거절).
목록이 화면과 같은지는 tests/test_skip_rules.py가 frontend/src/upload/skip-rules.json과 견준다(한쪽만 고치면 시험이 실패).

- 폴더: 개발 도구·빌드 폴더(node_modules, .git, build, dist 등)와 점으로 시작하는 폴더. 경로의 폴더 하나라도 걸리면 건너뜀
- 파일: 시스템 파일(Thumbs.db 등), 오피스 잠금(~$), 숨김(.), 편집기 자동 저장(#이름#), 끝이 ~인 백업, 확장자 목록
  (CAD 백업·잠금, 빌드 결과물, 임시 파일). .obj는 3D 모델일 수 있어 Visual Studio 빌드 폴더(Debug 등) 안일 때만
사용자 자료일 수 있는 것(.zip, .pdf, 이미지, 코드 원본)은 거르지 않는다. 목록과 이유는 docs/local-folder.md.
"""

from __future__ import annotations

# 화면 skip-rules.json과 같은 값(순서도 같게 둔다: 앞에서부터 처음 걸리는 이유를 쓴다)
SKIP_DIRS = frozenset({
    "node_modules", "venv", ".venv", ".git", "__pycache__", ".idea", ".vscode", "build", "dist", ".gradle", ".next", "target",
})
SKIP_NAMES: dict[str, str] = {
    "thumbs.db": "system",
    "ehthumbs.db": "system",
    "desktop.ini": "system",
    ".ds_store": "system",
}
SKIP_PREFIXES: dict[str, str] = {"~$": "lock", ".": "hidden"}
SKIP_WRAPPED: dict[str, str] = {"#": "temp"}
SKIP_SUFFIXES: dict[str, str] = {"~": "temp"}
SKIP_EXTENSIONS: dict[str, str] = {
    ".bak": "backup",
    ".sv$": "backup",
    ".skb": "backup",
    ".3dmbak": "backup",
    ".dwl": "lock",
    ".dwl2": "lock",
    ".ac$": "temp",
    ".o": "build",
    ".class": "build",
    ".pyc": "build",
    ".pyo": "build",
    ".swp": "temp",
    ".swo": "temp",
    ".tmp": "temp",
    ".crdownload": "temp",
    ".part": "temp",
}
OBJ_EXTENSION = ".obj"
OBJ_DIRS = frozenset({"debug", "release", "obj", "x64", "x86"})

SKIP_LABEL: dict[str, str] = {
    "dir": "개발 도구·빌드 폴더",
    "system": "시스템 파일",
    "hidden": "숨김 파일",
    "lock": "잠금 파일",
    "backup": "자동 백업 파일",
    "build": "빌드 결과물",
    "temp": "임시·편집기 파일",
}


def skip_dir_reason(name: str) -> str | None:
    return "dir" if name in SKIP_DIRS or name.startswith(".") else None


def skip_file_reason(name: str, folders: list[str] | None = None) -> str | None:
    """파일 이름 하나의 건너뛸 이유(없으면 None). folders: 든 폴더 이름들(.obj 판정에만 씀)."""
    lower = name.lower()
    if lower in SKIP_NAMES:
        return SKIP_NAMES[lower]
    for prefix, reason in SKIP_PREFIXES.items():
        if lower.startswith(prefix):
            return reason
    for mark, reason in SKIP_WRAPPED.items():
        if len(lower) > 2 * len(mark) and lower.startswith(mark) and lower.endswith(mark):
            return reason
    for suffix, reason in SKIP_SUFFIXES.items():
        if lower.endswith(suffix):
            return reason
    dot = lower.rfind(".")
    ext = lower[dot:] if dot > 0 else ""
    if ext and ext in SKIP_EXTENSIONS:
        return SKIP_EXTENSIONS[ext]
    if ext == OBJ_EXTENSION and any(f.lower() in OBJ_DIRS for f in folders or []):
        return "build"
    return None


def skip_reason(path: str) -> str | None:
    """상대 경로("과목/build/a.o") 또는 파일 이름의 건너뛸 이유. 화면 skipPathReason과 같다."""
    parts = [p for p in (path or "").replace("\\", "/").split("/") if p not in ("", ".")]
    name = parts.pop() if parts else ""
    if any(skip_dir_reason(p) for p in parts):
        return "dir"
    return skip_file_reason(name, parts)


def upload_skip_reason(filename: str, relative_path: str | None = None) -> str | None:
    """올리기 한 건의 건너뛸 이유. 화면 collect.add와 같다: 폴더는 상대 경로에서, 파일 이름은 실제 파일 이름에서 본다."""
    folders = [p for p in (relative_path or "").replace("\\", "/").split("/")[:-1] if p not in ("", ".")]
    if any(skip_dir_reason(p) for p in folders):
        return "dir"
    base = (filename or "").replace("\\", "/").split("/")[-1]
    return skip_file_reason(base, folders)
