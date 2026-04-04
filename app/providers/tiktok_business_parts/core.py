"""Core HTTP and normalization helpers for TikTok Business provider."""

import json as jsonlib
from typing import Any

import httpx

from app.config import get_settings

from ..base import SocialProvider


class TikTokBusinessCore(SocialProvider):
    """Base behaviors reused by TikTok Business auth and content mixins."""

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

    @staticmethod
    def _to_filters(page: int, page_size: int) -> str:
        return jsonlib.dumps({"page": page, "page_size": page_size}, separators=(",", ":"))

