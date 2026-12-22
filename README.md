# cloud-storage (`storage-lib`)

Reusable, framework-agnostic Python cloud file storage library using the Adapter Pattern.

## Installation

```powershell
# Local editable install (inside this repo)
pip install -e ".[dev]"

# External app install from GitHub
pip install git+https://github.com/mahivyas001/storage-lib.git
```

## Usage

```python
from cloud_storage import OneDriveProvider, DropboxProvider, validate_resume

ext, mime = validate_resume(file_bytes, "resume.pdf", content_type="application/pdf")
provider = OneDriveProvider(
    client_id="your-client-id",
    redirect_uri="http://localhost:8000/auth/onedrive/callback",
    access_token="your-access-token",
)
result = provider.upload(file_bytes, "resume.pdf", content_type="application/pdf")
```

## `StorageProvider` Contract
- `upload(file_bytes, original_name, content_type=None) -> UploadResult` (simple `PUT` <= 4 MB, `createUploadSession` > 4 MB)
- `download_stream(provider_file_id, chunk_size=65536) -> Iterator[bytes]`
- `replace(provider_file_id, file_bytes, original_name="document.pdf", content_type=None) -> UploadResult`
- `delete(provider_file_id) -> None`
- `get_metadata(provider_file_id) -> FileMetadata`
- `list_files() -> list[FileMetadata]`
- `check_connection() -> bool`

## Exceptions
`StorageError`, `InvalidFileError`, `StorageAuthError`, `StorageNotFoundError`, `StorageQuotaError`, `StorageRateLimitError`, `StorageNetworkError`.

## Tests

```powershell
python -m pytest tests -v
```
