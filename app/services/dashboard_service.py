from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import InboxItem, Lead, MessageLog
from app.schemas import DashboardMetricsResponse


def get_dashboard_metrics(db: Session) -> DashboardMetricsResponse:
    total_comments = int(
        db.execute(select(func.count()).select_from(InboxItem).where(InboxItem.item_type == "comment")).scalar_one()
    )
    total_direct_messages = int(
        db.execute(select(func.count()).select_from(InboxItem).where(InboxItem.item_type == "dm")).scalar_one()
    )
    total_leads = int(db.execute(select(func.count()).select_from(Lead)).scalar_one())
    total_outbound_messages = int(
        db.execute(select(func.count()).select_from(MessageLog).where(MessageLog.direction == "outbound")).scalar_one()
    )
    total_outbound_confirmed = int(
        db.execute(
            select(func.count())
            .select_from(MessageLog)
            .where(
                MessageLog.direction == "outbound",
                MessageLog.delivery_status.in_(["confirmed", "sent"]),
            )
        ).scalar_one()
    )

    rate = 0.0
    if total_outbound_messages > 0:
        rate = round((total_outbound_confirmed / total_outbound_messages) * 100, 2)

    return DashboardMetricsResponse(
        total_comments=total_comments,
        total_direct_messages=total_direct_messages,
        total_leads=total_leads,
        total_outbound_messages=total_outbound_messages,
        total_outbound_confirmed=total_outbound_confirmed,
        outbound_confirmation_rate=rate,
    )
