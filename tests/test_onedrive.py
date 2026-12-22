from unittest.mock import MagicMock, patch

import httpx
import pytest

from cloud_storage import (
    OneDriveProvider,
    StorageNetworkError,
    StorageQuotaError,
    StorageRateLimitError,
)
from cloud_storage.onedrive import SIMPLE_UPLOAD_LIMIT_BYTES, UPLOAD_CHUNK_SIZE


def _provider() -> OneDriveProvider:
    return OneDriveProvider(
        client_id="cid",
        redirect_uri="http://localhost:8000/auth/onedrive/callback",
        access_token="tok",
    )


def test_chunked_upload_session_for_files_over_4mb() -> None:
    payload = b"%PDF-1.4\n" + b"A" * (SIMPLE_UPLOAD_LIMIT_BYTES + 100_000)
    provider = _provider()

    session_resp = MagicMock(status_code=200)
    session_resp.json.return_value = {"uploadUrl": "https://upload.example.com/session1"}

    chunk1_resp = MagicMock(status_code=202, content=b"")
    chunk2_resp = MagicMock(status_code=201, content=b'{"id": "item-big", "size": 4294313}')
    chunk2_resp.json.return_value = {"id": "item-big", "size": len(payload)}

    with patch("httpx.Client.request", side_effect=[session_resp, chunk1_resp, chunk2_resp]) as mock_req:
        result = provider.upload(payload, "big.pdf", content_type="application/pdf")

    assert result.provider_file_id == "item-big"
    assert result.storage_filename.endswith(".pdf")
    assert result.mime_type == "application/pdf"
    assert mock_req.call_count == 3
    # Verify chunk 1 Content-Range uses exact UPLOAD_CHUNK_SIZE
    first_chunk_headers = mock_req.call_args_list[1].kwargs["headers"]
    assert first_chunk_headers["Content-Range"] == f"bytes 0-{UPLOAD_CHUNK_SIZE - 1}/{len(payload)}"


def test_get_metadata_list_files_and_check_connection() -> None:
    provider = _provider()

    meta_resp = MagicMock(status_code=200)
    meta_resp.json.return_value = {
        "id": "id-1",
        "name": "abc.pdf",
        "size": 123,
        "file": {"mimeType": "application/pdf"},
    }
    list_resp = MagicMock(status_code=200)
    list_resp.json.return_value = {"value": [meta_resp.json.return_value]}
    conn_resp = MagicMock(status_code=200)

    with patch("httpx.Client.request", side_effect=[meta_resp, list_resp, conn_resp]):
        meta = provider.get_metadata("id-1")
        items = provider.list_files()
        ok = provider.check_connection()

    assert meta.provider_file_id == "id-1"
    assert len(items) == 1
    assert ok is True


def test_error_mapping_429_507_and_network() -> None:
    provider = _provider()

    r429 = MagicMock(status_code=429, headers={"Retry-After": "0"}, text="rate limit")
    r429.json.return_value = {"error": {"code": "activityLimitReached", "message": "Slow down"}}
    with patch("httpx.Client.request", return_value=r429), patch("time.sleep"):
        with pytest.raises(StorageRateLimitError):
            provider.check_connection()

    r507 = MagicMock(status_code=507, headers={}, text="quota")
    r507.json.return_value = {"error": {"code": "insufficientStorage", "message": "Full"}}
    with patch("httpx.Client.request", return_value=r507):
        with pytest.raises(StorageQuotaError):
            provider.check_connection()

    with patch("httpx.Client.request", side_effect=httpx.TimeoutException("timed out")):
        with pytest.raises(StorageNetworkError):
            provider.check_connection()
