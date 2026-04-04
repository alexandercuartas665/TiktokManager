from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_session, init_db
from app.schemas import (
    AccountResponse,
    AccountUpsertRequest,
    ActionRequest,
    DashboardMetricsResponse,
    InboxItemResponse,
    InboxSendMessageRequest,
    InboxScrapeRequest,
    LeadResponse,
    MessageLogResponse,
    PlatformEnum,
    ProviderResult,
    TikTokBusinessAuthUrlRequest,
    TikTokBusinessAuthUrlResponse,
    TikTokBusinessExchangeCodeRequest,
    TikTokBusinessInboxSyncRequest,
    TikTokBusinessRefreshTokenRequest,
    TikTokBusinessReplyRequest,
    TikTokBusinessVideoSyncRequest,
    TikTokAuthUrlRequest,
    TikTokAuthUrlResponse,
    TikTokExchangeCodeRequest,
    TikTokInboxSyncRequest,
    TikTokRefreshTokenRequest,
    TikTokVideoSyncRequest,
    VideoItemResponse,
)
from app.services.crm_service import add_lead_from_inbox_item, list_leads, list_message_logs_for_inbox_item
from app.services.dashboard_service import get_dashboard_metrics
from app.services.account_service import (
    build_tiktok_business_auth_url,
    build_tiktok_auth_url,
    exchange_tiktok_business_code,
    exchange_tiktok_code,
    get_account_or_404,
    list_accounts,
    refresh_tiktok_business_token,
    refresh_tiktok_token,
    run_action,
    to_account_response,
    upsert_account,
)
from app.services.inbox_service import (
    list_inbox_items,
    reply_tiktok_business_inbox_comment,
    send_message_from_inbox_item,
    scrape_tiktok_comments_from_inbox_item,
    sync_tiktok_business_comments_to_inbox,
    sync_tiktok_comments_to_inbox,
)
from app.services.video_service import list_videos, sync_tiktok_business_videos, sync_tiktok_videos

settings = get_settings()


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    yield


app = FastAPI(title=settings.app_name, lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/api/health")
def health() -> dict[str, str | bool]:
    return {
        "app": settings.app_name,
        "environment": settings.environment,
        "simulation_mode": settings.simulation_mode,
        "status": "ok",
    }


@app.get("/api/dashboard/metrics", response_model=DashboardMetricsResponse)
def api_dashboard_metrics(db: Session = Depends(get_session)) -> DashboardMetricsResponse:
    return get_dashboard_metrics(db)


@app.get("/api/accounts", response_model=list[AccountResponse])
def api_list_accounts(db: Session = Depends(get_session)) -> list[AccountResponse]:
    return list_accounts(db)


@app.get("/api/accounts/{platform}", response_model=AccountResponse)
def api_get_account(platform: PlatformEnum, db: Session = Depends(get_session)) -> AccountResponse:
    account = get_account_or_404(db, platform)
    return to_account_response(account)


@app.put("/api/accounts/{platform}", response_model=AccountResponse)
def api_upsert_account(
    platform: PlatformEnum,
    payload: AccountUpsertRequest,
    db: Session = Depends(get_session),
) -> AccountResponse:
    return upsert_account(db, platform, payload)


@app.post("/api/accounts/{platform}/test-token", response_model=ProviderResult)
async def api_test_token(
    platform: PlatformEnum,
    payload: ActionRequest,
    db: Session = Depends(get_session),
) -> ProviderResult:
    return await run_action(db, platform, "validate_token", payload)


@app.post("/api/accounts/{platform}/test-read-comments", response_model=ProviderResult)
async def api_test_read_comments(
    platform: PlatformEnum,
    payload: ActionRequest,
    db: Session = Depends(get_session),
) -> ProviderResult:
    return await run_action(db, platform, "read_comments", payload)


@app.post("/api/accounts/{platform}/test-write-comment", response_model=ProviderResult)
async def api_test_write_comment(
    platform: PlatformEnum,
    payload: ActionRequest,
    db: Session = Depends(get_session),
) -> ProviderResult:
    return await run_action(db, platform, "write_comment", payload)


@app.post("/api/accounts/{platform}/test-read-messages", response_model=ProviderResult)
async def api_test_read_messages(
    platform: PlatformEnum,
    payload: ActionRequest,
    db: Session = Depends(get_session),
) -> ProviderResult:
    return await run_action(db, platform, "read_messages", payload)


@app.post("/api/accounts/{platform}/test-write-dm", response_model=ProviderResult)
async def api_test_write_dm(
    platform: PlatformEnum,
    payload: ActionRequest,
    db: Session = Depends(get_session),
) -> ProviderResult:
    return await run_action(db, platform, "write_dm", payload)


@app.post("/api/accounts/tiktok/oauth/auth-url", response_model=TikTokAuthUrlResponse)
def api_tiktok_auth_url(
    payload: TikTokAuthUrlRequest,
    db: Session = Depends(get_session),
) -> TikTokAuthUrlResponse:
    return build_tiktok_auth_url(db, payload)


@app.post("/api/accounts/tiktok/oauth/exchange-code", response_model=ProviderResult)
async def api_tiktok_exchange_code(
    payload: TikTokExchangeCodeRequest,
    db: Session = Depends(get_session),
) -> ProviderResult:
    return await exchange_tiktok_code(db, payload)


@app.post("/api/accounts/tiktok/oauth/refresh", response_model=ProviderResult)
async def api_tiktok_refresh_token(
    payload: TikTokRefreshTokenRequest,
    db: Session = Depends(get_session),
) -> ProviderResult:
    return await refresh_tiktok_token(db, payload)


@app.post("/api/accounts/tiktok-business/oauth/auth-url", response_model=TikTokBusinessAuthUrlResponse)
def api_tiktok_business_auth_url(
    payload: TikTokBusinessAuthUrlRequest,
    db: Session = Depends(get_session),
) -> TikTokBusinessAuthUrlResponse:
    return build_tiktok_business_auth_url(db, payload)


@app.post("/api/accounts/tiktok-business/oauth/exchange-code", response_model=ProviderResult)
async def api_tiktok_business_exchange_code(
    payload: TikTokBusinessExchangeCodeRequest,
    db: Session = Depends(get_session),
) -> ProviderResult:
    return await exchange_tiktok_business_code(db, payload)


@app.post("/api/accounts/tiktok-business/oauth/refresh", response_model=ProviderResult)
async def api_tiktok_business_refresh_token(
    payload: TikTokBusinessRefreshTokenRequest,
    db: Session = Depends(get_session),
) -> ProviderResult:
    return await refresh_tiktok_business_token(db, payload)


@app.get("/api/inbox", response_model=list[InboxItemResponse])
def api_list_inbox(
    platform: PlatformEnum | None = Query(default=None),
    limit: int = Query(default=200, ge=1, le=1000),
    db: Session = Depends(get_session),
) -> list[InboxItemResponse]:
    return list_inbox_items(db, platform=platform, limit=limit)


@app.post("/api/inbox/sync/tiktok", response_model=ProviderResult)
async def api_sync_tiktok_inbox(
    payload: TikTokInboxSyncRequest,
    db: Session = Depends(get_session),
) -> ProviderResult:
    return await sync_tiktok_comments_to_inbox(db, payload)


@app.post("/api/inbox/sync/tiktok-business", response_model=ProviderResult)
async def api_sync_tiktok_business_inbox(
    payload: TikTokBusinessInboxSyncRequest,
    db: Session = Depends(get_session),
) -> ProviderResult:
    return await sync_tiktok_business_comments_to_inbox(db, payload)


@app.post("/api/inbox/{item_id}/scrape-comments", response_model=ProviderResult)
async def api_scrape_inbox_item_comments(
    item_id: int,
    payload: InboxScrapeRequest,
    db: Session = Depends(get_session),
) -> ProviderResult:
    return await scrape_tiktok_comments_from_inbox_item(db, item_id=item_id, payload=payload)


@app.post("/api/inbox/{item_id}/reply/tiktok-business", response_model=ProviderResult)
async def api_reply_tiktok_business_comment(
    item_id: int,
    payload: TikTokBusinessReplyRequest,
    db: Session = Depends(get_session),
) -> ProviderResult:
    return await reply_tiktok_business_inbox_comment(db, item_id=item_id, payload=payload)


@app.get("/api/inbox/{item_id}/messages", response_model=list[MessageLogResponse])
def api_list_inbox_messages(
    item_id: int,
    limit: int = Query(default=300, ge=1, le=2000),
    db: Session = Depends(get_session),
) -> list[MessageLogResponse]:
    return list_message_logs_for_inbox_item(db, inbox_item_id=item_id, limit=limit)


@app.post("/api/inbox/{item_id}/messages/send", response_model=ProviderResult)
async def api_send_message_from_inbox(
    item_id: int,
    payload: InboxSendMessageRequest,
    db: Session = Depends(get_session),
) -> ProviderResult:
    return await send_message_from_inbox_item(db, item_id=item_id, payload=payload)


@app.get("/api/leads", response_model=list[LeadResponse])
def api_list_leads(
    limit: int = Query(default=500, ge=1, le=2000),
    db: Session = Depends(get_session),
) -> list[LeadResponse]:
    return list_leads(db, limit=limit)


@app.post("/api/leads/from-inbox/{item_id}", response_model=LeadResponse)
def api_add_lead_from_inbox(
    item_id: int,
    db: Session = Depends(get_session),
) -> LeadResponse:
    return add_lead_from_inbox_item(db, inbox_item_id=item_id)


@app.get("/api/videos", response_model=list[VideoItemResponse])
def api_list_videos(
    platform: PlatformEnum | None = Query(default=None),
    limit: int = Query(default=200, ge=1, le=1000),
    db: Session = Depends(get_session),
) -> list[VideoItemResponse]:
    return list_videos(db, platform=platform, limit=limit)


@app.post("/api/videos/sync/tiktok", response_model=ProviderResult)
async def api_sync_tiktok_videos(
    payload: TikTokVideoSyncRequest,
    db: Session = Depends(get_session),
) -> ProviderResult:
    return await sync_tiktok_videos(db, payload)


@app.post("/api/videos/sync/tiktok-business", response_model=ProviderResult)
async def api_sync_tiktok_business_videos(
    payload: TikTokBusinessVideoSyncRequest,
    db: Session = Depends(get_session),
) -> ProviderResult:
    return await sync_tiktok_business_videos(db, payload)


@app.get("/")
def prototype_page():
    prototype_path = Path(__file__).resolve().parents[1] / "Documentacion" / "prototipo.html"
    if prototype_path.exists():
        return FileResponse(prototype_path)
    return {
        "app": settings.app_name,
        "status": "ok",
        "ui": "Documentacion/prototipo.html no existe en esta version.",
    }
