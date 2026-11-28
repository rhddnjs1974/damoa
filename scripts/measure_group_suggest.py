"""분류 안 된 파일 묶음 제안의 계산 시간 재기(docs/classification.md '분류 안 된 파일 묶어 새 프로젝트 제안').

합성 자료만 쓴다(인메모리 SQLite, 실제 DB·파일 없음). 크기마다 새 DB를 만들고 suggest_groups를 여섯 번 부른다:
첫 번째(개념이 비어 있어 채울 수 있으면 채움)와 나머지 다섯 번의 중앙값.

실행: backend 가상환경의 파이썬으로 `python scripts/measure_group_suggest.py`
"""

from __future__ import annotations

import random
import statistics
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from sqlalchemy.orm import sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

import app.domain.models  # noqa: E402,F401
from app.db import Base, make_engine  # noqa: E402
from app.domain.models import Course, File, FileOrigin, FileText, Source, User  # noqa: E402
from app.domain.services.group_suggest import suggest_groups  # noqa: E402

T0 = datetime(2026, 9, 1, tzinfo=UTC)
WORDS_KO = ["스택", "큐", "트리", "그래프", "해시", "정렬", "탐색", "재귀", "포인터", "배열", "드론", "비행", "모터", "센서",
            "예산", "회의", "발표", "설계", "로봇", "관절", "번역", "원고", "창업", "시장", "고객", "봉사", "일정", "웹진",
            "기사", "편집", "행렬", "벡터", "미분", "적분", "확률", "분포", "회귀", "신경망", "학습", "데이터베이스"]
WORDS_EN = ["stack", "queue", "tree", "graph", "hash", "sort", "drone", "motor", "sensor", "budget", "robot", "market"]
TOPICS = ["드론동아리", "로봇팔", "웹진", "봉사단", "창업팀", "번역스터디"]


def build(n_files: int, unclassified_ratio: float, chars: int, seed: int = 7):
    random.seed(seed)
    eng = make_engine("sqlite://", poolclass=StaticPool)
    Base.metadata.create_all(eng)
    s = sessionmaker(bind=eng, autoflush=False, expire_on_commit=False)()
    u = User(display_name="측정", email="measure@example.com", password_hash="x")
    s.add(u)
    s.commit()
    courses = [Course(user_id=u.id, source=Source.CANVAS, external_id=f"c{i}", name=f"과목{i}") for i in range(12)]
    s.add_all(courses)
    s.flush()
    n_un = int(n_files * unclassified_ratio)
    for i in range(n_files):
        un = i < n_un
        if un and i < n_un * 0.4:  # 분류 안 된 파일의 40%는 주제 이름이 붙은 파일
            name = f"{TOPICS[i % len(TOPICS)]}_{random.choice(['회의록', '발표', '예산', '계획'])}_{i}.pdf"
        elif un:
            name = f"{random.choice(['scan', 'IMG', '문서', 'untitled'])}_{i}.pdf"
        else:
            name = f"필기_{i}_{random.choice(WORDS_KO)}.pdf"
        f = File(user_id=u.id, origin=FileOrigin.USER_UPLOAD, filename=name, size_bytes=5000, source=Source.MANUAL,
                 course_id=None if un else courses[i % 12].id, created_at=T0 + timedelta(minutes=37 * i))
        s.add(f)
        s.flush()
        words: list[str] = []
        size = 0
        while size < chars:
            w = random.choice(WORDS_KO + WORDS_EN) + random.choice(["는", "를", "의", "", "에서"])
            words.append(w)
            size += len(w) + 1
        text = " ".join(words)
        s.add(FileText(file_id=f.id, method="text", text=text, char_count=len(text)))  # 개념은 비워 둠
    s.commit()
    return s, u


def main() -> None:
    for n, ratio, chars in [(300, 0.5, 3000), (500, 0.6, 3000), (500, 0.6, 20000), (1000, 0.5, 3000)]:
        s, u = build(n, ratio, chars)
        t = time.perf_counter()
        first = suggest_groups(s, u.id)
        cold = (time.perf_counter() - t) * 1000
        warm = []
        for _ in range(5):
            t = time.perf_counter()
            r = suggest_groups(s, u.id)
            warm.append((time.perf_counter() - t) * 1000)
        print(f"파일 {n}개(분류 안 됨 {first.pool}개, 본문 {chars}자): 처음 {cold:.0f}ms(개념 {first.concepts}), "
              f"그 뒤 중앙값 {statistics.median(warm):.0f}ms(최대 {max(warm):.0f}ms), 묶음 {len(r.groups)}개")


if __name__ == "__main__":
    main()
