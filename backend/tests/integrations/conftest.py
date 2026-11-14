"""LMS 어댑터 테스트 공용 픽스처(가짜 Canvas 서버)."""

from collections.abc import Iterator

import pytest

from app.integrations.lms.canvas.adapter import CanvasAdapter
from app.integrations.lms.canvas.auth import BearerTokenAuth
from app.integrations.lms.canvas.client import CanvasClient
from tests.integrations.canvas_fake import BASE_URL, FAKE_TOKEN, FakeCanvas


@pytest.fixture
def fake_canvas() -> FakeCanvas:
    return FakeCanvas()


@pytest.fixture
def canvas_client(fake_canvas: FakeCanvas) -> Iterator[CanvasClient]:
    with CanvasClient(BASE_URL, BearerTokenAuth(FAKE_TOKEN), transport=fake_canvas.transport) as client:
        yield client


@pytest.fixture
def canvas_adapter(fake_canvas: FakeCanvas) -> Iterator[CanvasAdapter]:
    with CanvasAdapter(BASE_URL, BearerTokenAuth(FAKE_TOKEN), transport=fake_canvas.transport) as adapter:
        yield adapter
