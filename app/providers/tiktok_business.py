import json as jsonlib
from typing import Any
from urllib.parse import urlencode

import httpx

from app.config import get_settings
from app.schemas import ProviderResult

from .base import SocialProvider


class TikTokBusinessProvider(SocialProvider):
    """Provider para TikTok Business API (OAuth, videos, comentarios y reply)."""

    def __init__(self, platform) -> None:
        super().__init__(platform)
        self.settings = get_settings()

    def _build_url(self, path: str) -> str:
        base = self.settings.tiktok_biz_base_url.rstrip("/")
        clean_path = path.lstrip("/")
        return f"{base}/{clean_path}"

    async def _request(
        self,
        method: str,
        path: str,
        token: str | None = None,
        *,
        params: dict[str, Any] | None = None,
        json: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        request_headers: dict[str, str] = {}
        if token:
            request_headers["Access-Token"] = token
            request_headers["Authorization"] = f"Bearer {token}"
        if headers:
            request_headers.update(headers)

        async with httpx.AsyncClient(timeout=self.settings.request_timeout_seconds) as client:
            return await client.request(
                method,
                self._build_url(path),
                headers=request_headers,
                params=params or {},
                json=json,
            )

    @staticmethod
    def build_authorize_url(
        *,
        authorize_url: str,
        app_id: str,
        redirect_uri: str,
        state: str,
        scope: str | None = None,
    ) -> str:
        clean_authorize = authorize_url.rstrip("/")
        is_account_holder_auth = "tiktok.com/v2/auth/authorize" in clean_authorize

        if is_account_holder_auth:
            query: dict[str, str] = {
                "client_key": app_id,
                "state": state,
                "redirect_uri": redirect_uri,
                "response_type": "code",
            }
        else:
            query = {
                "app_id": app_id,
                "state": state,
                "redirect_uri": redirect_uri,
                "response_type": "code",
            }
        if scope:
            query["scope"] = scope
        return f"{clean_authorize}?{urlencode(query)}"

    async def exchange_code_for_token(
        self,
        *,
        app_id: str,
        app_secret: str,
        auth_code: str,
        redirect_uri: str,
    ) -> ProviderResult:
        payload_tt_user = {
            "client_id": app_id,
            "client_secret": app_secret,
            "grant_type": "authorization_code",
            "auth_code": auth_code,
            "redirect_uri": redirect_uri,
        }
        payload_oauth2 = {
            "app_id": app_id,
            "secret": app_secret,
            "auth_code": auth_code,
            "grant_type": "authorization_code",
        }
        try:
            response = await self._request(
                "POST",
                "/tt_user/oauth2/token/",
                headers={"Content-Type": "application/json"},
                json=payload_tt_user,
            )
        except httpx.HTTPError as exc:
            return self._error("exchange_code", f"Error de red canjeando code TikTok Business: {exc}")

        body = self._safe_json(response)
        if response.is_success and self._is_business_success(body):
            data = body.get("data", body)
            return self._ok(
                "exchange_code",
                "Code de OAuth canjeado correctamente en TikTok Business.",
                data=data if isinstance(data, dict) else {"raw": data},
            )

        # Fallback para apps que usan AuthenticationApi (/oauth2/access_token/)
        try:
            fallback = await self._request(
                "POST",
                "/oauth2/access_token/",
                headers={"Content-Type": "application/json"},
                json=payload_oauth2,
            )
        except httpx.HTTPError as exc:
            return self._error(
                "exchange_code",
                (
                    f"{self._extract_business_error(body) or 'Fallo en /tt_user/oauth2/token/.'} "
                    f"Tambien fallo fallback /oauth2/access_token/: {exc}"
                ),
                data=body,
            )

        fallback_body = self._safe_json(fallback)
        if fallback.is_success and self._is_business_success(fallback_body):
            data = fallback_body.get("data", fallback_body)
            return self._ok(
                "exchange_code",
                "Code de OAuth canjeado correctamente en TikTok Business (fallback /oauth2/access_token/).",
                data=data if isinstance(data, dict) else {"raw": data},
            )

        return self._error(
            "exchange_code",
            (
                f"{self._extract_business_error(body) or 'No se pudo canjear en /tt_user/oauth2/token/.'} "
                f"Fallback /oauth2/access_token/: "
                f"{self._extract_business_error(fallback_body) or 'sin detalle'}"
            ),
            data={
                "primary": body,
                "fallback": fallback_body,
            },
        )

    async def refresh_access_token(
        self,
        *,
        app_id: str,
        app_secret: str,
        refresh_token: str,
    ) -> ProviderResult:
        payload_tt_user = {
            "client_id": app_id,
            "client_secret": app_secret,
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
        }
        payload_oauth2 = {
            "app_id": app_id,
            "secret": app_secret,
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        }
        try:
            response = await self._request(
                "POST",
                "/tt_user/oauth2/token/",
                headers={"Content-Type": "application/json"},
                json=payload_tt_user,
            )
        except httpx.HTTPError as exc:
            return self._error("refresh_token", f"Error de red refrescando token TikTok Business: {exc}")

        body = self._safe_json(response)
        if response.is_success and self._is_business_success(body):
            data = body.get("data", body)
            return self._ok(
                "refresh_token",
                "Access token de TikTok Business refrescado correctamente.",
                data=data if isinstance(data, dict) else {"raw": data},
            )

        # Fallback para apps que usan AuthenticationApi (/oauth2/refresh_token/)
        try:
            fallback = await self._request(
                "POST",
                "/oauth2/refresh_token/",
                headers={"Content-Type": "application/json"},
                json=payload_oauth2,
            )
        except httpx.HTTPError as exc:
            return self._error(
                "refresh_token",
                (
                    f"{self._extract_business_error(body) or 'Fallo en /tt_user/oauth2/token/.'} "
                    f"Tambien fallo fallback /oauth2/refresh_token/: {exc}"
                ),
                data=body,
            )

        fallback_body = self._safe_json(fallback)
        if fallback.is_success and self._is_business_success(fallback_body):
            data = fallback_body.get("data", fallback_body)
            return self._ok(
                "refresh_token",
                "Access token de TikTok Business refrescado correctamente (fallback /oauth2/refresh_token/).",
                data=data if isinstance(data, dict) else {"raw": data},
            )

        return self._error(
            "refresh_token",
            (
                f"{self._extract_business_error(body) or 'No se pudo refrescar en /tt_user/oauth2/token/.'} "
                f"Fallback /oauth2/refresh_token/: "
                f"{self._extract_business_error(fallback_body) or 'sin detalle'}"
            ),
            data={
                "primary": body,
                "fallback": fallback_body,
            },
        )

    async def validate_token(self, token: str) -> ProviderResult:
        if not token or len(token.strip()) < 10:
            return self._error("validate_token", "Token vacio o invalido para TikTok Business.")
        return self._ok(
            "validate_token",
            "Token TikTok Business recibido. Validacion profunda ocurre en sync de videos/comentarios.",
            capabilities={
                "read_comments": True,
                "write_comment": True,
                "read_messages": False,
                "write_dm": False,
            },
        )

    async def list_videos(
        self,
        token: str,
        *,
        business_id: str,
        cursor: int = 0,
        max_count: int = 20,
    ) -> ProviderResult:
        if not business_id:
            return self._error("list_videos", "Debes enviar business_id para listar videos.")
        page_size = max(1, min(20, max_count))
        page = max(1, (max(0, cursor) // page_size) + 1)
        params = {
            "business_id": business_id,
            "filters": jsonlib.dumps({"page": page, "page_size": page_size}, separators=(",", ":")),
            "fields": jsonlib.dumps(
                [
                    "item_id",
                    "thumbnail_url",
                    "caption",
                    "likes",
                    "comments",
                    "shares",
                    "video_views",
                    "create_time",
                ],
                separators=(",", ":"),
            ),
        }
        try:
            response = await self._request(
                "GET",
                "/business/video/list/",
                token=token,
                params=params,
            )
        except httpx.HTTPError as exc:
            return self._error("list_videos", f"Error de red listando videos TikTok Business: {exc}")

        payload = self._safe_json(response)
        if response.is_success and self._is_business_success(payload):
            data = payload.get("data", payload)
            videos_raw = []
            if isinstance(data, dict):
                videos_raw = data.get("list") or data.get("videos") or data.get("items") or data.get("video_list") or []
            if not isinstance(videos_raw, list):
                videos_raw = []
            videos = [self._normalize_video_item(v) for v in videos_raw if isinstance(v, dict)]

            has_more = False
            next_cursor = cursor
            if isinstance(data, dict):
                has_more = bool(data.get("has_more"))
                next_cursor = int(data.get("cursor") or data.get("next_cursor") or cursor)
                if "page_info" in data and isinstance(data["page_info"], dict):
                    has_more = bool(data["page_info"].get("has_next_page", has_more))
            if not has_more:
                has_more = len(videos) >= page_size
            if next_cursor == cursor:
                next_cursor = cursor + len(videos)

            return self._ok(
                "list_videos",
                f"Videos TikTok Business obtenidos: {len(videos)}.",
                data={
                    "business_id": business_id,
                    "cursor": next_cursor,
                    "has_more": has_more,
                    "total": len(videos),
                },
                items=videos,
            )

        return self._error(
            "list_videos",
            self._extract_business_error(payload) or "No se pudieron listar videos en TikTok Business.",
            data=payload,
        )

    async def list_comments_for_video(
        self,
        token: str,
        *,
        business_id: str,
        video_id: str,
        cursor: int = 0,
        max_count: int = 20,
    ) -> ProviderResult:
        if not business_id:
            return self._error("read_comments", "Debes enviar business_id para listar comentarios.")
        if not video_id:
            return self._error("read_comments", "Debes enviar video_id para listar comentarios.")

        body = {
            "business_id": business_id,
            "video_id": video_id,
            "page": max(1, (max(0, cursor) // max(1, min(50, max_count))) + 1),
            "page_size": max(1, min(50, max_count)),
            "status": "ALL",
        }
        try:
            # En la coleccion oficial aparece como GET con body JSON.
            response = await self._request(
                "GET",
                "/business/comment/list/",
                token=token,
                headers={"Content-Type": "application/json"},
                json=body,
            )
        except httpx.HTTPError:
            try:
                response = await self._request(
                "POST",
                "/business/comment/list/",
                token=token,
                headers={"Content-Type": "application/json"},
                json=body,
            )
            except httpx.HTTPError as exc:
                return self._error("read_comments", f"Error de red listando comentarios TikTok Business: {exc}")

        payload = self._safe_json(response)
        if response.is_success and self._is_business_success(payload):
            data = payload.get("data", payload)
            comments_raw = []
            if isinstance(data, dict):
                comments_raw = (
                    data.get("comments")
                    or data.get("comment_list")
                    or data.get("list")
                    or data.get("items")
                    or []
                )
            if not isinstance(comments_raw, list):
                comments_raw = []
            comments = [self._normalize_comment_item(c) for c in comments_raw if isinstance(c, dict)]

            has_more = False
            next_cursor = cursor
            if isinstance(data, dict):
                has_more = bool(data.get("has_more"))
                next_cursor = int(data.get("cursor") or data.get("next_cursor") or cursor)
                if "page_info" in data and isinstance(data["page_info"], dict):
                    has_more = bool(data["page_info"].get("has_next_page", has_more))

            return self._ok(
                "read_comments",
                f"Comentarios TikTok Business leidos para {video_id}: {len(comments)}.",
                data={
                    "business_id": business_id,
                    "video_id": video_id,
                    "cursor": next_cursor,
                    "has_more": has_more,
                    "total": len(comments),
                },
                items=comments,
            )

        return self._error(
            "read_comments",
            self._extract_business_error(payload) or f"No se pudieron leer comentarios de {video_id}.",
            data=payload,
        )

    async def reply_comment(
        self,
        token: str,
        *,
        business_id: str,
        video_id: str,
        comment_id: str,
        text: str,
    ) -> ProviderResult:
        if not business_id:
            return self._error("write_comment", "Debes enviar business_id para responder comentarios.")
        if not video_id:
            return self._error("write_comment", "Debes enviar video_id para responder comentarios.")
        if not comment_id:
            return self._error("write_comment", "Debes enviar comment_id para responder comentarios.")
        if not text.strip():
            return self._error("write_comment", "Debes enviar texto para responder el comentario.")

        body = {
            "business_id": business_id,
            "video_id": video_id,
            "comment_id": comment_id,
            "text": text.strip(),
        }
        try:
            response = await self._request(
                "POST",
                "/business/comment/reply/create/",
                token=token,
                headers={"Content-Type": "application/json"},
                json=body,
            )
        except httpx.HTTPError as exc:
            return self._error("write_comment", f"Error de red respondiendo comentario TikTok Business: {exc}")

        payload = self._safe_json(response)
        if response.is_success and self._is_business_success(payload):
            return self._ok(
                "write_comment",
                "Respuesta enviada al comentario en TikTok Business.",
                data=payload if isinstance(payload, dict) else {"raw": payload},
            )

        return self._error(
            "write_comment",
            self._extract_business_error(payload) or "No se pudo responder el comentario en TikTok Business.",
            data=payload,
        )

    async def list_replies_for_comment(
        self,
        token: str,
        *,
        business_id: str,
        video_id: str,
        comment_id: str,
        cursor: int = 0,
        max_count: int = 20,
    ) -> ProviderResult:
        if not business_id:
            return self._error("read_comment_replies", "Debes enviar business_id para listar replies.")
        if not video_id:
            return self._error("read_comment_replies", "Debes enviar video_id para listar replies.")
        if not comment_id:
            return self._error("read_comment_replies", "Debes enviar comment_id para listar replies.")

        page_size = max(1, min(50, max_count))
        params = {
            "business_id": business_id,
            "video_id": video_id,
            "comment_id": comment_id,
            "page": max(1, (max(0, cursor) // page_size) + 1),
            "page_size": page_size,
            "status": "ALL",
        }
        try:
            response = await self._request(
                "GET",
                "/business/comment/reply/list/",
                token=token,
                params=params,
            )
        except httpx.HTTPError as exc:
            return self._error("read_comment_replies", f"Error de red listando replies TikTok Business: {exc}")

        payload = self._safe_json(response)
        if response.is_success and self._is_business_success(payload):
            data = payload.get("data", payload)
            replies_raw = []
            if isinstance(data, dict):
                replies_raw = (
                    data.get("comments")
                    or data.get("reply_list")
                    or data.get("list")
                    or data.get("items")
                    or []
                )
            if not isinstance(replies_raw, list):
                replies_raw = []

            replies: list[dict[str, Any]] = []
            for raw in replies_raw:
                if not isinstance(raw, dict):
                    continue
                reply_id = raw.get("comment_id") or raw.get("id") or raw.get("cid")
                text = raw.get("text") or raw.get("comment_text") or raw.get("content") or ""
                replies.append(
                    {
                        **raw,
                        "id": str(reply_id).strip() if reply_id is not None else "",
                        "text": text,
                        "status": raw.get("status"),
                        "parent_comment_id": raw.get("parent_comment_id"),
                    }
                )

            has_more = False
            next_cursor = cursor
            if isinstance(data, dict):
                has_more = bool(data.get("has_more"))
                next_cursor = int(data.get("cursor") or data.get("next_cursor") or cursor)
                if "page_info" in data and isinstance(data["page_info"], dict):
                    has_more = bool(data["page_info"].get("has_next_page", has_more))
            if not has_more:
                has_more = len(replies) >= page_size
            if next_cursor == cursor:
                next_cursor = cursor + len(replies)

            return self._ok(
                "read_comment_replies",
                f"Replies TikTok Business leidos para comment_id={comment_id}: {len(replies)}.",
                data={
                    "business_id": business_id,
                    "video_id": video_id,
                    "comment_id": comment_id,
                    "cursor": next_cursor,
                    "has_more": has_more,
                    "total": len(replies),
                },
                items=replies,
            )

        return self._error(
            "read_comment_replies",
            self._extract_business_error(payload) or "No se pudieron listar replies en TikTok Business.",
            data=payload,
        )

    @staticmethod
    def _extract_business_error(payload: dict[str, Any]) -> str | None:
        code = payload.get("code")
        message = payload.get("message")
        request_id = payload.get("request_id") or payload.get("log_id")

        if isinstance(message, str) and message.strip():
            details: list[str] = []
            if code is not None:
                details.append(f"code={code}")
            if isinstance(request_id, str) and request_id.strip():
                details.append(f"request_id={request_id.strip()}")
            if details:
                return f"{message.strip()} ({', '.join(details)})"
            return message.strip()

        error = payload.get("error")
        if isinstance(error, dict):
            err_msg = error.get("message")
            err_code = error.get("code")
            if isinstance(err_msg, str):
                if err_code is None:
                    return err_msg
                return f"{err_msg} (code={err_code})"
        return None

    @staticmethod
    def _is_business_success(payload: dict[str, Any]) -> bool:
        code = payload.get("code")
        if code in {0, "0", "OK", "ok", "success"}:
            return True
        message = payload.get("message")
        if isinstance(message, str) and message.strip().lower() in {"ok", "success"}:
            return True
        if isinstance(payload.get("data"), dict) and payload.get("message") in {None, ""}:
            return True
        return False

    @staticmethod
    def _normalize_video_item(video: dict[str, Any]) -> dict[str, Any]:
        item_id = video.get("id") or video.get("item_id")
        title = video.get("title") or video.get("caption") or video.get("video_description")
        return {
            **video,
            "id": str(item_id).strip() if item_id is not None else "",
            "title": title,
            "video_description": video.get("video_description") or video.get("caption") or title,
            "comment_count": video.get("comment_count", video.get("comments", 0)),
            "like_count": video.get("like_count", video.get("likes", 0)),
            "view_count": video.get("view_count", video.get("video_views", 0)),
            "cover_image_url": video.get("cover_image_url") or video.get("thumbnail_url"),
            "share_url": video.get("share_url"),
        }

    @staticmethod
    def _normalize_comment_item(comment: dict[str, Any]) -> dict[str, Any]:
        user = comment.get("user")
        username = None
        author_id = None
        avatar = None
        if isinstance(user, dict):
            username = user.get("username") or user.get("display_name") or user.get("nickname")
            author_id = user.get("id") or user.get("uid")
            avatar = user.get("avatar_url")
        text = comment.get("text") or comment.get("comment_text") or comment.get("content") or ""
        return {
            **comment,
            "id": comment.get("id") or comment.get("comment_id") or comment.get("cid"),
            "text": text,
            "author_name": comment.get("author_name") or username,
            "author_id": comment.get("author_id") or author_id,
            "author_avatar_url": comment.get("author_avatar_url") or avatar,
        }

    @staticmethod
    def _safe_json(response: httpx.Response) -> dict[str, Any]:
        try:
            payload = response.json()
            if isinstance(payload, dict):
                return payload
            return {"raw": payload}
        except ValueError:
            return {"raw": response.text}
