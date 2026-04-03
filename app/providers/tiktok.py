from typing import Any
from urllib.parse import urlencode

import httpx

from app.config import get_settings
from app.schemas import ProviderResult

from .base import SocialProvider

TIKTOK_BASE = "https://open.tiktokapis.com/v2"
TIKTOK_AUTHORIZE_URL = "https://www.tiktok.com/v2/auth/authorize/"
TIKTOK_TOKEN_URL = "https://open.tiktokapis.com/v2/oauth/token/"


class TikTokProvider(SocialProvider):
    """Provider para checks de token TikTok Open API."""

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
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        request_headers = {"Authorization": f"Bearer {token}"}
        if headers:
            request_headers.update(headers)
        async with httpx.AsyncClient(timeout=self.settings.request_timeout_seconds) as client:
            return await client.request(
                method,
                f"{TIKTOK_BASE}{path}",
                headers=request_headers,
                params=params or {},
                json=json,
            )

    @staticmethod
    def build_authorize_url(
        *,
        client_key: str,
        redirect_uri: str,
        scope: str,
        state: str,
        code_challenge: str,
        code_challenge_method: str = "S256",
    ) -> str:
        query = {
            "client_key": client_key,
            "response_type": "code",
            "scope": scope,
            "redirect_uri": redirect_uri,
            "state": state,
            "code_challenge": code_challenge,
            "code_challenge_method": code_challenge_method,
        }
        return f"{TIKTOK_AUTHORIZE_URL}?{urlencode(query)}"

    async def exchange_code_for_token(
        self,
        *,
        client_key: str,
        client_secret: str,
        code: str,
        redirect_uri: str,
        code_verifier: str,
    ) -> ProviderResult:
        payload = {
            "client_key": client_key,
            "client_secret": client_secret,
            "code": code,
            "grant_type": "authorization_code",
            "redirect_uri": redirect_uri,
            "code_verifier": code_verifier,
        }
        headers = {"Content-Type": "application/x-www-form-urlencoded"}
        try:
            async with httpx.AsyncClient(timeout=self.settings.request_timeout_seconds) as client:
                response = await client.post(TIKTOK_TOKEN_URL, data=payload, headers=headers)
        except httpx.HTTPError as exc:
            return self._error("exchange_code", f"Error de red canjeando code TikTok: {exc}")

        body = self._safe_json(response)
        if response.is_success and self._is_tiktok_success(body):
            token_data = body.get("data", body)
            return self._ok(
                "exchange_code",
                "Code de OAuth canjeado correctamente en TikTok.",
                data=token_data if isinstance(token_data, dict) else {"raw": token_data},
            )

        return self._error(
            "exchange_code",
            self._extract_tiktok_error(body) or "No se pudo canjear el code de TikTok.",
            data=body,
        )

    async def refresh_access_token(
        self,
        *,
        client_key: str,
        client_secret: str,
        refresh_token: str,
    ) -> ProviderResult:
        payload = {
            "client_key": client_key,
            "client_secret": client_secret,
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        }
        headers = {"Content-Type": "application/x-www-form-urlencoded"}
        try:
            async with httpx.AsyncClient(timeout=self.settings.request_timeout_seconds) as client:
                response = await client.post(TIKTOK_TOKEN_URL, data=payload, headers=headers)
        except httpx.HTTPError as exc:
            return self._error("refresh_token", f"Error de red refrescando token TikTok: {exc}")

        body = self._safe_json(response)
        if response.is_success and self._is_tiktok_success(body):
            token_data = body.get("data", body)
            return self._ok(
                "refresh_token",
                "Access token de TikTok refrescado correctamente.",
                data=token_data if isinstance(token_data, dict) else {"raw": token_data},
            )

        return self._error(
            "refresh_token",
            self._extract_tiktok_error(body) or "No se pudo refrescar token de TikTok.",
            data=body,
        )

    async def get_client_access_token(self, *, client_key: str, client_secret: str) -> ProviderResult:
        payload = {
            "client_key": client_key,
            "client_secret": client_secret,
            "grant_type": "client_credentials",
        }
        headers = {"Content-Type": "application/x-www-form-urlencoded"}
        try:
            async with httpx.AsyncClient(timeout=self.settings.request_timeout_seconds) as client:
                response = await client.post(TIKTOK_TOKEN_URL, data=payload, headers=headers)
        except httpx.HTTPError as exc:
            return self._error("client_token", f"Error de red obteniendo client token TikTok: {exc}")

        body = self._safe_json(response)
        if response.is_success and self._is_tiktok_success(body):
            return self._ok(
                "client_token",
                "Client access token de TikTok obtenido.",
                data=body if isinstance(body, dict) else {"raw": body},
            )

        return self._error(
            "client_token",
            self._extract_tiktok_error(body) or "No se pudo obtener client access token de TikTok.",
            data=body,
        )

    async def validate_token(self, token: str) -> ProviderResult:
        params = {"fields": "open_id,union_id,avatar_url,display_name"}
        try:
            response = await self._request("GET", "/user/info/", token, params=params)
        except httpx.HTTPError as exc:
            return self._error("validate_token", f"Error de red validando token TikTok: {exc}")

        payload = self._safe_json(response)
        if response.is_success and self._is_tiktok_success(payload):
            return self._ok(
                "validate_token",
                "Token valido para TikTok Open API.",
                capabilities={
                    "read_comments": True,
                    "write_comment": False,
                    "read_messages": False,
                    "write_dm": False,
                },
                data=payload,
            )

        return self._error(
            "validate_token",
            self._extract_tiktok_error(payload) or "Token invalido para TikTok Open API.",
            data=payload,
        )

    async def list_videos(self, token: str, *, cursor: int = 0, max_count: int = 20) -> ProviderResult:
        params = {
            "fields": (
                "id,title,video_description,create_time,cover_image_url,share_url,embed_link,"
                "comment_count,like_count,view_count"
            )
        }
        body = {
            "cursor": max(0, cursor),
            "max_count": max(1, min(20, max_count)),
        }
        try:
            response = await self._request(
                "POST",
                "/video/list/",
                token,
                params=params,
                json=body,
                headers={"Content-Type": "application/json"},
            )
        except httpx.HTTPError as exc:
            return self._error("list_videos", f"Error de red leyendo videos TikTok: {exc}")

        payload = self._safe_json(response)
        if response.is_success and self._is_tiktok_success(payload):
            data = payload.get("data", payload)
            videos = []
            if isinstance(data, dict):
                videos = data.get("videos") or data.get("video_list") or data.get("items") or []
            if not isinstance(videos, list):
                videos = []
            meta = {
                "cursor": data.get("cursor") if isinstance(data, dict) else None,
                "has_more": data.get("has_more") if isinstance(data, dict) else None,
                "total": len(videos),
            }
            return self._ok("list_videos", f"Videos TikTok obtenidos: {len(videos)}.", data=meta, items=videos)

        return self._error(
            "list_videos",
            self._extract_tiktok_error(payload) or "No se pudieron listar videos de TikTok.",
            data=payload,
        )

    async def list_research_comments_for_video(
        self,
        client_access_token: str,
        *,
        video_id: str,
        cursor: int = 0,
        max_count: int = 20,
    ) -> ProviderResult:
        if not video_id:
            return self._error("read_comments", "Debes enviar video_id para listar comentarios.")

        params = {"fields": "id,text,video_id,parent_comment_id,like_count,reply_count,create_time"}
        body = {
            "video_id": video_id,
            "cursor": max(0, cursor),
            "max_count": max(1, min(100, max_count)),
        }
        try:
            response = await self._request(
                "POST",
                "/research/video/comment/list/",
                client_access_token,
                params=params,
                json=body,
                headers={"Content-Type": "application/json"},
            )
        except httpx.HTTPError as exc:
            return self._error("read_comments", f"Error de red leyendo comentarios TikTok: {exc}")

        payload = self._safe_json(response)
        if response.is_success and self._is_tiktok_success(payload):
            data = payload.get("data", payload)
            comments = []
            if isinstance(data, dict):
                comments = data.get("comments") or data.get("comment_list") or data.get("items") or []
            if not isinstance(comments, list):
                comments = []
            meta = {
                "video_id": video_id,
                "cursor": data.get("cursor") if isinstance(data, dict) else None,
                "has_more": data.get("has_more") if isinstance(data, dict) else None,
                "total": len(comments),
            }
            return self._ok(
                "read_comments",
                f"Comentarios TikTok leidos para {video_id}: {len(comments)}.",
                data=meta,
                items=comments,
            )

        return self._error(
            "read_comments",
            self._extract_tiktok_error(payload) or f"No se pudieron leer comentarios de {video_id}.",
            data=payload,
        )

    async def list_comments_for_video(
        self,
        token: str,
        *,
        video_id: str,
        cursor: int = 0,
        max_count: int = 20,
    ) -> ProviderResult:
        _ = (token, video_id, cursor, max_count)
        return self._unsupported(
            "read_comments",
            "TikTok Display API no expone texto de comentarios. Se requiere Research API (research.data.basic).",
        )

    async def read_comments(self, token: str, target_id: str | None, dry_run: bool = False) -> ProviderResult:
        if dry_run:
            return self._ok(
                "read_comments",
                "Dry run ejecutado. TikTok requiere alcance/endpoint especifico para comentarios.",
            )
        _ = (token, target_id)
        return self._unsupported(
            "read_comments",
            "TikTok Display API no expone texto de comentarios. Usa sincronizacion de inbox con Research API.",
        )

    async def write_comment(
        self,
        token: str,
        target_id: str | None,
        message: str | None,
        dry_run: bool = False,
    ) -> ProviderResult:
        if dry_run:
            return self._ok(
                "write_comment",
                "Dry run ejecutado. Publicacion de comentarios depende de permisos avanzados TikTok.",
            )
        return self._unsupported(
            "write_comment",
            "TikTok Open API no permite responder comentarios en este flujo base.",
        )

    async def read_messages(self, token: str, target_id: str | None, dry_run: bool = False) -> ProviderResult:
        if dry_run:
            return self._ok("read_messages", "Dry run ejecutado. TikTok DM requiere integracion no publica.")
        return self._unsupported("read_messages", "TikTok no ofrece lectura de DMs en Open API estandar.")

    async def write_direct_message(
        self,
        token: str,
        target_id: str | None,
        message: str | None,
        dry_run: bool = False,
    ) -> ProviderResult:
        if dry_run:
            return self._ok("write_dm", "Dry run ejecutado. TikTok DM requiere integracion no publica.")
        return self._unsupported("write_dm", "TikTok no permite envio de DMs via Open API estandar.")

    @staticmethod
    def _extract_tiktok_error(payload: dict[str, Any]) -> str | None:
        error = payload.get("error")
        if isinstance(error, dict):
            description = error.get("message")
            code = error.get("code")
            log_id = error.get("log_id")
            if isinstance(description, str):
                details: list[str] = []
                if code is not None:
                    details.append(f"code={code}")
                if isinstance(log_id, str) and log_id.strip():
                    details.append(f"log_id={log_id.strip()}")
                if details:
                    return f"{description} ({', '.join(details)})"
                return description
        if isinstance(payload.get("message"), str):
            return payload.get("message")
        return None

    @staticmethod
    def _is_tiktok_success(payload: dict[str, Any]) -> bool:
        error = payload.get("error")
        if isinstance(error, dict):
            code = error.get("code")
            return code in {"ok", 0, "0"}
        code = payload.get("code")
        message = payload.get("message")
        if code in {0, "0"} and (message in {None, "", "success"} or isinstance(message, str)):
            return True
        return "access_token" in payload or isinstance(payload.get("data"), dict)

    @staticmethod
    def _safe_json(response: httpx.Response) -> dict[str, Any]:
        try:
            payload = response.json()
            if isinstance(payload, dict):
                return payload
            return {"raw": payload}
        except ValueError:
            return {"raw": response.text}
