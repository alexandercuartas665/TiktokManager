import os
from pathlib import Path

from fastapi.testclient import TestClient

os.environ["SIMULATION_MODE"] = "true"
os.environ["TOKEN_ENCRYPTION_SECRET"] = "test-secret"
os.environ["DATABASE_URL"] = "sqlite:///./data/test-api.db"

from app.config import get_settings  # noqa: E402

get_settings.cache_clear()

from app.main import app  # noqa: E402


def test_api_account_flow() -> None:
    db_file = Path("data/test-api.db")
    if db_file.exists():
        db_file.unlink()

    with TestClient(app) as client:
        health = client.get("/api/health")
        assert health.status_code == 200
        assert health.json()["status"] == "ok"

        upsert = client.put(
            "/api/accounts/facebook",
            json={"name": "Cuenta Facebook", "token": "token-demo-123456789"},
        )
        assert upsert.status_code == 200
        assert upsert.json()["platform"] == "facebook"

        validate = client.post("/api/accounts/facebook/test-token", json={"dry_run": False})
        assert validate.status_code == 200
        assert validate.json()["success"] is True

        tiktok_auth_url = client.post(
            "/api/accounts/tiktok/oauth/auth-url",
            json={
                "client_key": "demo-client-key",
                "client_secret": "demo-client-secret-12345",
                "redirect_uri": "http://localhost:8000/",
            },
        )
        assert tiktok_auth_url.status_code == 200
        tiktok_auth_data = tiktok_auth_url.json()
        assert "tiktok.com" in tiktok_auth_data["auth_url"]
        assert "code_challenge=" in tiktok_auth_data["auth_url"]

        tiktok_exchange = client.post(
            "/api/accounts/tiktok/oauth/exchange-code",
            json={
                "code": "sandbox-code-001",
                "redirect_uri": "http://localhost:8000/",
                "client_key": "demo-client-key",
                "client_secret": "demo-client-secret-12345",
                "state": tiktok_auth_data["state"],
            },
        )
        assert tiktok_exchange.status_code == 200
        assert tiktok_exchange.json()["success"] is True

        sync_inbox = client.post(
            "/api/inbox/sync/tiktok",
            json={"max_videos": 5, "comments_per_video": 5},
        )
        assert sync_inbox.status_code == 200
        assert sync_inbox.json()["success"] is True

        sync_videos = client.post(
            "/api/videos/sync/tiktok",
            json={"max_videos": 5},
        )
        assert sync_videos.status_code == 200
        assert sync_videos.json()["success"] is True

        videos = client.get("/api/videos?platform=tiktok")
        assert videos.status_code == 200
        assert len(videos.json()) >= 1
        assert "external_id" in videos.json()[0]

        inbox = client.get("/api/inbox?platform=tiktok")
        assert inbox.status_code == 200
        assert len(inbox.json()) >= 1
        first_item = inbox.json()[0]
        assert isinstance(first_item.get("debug_trace"), list)
        assert len(first_item.get("debug_trace")) >= 1
        assert first_item.get("video_url")

        upsert_biz = client.put(
            "/api/accounts/tiktok-business",
            json={
                "name": "Cuenta TikTok Business",
                "client_key": "biz-app-id-12345",
                "client_secret": "biz-app-secret-12345",
                "business_id": "biz-account-001",
                "oauth_redirect_uri": "http://localhost:8010/callback",
                "oauth_scope": "video.list,comment.list,comment.list.manage,user.info.basic",
            },
        )
        assert upsert_biz.status_code == 200
        assert upsert_biz.json()["platform"] == "tiktok-business"

        tiktok_biz_auth_url = client.post(
            "/api/accounts/tiktok-business/oauth/auth-url",
            json={
                "app_id": "biz-app-id-12345",
                "app_secret": "biz-app-secret-12345",
                "redirect_uri": "http://localhost:8010/callback",
                "scope": "video.list,comment.list",
                "business_id": "biz-account-001",
            },
        )
        assert tiktok_biz_auth_url.status_code == 200
        tiktok_biz_auth_data = tiktok_biz_auth_url.json()
        assert (
            "business-api.tiktok.com" in tiktok_biz_auth_data["auth_url"]
            or "www.tiktok.com/v2/auth/authorize" in tiktok_biz_auth_data["auth_url"]
        )
        assert (
            "app_id=" in tiktok_biz_auth_data["auth_url"]
            or "client_key=" in tiktok_biz_auth_data["auth_url"]
        )

        tiktok_biz_exchange = client.post(
            "/api/accounts/tiktok-business/oauth/exchange-code",
            json={
                "auth_code": "biz-sandbox-code-001",
                "redirect_uri": "http://localhost:8010/callback",
                "app_id": "biz-app-id-12345",
                "app_secret": "biz-app-secret-12345",
                "state": tiktok_biz_auth_data["state"],
                "business_id": "biz-account-001",
            },
        )
        assert tiktok_biz_exchange.status_code == 200
        assert tiktok_biz_exchange.json()["success"] is True

        sync_biz_videos = client.post(
            "/api/videos/sync/tiktok-business",
            json={"max_videos": 5, "business_id": "biz-account-001"},
        )
        assert sync_biz_videos.status_code == 200
        assert sync_biz_videos.json()["success"] is True

        biz_videos = client.get("/api/videos?platform=tiktok-business")
        assert biz_videos.status_code == 200
        assert len(biz_videos.json()) >= 1

        sync_biz_inbox = client.post(
            "/api/inbox/sync/tiktok-business",
            json={"max_videos": 5, "comments_per_video": 5, "business_id": "biz-account-001"},
        )
        assert sync_biz_inbox.status_code == 200
        assert sync_biz_inbox.json()["success"] is True

        biz_inbox = client.get("/api/inbox?platform=tiktok-business")
        assert biz_inbox.status_code == 200
        assert len(biz_inbox.json()) >= 1
        biz_item_id = biz_inbox.json()[0]["id"]

        reply_biz = client.post(
            f"/api/inbox/{biz_item_id}/reply/tiktok-business",
            json={"message": "Gracias por tu comentario"},
        )
        assert reply_biz.status_code == 200
        assert reply_biz.json()["success"] is True

        send_from_chat = client.post(
            f"/api/inbox/{biz_item_id}/messages/send",
            json={"message": "Mensaje enviado desde bandeja"},
        )
        assert send_from_chat.status_code == 200
        assert send_from_chat.json()["action"] == "write_comment"

        message_history = client.get(f"/api/inbox/{biz_item_id}/messages?limit=20")
        assert message_history.status_code == 200
        assert any(row["direction"] == "inbound" for row in message_history.json())
        assert any(row["direction"] == "outbound" for row in message_history.json())

        create_lead = client.post(f"/api/leads/from-inbox/{biz_item_id}")
        assert create_lead.status_code == 200
        assert create_lead.json()["source_inbox_item_id"] == biz_item_id

        leads = client.get("/api/leads?limit=20")
        assert leads.status_code == 200
        assert len(leads.json()) >= 1

        metrics = client.get("/api/dashboard/metrics")
        assert metrics.status_code == 200
        metrics_payload = metrics.json()
        assert metrics_payload["total_comments"] >= 1
        assert metrics_payload["total_leads"] >= 1
        assert metrics_payload["total_outbound_messages"] >= 1

        accounts = client.get("/api/accounts")
        assert accounts.status_code == 200
        tiktok_account = next(item for item in accounts.json() if item["platform"] == "tiktok")
        assert tiktok_account["oauth_redirect_uri"] == "http://localhost:8000/"

        tiktok_business_account = next(item for item in accounts.json() if item["platform"] == "tiktok-business")
        assert tiktok_business_account["business_id"] == "biz-account-001"
