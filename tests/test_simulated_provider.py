import pytest

from app.providers.simulated import SimulatedProvider
from app.schemas import PlatformEnum


@pytest.mark.asyncio
async def test_simulated_provider_token_validation_success() -> None:
    provider = SimulatedProvider(PlatformEnum.instagram)
    result = await provider.validate_token("valid-token-12345")
    assert result.success is True
    assert result.capabilities.get("read_comments") is True


@pytest.mark.asyncio
async def test_simulated_provider_token_validation_error() -> None:
    provider = SimulatedProvider(PlatformEnum.facebook)
    result = await provider.validate_token("invalid")
    assert result.success is False
    assert "rechazado" in result.message.lower()

