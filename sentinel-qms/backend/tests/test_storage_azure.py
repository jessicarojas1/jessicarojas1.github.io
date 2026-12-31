"""Azure Blob uploads: configuration, and a live round trip against Azurite in CI."""

from __future__ import annotations

import os
import time
from types import SimpleNamespace

import pytest
from jose import jwt
from pydantic import ValidationError

from app.core.config import Settings, settings
from app.services import storage

ACCOUNT_URL = "https://acct.blob.core.usgovcloudapi.net"
AZURITE_URL = os.getenv("AZURITE_URL", "")
AZURITE_KEY = os.getenv("AZURITE_KEY", "")
PDF = b"%PDF-1.4\n%%EOF\n"


@pytest.fixture(autouse=True)
def _fresh_backend(monkeypatch):
    monkeypatch.setattr(storage, "_backend", None)


@pytest.mark.parametrize(
    "config",
    [
        {"STORAGE_BACKEND": "s3"},
        {"STORAGE_BACKEND": "azure_blob"},
        {"STORAGE_BACKEND": "azure_blob", "AZURE_STORAGE_ACCOUNT_URL": "http://acct.example"},
    ],
)
def test_unconfigured_storage_refuses_to_start(config):
    with pytest.raises(ValidationError):
        Settings(**config)


def test_configured_storage_is_accepted():
    Settings(STORAGE_BACKEND="s3", S3_BUCKET="uploads")
    Settings(STORAGE_BACKEND="azure_blob", AZURE_STORAGE_ACCOUNT_URL=ACCOUNT_URL)
    Settings(STORAGE_BACKEND="azure_blob", AZURE_STORAGE_CONNECTION_STRING="placeholder")


def test_account_url_signs_in_with_the_platform_identity(monkeypatch):
    from azure.identity import DefaultAzureCredential

    monkeypatch.setattr(settings, "STORAGE_BACKEND", "azure_blob")
    monkeypatch.setattr(settings, "AZURE_STORAGE_ACCOUNT_URL", ACCOUNT_URL)
    backend = storage.get_storage()

    assert isinstance(backend, storage.AzureBlobStorage)
    assert backend.service.url.rstrip("/") == ACCOUNT_URL
    assert isinstance(backend.service.credential, DefaultAzureCredential)


class _EntraToken:
    """Stands in for DefaultAzureCredential; Azurite checks the claims, not the signature."""

    def get_token(self, *scopes, **_):
        assert scopes == ("https://storage.azure.com/.default",)
        now = int(time.time())
        claims = {
            "aud": "https://storage.azure.com",
            "iss": "https://sts.windows.net/ci/",
            "iat": now - 60,
            "nbf": now - 60,
            "exp": now + 3600,
        }
        return SimpleNamespace(token=jwt.encode(claims, "unused"), expires_on=now + 3600)


@pytest.mark.skipif(not AZURITE_URL, reason="needs the Azurite emulator")
@pytest.mark.parametrize("auth", ["identity", "connection_string"])
def test_live_upload_and_download(client, auth_headers, monkeypatch, auth):
    from azure.core.exceptions import ResourceNotFoundError
    from azure.storage.blob import BlobServiceClient

    container = f"uploads-{auth.replace('_', '-')}"
    monkeypatch.setattr(settings, "STORAGE_BACKEND", "azure_blob")
    monkeypatch.setattr(settings, "AZURE_STORAGE_CONTAINER", container)
    if auth == "identity":
        monkeypatch.setattr("azure.identity.DefaultAzureCredential", _EntraToken)
        monkeypatch.setattr(settings, "AZURE_STORAGE_ACCOUNT_URL", AZURITE_URL)
        BlobServiceClient(AZURITE_URL, credential=_EntraToken()).create_container(container)
    else:
        monkeypatch.setattr(
            settings,
            "AZURE_STORAGE_CONNECTION_STRING",
            "DefaultEndpointsProtocol=https;AccountName=devstoreaccount1;"
            f"AccountKey={AZURITE_KEY};BlobEndpoint={AZURITE_URL};",
        )

    headers = auth_headers("manager")
    created = client.post(
        "/api/v1/attachments",
        headers=headers,
        data={"entity_type": "nonconformance", "entity_id": "1"},
        files={"file": ("report.pdf", PDF, "application/pdf")},
    )
    assert created.status_code == 201, created.text
    attachment = created.json()["attachment"]
    downloaded = client.get(f"/api/v1/attachments/{attachment['id']}/download", headers=headers)
    assert downloaded.status_code == 200
    assert downloaded.content == PDF

    backend = storage.get_storage()
    stored = backend.save(PDF, content_type="application/pdf", original_filename="x.pdf")
    assert stored.backend == "azure_blob"
    assert backend.load(stored.key) == PDF
    backend.delete(stored.key)
    with pytest.raises(ResourceNotFoundError):
        backend.load(stored.key)
