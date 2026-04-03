from abc import ABC, abstractmethod

from app.schemas import PlatformEnum, ProviderResult


class SocialProvider(ABC):
    def __init__(self, platform: PlatformEnum) -> None:
        self.platform = platform

    @abstractmethod
    async def validate_token(self, token: str) -> ProviderResult:
        raise NotImplementedError

    async def read_comments(self, token: str, target_id: str | None, dry_run: bool = False) -> ProviderResult:
        return self._unsupported("read_comments", "Esta red no soporta lectura de comentarios por API.")

    async def write_comment(
        self,
        token: str,
        target_id: str | None,
        message: str | None,
        dry_run: bool = False,
    ) -> ProviderResult:
        return self._unsupported("write_comment", "Esta red no soporta respuesta a comentarios por API.")

    async def read_messages(self, token: str, target_id: str | None, dry_run: bool = False) -> ProviderResult:
        return self._unsupported("read_messages", "Esta red no soporta lectura de mensajes directos por API.")

    async def write_direct_message(
        self,
        token: str,
        target_id: str | None,
        message: str | None,
        dry_run: bool = False,
    ) -> ProviderResult:
        return self._unsupported("write_dm", "Esta red no soporta envio de mensajes directos por API.")

    def _unsupported(self, action: str, message: str) -> ProviderResult:
        return ProviderResult(
            success=False,
            platform=self.platform,
            action=action,
            message=message,
        )

    def _ok(
        self,
        action: str,
        message: str,
        *,
        capabilities: dict[str, bool] | None = None,
        data: dict | None = None,
        items: list[dict] | None = None,
    ) -> ProviderResult:
        return ProviderResult(
            success=True,
            platform=self.platform,
            action=action,
            message=message,
            capabilities=capabilities or {},
            data=data or {},
            items=items or [],
        )

    def _error(self, action: str, message: str, *, data: dict | None = None) -> ProviderResult:
        return ProviderResult(
            success=False,
            platform=self.platform,
            action=action,
            message=message,
            data=data or {},
        )

