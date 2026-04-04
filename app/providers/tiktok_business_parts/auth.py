"""OAuth and token validation methods for TikTok Business provider."""

from urllib.parse import urlencode

import httpx

from app.schemas import ProviderResult


class TikTokBusinessAuthMixin:
    """Handles authorize URL, code exchange, refresh and lightweight validation."""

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

