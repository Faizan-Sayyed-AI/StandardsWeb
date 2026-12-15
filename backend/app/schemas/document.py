"""
Pydantic schemas for the documents API (M4).

Endpoints:
  GET  /standards/{id}/documents      → Page[DocumentResponse]
  POST /standards/{id}/documents      → DocumentUploadResponse
  GET  /documents/{id}/download       → DocumentDownloadResponse
  DELETE /documents/{id}              → 204 No Content
"""

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, field_validator


class DocumentTagResponse(BaseModel):
    """AI-generated tag data for one document version."""

    status: str  # "pending" | "ok" | "failed"
    document_type: str | None
    summary: str | None
    department: str | None
    raw_response: dict[str, Any] | None
    error_message: str | None
    completed_at: datetime | None

    model_config = {"from_attributes": True}

    @field_validator("raw_response")
    @classmethod
    def _hide_internal_keys(cls, value: dict[str, Any] | None) -> dict[str, Any] | None:
        """Keys starting with an underscore are bookkeeping for how tags were loaded; never sent out."""
        if value is None:
            return None
        return {k: v for k, v in value.items() if not str(k).startswith("_")}


class DocumentResponse(BaseModel):
    """Full document metadata — returned in list and after upload."""

    id: uuid.UUID
    standard_id: uuid.UUID
    version_number: int
    filename: str
    file_size_bytes: int
    sha256_checksum: str
    mime_type: str
    change_notes: str | None
    uploaded_by: uuid.UUID
    uploaded_at: datetime
    is_current: bool
    tags: DocumentTagResponse | None = None

    model_config = {"from_attributes": True}


class DocumentUploadResponse(DocumentResponse):
    """Returned after a successful upload — identical to DocumentResponse for now."""

    pass


class DocumentDownloadResponse(BaseModel):
    """Returned by the download endpoint.

    For local storage: `download_url` is a signed path token; the frontend
    should follow this URL which FastAPI will stream as a file attachment.
    For S3: `download_url` is a pre-signed S3 URL valid for 15 minutes.
    """

    document_id: uuid.UUID
    filename: str
    download_url: str
    expires_in_seconds: int | None  # None for local (no expiry — streamed directly)
