"""TikTok Business provider composed from focused mixins."""

from .tiktok_business_parts import (
    TikTokBusinessAuthMixin,
    TikTokBusinessContentMixin,
    TikTokBusinessCore,
)


class TikTokBusinessProvider(TikTokBusinessAuthMixin, TikTokBusinessContentMixin, TikTokBusinessCore):
    """Provider para TikTok Business API (OAuth, videos, comentarios y reply)."""

    pass

