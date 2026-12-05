"""A grace period after a paid subscription runs out (docs/s/README.md).

When the panel reports a paid subscription EXPIRED, the panel user is kept
ACTIVE for ``days`` more on the grace squads (say, a host whose note asks to
renew, and a proxy for Telegram), and the user is told until when. The bot's
own record is left alone: it keeps the plan's squads and the real expiry, so
a renewal counts from the real expiry and brings the plan back, and the
grace is over the moment the subscription gets a new expiry.

At the end of the grace the plan's squads go back to the panel user, which
stays EXPIRED: it gets nothing (or what the panel serves the expired), and the
usual "subscription expired" notice goes out. Each lapse gets one grace.

The grace is held in three places:

* ``SRemnawave`` writes the grace terms whenever the subscription is written
  to the panel during the grace, so an admin's edit or a sync never turns it
  into full access;
* ``SSyncRemnaUser`` keeps the panel's grace terms out of the bot's record;
* ``SRemnaWebhookService`` starts and ends it on the panel's EXPIRED, and
  turns the panel's "expires in N days" during the grace into "the grace ends".

A job ends a grace whose EXPIRED webhook never came.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional

from loguru import logger
from redis.asyncio import Redis

from src.application.common import BotService, Cryptographer, EventPublisher, Notifier, Remnawave
from src.application.common.dao import SettingsDao, SubscriptionDao, UserDao
from src.application.common.uow import UnitOfWork
from src.application.dto import (
    MessagePayloadDto,
    RemnaSubscriptionDto,
    SubscriptionDto,
    UserDto,
)
from src.application.dto.s_settings import GracePeriodSettingsDto
from src.application.events.user import SubscriptionExpiredAgoEvent, SubscriptionExpiredEvent
from src.application.services.remnawave import (
    RemnaUserEvent,
    RemnaWebhookService,
    _expiring_notification_type,
)
from src.application.use_cases.remnawave.commands.synchronization import (
    SyncRemnaUser,
    SyncRemnaUserDto,
)
from src.core.config import AppConfig
from src.core.enums import SubscriptionStatus, UserNotificationType
from src.core.types import RemnaUserDto
from src.core.utils.s_time import DATE_TIME, tg_time
from src.core.utils.time import datetime_now
from src.infrastructure.database.dao.s_blocks import UserBlockDao
from src.infrastructure.database.dao.s_grace import Grace, GraceDao
from src.telegram.keyboards import get_renew_keyboard

from .remnawave import SRemnawave

# An EXPIRED this long before the grace's end is a repeat of the first one.
EARLY = timedelta(minutes=10)


def local_moment(moment: datetime) -> str:
    """The grace's end for a message: in the reader's format, plain for old clients."""
    return tg_time(moment, DATE_TIME, moment.strftime("%d.%m.%Y %H:%M UTC"))


def grace_until(subscription: SubscriptionDto, settings: GracePeriodSettingsDto) -> datetime:
    """Counted from the real expiry, so a late webhook gives no extra days."""
    return subscription.expire_at + timedelta(days=settings.days)


def eligible(
    subscription: SubscriptionDto, settings: GracePeriodSettingsDto, now: datetime
) -> bool:
    return (
        settings.enabled
        and not subscription.is_trial
        and not subscription.is_unlimited
        and subscription.status != SubscriptionStatus.DISABLED
        and grace_until(subscription, settings) > now + timedelta(minutes=1)
    )


def shield_sync(
    grace: Optional[Grace], target: SubscriptionDto, source: RemnaSubscriptionDto
) -> None:
    """Keep the grace's panel terms out of the bot's record.

    The panel's expiry is the grace's end (and stays so after it: the panel
    takes no expiry in the past), never the subscription's. During the grace
    the squads and traffic are the grace's, and the subscription is expired
    though the panel user is active.
    """
    if grace is None or not grace.covers(target.expire_at):
        return
    source.expire_at = target.expire_at
    if not grace.active:
        return
    source.internal_squads = list(target.internal_squads)
    source.external_squad = target.external_squad
    source.traffic_limit = target.traffic_limit
    source.traffic_limit_strategy = target.traffic_limit_strategy
    source.tag = target.tag
    if source.status == SubscriptionStatus.ACTIVE:
        source.status = SubscriptionStatus.EXPIRED


@dataclass
class GraceReport:
    ended: int = 0
    removed: int = 0


class GracePeriod:
    def __init__(
        self,
        uow: UnitOfWork,
        settings_dao: SettingsDao,
        user_dao: UserDao,
        subscription_dao: SubscriptionDao,
        grace_dao: GraceDao,
        block_dao: UserBlockDao,
        remnawave: SRemnawave,
        notifier: Notifier,
        event_bus: EventPublisher,
    ) -> None:
        self.uow = uow
        self.settings_dao = settings_dao
        self.user_dao = user_dao
        self.subscription_dao = subscription_dao
        self.grace_dao = grace_dao
        self.block_dao = block_dao
        self.remnawave = remnawave
        self.notifier = notifier
        self.event_bus = event_bus

    async def current(self, subscription: SubscriptionDto) -> Optional[Grace]:
        """The grace this subscription is in right now, if any."""
        grace = await self.grace_dao.find(subscription.user_remna_id)
        if grace is None or not grace.active or not grace.covers(subscription.expire_at):
            return None
        return grace

    async def _lapse_grace(self, subscription: SubscriptionDto) -> Optional[Grace]:
        """The grace of this very lapse, active or ended; a stale one is dropped."""
        grace = await self.grace_dao.find(subscription.user_remna_id)
        if grace is not None and not grace.covers(subscription.expire_at):
            async with self.uow:
                await self.grace_dao.remove(subscription.user_remna_id)
                await self.uow.commit()
            return None
        return grace

    # ── the panel's EXPIRED ─────────────────────────────────────────────────

    async def on_expired(self, user: UserDto, subscription: SubscriptionDto) -> bool:
        """True when the grace took the EXPIRED over: no usual notice then."""
        grace = await self._lapse_grace(subscription)
        now = datetime_now()

        if grace is None:
            settings = (await self.settings_dao.get()).extra.s.grace
            if not eligible(subscription, settings, now):
                return False
            if await self.block_dao.get(user.id) is not None:
                return False
            return await self._start(user, subscription, settings)

        if grace.active:
            if now < grace.until - EARLY:
                return True
            # ended here: the usual notice follows; if the job was first, it told
            return not await self._end(user, subscription)
        return True

    async def _start(
        self, user: UserDto, subscription: SubscriptionDto, settings: GracePeriodSettingsDto
    ) -> bool:
        uuid = subscription.user_remna_id
        until = grace_until(subscription, settings)
        # noted first: the panel's write and every write after it see the grace
        async with self.uow:
            await self.grace_dao.start(uuid, user.id, subscription.expire_at, until)
            await self.uow.commit()
        try:
            await self.remnawave.update_user(
                user=user,
                uuid=uuid,
                subscription=subscription,
                reset_traffic=settings.traffic_limited,
            )
        except Exception as e:
            logger.error(f"Grace for {user.log} not started, the panel refused: {e}")
            async with self.uow:
                await self.grace_dao.remove(uuid)
                await self.uow.commit()
            return False

        logger.info(f"Grace for {user.log} started, until {until}")
        notifications = (await self.settings_dao.get()).notifications
        if not notifications.is_enabled(UserNotificationType.EXPIRED):
            return True
        await self._notify(
            user,
            MessagePayloadDto(
                i18n_key="ntf-s-grace.started",
                i18n_kwargs={
                    "date": local_moment(until),
                    "full": int(not settings.internal_squads),
                },
                reply_markup=get_renew_keyboard(),
                disable_default_markup=False,
                delete_after=None,
            ),
        )
        return True

    async def _end(self, user: UserDto, subscription: SubscriptionDto) -> bool:
        """Give the plan's squads back; False if the grace had ended already."""
        uuid = subscription.user_remna_id
        async with self.uow:
            if not await self.grace_dao.mark_ended(uuid):
                return False
            await self.uow.commit()
        try:
            # a plain write now: the plan's squads; the past expiry is left out
            # and the panel user stays EXPIRED
            await self.remnawave.update_user(user=user, uuid=uuid, subscription=subscription)
        except Exception as e:
            # expired anyway, so nothing is served; the squads wait for a renewal
            logger.error(f"Grace for {user.log} ended, the plan's squads not restored: {e}")
        logger.info(f"Grace for {user.log} ended")
        return True

    # ── the panel's "expires in N days" ─────────────────────────────────────

    async def on_expiration(self, user: UserDto, subscription: SubscriptionDto, hours: int) -> bool:
        """True when the grace took the notice over.

        The panel counts from its own expiry, the grace's end: "expires in N
        days" becomes "the grace ends in N days", and "expired N days ago"
        counts from the real expiry.
        """
        grace = await self._lapse_grace(subscription)
        if grace is None:
            return False
        day = max(1, round(abs(hours) / 24))
        if grace.active:
            if hours < 0:
                notifications = (await self.settings_dao.get()).notifications
                if notifications.is_enabled(_expiring_notification_type(day)):
                    await self._notify(
                        user,
                        MessagePayloadDto(
                            i18n_key="ntf-s-grace.ending",
                            i18n_kwargs={"value": day, "date": local_moment(grace.until)},
                            reply_markup=get_renew_keyboard(),
                            disable_default_markup=False,
                            delete_after=None,
                        ),
                    )
            return True
        if hours >= 0:
            since = (datetime_now() - subscription.expire_at).days
            await self.event_bus.publish(
                SubscriptionExpiredAgoEvent(
                    user=user, is_trial=subscription.is_trial, day=max(1, since)
                )
            )
        return True

    # ── the job ─────────────────────────────────────────────────────────────

    async def run(self) -> GraceReport:
        """End the graces that ran out unseen; drop those a renewal left behind."""
        report = GraceReport()
        now = datetime_now()
        for grace in await self.grace_dao.all():
            subscription = await self.subscription_dao.get_current(grace.user_id)
            if (
                subscription is None
                or subscription.user_remna_id != grace.user_remna_id
                or not grace.covers(subscription.expire_at)
            ):
                async with self.uow:
                    await self.grace_dao.remove(grace.user_remna_id)
                    await self.uow.commit()
                report.removed += 1
                continue
            if not grace.active or now < grace.until:
                continue
            user = await self.user_dao.get_by_id(grace.user_id)
            if user is None:
                continue
            if await self._end(user, subscription):
                report.ended += 1
                await self.event_bus.publish(
                    SubscriptionExpiredEvent(user=user, is_trial=subscription.is_trial)
                )
        if report.ended or report.removed:
            logger.info(f"Grace periods: {report}")
        return report

    async def _notify(self, user: UserDto, payload: MessagePayloadDto) -> None:
        try:
            await self.notifier.notify_user(user, payload=payload)
        except Exception as e:
            logger.warning(f"Grace notice to {user.log} failed: {e}")


class SSyncRemnaUser(SyncRemnaUser):
    """Upstream's sync, which keeps a grace's panel terms out of the bot's record."""

    def __init__(
        self,
        uow: UnitOfWork,
        user_dao: UserDao,
        subscription_dao: SubscriptionDao,
        config: AppConfig,
        remnawave: Remnawave,
        cryptographer: Cryptographer,
        settings_dao: SettingsDao,
        grace_dao: GraceDao,
    ) -> None:
        super().__init__(
            uow, user_dao, subscription_dao, config, remnawave, cryptographer, settings_dao
        )
        self.grace_dao = grace_dao

    async def _update_subscription(
        self, target: SubscriptionDto, source: RemnaSubscriptionDto
    ) -> bool:
        shield_sync(await self.grace_dao.find(target.user_remna_id), target, source)
        return await super()._update_subscription(target, source)


class SRemnaWebhookService(RemnaWebhookService):
    """Upstream's webhook handling, with the grace period at expiry."""

    def __init__(
        self,
        config: AppConfig,
        uow: UnitOfWork,
        user_dao: UserDao,
        subscription_dao: SubscriptionDao,
        event_bus: EventPublisher,
        redis: Redis,
        bot_service: BotService,
        sync_user: SyncRemnaUser,
        grace: GracePeriod,
    ) -> None:
        super().__init__(
            config, uow, user_dao, subscription_dao, event_bus, redis, bot_service, sync_user
        )
        self.grace = grace

    async def _process_status(
        self,
        user: UserDto,
        current_subscription: SubscriptionDto,
        event: str,
        remna_user: RemnaUserDto,
    ) -> None:
        if event == RemnaUserEvent.EXPIRED and await self.grace.on_expired(
            user, current_subscription
        ):
            await self.sync_user.system(SyncRemnaUserDto(remna_user=remna_user, creating=False))
            return
        await super()._process_status(user, current_subscription, event, remna_user)

    async def _process_expiration(
        self,
        user: UserDto,
        current_subscription: SubscriptionDto,
        remna_user: RemnaUserDto,
        expiration_hours: Optional[int],
    ) -> None:
        if expiration_hours is not None and await self.grace.on_expiration(
            user, current_subscription, expiration_hours
        ):
            return
        await super()._process_expiration(user, current_subscription, remna_user, expiration_hours)
