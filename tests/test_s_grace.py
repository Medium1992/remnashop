"""The grace period after a paid subscription runs out.

What must hold: the grace starts once per lapse and never for a trial; it
gives the grace squads and nothing more, whoever writes the panel user during
it; the bot's own record keeps the real expiry and the plan's squads, so a
renewal counts from the real expiry; at its end the plan's squads come back
and the usual "expired" notice goes out exactly once.
"""

from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional
from uuid import UUID, uuid4

import httpx
import pytest
from conftest import PanelStub, user_payload
from test_identity_invariants import parsed_user
from test_service_end_to_end import a_subscription, a_user, metadata

from src.application.dto import RemnaSubscriptionDto, SettingsDto, UserDto
from src.application.events.user import SubscriptionExpiredAgoEvent, SubscriptionExpiredEvent
from src.core.enums import SubscriptionStatus, UserNotificationType
from src.core.utils.time import datetime_now
from src.infrastructure.database.dao.s_grace import Grace, GraceDao
from src.infrastructure.services.s.grace import (
    GracePeriod,
    SRemnaWebhookService,
    grace_until,
    shield_sync,
)
from src.infrastructure.services.s.remnawave import SRemnawave

GRACE_SQUAD = uuid4()
PLAN_SQUAD = UUID("e5b4f4a1-3e7e-4f7e-9c6e-1f2a3b4c5d6e")


def settings(**grace: Any) -> SettingsDto:
    dto = SettingsDto()
    terms = dto.extra.s.grace
    terms.enabled = True
    terms.days = 3
    terms.internal_squads = [GRACE_SQUAD]
    for key, value in grace.items():
        setattr(terms, key, value)
    return dto


class FakeSettingsDao:
    def __init__(self, dto: SettingsDto) -> None:
        self.dto = dto

    async def get(self) -> SettingsDto:
        return self.dto


class FakeGraceDao:
    def __init__(self) -> None:
        self.rows: Dict[UUID, Grace] = {}

    async def start(self, uuid: UUID, user_id: int, expire_at: datetime, until: datetime) -> None:
        self.rows[uuid] = Grace(uuid, user_id, expire_at, until, None)

    async def find(self, uuid: UUID) -> Optional[Grace]:
        return self.rows.get(uuid)

    async def mark_ended(self, uuid: UUID) -> bool:
        grace = self.rows.get(uuid)
        if grace is None or not grace.active:
            return False
        self.rows[uuid] = Grace(
            grace.user_remna_id, grace.user_id, grace.expire_at, grace.until, datetime_now()
        )
        return True

    async def remove(self, uuid: UUID) -> None:
        self.rows.pop(uuid, None)

    async def all(self) -> List[Grace]:
        return list(self.rows.values())


class Uow:
    async def __aenter__(self) -> "Uow":
        return self

    async def __aexit__(self, *args: Any) -> None:
        return None

    async def commit(self) -> None:
        return None


class Panel:
    """Records each write with whether the grace was noted at that moment."""

    def __init__(self, graces: FakeGraceDao, fail: bool = False) -> None:
        self.graces = graces
        self.fail = fail
        self.writes: List[Dict[str, Any]] = []

    async def update_user(
        self, user: Any, uuid: UUID, subscription: Any = None, reset_traffic: bool = False
    ) -> None:
        grace = self.graces.rows.get(uuid)
        self.writes.append(
            {"in_grace": grace is not None and grace.active, "reset_traffic": reset_traffic}
        )
        if self.fail:
            raise RuntimeError("panel down")


class Notifier:
    def __init__(self) -> None:
        self.sent: List[Any] = []

    async def notify_user(self, user: Any, payload: Any = None, i18n_key: Any = None) -> None:
        self.sent.append(payload)

    @property
    def keys(self) -> List[str]:
        return [payload.i18n_key for payload in self.sent]


class Bus:
    def __init__(self) -> None:
        self.events: List[Any] = []

    async def publish(self, event: Any) -> None:
        self.events.append(event)


class Blocks:
    def __init__(self, blocked: Optional[set] = None) -> None:
        self.blocked = blocked or set()

    async def get(self, user_id: int) -> Any:
        return object() if user_id in self.blocked else None


class Subscriptions:
    def __init__(self, current: Any) -> None:
        self.current = current

    async def get_current(self, user_id: int) -> Any:
        return self.current


class Users:
    async def get_by_id(self, user_id: int) -> UserDto:
        return USER


USER = UserDto(id=7, telegram_id=1007, name="Test")


def lapsed(hours_ago: float = 0.1, **overrides: Any) -> Any:
    sub = a_subscription(
        expire_at=datetime_now() - timedelta(hours=hours_ago),
        internal_squads=[PLAN_SQUAD],
        **overrides,
    )
    sub.user_id = USER.id
    return sub


class Rig:
    def __init__(self, subscription: Any, fail: bool = False, **grace: Any) -> None:
        self.subscription = subscription
        self.dto = settings(**grace)
        self.graces = FakeGraceDao()
        self.panel = Panel(self.graces, fail)
        self.notifier = Notifier()
        self.bus = Bus()
        self.blocks = Blocks()
        self.service = GracePeriod(
            uow=Uow(),  # type: ignore[arg-type]
            settings_dao=FakeSettingsDao(self.dto),  # type: ignore[arg-type]
            user_dao=Users(),  # type: ignore[arg-type]
            subscription_dao=Subscriptions(subscription),  # type: ignore[arg-type]
            grace_dao=self.graces,  # type: ignore[arg-type]
            block_dao=self.blocks,  # type: ignore[arg-type]
            remnawave=self.panel,  # type: ignore[arg-type]
            notifier=self.notifier,  # type: ignore[arg-type]
            event_bus=self.bus,  # type: ignore[arg-type]
        )

    @property
    def grace(self) -> Optional[Grace]:
        return self.graces.rows.get(self.subscription.user_remna_id)

    def overdue(self) -> None:
        """Move the grace's end into the past."""
        grace = self.grace
        assert grace is not None
        self.graces.rows[grace.user_remna_id] = Grace(
            grace.user_remna_id,
            grace.user_id,
            grace.expire_at,
            datetime_now() - timedelta(minutes=1),
            grace.ended_at,
        )


# -- the start ---------------------------------------------------------------


class TestTheStart:
    async def test_a_paid_subscription_gets_a_grace_counted_from_its_real_expiry(self) -> None:
        sub = lapsed(hours_ago=5)
        rig = Rig(sub)

        assert await rig.service.on_expired(USER, sub) is True  # no usual notice

        grace = rig.grace
        assert grace is not None and grace.active
        assert grace.expire_at == sub.expire_at
        assert grace.until == sub.expire_at + timedelta(days=3)
        # noted before the panel was written, so the write carried the grace
        assert rig.panel.writes == [{"in_grace": True, "reset_traffic": False}]
        assert rig.notifier.keys == ["ntf-s-grace.started"]
        assert rig.notifier.sent[0].i18n_kwargs["full"] == 0

    async def test_no_grace_squads_means_full_access_and_says_so(self) -> None:
        sub = lapsed()
        rig = Rig(sub, internal_squads=[])
        await rig.service.on_expired(USER, sub)
        assert rig.notifier.sent[0].i18n_kwargs["full"] == 1

    async def test_a_traffic_cap_counts_from_the_start(self) -> None:
        sub = lapsed()
        rig = Rig(sub, traffic_limited=True, traffic_mb=500)
        await rig.service.on_expired(USER, sub)
        assert rig.panel.writes == [{"in_grace": True, "reset_traffic": True}]

    @pytest.mark.parametrize(
        "case",
        ["off", "trial", "unlimited", "disabled", "too_late", "blocked"],
    )
    async def test_no_grace(self, case: str) -> None:
        overrides: Dict[str, Any] = {}
        hours_ago = 0.1
        if case == "trial":
            overrides["is_trial"] = True
        if case == "disabled":
            overrides["status"] = SubscriptionStatus.DISABLED
        if case == "too_late":
            hours_ago = 24 * 3 + 1  # the panel's EXPIRED came after the grace would end
        sub = lapsed(hours_ago=hours_ago, **overrides)
        if case == "unlimited":
            sub.expire_at = datetime(2099, 1, 1, tzinfo=sub.expire_at.tzinfo)
        rig = Rig(sub, enabled=case != "off")
        if case == "blocked":
            rig.blocks.blocked.add(USER.id)

        assert await rig.service.on_expired(USER, sub) is False  # the usual notice
        assert rig.grace is None and not rig.panel.writes and not rig.notifier.sent

    async def test_the_notice_follows_the_expired_switch(self) -> None:
        sub = lapsed()
        rig = Rig(sub)
        rig.dto.notifications.toggle(UserNotificationType.EXPIRED)
        assert await rig.service.on_expired(USER, sub) is True
        assert rig.grace is not None and not rig.notifier.sent

    async def test_a_panel_refusal_leaves_no_grace_behind(self) -> None:
        sub = lapsed()
        rig = Rig(sub, fail=True)
        assert await rig.service.on_expired(USER, sub) is False
        assert rig.grace is None and not rig.notifier.sent

    async def test_a_repeated_expired_starts_nothing_more(self) -> None:
        sub = lapsed()
        rig = Rig(sub)
        await rig.service.on_expired(USER, sub)
        assert await rig.service.on_expired(USER, sub) is True
        assert len(rig.panel.writes) == 1 and rig.notifier.keys == ["ntf-s-grace.started"]

    async def test_a_grace_left_from_an_older_lapse_does_not_count(self) -> None:
        sub = lapsed()
        rig = Rig(sub)
        older = sub.expire_at - timedelta(days=30)
        await rig.graces.start(sub.user_remna_id, USER.id, older, older + timedelta(days=3))
        await rig.graces.mark_ended(sub.user_remna_id)

        assert await rig.service.on_expired(USER, sub) is True
        assert rig.grace is not None and rig.grace.active
        assert rig.grace.expire_at == sub.expire_at


# -- the end -----------------------------------------------------------------


class TestTheEnd:
    async def test_the_end_brings_the_plan_back_and_lets_the_usual_notice_go(self) -> None:
        sub = lapsed()
        rig = Rig(sub)
        await rig.service.on_expired(USER, sub)
        rig.overdue()

        assert await rig.service.on_expired(USER, sub) is False  # upstream tells "expired"
        assert rig.grace is not None and not rig.grace.active
        # a plain write: the grace was over when it was made
        assert rig.panel.writes[-1] == {"in_grace": False, "reset_traffic": False}

    async def test_after_the_end_nothing_more(self) -> None:
        sub = lapsed()
        rig = Rig(sub)
        await rig.service.on_expired(USER, sub)
        rig.overdue()
        await rig.service.on_expired(USER, sub)
        writes = len(rig.panel.writes)

        assert await rig.service.on_expired(USER, sub) is True
        assert len(rig.panel.writes) == writes

    async def test_the_job_ends_a_grace_whose_webhook_never_came(self) -> None:
        sub = lapsed()
        rig = Rig(sub)
        await rig.service.on_expired(USER, sub)
        rig.overdue()

        report = await rig.service.run()

        assert report.ended == 1
        assert [type(e) for e in rig.bus.events] == [SubscriptionExpiredEvent]
        # the webhook that comes later says nothing again
        assert await rig.service.on_expired(USER, sub) is True
        assert len(rig.bus.events) == 1

    async def test_the_job_leaves_a_running_grace_alone(self) -> None:
        sub = lapsed()
        rig = Rig(sub)
        await rig.service.on_expired(USER, sub)
        report = await rig.service.run()
        assert report.ended == 0 and rig.grace is not None and rig.grace.active

    async def test_a_renewal_leaves_the_grace_behind_and_the_job_drops_it(self) -> None:
        sub = lapsed()
        rig = Rig(sub)
        await rig.service.on_expired(USER, sub)
        sub.expire_at = datetime_now() + timedelta(days=30)  # renewed

        assert await rig.service.current(sub) is None
        report = await rig.service.run()
        assert report.removed == 1 and rig.grace is None and not rig.bus.events


# -- the panel's reminders ---------------------------------------------------


class TestReminders:
    async def test_expires_in_n_days_becomes_the_grace_ends(self) -> None:
        sub = lapsed()
        rig = Rig(sub)
        await rig.service.on_expired(USER, sub)

        assert await rig.service.on_expiration(USER, sub, -24) is True
        assert rig.notifier.keys[-1] == "ntf-s-grace.ending"
        assert rig.notifier.sent[-1].i18n_kwargs["value"] == 1

    async def test_the_reminder_follows_the_notification_switch(self) -> None:
        sub = lapsed()
        rig = Rig(sub)
        rig.dto.notifications.toggle(UserNotificationType.EXPIRES_IN_1_DAY)
        await rig.service.on_expired(USER, sub)

        assert await rig.service.on_expiration(USER, sub, -24) is True
        assert rig.notifier.keys == ["ntf-s-grace.started"]

    async def test_expired_ago_counts_from_the_real_expiry(self) -> None:
        sub = lapsed(hours_ago=24 * 4)
        rig = Rig(sub)
        await rig.graces.start(
            sub.user_remna_id, USER.id, sub.expire_at, sub.expire_at + timedelta(days=3)
        )
        await rig.graces.mark_ended(sub.user_remna_id)

        assert await rig.service.on_expiration(USER, sub, 24) is True
        (event,) = rig.bus.events
        assert isinstance(event, SubscriptionExpiredAgoEvent) and event.day == 4

    async def test_without_a_grace_the_panel_s_reminders_go_as_they_are(self) -> None:
        rig = Rig(lapsed())
        assert await rig.service.on_expiration(USER, rig.subscription, -24) is False


# -- the bot's record --------------------------------------------------------


def panel_view(sub: Any, **overrides: Any) -> RemnaSubscriptionDto:
    values: Dict[str, Any] = {
        "uuid": sub.user_remna_id,
        "status": SubscriptionStatus.ACTIVE,
        "expire_at": sub.expire_at + timedelta(days=3),
        "url": sub.url,
        "traffic_limit": 0,
        "device_limit": sub.device_limit,
        "traffic_limit_strategy": "NO_RESET",
        "internal_squads": [GRACE_SQUAD],
        "external_squad": None,
    }
    values.update(overrides)
    return RemnaSubscriptionDto(**values)


class TestTheRecord:
    def test_a_sync_during_the_grace_keeps_the_plan_and_the_real_expiry(self) -> None:
        sub = lapsed()
        grace = Grace(sub.user_remna_id, 7, sub.expire_at, sub.expire_at + timedelta(days=3), None)
        source = panel_view(sub)

        shield_sync(grace, sub, source)

        assert source.expire_at == sub.expire_at
        assert source.internal_squads == [PLAN_SQUAD]
        assert source.traffic_limit == sub.traffic_limit
        assert source.status == SubscriptionStatus.EXPIRED

    def test_after_the_end_only_the_expiry_is_kept(self) -> None:
        # the panel takes no past expiry: it keeps the grace's end for good
        sub = lapsed()
        grace = Grace(
            sub.user_remna_id, 7, sub.expire_at, sub.expire_at + timedelta(days=3), datetime_now()
        )
        source = panel_view(sub, status=SubscriptionStatus.EXPIRED, internal_squads=[PLAN_SQUAD])
        shield_sync(grace, sub, source)
        assert source.expire_at == sub.expire_at
        assert source.status == SubscriptionStatus.EXPIRED

    def test_a_renewed_subscription_syncs_as_usual(self) -> None:
        sub = lapsed()
        grace = Grace(sub.user_remna_id, 7, sub.expire_at, sub.expire_at + timedelta(days=3), None)
        sub.expire_at = datetime_now() + timedelta(days=30)
        source = panel_view(sub, expire_at=sub.expire_at, internal_squads=[PLAN_SQUAD])
        shield_sync(grace, sub, source)
        assert source.status == SubscriptionStatus.ACTIVE

    def test_the_grace_ends_where_it_was_counted_from(self) -> None:
        sub = lapsed(hours_ago=10)
        assert grace_until(sub, settings().extra.s.grace) == sub.expire_at + timedelta(days=3)


# -- what the panel is told --------------------------------------------------


class FakeScope:
    def __init__(self, graces: FakeGraceDao, dao: FakeSettingsDao) -> None:
        self.graces, self.dao = graces, dao

    async def __aenter__(self) -> "FakeScope":
        return self

    async def __aexit__(self, *exc: Any) -> None:
        return None

    async def get(self, kind: Any) -> Any:
        if kind is GraceDao:
            return self.graces
        if kind.__name__ == "UserBlockDao":
            return Blocks()
        return self.dao


class FakeContainer:
    def __init__(self, graces: FakeGraceDao, dao: FakeSettingsDao) -> None:
        self.graces, self.dao = graces, dao

    def __call__(self) -> FakeScope:
        return FakeScope(self.graces, self.dao)


class FakeRedis:
    async def get(self, name: str) -> None:
        return None


async def a_client(
    sdk: Any, http: httpx.AsyncClient, panel: PanelStub, graces: FakeGraceDao, dto: SettingsDto
) -> SRemnawave:
    panel.on("GET", "/api/system/metadata", metadata("3.4.5"))
    panel.on("PATCH", "/api/users", user_payload(line="v3"))
    container = FakeContainer(graces, FakeSettingsDao(dto))
    client = SRemnawave(sdk, http, container, FakeRedis())  # type: ignore[arg-type]
    await client.try_connection()
    return client


def written(panel: PanelStub) -> Dict[str, Any]:
    bodies = [c.body for c in panel.calls if c.method == "PATCH" and c.body]
    return bodies[-1]


class TestThePanelWrite:
    async def test_any_write_during_the_grace_carries_the_grace(
        self, sdk: Any, http: httpx.AsyncClient, panel: PanelStub
    ) -> None:
        sub = lapsed()
        sub.status = SubscriptionStatus.EXPIRED
        graces, dto = FakeGraceDao(), settings(traffic_limited=True, traffic_mb=500)
        until = sub.expire_at + timedelta(days=3)
        await graces.start(sub.user_remna_id, 7, sub.expire_at, until)
        client = await a_client(sdk, http, panel, graces, dto)

        await client.update_user(a_user(), sub.user_remna_id, subscription=sub)

        body = written(panel)
        assert body["activeInternalSquads"] == [str(GRACE_SQUAD)]
        assert body["status"] == "ACTIVE"
        assert body["trafficLimitBytes"] == 500 * 1024 * 1024
        assert body["trafficLimitStrategy"] == "NO_RESET"
        assert datetime.fromisoformat(body["expireAt"].replace("Z", "+00:00")) == until

    async def test_a_disabled_profile_is_not_switched_on_by_the_grace(
        self, sdk: Any, http: httpx.AsyncClient, panel: PanelStub
    ) -> None:
        sub = lapsed(status=SubscriptionStatus.DISABLED)
        graces = FakeGraceDao()
        await graces.start(sub.user_remna_id, 7, sub.expire_at, sub.expire_at + timedelta(days=3))
        client = await a_client(sdk, http, panel, graces, settings())

        await client.update_user(a_user(), sub.user_remna_id, subscription=sub)

        assert written(panel)["status"] == "DISABLED"

    async def test_after_the_end_the_plan_goes_back(
        self, sdk: Any, http: httpx.AsyncClient, panel: PanelStub
    ) -> None:
        sub = lapsed()
        sub.status = SubscriptionStatus.EXPIRED
        graces = FakeGraceDao()
        await graces.start(sub.user_remna_id, 7, sub.expire_at, sub.expire_at + timedelta(days=3))
        await graces.mark_ended(sub.user_remna_id)
        client = await a_client(sdk, http, panel, graces, settings())

        await client.update_user(a_user(), sub.user_remna_id, subscription=sub)

        body = written(panel)
        assert body["activeInternalSquads"] == [str(PLAN_SQUAD)]
        # the past expiry is left out and the status untouched: it stays EXPIRED
        assert body.get("expireAt") is None and body.get("status") is None

    async def test_a_renewal_is_written_as_it_is(
        self, sdk: Any, http: httpx.AsyncClient, panel: PanelStub
    ) -> None:
        sub = lapsed()
        graces = FakeGraceDao()
        await graces.start(sub.user_remna_id, 7, sub.expire_at, sub.expire_at + timedelta(days=3))
        sub.expire_at = datetime_now() + timedelta(days=30)
        client = await a_client(sdk, http, panel, graces, settings())

        await client.update_user(a_user(), sub.user_remna_id, subscription=sub)

        body = written(panel)
        assert body["activeInternalSquads"] == [str(PLAN_SQUAD)]
        assert body["status"] == "ACTIVE"


# -- the webhook -------------------------------------------------------------


class FakeGrace:
    def __init__(self, takes_over: bool) -> None:
        self.takes_over = takes_over

    async def on_expired(self, user: Any, subscription: Any) -> bool:
        return self.takes_over


class FakeSync:
    def __init__(self) -> None:
        self.runs = 0

    @property
    def system(self) -> Any:
        async def run(dto: Any) -> bool:
            self.runs += 1
            return False

        return run


class TestTheWebhook:
    def service(self, takes_over: bool) -> tuple[SRemnaWebhookService, Bus, FakeSync]:
        bus, sync = Bus(), FakeSync()
        service = SRemnaWebhookService.__new__(SRemnaWebhookService)
        service.grace = FakeGrace(takes_over)  # type: ignore[assignment]
        service.sync_user = sync  # type: ignore[assignment]
        service.event_bus = bus  # type: ignore[assignment]
        return service, bus, sync

    def remna_user(self) -> Any:
        return parsed_user("v3", status="EXPIRED", expireAt=datetime_now().isoformat())

    async def test_a_grace_takes_the_expired_over_but_the_record_still_syncs(self) -> None:
        service, bus, sync = self.service(takes_over=True)
        await service._process_status(USER, lapsed(), "user.expired", self.remna_user())
        assert sync.runs == 1 and not bus.events

    async def test_otherwise_the_usual_expired_notice(self) -> None:
        service, bus, sync = self.service(takes_over=False)
        await service._process_status(USER, lapsed(), "user.expired", self.remna_user())
        assert sync.runs == 1
        assert [type(e) for e in bus.events] == [SubscriptionExpiredEvent]
