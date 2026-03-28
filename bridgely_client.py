"""Reusable Bridgely API client."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional

try:
    import requests  # type: ignore
    from requests import HTTPError
except ModuleNotFoundError:  # pragma: no cover - optional dependency
    requests = None

    class HTTPError(Exception):
        """Fallback HTTPError when requests is unavailable."""

        def __init__(self, message: str = "", response: Any = None) -> None:
            super().__init__(message)
            self.response = response


@dataclass
class BridgelyClientConfig:
    """Configuration holder so tests can build lightweight configs."""

    base_url: str
    token: str
    timeout_seconds: int = 30


class BridgelyClient:
    """Minimal Bridgely API client that wraps the handful of endpoints we need."""

    def __init__(
        self,
        config: BridgelyClientConfig,
        *,
        session: Optional[Any] = None,
    ) -> None:
        if not config.base_url:
            raise ValueError("base_url is required")
        if not config.token:
            raise ValueError("token is required")

        self._config = config
        self._base_url = config.base_url.rstrip("/")
        if session is None:
            if requests is None:
                raise ImportError("requests is required when no session is provided.")
            session = requests.Session()
        self._session = session
        # Only set the Authorization header globally; allow requests to add other headers.
        self._session.headers.update({"Authorization": config.token})

    @property
    def base_url(self) -> str:
        return self._base_url

    def bulk_upsert_children(self, children_payloads: Iterable[Dict[str, Any]]) -> Dict[str, Any]:
        """Call Bridgely's bulk upsert endpoint."""
        payload_list = list(children_payloads)
        if not payload_list:
            return {"status": "skipped", "reason": "no children to upload"}

        payload = {
            "children": payload_list,
            "initiatives": [],
            "campaigns": [],
        }
        return self._request("post", "/causes/bulk", json=payload)

    def upload_profile_photo(
        self,
        *,
        external_id: str,
        program_id: str,
        photo_path: str,
    ) -> Dict[str, Any]:
        """Upload or overwrite the profile photo for a child."""
        files = {}
        with open(photo_path, "rb") as fh:
            files["profilePicture"] = (photo_path, fh, "image/jpeg")
            response = self._session.patch(
                f"{self._base_url}/children/profile-picture",
                files=files,
                data={"externalId": external_id, "program": program_id},
                timeout=self._config.timeout_seconds,
            )
        response.raise_for_status()
        return response.json() if response.content else {}

    def get_child_by_external_id(self, external_id: str) -> Optional[Dict[str, Any]]:
        """Fetch a child by external ID, returning None when not found."""
        if not external_id:
            raise ValueError("external_id is required")

        try:
            response = self._request("get", "/children", params={"externalId": external_id})
        except HTTPError as exc:
            if getattr(exc.response, "status_code", None) == 404:
                return None
            raise
        records: List[Dict[str, Any]] = []
        if isinstance(response, dict):
            if "children" in response and isinstance(response["children"], list):
                records = response["children"]
            elif "data" in response and isinstance(response["data"], list):
                records = response["data"]
            elif all(isinstance(v, dict) for v in response.values()):
                records = list(response.values())  # fall back to any dict payload
            else:
                # Some environments return the record directly
                if response.get("externalId") == external_id:
                    return response
        elif isinstance(response, list):
            records = response

        for record in records:
            if str(record.get("externalId")) == str(external_id):
                return record
        return None

    def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        """Wrapper that normalizes responses and errors."""
        url = f"{self._base_url}{path}"
        response = self._session.request(
            method.upper(),
            url,
            timeout=kwargs.pop("timeout", self._config.timeout_seconds),
            **kwargs,
        )
        response.raise_for_status()
        if not response.content:
            return {}
        try:
            return response.json()
        except ValueError:
            return {"raw": response.text}
