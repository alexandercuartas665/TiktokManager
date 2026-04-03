from app.schemas import PlatformEnum

from .base import SocialProvider
from .meta import MetaProvider
from .simulated import SimulatedProvider
from .tiktok import TikTokProvider
from .tiktok_business import TikTokBusinessProvider
from .youtube import YouTubeProvider


class ProviderFactory:
    @staticmethod
    def get_provider(platform: PlatformEnum, *, simulation_mode: bool) -> SocialProvider:
        if simulation_mode:
            return SimulatedProvider(platform)

        if platform in {PlatformEnum.instagram, PlatformEnum.facebook}:
            return MetaProvider(platform)
        if platform == PlatformEnum.youtube:
            return YouTubeProvider(platform)
        if platform == PlatformEnum.tiktok:
            return TikTokProvider(platform)
        if platform == PlatformEnum.tiktok_business:
            return TikTokBusinessProvider(platform)

        return SimulatedProvider(platform)
