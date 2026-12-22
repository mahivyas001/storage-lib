from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterator
from dataclasses import dataclass


class StorageError(Exception):
    """Base exception for all cloud_storage errors."""


class InvalidFileError(StorageError):
    """Raised when a file fails validation (extension, MIME, size, or content)."""


class StorageAuthError(StorageError):
    """Raised when authentication or token refresh fails."""


class StorageNotFoundError(StorageError):
    """Raised when a requested file does not exist in the storage provider."""


class StorageQuotaError(StorageError):
    """Raised when the storage provider quota is exhausted (HTTP 507)."""


class StorageRateLimitError(StorageError):
    """Raised when the storage provider rate-limits requests (HTTP 429)."""


class StorageNetworkError(StorageError):
    """Raised when a network or timeout error occurs communicating with the provider."""


@dataclass(frozen=True)
class UploadResult:
    """Metadata returned after a successful upload or replace operation."""

    provider: str
    provider_file_id: str
    storage_filename: str
    size_bytes: int
    mime_type: str = "application/pdf"
    storage_path: str = ""


@dataclass(frozen=True)
class FileMetadata:
    """Metadata for a file stored in the cloud provider."""

    provider: str
    provider_file_id: str
    name: str
    size_bytes: int
    mime_type: str | None = None
    storage_path: str = ""
    created_at: str | None = None
    updated_at: str | None = None


class StorageProvider(ABC):
    """Abstract base class for cloud storage adapters."""

    @abstractmethod
    def upload(
        self,
        file_bytes: bytes,
        original_name: str,
        content_type: str | None = None,
    ) -> UploadResult:
        """Validate and upload file bytes, returning provider metadata."""

    @abstractmethod
    def download_stream(
        self,
        provider_file_id: str,
        chunk_size: int = 65536,
    ) -> Iterator[bytes]:
        """Stream file bytes in chunks from the provider."""

    @abstractmethod
    def replace(
        self,
        provider_file_id: str,
        file_bytes: bytes,
        original_name: str = "document.pdf",
        content_type: str | None = None,
    ) -> UploadResult:
        """Validate and overwrite an existing file in place."""

    @abstractmethod
    def delete(self, provider_file_id: str) -> None:
        """Permanently delete a file from the provider."""

    @abstractmethod
    def get_metadata(self, provider_file_id: str) -> FileMetadata:
        """Fetch metadata for a single file from the provider."""

    @abstractmethod
    def list_files(self) -> list[FileMetadata]:
        """List files in the provider's app storage root."""

    @abstractmethod
    def check_connection(self) -> bool:
        """Verify that the provider credentials/connection are working."""
