"""Encrypted object storage on local disk, S3-compatible storage or Azure Blob Storage.

Objects are encrypted before they leave the process, so the storage provider only holds
ciphertext. Objects are written before the database row commits; a failed transaction can leave
an unreferenced object, which the ``storage_sweep`` job removes.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import os
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any, Protocol

from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.crypto import CHUNK, ObjectCipher, open_bytes, seal_bytes
from app.core.errors import AppError
from app.models import Blob


class Backend(Protocol):
    def put(self, key: str, data: bytes) -> None: ...
    def get(self, key: str, start: int, end: int) -> bytes: ...
    def delete(self, key: str) -> None: ...
    def list(self) -> Iterator[tuple[str, datetime]]: ...


class LocalBackend:
    def __init__(self, root: str):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)

    def _path(self, key: str) -> Path:
        path = (self.root / key).resolve()
        if not path.is_relative_to(self.root):
            raise ValueError("object key escapes the storage root")
        return path

    def put(self, key: str, data: bytes) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        tmp = path.with_suffix(".tmp")
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        tmp.rename(path)

    def get(self, key: str, start: int, end: int) -> bytes:
        with self._path(key).open("rb") as fh:
            fh.seek(start)
            return fh.read(end - start)

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)

    def list(self) -> Iterator[tuple[str, datetime]]:
        for path in self.root.rglob("*"):
            if path.is_file():
                with contextlib.suppress(FileNotFoundError):
                    when = datetime.fromtimestamp(path.stat().st_mtime, UTC)
                    yield str(path.relative_to(self.root)), when


class S3Backend:
    def __init__(self) -> None:
        import boto3

        self.bucket = settings.s3_bucket
        self.client: Any = boto3.client(
            "s3", region_name=settings.s3_region or None, endpoint_url=settings.s3_endpoint or None
        )

    def put(self, key: str, data: bytes) -> None:
        extra = {}
        if settings.s3_kms_key:
            extra = {"ServerSideEncryption": "aws:kms", "SSEKMSKeyId": settings.s3_kms_key}
        self.client.put_object(Bucket=self.bucket, Key=key, Body=data, **extra)

    def get(self, key: str, start: int, end: int) -> bytes:
        got = self.client.get_object(Bucket=self.bucket, Key=key, Range=f"bytes={start}-{end - 1}")
        return got["Body"].read()

    def delete(self, key: str) -> None:
        self.client.delete_object(Bucket=self.bucket, Key=key)

    def list(self) -> Iterator[tuple[str, datetime]]:
        for page in self.client.get_paginator("list_objects_v2").paginate(Bucket=self.bucket):
            for item in page.get("Contents", []):
                yield item["Key"], item["LastModified"]


class AzureBackend:
    def __init__(self) -> None:
        from azure.identity import DefaultAzureCredential
        from azure.storage.blob import ContainerClient

        self.client: Any = ContainerClient(
            settings.azure_account_url, settings.azure_container,
            credential=DefaultAzureCredential(authority=settings.azure_authority_host),
        )  # fmt: skip

    def put(self, key: str, data: bytes) -> None:
        self.client.upload_blob(key, data, overwrite=False)

    def get(self, key: str, start: int, end: int) -> bytes:
        return self.client.download_blob(key, offset=start, length=end - start).readall()

    def delete(self, key: str) -> None:
        from azure.core.exceptions import ResourceNotFoundError

        with contextlib.suppress(ResourceNotFoundError):
            self.client.delete_blob(key)

    def list(self) -> Iterator[tuple[str, datetime]]:
        for item in self.client.list_blobs():
            yield item.name, item.last_modified


@lru_cache(maxsize=1)
def backend() -> Backend:
    if settings.storage_backend == "s3":
        return S3Backend()
    if settings.storage_backend == "azure":
        return AzureBackend()
    return LocalBackend(settings.storage_path)


def save(db: Session, org_id: uuid.UUID, data: bytes, content_type: str) -> Blob:
    blob_id, key = uuid.uuid4(), os.urandom(32)
    name = f"{org_id}/{blob_id.hex[:2]}/{blob_id.hex}"
    backend().put(name, ObjectCipher(key, len(data)).encrypt(data))
    blob = Blob(
        id=blob_id, org_id=org_id, key=name, size=len(data), content_type=content_type,
        sha256=hashlib.sha256(data).hexdigest(), wrapped_key=seal_bytes(key, f"object:{name}"),
    )  # fmt: skip
    db.add(blob)
    db.flush()
    return blob


def _cipher(blob: Blob) -> ObjectCipher:
    if blob.deleted_at is not None:
        raise AppError(410, "content_disposed", "The content of this file has been disposed of.")
    return ObjectCipher(open_bytes(blob.wrapped_key, f"object:{blob.key}"), blob.size)


def load(blob: Blob) -> bytes:
    data = read_range(blob, 0, blob.size)
    if hashlib.sha256(data).hexdigest() != blob.sha256:
        raise AppError(500, "integrity", "A stored file failed its integrity check.")
    return data


def read_range(blob: Blob, start: int, end: int) -> bytes:
    cipher = _cipher(blob)
    first, last = start // CHUNK, max(start, end - 1) // CHUNK
    lo, hi = cipher.stored_range(first, last)
    plain = cipher.decrypt(backend().get(blob.key, lo, hi), first)
    offset = first * CHUNK
    return plain[start - offset : end - offset]


def content_key(blob: Blob) -> str:
    return base64.urlsafe_b64encode(bytes.fromhex(blob.sha256)).decode().rstrip("=")
