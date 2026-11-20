"""파일럿 참가자 데이터 지우기(11/19 결정: 파일럿 데이터는 12/31에 지운다, 11/20 6번 묶음).

users.cohort = pilot인 계정을 탈퇴와 같은 함수(app/api/account.py purge_account)로 하나씩 지운다. 계정, 올린 파일,
Blob 실물(u/<id>/ 아래), 내 PC 저장 실물(다른 행이 쓰지 않는 것만)을 지우고, 지표용 기록은 사람 번호만 비워 남긴다.

- 기본은 미리보기: 지울 사람 수와 파일 수만 보인다(이메일·이름은 출력하지 않는다).
- --yes를 붙여야 실제로 지운다.
- 대상 DB는 backend/.env 또는 환경변수 DATABASE_URL. Blob 실물까지 지우려면 BLOB_READ_WRITE_TOKEN도 있어야 한다
  (없으면 DB만 지우고, 남은 실물은 배포 서버의 하루 1회 고아 정리가 2시간 지난 것부터 지운다).

사용 (저장소 루트에서, 12/31 실행 순서는 docs/privacy.md)
  backend\\.venv\\Scripts\\python.exe scripts\\delete_pilot_data.py          미리보기
  backend\\.venv\\Scripts\\python.exe scripts\\delete_pilot_data.py --yes    지우기
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


def run(session: Any, storage_dir: Path, *, yes: bool, lister: Any = None, deleter: Any = None) -> int:
    """미리보기 또는 지우기. 시험도 이 함수를 부른다(lister·deleter는 가짜 Blob)."""
    import sqlalchemy as sa

    from app.api.account import purge_account
    from app.domain.models import File, User, UserCohort

    ids = list(session.scalars(sa.select(User.id).where(User.cohort == UserCohort.PILOT)).all())
    files = session.scalar(sa.select(sa.func.count()).select_from(File).where(File.user_id.in_(ids))) if ids else 0
    print(f"파일럿 참가자 {len(ids)}명, 그 사람들의 파일 {files or 0}개")
    if not yes:
        print("미리보기만 했습니다. 지우려면 --yes를 붙여 다시 실행하세요.")
        return 0
    done = blob_failed = local_failed = 0
    for user_id in ids:
        result = purge_account(session, user_id, storage_dir, lister=lister, deleter=deleter)
        done += 1
        blob_failed += int(result.blob_failed)
        local_failed += result.local_failed
    print(f"지움: {done}명. Blob 실물을 바로 지우지 못한 사람 {blob_failed}명, 지우지 못한 내 PC 저장 실물 {local_failed}개")
    if blob_failed:
        print("남은 Blob 실물은 배포 서버의 하루 1회 고아 정리가 지웁니다(2시간 지난 것부터).")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="파일럿 참가자(cohort=pilot) 데이터 지우기. 기본은 미리보기")
    parser.add_argument("--yes", action="store_true", help="실제로 지운다")
    args = parser.parse_args(argv)

    from app.config import settings
    from app.db import SessionLocal

    with SessionLocal() as session:
        return run(session, Path(settings.STORAGE_DIR), yes=args.yes)


if __name__ == "__main__":
    sys.exit(main())
