from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    app_name: str = "RedContact Social Account Manager"
    environment: Literal["dev", "test", "prod"] = "dev"
    database_url: str = Field(default="sqlite:///./data/redcontact.db")
    database_config_enabled: bool = True
    database_config_file: str = "config/database.json"
    token_encryption_secret: str = "change-this-secret-before-prod"
    request_timeout_seconds: int = 20
    simulation_mode: bool = False
    cors_origins: str = "*"
    default_test_message: str = "Mensaje de prueba desde RedContact"
    default_comment_reply: str = "Respuesta de prueba desde RedContact"
    tiktok_biz_base_url: str = "https://business-api.tiktok.com/open_api/v1.3"
    tiktok_biz_authorize_url: str = "https://www.tiktok.com/v2/auth/authorize/"
    tiktok_biz_scope: str = (
        "user.info.basic,biz.creator.info,biz.creator.insights,video.list,tto.campaign.link,"
        "user.info.username,user.info.stats,user.info.profile,user.account.type,user.insights,"
        "video.insights,comment.list,comment.list.manage,video.publish,video.upload,biz.spark.auth,"
        "discovery.search.words,biz.brand.insights,biz.ads.recommend"
    )
    tiktok_biz_app_id: str = ""
    tiktok_biz_app_secret: str = ""
    tiktok_biz_redirect_uri: str = ""

    @property
    def cors_origins_list(self) -> list[str]:
        raw = (self.cors_origins or "").strip()
        if raw == "*" or not raw:
            return ["*"]
        return [origin.strip() for origin in raw.split(",") if origin.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
