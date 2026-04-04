from datetime import datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator


class PlatformEnum(str, Enum):
    tiktok = "tiktok"
    tiktok_business = "tiktok-business"
    instagram = "instagram"
    facebook = "facebook"
    youtube = "youtube"


class AccountUpsertRequest(BaseModel):
    name: str | None = Field(default=None, max_length=120)
    token: str | None = Field(default=None, min_length=8)
    refresh_token: str | None = Field(default=None, min_length=8)
    client_key: str | None = Field(default=None, max_length=255)
    client_secret: str | None = Field(default=None, min_length=8, max_length=255)
    business_id: str | None = Field(default=None, max_length=255)
    oauth_scope: str | None = Field(default=None, max_length=1000)
    oauth_redirect_uri: str | None = Field(default=None, max_length=2000)
    test_comment_target: str | None = Field(default=None, max_length=255)
    test_dm_target: str | None = Field(default=None, max_length=255)
    enabled: bool = True


class AccountResponse(BaseModel):
    id: int
    platform: PlatformEnum
    name: str
    token_masked: str
    refresh_token_masked: str | None
    client_key: str | None
    has_client_secret: bool = False
    business_id: str | None
    oauth_scope: str | None
    oauth_redirect_uri: str | None
    token_expires_at: datetime | None
    test_comment_target: str | None
    test_dm_target: str | None
    enabled: bool
    last_status: str
    last_status_detail: str | None
    last_tested_at: datetime | None
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class ActionRequest(BaseModel):
    target_id: str | None = Field(default=None, max_length=255)
    message: str | None = Field(default=None, max_length=2000)
    dry_run: bool = False


class ProviderResult(BaseModel):
    success: bool
    platform: PlatformEnum
    action: str
    message: str
    capabilities: dict[str, bool] = Field(default_factory=dict)
    data: dict[str, Any] = Field(default_factory=dict)
    items: list[dict[str, Any]] = Field(default_factory=list)


class DashboardMetricsResponse(BaseModel):
    total_comments: int
    total_direct_messages: int
    total_leads: int
    total_outbound_messages: int
    total_outbound_confirmed: int
    outbound_confirmation_rate: float


class TikTokAuthUrlRequest(BaseModel):
    client_key: str | None = Field(default=None, max_length=255)
    client_secret: str | None = Field(default=None, min_length=8, max_length=255)
    redirect_uri: str | None = Field(default=None, min_length=8, max_length=2000)
    scope: str = Field(default="user.info.basic,video.list", min_length=4, max_length=255)
    state: str | None = Field(default=None, max_length=255)


class TikTokAuthUrlResponse(BaseModel):
    auth_url: str
    state: str


class TikTokExchangeCodeRequest(BaseModel):
    code: str = Field(min_length=5, max_length=2000)
    redirect_uri: str | None = Field(default=None, min_length=8, max_length=2000)
    client_key: str | None = Field(default=None, max_length=255)
    client_secret: str | None = Field(default=None, min_length=8, max_length=255)
    state: str | None = Field(default=None, max_length=255)
    code_verifier: str | None = Field(default=None, min_length=43, max_length=128)


class TikTokRefreshTokenRequest(BaseModel):
    refresh_token: str | None = Field(default=None, min_length=8, max_length=2000)
    client_key: str | None = Field(default=None, max_length=255)
    client_secret: str | None = Field(default=None, min_length=8, max_length=255)


class TikTokBusinessAuthUrlRequest(BaseModel):
    app_id: str | None = Field(default=None, max_length=255)
    app_secret: str | None = Field(default=None, min_length=8, max_length=255)
    redirect_uri: str | None = Field(default=None, min_length=8, max_length=2000)
    scope: str | None = Field(default=None, min_length=4, max_length=1000)
    state: str | None = Field(default=None, max_length=255)
    business_id: str | None = Field(default=None, max_length=255)


class TikTokBusinessAuthUrlResponse(BaseModel):
    auth_url: str
    state: str


class TikTokBusinessExchangeCodeRequest(BaseModel):
    auth_code: str | None = Field(default=None, min_length=5, max_length=2000)
    code: str | None = Field(default=None, min_length=5, max_length=2000)
    redirect_uri: str | None = Field(default=None, min_length=8, max_length=2000)
    app_id: str | None = Field(default=None, max_length=255)
    app_secret: str | None = Field(default=None, min_length=8, max_length=255)
    state: str | None = Field(default=None, max_length=255)
    business_id: str | None = Field(default=None, max_length=255)

    @model_validator(mode="after")
    def validate_code_present(self):
        if not (self.auth_code or self.code):
            raise ValueError("Debes enviar auth_code o code.")
        return self


class TikTokBusinessRefreshTokenRequest(BaseModel):
    refresh_token: str | None = Field(default=None, min_length=8, max_length=2000)
    app_id: str | None = Field(default=None, max_length=255)
    app_secret: str | None = Field(default=None, min_length=8, max_length=255)


class InboxItemResponse(BaseModel):
    id: int
    platform: PlatformEnum
    item_type: str
    external_id: str
    thread_id: str | None
    author_id: str | None
    author_name: str | None
    author_avatar_url: str | None
    video_url: str | None = None
    video_title: str | None = None
    text: str
    source_created_at: datetime | None
    unread: bool
    received_at: datetime
    updated_at: datetime
    debug_trace: list[str] = Field(default_factory=list)

    model_config = ConfigDict(from_attributes=True)


class MessageLogResponse(BaseModel):
    id: int
    inbox_item_id: int | None
    platform: PlatformEnum
    direction: str
    item_type: str
    external_id: str | None
    thread_id: str | None
    author_id: str | None
    author_name: str | None
    text: str
    delivery_status: str
    provider_code: str | None
    provider_request_id: str | None
    debug_trace: list[str] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class InboxSendMessageRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)


class TikTokInboxSyncRequest(BaseModel):
    max_videos: int = Field(default=20, ge=1, le=100)
    comments_per_video: int = Field(default=20, ge=1, le=100)


class TikTokBusinessInboxSyncRequest(BaseModel):
    max_videos: int = Field(default=20, ge=1, le=100)
    comments_per_video: int = Field(default=20, ge=1, le=100)
    business_id: str | None = Field(default=None, max_length=255)


class InboxScrapeRequest(BaseModel):
    max_comments: int = Field(default=20, ge=1, le=100)


class VideoItemResponse(BaseModel):
    id: int
    platform: PlatformEnum
    external_id: str
    title: str | None
    description: str | None
    share_url: str | None
    embed_link: str | None
    cover_image_url: str | None
    source_created_at: datetime | None
    comment_count: int
    like_count: int
    view_count: int
    synced_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class LeadResponse(BaseModel):
    id: int
    platform: PlatformEnum
    source_inbox_item_id: int | None
    source_external_id: str
    source_thread_id: str | None
    author_id: str | None
    author_name: str | None
    status: str
    estimated_value: str | None
    notes: str | None
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class TikTokVideoSyncRequest(BaseModel):
    max_videos: int = Field(default=20, ge=1, le=100)


class TikTokBusinessVideoSyncRequest(BaseModel):
    max_videos: int = Field(default=20, ge=1, le=100)
    business_id: str | None = Field(default=None, max_length=255)


class TikTokBusinessReplyRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    video_id: str | None = Field(default=None, max_length=255)
    comment_id: str | None = Field(default=None, max_length=255)
    business_id: str | None = Field(default=None, max_length=255)
