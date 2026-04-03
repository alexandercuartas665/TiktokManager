from typing import Any

import httpx

from app.config import get_settings
from app.schemas import PlatformEnum, ProviderResult

from .base import SocialProvider

GRAPH_BASE = "https://graph.facebook.com/v19.0"


class MetaProvider(SocialProvider):
    """Provider para Instagram/Facebook via Meta Graph API."""

    def __init__(self, platform: PlatformEnum) -> None:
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
        query = dict(params or {})
        query["access_token"] = token
        async with httpx.AsyncClient(timeout=self.settings.request_timeout_seconds) as client:
            return await client.request(method, f"{GRAPH_BASE}{path}", params=query, json=json)

    async def validate_token(self, token: str) -> ProviderResult:
        try:
            response = await self._request("GET", "/me", token, params={"fields": "id,name"})
        except httpx.HTTPError as exc:
            return self._error("validate_token", f"Error de red validando token: {exc}")

        payload = self._safe_json(response)
        if response.is_success:
            capabilities = {
                "read_comments": True,
                "write_comment": True,
                "read_messages": self.platform == PlatformEnum.facebook,
                "write_dm": self.platform == PlatformEnum.facebook,
            }
            return self._ok(
                "validate_token",
                "Token valido contra Meta Graph API.",
                capabilities=capabilities,
                data={"profile": payload},
            )

        return self._error(
            "validate_token",
            payload.get("error", {}).get("message", "Token invalido para Meta Graph API."),
            data=payload,
        )

    async def read_comments(self, token: str, target_id: str | None, dry_run: bool = False) -> ProviderResult:
        if dry_run:
            return self._ok("read_comments", "Dry run de lectura de comentarios ejecutado.")
        if not target_id:
            return self._error(
                "read_comments",
                "Debes enviar target_id (post/media id) para leer comentarios en Meta.",
            )

        try:
            response = await self._request("GET", f"/{target_id}/comments", token, params={"limit": 5})
        except httpx.HTTPError as exc:
            return self._error("read_comments", f"Error de red leyendo comentarios: {exc}")

        payload = self._safe_json(response)
        if response.is_success:
            comments = payload.get("data", [])
            return self._ok("read_comments", "Comentarios leidos exitosamente.", items=comments, data=payload)

        return self._error(
            "read_comments",
            payload.get("error", {}).get("message", "No se pudo leer comentarios."),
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
            return self._ok("write_comment", "Dry run de respuesta a comentario ejecutado.")
        if not target_id:
            return self._error(
                "write_comment",
                "Debes enviar target_id (post id o comment id) para responder comentario.",
            )

        try:
            response = await self._request(
                "POST",
                f"/{target_id}/comments",
                token,
                params={"message": message},
            )
        except httpx.HTTPError as exc:
            return self._error("write_comment", f"Error de red respondiendo comentario: {exc}")

        payload = self._safe_json(response)
        if response.is_success:
            return self._ok("write_comment", "Comentario publicado correctamente.", data=payload)

        return self._error(
            "write_comment",
            payload.get("error", {}).get("message", "No se pudo publicar comentario."),
            data=payload,
        )

    async def read_messages(self, token: str, target_id: str | None, dry_run: bool = False) -> ProviderResult:
        if self.platform != PlatformEnum.facebook:
            return self._unsupported(
                "read_messages",
                "Instagram requiere webhook/messaging API para lectura de DMs; no disponible en pull directo.",
            )

        if dry_run:
            return self._ok("read_messages", "Dry run de lectura de mensajes de Facebook ejecutado.")

        return self._unsupported(
            "read_messages",
            "Facebook Messenger requiere webhook para lectura de conversaciones; usa este endpoint como check funcional.",
        )

    async def write_direct_message(
        self,
        token: str,
        target_id: str | None,
        message: str | None,
        dry_run: bool = False,
    ) -> ProviderResult:
        if not message:
            return self._error("write_dm", "El mensaje directo es obligatorio.")
        if self.platform != PlatformEnum.facebook:
            return self._unsupported(
                "write_dm",
                "Instagram DM no se envia desde este endpoint base; requiere configuracion de Instagram Messaging.",
            )
        if dry_run:
            return self._ok("write_dm", "Dry run de envio de DM de Facebook ejecutado.")
        if not target_id:
            return self._error("write_dm", "Debes enviar target_id (PSID del contacto en Messenger).")

        payload = {
            "recipient": {"id": target_id},
            "messaging_type": "RESPONSE",
            "message": {"text": message},
        }
        try:
            response = await self._request("POST", "/me/messages", token, json=payload)
        except httpx.HTTPError as exc:
            return self._error("write_dm", f"Error de red enviando DM: {exc}")

        response_payload = self._safe_json(response)
        if response.is_success:
            return self._ok("write_dm", "DM enviado por Facebook Messenger.", data=response_payload)

        return self._error(
            "write_dm",
            response_payload.get("error", {}).get("message", "No se pudo enviar DM."),
            data=response_payload,
        )

    @staticmethod
    def _safe_json(response: httpx.Response) -> dict[str, Any]:
        try:
            payload = response.json()
            if isinstance(payload, dict):
                return payload
            return {"raw": payload}
        except ValueError:
            return {"raw": response.text}

