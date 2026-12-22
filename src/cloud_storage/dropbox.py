from __future__ import annotations

from collections.abc import Iterator

from cloud_storage.base import FileMetadata, StorageProvider, UploadResult


class DropboxProvider(StorageProvider):
    """Stub adapter demonstrating provider swappability."""

    def upload(
        self,
        file_bytes: bytes,
        original_name: str,
        content_type: str | None = None,
    ) -> UploadResult:
        raise NotImplementedError("DropboxProvider.upload is not implemented in this PoC.")

    def download_stream(
        self,
        provider_file_id: str,
        chunk_size: int = 65536,
    ) -> Iterator[bytes]:
        raise NotImplementedError("DropboxProvider.download_stream is not implemented in this PoC.")

    def replace(
        self,
        provider_file_id: str,
        file_bytes: bytes,
        original_name: str = "document.pdf",
        content_type: str | None = None,
    ) -> UploadResult:
        raise NotImplementedError("DropboxProvider.replace is not implemented in this PoC.")

    def delete(self, provider_file_id: str) -> None:
        raise NotImplementedError("DropboxProvider.delete is not implemented in this PoC.")

    def get_metadata(self, provider_file_id: str) -> FileMetadata:
        raise NotImplementedError("DropboxProvider.get_metadata is not implemented in this PoC.")

    def list_files(self) -> list[FileMetadata]:
        raise NotImplementedError("DropboxProvider.list_files is not implemented in this PoC.")

    def check_connection(self) -> bool:
        raise NotImplementedError("DropboxProvider.check_connection is not implemented in this PoC.")
