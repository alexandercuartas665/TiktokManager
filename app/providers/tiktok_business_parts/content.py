"""Video and comment operations for TikTok Business provider."""

import json as jsonlib
from typing import Any

import httpx

from app.schemas import ProviderResult


class TikTokBusinessContentMixin:
    """Handles list videos/comments and write/read replies."""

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

