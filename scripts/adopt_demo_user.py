"""예전 "시연 사용자"(demo@damoa.local)의 데이터를 내 로그인 계정으로 넘긴다(내 PC 개발 DB용, 한 번만).

11/15에 로그인을 넣기 전까지는 모든 데이터가 시연 사용자 한 명에게 쌓였다. 이 스크립트는 그 사용자 행에
이메일·이름·비밀번호를 넣어 로그인할 수 있게 바꾼다(과목·제출물·올린 파일은 그대로 남는다).
비밀번호는 화면에 보이지 않게 직접 입력한다.

사용 (저장소 루트에서)
  backend\\.venv\\Scripts\\python.exe scripts\\adopt_demo_user.py --email 내메일 --name 내이름
"""

from __future__ import annotations

import argparse
import getpass
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="시연 사용자 데이터를 내 로그인 계정으로")
    parser.add_argument("--email", required=True)
    parser.add_argument("--name", required=True)
    args = parser.parse_args(argv)

    import sqlalchemy as sa

    from app.db import SessionLocal
    from app.domain.models import User
    from app.domain.services.auth import MIN_PASSWORD, hash_password, normalize_email
    from app.domain.services.demo import get_demo_user

    email = normalize_email(args.email)
    with SessionLocal() as session:
        demo = get_demo_user(session)
        if demo is None:
            print("시연 사용자가 없습니다(이미 넘겼거나 빈 DB). 화면에서 가입하세요.")
            return 1
        if session.scalars(sa.select(User.id).where(User.email == email)).first() is not None:
            print("그 이메일로 가입한 계정이 이미 있습니다. 다른 이메일을 쓰세요.")
            return 1
        password = getpass.getpass("새 비밀번호: ")
        if len(password) < MIN_PASSWORD:
            print(f"비밀번호는 {MIN_PASSWORD}자 이상이어야 합니다.")
            return 1
        if getpass.getpass("한 번 더: ") != password:
            print("두 비밀번호가 다릅니다.")
            return 1
        demo.email = email
        demo.display_name = args.name.strip()[:100] or demo.display_name
        demo.password_hash = hash_password(password)
        session.commit()
    print(f"완료: {email}로 로그인하면 기존 과목·자료가 보입니다.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
