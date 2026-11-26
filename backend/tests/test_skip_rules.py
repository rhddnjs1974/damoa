"""올리지 않는 파일·폴더 규칙(11/26): app/domain/services/skip_rules.py와 화면 규칙이 같은지, 올리기가 거절하는지. 합성 데이터만.

- 목록: frontend/src/upload/skip-rules.json(화면이 읽는 목록)과 서버 상수가 같아야 한다
- 경로 표: frontend/e2e/skip-cases.json을 화면 시험(e2e/skip-rules.spec.ts)과 함께 쓴다(같은 경로에 같은 이유)
저장소에 frontend가 없는 환경(백엔드만 내려받음)에서는 견주는 시험만 건너뛴다.
"""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.domain.models import User
from app.domain.services import skip_rules as rules
from app.domain.services.uploads import UploadInput, store_uploads

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"
RULES_JSON = FRONTEND / "src" / "upload" / "skip-rules.json"
CASES_JSON = FRONTEND / "e2e" / "skip-cases.json"


def _load(path: Path):  # noqa: ANN202
    if not path.is_file():
        pytest.skip(f"{path.name}이 없음(frontend 없이 받은 저장소)")
    return json.loads(path.read_text(encoding="utf-8"))


def test_server_lists_match_screen_lists() -> None:
    front = _load(RULES_JSON)
    assert set(front["dirs"]) == rules.SKIP_DIRS
    # 순서도 같아야 한다(앞에서부터 처음 걸리는 이유를 쓴다)
    assert list(front["names"].items()) == list(rules.SKIP_NAMES.items())
    assert list(front["prefixes"].items()) == list(rules.SKIP_PREFIXES.items())
    assert list(front["wrapped"].items()) == list(rules.SKIP_WRAPPED.items())
    assert list(front["suffixes"].items()) == list(rules.SKIP_SUFFIXES.items())
    assert list(front["extensions"].items()) == list(rules.SKIP_EXTENSIONS.items())
    assert front["objExtension"] == rules.OBJ_EXTENSION
    assert set(front["objDirs"]) == rules.OBJ_DIRS
    assert set(front) == {"dirs", "names", "prefixes", "wrapped", "suffixes", "extensions", "objExtension", "objDirs"}


def test_every_reason_has_label() -> None:
    reasons = {"dir", *rules.SKIP_NAMES.values(), *rules.SKIP_PREFIXES.values(), *rules.SKIP_WRAPPED.values(),
               *rules.SKIP_SUFFIXES.values(), *rules.SKIP_EXTENSIONS.values(), "build"}
    assert reasons <= set(rules.SKIP_LABEL)


def test_cases_table_same_as_screen() -> None:
    cases = _load(CASES_JSON)
    assert len(cases) >= 40
    wrong = [(c["path"], c["reason"], rules.skip_reason(c["path"])) for c in cases if rules.skip_reason(c["path"]) != c["reason"]]
    assert wrong == []


@pytest.mark.parametrize("name", ["보고서.pdf", "과제.zip", "IMG_0001.JPG", "main.py", "Main.java", "평면도.dwg", "의자.obj", "발표.pptx"])
def test_user_material_is_not_skipped(name: str) -> None:
    assert rules.upload_skip_reason(name, f"과목/3주차/{name}") is None


def test_upload_reason_uses_folders_of_path_and_real_name() -> None:
    assert rules.upload_skip_reason("a.o", "proj/build/a.o") == "dir"
    assert rules.upload_skip_reason("main.obj", "proj/Debug/main.obj") == "build"
    assert rules.upload_skip_reason("main.obj", "모델/main.obj") is None
    assert rules.upload_skip_reason("평면도.bak", None) == "backup"
    assert rules.upload_skip_reason("C:\\도면\\평면도.dwl", None) == "lock"  # 윈도우 경로가 이름에 섞여 와도


def _upload(name: str, path: str | None = None) -> UploadInput:
    return UploadInput(filename=name, content_type="application/octet-stream", data=b"synthetic", relative_path=path)


def test_store_uploads_refuses_intermediate_files(session: Session, user: User, tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="올리지 않는 파일입니다\\(자동 백업 파일\\)"):
        store_uploads(session, user, [_upload("보고서.txt"), _upload("평면도.bak")], tmp_path)
    with pytest.raises(ValueError, match="개발 도구·빌드 폴더"):
        store_uploads(session, user, [_upload("index.js", "proj/node_modules/x/index.js")], tmp_path)
    # 한 파일이라도 걸리면 묶음 전체를 받지 않는다(화면이 먼저 걸러 보내므로 화면을 거치지 않은 요청만 여기 걸림)
    assert list(tmp_path.rglob("*.txt")) == []
    stored = store_uploads(session, user, [_upload("보고서.txt", "과목/보고서.txt")], tmp_path)
    assert [r.file.filename for r in stored] == ["보고서.txt"]


def test_upload_api_answers_400_with_reason(client: TestClient) -> None:
    files = [("files", ("~$보고서.docx", io.BytesIO(b"lock"), "application/octet-stream"))]
    response = client.post("/api/files", files=files)
    assert response.status_code == 400
    assert "잠금 파일" in response.json()["detail"]["message"]
