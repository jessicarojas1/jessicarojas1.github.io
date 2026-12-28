"""Settings read from environment variables, as every deployment supplies them."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.core.config import Settings


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("https://qms.example.gov", ["https://qms.example.gov"]),
        ("https://a.example, https://b.example", ["https://a.example", "https://b.example"]),
        ('["https://a.example", "https://b.example"]', ["https://a.example", "https://b.example"]),
        ("", []),
    ],
)
def test_cors_origins_accepts_commas_or_json(monkeypatch, raw, expected):
    monkeypatch.setenv("CORS_ORIGINS", raw)
    assert expected == Settings().CORS_ORIGINS


def test_malformed_json_list_is_rejected(monkeypatch):
    monkeypatch.setenv("CORS_ORIGINS", '["https://a.example"')
    with pytest.raises(ValidationError):
        Settings()


def test_other_structured_settings_from_env(monkeypatch):
    monkeypatch.setenv("OIDC_ALLOWED_DOMAINS", "Example.gov,example.com")
    monkeypatch.setenv("OIDC_GROUP_ROLE_MAP", '{"qms-admins": "System Admin"}')
    settings = Settings()
    assert settings.OIDC_ALLOWED_DOMAINS == ["example.gov", "example.com"]
    assert settings.OIDC_GROUP_ROLE_MAP == {"qms-admins": "System Admin"}

    monkeypatch.setenv("OIDC_GROUP_ROLE_MAP", "")
    assert Settings().OIDC_GROUP_ROLE_MAP == {}
