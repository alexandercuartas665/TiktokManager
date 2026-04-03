from typing import Any

import httpx

from app.config import get_settings
from app.schemas import ProviderResult

from .base import SocialProvider

YOUTUBE_BASE = "https://www.googleapis.com/youtube/v3"


class YouTubeProvider(SocialProvider):
    """Provider para operaciones de YouTube Data API."""

    def __init__(self, platform) -> None:
        super().__init__(platform)
        self.settings = get_settings()

    async def _request(
        self,
        method: str,
        path: str,
        token: str,
        *,
        params: dict[str, Any] | None = None,
        json: dict[str, Any] | None = None,
    ) -> httpx.Response:
        headers = {"Authorization": f"Bearer {token}"}
        async with httpx.AsyncClient(timeout=self.settings.request_timeout_seconds) as client:
            return await client.request(
                method,
                f"{YOUTUBE_BASE}{path}",
                headers=headers,
                params=params or {},
                json=json,
            )

    async def validate_token(self, token: str) -> ProviderResult:
        try:
            response = await self._request("GET", "/channels", token, params={"part": "id,snippet", "mine": "true"})
        except httpx.HTTPError as exc:
            return self._error("validate_token", f"Error de red validando token: {exc}")

        payload = self._safe_json(response)
        if response.is_success:
            return self._ok(
                "validate_token",
                "Token valido para YouTube Data API.",
                capabilities={
                    "read_comments": True,
                    "write_comment": True,
                    "read_messages": False,
                    "write_dm": False,
                },
                data=payload,
            )

        return self._error(
            "validate_token",
            payload.get("error", {}).get("message", "Token invalido para YouTube."),
            data=payload,
        )

    async def read_comments(self, token: str, target_id: str | None, dry_run: bool = False) -> ProviderResult:
        if dry_run:
            return self._ok("read_comments", "Dry run de lectura de comentarios de YouTube ejecutado.")
        if not target_id:
            return self._error("read_comments", "Debes enviar target_id (video id) para YouTube.")

        params = {
            "part": "snippet",
            "videoId": target_id,
            "maxResults": 10,
            "textFormat": "plainText",
        }
        try:
            response = await self._request("GET", "/commentThreads", token, params=params)
        except httpx.HTTPError as exc:
            return self._error("read_comments", f"Error de red leyendo comentarios: {exc}")

        payload = self._safe_json(response)
        if response.is_success:
            items = payload.get("items", [])
            return self._ok("read_comments", "Comentarios de YouTube leidos correctamente.", items=items, data=payload)

        return self._error(
            "read_comments",
            self._extract_google_error(payload) or "No se pudo leer comentarios de YouTube.",
            data=payload,
        )

    async def write_comment(
        self,
        token: str,
        target_id: str | None,
        message: str | None,
        dry_run: bool = False,
    ) -> ProviderResult:
        if not message:
            return self._error("write_comment", "El mensaje de respuesta es obligatorio.")
        if dry_run:
            return self._ok("write_comment", "Dry run de respuesta a comentario de YouTube ejecutado.")
        if not target_id:
            return self._error("write_comment", "Debes enviar target_id (comment id padre) para YouTube.")

        body = {"snippet": {"parentId": target_id, "textOriginal": message}}
        try:
            response = await self._request("POST", "/comments", token, params={"part": "snippet"}, json=body)
        except httpx.HTTPError as exc:
            return self._error("write_comment", f"Error de red publicando respuesta: {exc}")

        payload = self._safe_json(response)
        if response.is_success:
            return self._ok("write_comment", "Respuesta publicada en YouTube.", data=payload)

        return self._error(
            "write_comment",
            self._extract_google_error(payload) or "No se pudo publicar respuesta en YouTube.",
            data=payload,
        )

    async def read_messages(self, token: str, target_id: str | None, dry_run: bool = False) -> ProviderResult:
        return self._unsupported("read_messages", "YouTube no ofrece bandeja DM publica para integraciones API.")

    async def write_direct_message(
        self,
        token: str,
        target_id: str | None,
        message: str | None,
        dry_run: bool = False,
    ) -> ProviderResult:
        return self._unsupported("write_dm", "YouTube no permite envio de DMs via Data API.")

    @staticmethod
    def _extract_google_error(payload: dict[str, Any]) -> str | None:
        error = payload.get("error")
        if isinstance(error, dict):
            message = error.get("message")
            if isinstance(message, str):
                return message
        return None

    @staticmethod
    def _safe_json(response: httpx.Response) -> dict[str, Any]:
        try:
            payload = response.json()
            if isinstance(payload, dict):
                return payload
            return {"raw": payload}
        except ValueError:
            return {"raw": response.text}

