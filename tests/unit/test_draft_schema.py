import os

import pytest
from pydantic import ValidationError

from app.schemas.draft import Draft, empty_draft_skeleton


def test_empty_draft_skeleton_validates() -> None:
    draft = empty_draft_skeleton("draft_abc")
    assert draft.id == "draft_abc"
    assert draft.images.original.locked is True
    assert draft.price.currency == "RWF"
    # Round-trip through model_validate like an API PUT would.
    again = Draft.model_validate(draft.model_dump(mode="json"))
    assert again.images.original.id == draft.images.original.id


def test_unlocked_original_rejected() -> None:
    draft = empty_draft_skeleton("d1")
    payload = draft.model_dump(mode="json")
    payload["images"]["original"]["locked"] = False
    with pytest.raises(ValidationError):
        Draft.model_validate(payload)


@pytest.fixture(autouse=True)
def _test_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_SECRET_KEY", "test-secret-key-16+")
    monkeypatch.setenv("APP_ENV", "test")
    # Clear cached settings between tests.
    from app.core.settings import get_settings

    get_settings.cache_clear()
    yield
    get_settings.cache_clear()
