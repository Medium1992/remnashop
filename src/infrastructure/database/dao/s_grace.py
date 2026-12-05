from dataclasses import dataclass
from datetime import datetime
from typing import Optional
from uuid import UUID

from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.utils.time import datetime_now
from src.infrastructure.database.models.s import SGrace


@dataclass(frozen=True)
class Grace:
    user_remna_id: UUID
    user_id: int
    expire_at: datetime  # the real expiry this grace follows
    until: datetime
    ended_at: Optional[datetime]

    @property
    def active(self) -> bool:
        return self.ended_at is None

    def covers(self, expire_at: datetime) -> bool:
        """Whether this grace belongs to a subscription expiring then (not renewed)."""
        return abs((self.expire_at - expire_at).total_seconds()) < 1


def _grace(row: SGrace) -> Grace:
    return Grace(
        user_remna_id=row.user_remna_id,
        user_id=row.user_id,
        expire_at=row.expire_at,
        until=row.until,
        ended_at=row.ended_at,
    )


class GraceDao:
    """Grace periods after a lapse (``s_grace``)."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def start(
        self, user_remna_id: UUID, user_id: int, expire_at: datetime, until: datetime
    ) -> None:
        """Note a grace for this lapse, replacing one left from an older lapse."""
        stmt = insert(SGrace).values(
            user_remna_id=user_remna_id,
            user_id=user_id,
            expire_at=expire_at,
            until=until,
            started_at=datetime_now(),
            ended_at=None,
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=[SGrace.user_remna_id],
            set_={
                "user_id": stmt.excluded.user_id,
                "expire_at": stmt.excluded.expire_at,
                "until": stmt.excluded.until,
                "started_at": stmt.excluded.started_at,
                "ended_at": None,
            },
        )
        await self.session.execute(stmt)

    async def find(self, user_remna_id: UUID) -> Optional[Grace]:
        row = await self.session.scalar(select(SGrace).where(SGrace.user_remna_id == user_remna_id))
        return _grace(row) if row is not None else None

    async def mark_ended(self, user_remna_id: UUID) -> bool:
        """End the grace; False if it had ended already (someone else was first)."""
        ended = await self.session.scalar(
            update(SGrace)
            .where(SGrace.user_remna_id == user_remna_id, SGrace.ended_at.is_(None))
            .values(ended_at=datetime_now())
            .returning(SGrace.user_remna_id)
        )
        return ended is not None

    async def remove(self, user_remna_id: UUID) -> None:
        await self.session.execute(delete(SGrace).where(SGrace.user_remna_id == user_remna_id))

    async def all(self) -> list[Grace]:
        return [_grace(row) for row in (await self.session.scalars(select(SGrace))).all()]
