"""11/26 두 갈래 합치기: 파일 처리 단계(e7f8a9b0c1d2)와 프로젝트 = 과목(e6f7a8b9c0d1)

Revision ID: f8a9b0c1d2e3
Revises: e7f8a9b0c1d2, e6f7a8b9c0d1
Create Date: 2026-11-26 22:00:00

두 마이그레이션은 서로 다른 표·칸만 고친다(file_texts·lecture_highlights / courses·projects·files). 바꾸는 것 없음.
"""
from typing import Sequence, Union


revision: str = 'f8a9b0c1d2e3'
down_revision: Union[str, Sequence[str], None] = ('e7f8a9b0c1d2', 'e6f7a8b9c0d1')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
