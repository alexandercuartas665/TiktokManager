from datetime import datetime, timezone
from uuid import uuid4

from app.schemas import ProviderResult

from .base import SocialProvider


class SimulatedProvider(SocialProvider):
    """Provider de simulacion para demos y pruebas internas."""

    async def validate_token(self, token: str) -> ProviderResult:
        if len(token) < 10 or "invalid" in token.lower():
            return self._error(
                "validate_token",
                "Token rechazado por el simulador. Usa uno mas largo o sin la palabra 'invalid'.",
            )

        return self._ok(
            "validate_token",
            "Token valido en modo simulacion.",
            capabilities={
                "read_comments": True,
                "write_comment": True,
                "read_messages": True,
                "write_dm": True,
            },
            data={"simulated_user_id": f"{self.platform.value}-{uuid4().hex[:8]}"},
        )

    async def read_comments(self, token: str, target_id: str | None, dry_run: bool = False) -> ProviderResult:
        if dry_run:
            return self._ok("read_comments", "Dry run de lectura de comentarios ejecutado.")

        return self._ok(
            "read_comments",
            "Lectura simulada de comentarios ejecutada.",
            items=[
                {
                    "id": uuid4().hex[:10],
                    "author": "cliente_demo",
                    "text": "Hola, tienen disponibilidad para hoy?",
                    "target_id": target_id or "demo-target",
                    "created_at": datetime.now(timezone.utc).isoformat(),
                }
            ],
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
        if not target_id and not dry_run:
            return self._error("write_comment", "Debes indicar target_id para responder comentario.")

        if dry_run:
            return self._ok("write_comment", "Dry run de respuesta a comentario ejecutado.")

        return self._ok(
            "write_comment",
            "Respuesta simulada enviada al comentario.",
            data={
                "comment_id": uuid4().hex[:12],
                "target_id": target_id,
                "message": message,
            },
        )

    async def read_messages(self, token: str, target_id: str | None, dry_run: bool = False) -> ProviderResult:
        if dry_run:
            return self._ok("read_messages", "Dry run de lectura de mensajes directos ejecutado.")

        return self._ok(
            "read_messages",
            "Lectura simulada de mensajes directos ejecutada.",
            items=[
                {
                    "contact_id": target_id or "contacto-demo-001",
                    "author": "contacto_demo",
                    "text": "Necesito una cotizacion para 10 unidades.",
                    "created_at": datetime.now(timezone.utc).isoformat(),
                }
            ],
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
        if not target_id and not dry_run:
            return self._error("write_dm", "Debes indicar target_id para enviar DM.")

        if dry_run:
            return self._ok("write_dm", "Dry run de envio de DM ejecutado.")

        return self._ok(
            "write_dm",
            "Mensaje directo simulado enviado.",
            data={
                "dm_id": uuid4().hex[:12],
                "contact_id": target_id,
                "message": message,
            },
        )

