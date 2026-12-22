from __future__ import annotations

import base64
import hashlib
import secrets
import time
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from urllib.parse import quote, urlencode

import httpx

from cloud_storage.base import (
    FileMetadata,
    StorageAuthError,
    StorageError,
    StorageNetworkError,
    StorageNotFoundError,
    StorageProvider,
    StorageQuotaError,
    StorageRateLimitError,
    UploadResult,
)
from cloud_storage.validation import DEFAULT_MAX_UPLOAD_BYTES, validate_resume

GRAPH_BASE_URL = "https://graph.microsoft.com/v1.0"
DEFAULT_SCOPES = ("Files.ReadWrite.AppFolder", "offline_access")
SIMPLE_UPLOAD_LIMIT_BYTES = 4 * 1024 * 1024
UPLOAD_CHUNK_SIZE = 327680 * 10  # 3,276,800 bytes (multiple of 320 KiB)
MAX_RATE_LIMIT_RETRIES = 2


@dataclass(frozen=True)
class PKCEPair:
    """PKCE code_verifier and S256 code_challenge."""

    code_verifier: str
    code_challenge: str


@dataclass(frozen=True)
class OAuthTokens:
    """OAuth 2.0 token bundle returned by Microsoft identity platform."""

    access_token: str
    refresh_token: str | None
    expires_in: int
    token_type: str = "Bearer"
    scope: str = ""


class OneDriveProvider(StorageProvider):
    """Microsoft OneDrive storage adapter using Graph API and OAuth 2.0 PKCE."""

    def __init__(
        self,
        client_id: str,
        redirect_uri: str,
        tenant_id: str = "common",
        client_secret: str | None = None,
        access_token: str | None = None,
        max_file_size_bytes: int = DEFAULT_MAX_UPLOAD_BYTES,
        timeout_seconds: float = 30.0,
    ) -> None:
        self.client_id = client_id
        self.redirect_uri = redirect_uri
        self.tenant_id = tenant_id
        self.client_secret = client_secret
        self.access_token = access_token
        self.max_file_size_bytes = max_file_size_bytes
        self.timeout_seconds = timeout_seconds

    @property
    def _auth_base_url(self) -> str:
        return f"https://login.microsoftonline.com/{self.tenant_id}/oauth2/v2.0"

    @staticmethod
    def generate_pkce_pair() -> PKCEPair:
        """Generate a cryptographically random PKCE verifier and S256 challenge."""
        verifier = secrets.token_urlsafe(64)
        digest = hashlib.sha256(verifier.encode("ascii")).digest()
        challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
        return PKCEPair(code_verifier=verifier, code_challenge=challenge)

    def get_auth_url(
        self,
        code_challenge: str,
        state: str | None = None,
        scopes: tuple[str, ...] = DEFAULT_SCOPES,
    ) -> str:
        """Build the Microsoft OAuth 2.0 authorization URL with PKCE."""
        params: dict[str, str] = {
            "client_id": self.client_id,
            "response_type": "code",
            "redirect_uri": self.redirect_uri,
            "response_mode": "query",
            "scope": " ".join(scopes),
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
        }
        if state:
            params["state"] = state
        return f"{self._auth_base_url}/authorize?{urlencode(params)}"

    def exchange_code(
        self,
        code: str,
        code_verifier: str,
        scopes: tuple[str, ...] = DEFAULT_SCOPES,
    ) -> OAuthTokens:
        """Exchange an authorization code + PKCE verifier for access and refresh tokens."""
        data: dict[str, str] = {
            "client_id": self.client_id,
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": self.redirect_uri,
            "code_verifier": code_verifier,
            "scope": " ".join(scopes),
        }
        if self.client_secret:
            data["client_secret"] = self.client_secret
        return self._request_tokens(data)

    def refresh_access_token(
        self,
        refresh_token: str,
        scopes: tuple[str, ...] = DEFAULT_SCOPES,
    ) -> OAuthTokens:
        """Refresh an expired access token using a refresh token."""
        data: dict[str, str] = {
            "client_id": self.client_id,
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
            "scope": " ".join(scopes),
        }
        if self.client_secret:
            data["client_secret"] = self.client_secret
        return self._request_tokens(data)

    def _request_tokens(self, data: dict[str, str]) -> OAuthTokens:
        try:
            with httpx.Client(timeout=self.timeout_seconds) as client:
                resp = client.post(f"{self._auth_base_url}/token", data=data)
        except (httpx.TimeoutException, httpx.RequestError) as exc:
            raise StorageNetworkError(f"OAuth token network error: {exc}") from exc

        if resp.status_code >= 400:
            raise StorageAuthError(
                f"OAuth token request failed ({resp.status_code}): {self._extract_graph_error(resp)}"
            )
        payload = resp.json()
        return OAuthTokens(
            access_token=payload["access_token"],
            refresh_token=payload.get("refresh_token"),
            expires_in=int(payload.get("expires_in", 3600)),
            token_type=payload.get("token_type", "Bearer"),
            scope=payload.get("scope", ""),
        )

    def _auth_headers(self) -> dict[str, str]:
        if not self.access_token:
            raise StorageAuthError("OneDriveProvider has no access_token configured.")
        return {"Authorization": f"Bearer {self.access_token}"}

    @staticmethod
    def _extract_graph_error(resp: httpx.Response) -> str:
        try:
            payload = resp.json()
            if "error" in payload and isinstance(payload["error"], dict):
                err = payload["error"]
                code = err.get("code", "")
                msg = err.get("message", "")
                if code or msg:
                    return f"{code}: {msg}".strip(": ")
            if "error" in payload and isinstance(payload["error"], str):
                desc = payload.get("error_description", "")
                return f"{payload['error']}: {desc}".strip(": ")
        except Exception:
            pass
        return resp.text[:300]

    @classmethod
    def _raise_for_status(
        cls, resp: httpx.Response, context: str, is_upload: bool = False
    ) -> None:
        detail = cls._extract_graph_error(resp)
        if resp.status_code == 401 or "invalid_grant" in detail:
            raise StorageAuthError(f"{context} ({resp.status_code}): {detail}")
        if resp.status_code == 429:
            raise StorageRateLimitError(f"{context} (429): {detail}")
        if resp.status_code == 507 or "insufficientstorage" in detail.lower():
            raise StorageQuotaError(f"{context} ({resp.status_code}): {detail}")
        if resp.status_code == 404 and not is_upload:
            raise StorageNotFoundError(f"{context} (404): file not found in OneDrive ({detail}).")
        if resp.status_code >= 400:
            raise StorageError(f"{context} ({resp.status_code}): {detail}")

    def _request_with_retry(
        self,
        client: httpx.Client,
        method: str,
        url: str,
        **kwargs,
    ) -> httpx.Response:
        for attempt in range(MAX_RATE_LIMIT_RETRIES + 1):
            try:
                resp = client.request(method, url, **kwargs)
            except (httpx.TimeoutException, httpx.RequestError) as exc:
                raise StorageNetworkError(f"OneDrive network error: {exc}") from exc

            if resp.status_code == 429 and attempt < MAX_RATE_LIMIT_RETRIES:
                retry_after = float(resp.headers.get("Retry-After", "1") or "1")
                time.sleep(min(retry_after, 5.0))
                continue
            return resp
        return resp  # pragma: no cover

    def _upload_via_session(
        self,
        client: httpx.Client,
        session_url: str,
        file_bytes: bytes,
    ) -> dict:
        resp = self._request_with_retry(
            client,
            "POST",
            session_url,
            headers={**self._auth_headers(), "Content-Type": "application/json"},
            json={"item": {"@microsoft.graph.conflictBehavior": "replace"}},
        )
        self._raise_for_status(resp, "OneDrive createUploadSession failed", is_upload=True)
        upload_url = resp.json()["uploadUrl"]

        total = len(file_bytes)
        last_data: dict = {}
        for start in range(0, total, UPLOAD_CHUNK_SIZE):
            end = min(start + UPLOAD_CHUNK_SIZE, total) - 1
            chunk = file_bytes[start : end + 1]
            chunk_resp = self._request_with_retry(
                client,
                "PUT",
                upload_url,
                content=chunk,
                headers={
                    "Content-Length": str(len(chunk)),
                    "Content-Range": f"bytes {start}-{end}/{total}",
                },
            )
            self._raise_for_status(chunk_resp, "OneDrive chunk upload failed", is_upload=True)
            if chunk_resp.status_code in (200, 201) and chunk_resp.content:
                last_data = chunk_resp.json()
        return last_data

    def _upload_bytes(
        self,
        simple_url: str,
        session_url: str,
        file_bytes: bytes,
        mime_type: str,
        context: str,
    ) -> dict:
        with httpx.Client(timeout=self.timeout_seconds) as client:
            if len(file_bytes) <= SIMPLE_UPLOAD_LIMIT_BYTES:
                headers = {**self._auth_headers(), "Content-Type": mime_type}
                resp = self._request_with_retry(client, "PUT", simple_url, content=file_bytes, headers=headers)
                self._raise_for_status(resp, context, is_upload=True)
                return resp.json()
            return self._upload_via_session(client, session_url, file_bytes)

    def upload(
        self,
        file_bytes: bytes,
        original_name: str,
        content_type: str | None = None,
    ) -> UploadResult:
        ext, canonical_mime = validate_resume(
            file_bytes=file_bytes,
            filename=original_name,
            content_type=content_type,
            max_size_bytes=self.max_file_size_bytes,
        )
        storage_filename = f"{uuid.uuid4()}{ext}"
        encoded_name = quote(storage_filename, safe="")
        simple_url = f"{GRAPH_BASE_URL}/me/drive/special/approot:/{encoded_name}:/content"
        session_url = f"{GRAPH_BASE_URL}/me/drive/special/approot:/{encoded_name}:/createUploadSession"

        try:
            data = self._upload_bytes(
                simple_url=simple_url,
                session_url=session_url,
                file_bytes=file_bytes,
                mime_type=canonical_mime,
                context="OneDrive upload failed",
            )
        except StorageError as exc:
            if "(404)" not in str(exc):
                raise
            with httpx.Client(timeout=self.timeout_seconds) as client:
                approot_resp = self._request_with_retry(
                    client,
                    "GET",
                    f"{GRAPH_BASE_URL}/me/drive/special/approot",
                    headers=self._auth_headers(),
                )
                self._raise_for_status(approot_resp, "OneDrive approot lookup failed", is_upload=True)
                approot_id = approot_resp.json()["id"]
            data = self._upload_bytes(
                simple_url=f"{GRAPH_BASE_URL}/me/drive/items/{approot_id}:/{encoded_name}:/content",
                session_url=f"{GRAPH_BASE_URL}/me/drive/items/{approot_id}:/{encoded_name}:/createUploadSession",
                file_bytes=file_bytes,
                mime_type=canonical_mime,
                context="OneDrive upload failed",
            )

        storage_path = f"/drive/special/approot/{storage_filename}"
        return UploadResult(
            provider="onedrive",
            provider_file_id=data["id"],
            storage_filename=storage_filename,
            size_bytes=int(data.get("size", len(file_bytes))),
            mime_type=canonical_mime,
            storage_path=storage_path,
        )

    def download_stream(
        self,
        provider_file_id: str,
        chunk_size: int = 65536,
    ) -> Iterator[bytes]:
        url = f"{GRAPH_BASE_URL}/me/drive/items/{provider_file_id}/content"
        headers = self._auth_headers()
        try:
            with httpx.Client(timeout=self.timeout_seconds, follow_redirects=True) as client:
                with client.stream("GET", url, headers=headers) as resp:
                    if resp.status_code >= 400:
                        resp.read()
                        self._raise_for_status(resp, "OneDrive download failed")
                    for chunk in resp.iter_bytes(chunk_size=chunk_size):
                        if chunk:
                            yield chunk
        except (httpx.TimeoutException, httpx.RequestError) as exc:
            raise StorageNetworkError(f"OneDrive download network error: {exc}") from exc

    def replace(
        self,
        provider_file_id: str,
        file_bytes: bytes,
        original_name: str = "document.pdf",
        content_type: str | None = None,
    ) -> UploadResult:
        _, canonical_mime = validate_resume(
            file_bytes=file_bytes,
            filename=original_name,
            content_type=content_type,
            max_size_bytes=self.max_file_size_bytes,
        )
        simple_url = f"{GRAPH_BASE_URL}/me/drive/items/{provider_file_id}/content"
        session_url = f"{GRAPH_BASE_URL}/me/drive/items/{provider_file_id}/createUploadSession"
        data = self._upload_bytes(
            simple_url=simple_url,
            session_url=session_url,
            file_bytes=file_bytes,
            mime_type=canonical_mime,
            context="OneDrive replace failed",
        )
        return UploadResult(
            provider="onedrive",
            provider_file_id=data.get("id", provider_file_id),
            storage_filename=data.get("name", ""),
            size_bytes=int(data.get("size", len(file_bytes))),
            mime_type=canonical_mime,
            storage_path=f"/drive/items/{provider_file_id}",
        )

    def delete(self, provider_file_id: str) -> None:
        url = f"{GRAPH_BASE_URL}/me/drive/items/{provider_file_id}"
        with httpx.Client(timeout=self.timeout_seconds) as client:
            resp = self._request_with_retry(client, "DELETE", url, headers=self._auth_headers())
        self._raise_for_status(resp, "OneDrive delete failed")

    def get_metadata(self, provider_file_id: str) -> FileMetadata:
        url = f"{GRAPH_BASE_URL}/me/drive/items/{provider_file_id}"
        with httpx.Client(timeout=self.timeout_seconds) as client:
            resp = self._request_with_retry(client, "GET", url, headers=self._auth_headers())
        self._raise_for_status(resp, "OneDrive get_metadata failed")
        data = resp.json()
        return FileMetadata(
            provider="onedrive",
            provider_file_id=data["id"],
            name=data.get("name", ""),
            size_bytes=int(data.get("size", 0)),
            mime_type=(data.get("file") or {}).get("mimeType"),
            storage_path=f"/drive/items/{data['id']}",
            created_at=data.get("createdDateTime"),
            updated_at=data.get("lastModifiedDateTime"),
        )

    def list_files(self) -> list[FileMetadata]:
        url = f"{GRAPH_BASE_URL}/me/drive/special/approot/children"
        with httpx.Client(timeout=self.timeout_seconds) as client:
            resp = self._request_with_retry(client, "GET", url, headers=self._auth_headers())
        self._raise_for_status(resp, "OneDrive list_files failed")
        items = resp.json().get("value", [])
        return [
            FileMetadata(
                provider="onedrive",
                provider_file_id=item["id"],
                name=item.get("name", ""),
                size_bytes=int(item.get("size", 0)),
                mime_type=(item.get("file") or {}).get("mimeType"),
                storage_path=f"/drive/special/approot/{item.get('name', '')}",
                created_at=item.get("createdDateTime"),
                updated_at=item.get("lastModifiedDateTime"),
            )
            for item in items
        ]

    def check_connection(self) -> bool:
        url = f"{GRAPH_BASE_URL}/me/drive/special/approot"
        with httpx.Client(timeout=self.timeout_seconds) as client:
            resp = self._request_with_retry(client, "GET", url, headers=self._auth_headers())
        self._raise_for_status(resp, "OneDrive check_connection failed")
        return True
