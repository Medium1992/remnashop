"""Settings of the "s" edition (docs/s/README.md).

They live under ``settings.extra.s`` so that the edition adds no column and no
migration to the upstream ``settings`` table: a row written before these fields
existed loads with the defaults below. Every feature defaults to off, so an
"s" build behaves like 3x until something is switched on.
"""

from dataclasses import dataclass, field
from typing import Any, Optional
from uuid import UUID

from .base import TrackableMixin


@dataclass(kw_only=True)
class SlotsSettingsDto(TrackableMixin):
    enabled: bool = False
    # The panel limit never drops below this, even with nothing connected.
    base_limit: int = 1
    slot_ttl_minutes: int = 5


@dataclass(kw_only=True)
class ClientVersionsSettingsDto(TrackableMixin):
    enabled: bool = False
    refresh_hours: int = 6
    # A version seen on fewer devices than this is not trusted as released.
    observed_min_devices: int = 2
    # A gap only in the last number (3.5.5 -> 3.5.7) is not worth a message.
    ignore_patch: bool = True
    min_minor_gap: int = 1
    notify_enabled: bool = False
    interval_days: int = 7
    # Admin edits over the built-in sources: {app: {channel: {key: value}}}.
    sources: dict[str, dict[str, dict[str, Any]]] = field(default_factory=dict)


@dataclass(kw_only=True)
class StaleSubscriptionSettingsDto(TrackableMixin):
    enabled: bool = False
    stale_hours: int = 72
    interval_days: int = 7


@dataclass(kw_only=True)
class InactiveCleanupSettingsDto(TrackableMixin):
    enabled: bool = False
    delete_after_days: int = 30
    warn_days: int = 3
    include_disabled: bool = False
    # Switch the panel user off instead of deleting it: until then the profile
    # stays EXPIRED (the panel can still serve hosts meant for expired users),
    # and a renewal switches it back on.
    disable_instead: bool = False


@dataclass(kw_only=True)
class GracePeriodSettingsDto(TrackableMixin):
    """A grace period after a paid subscription runs out (docs/s/README.md).

    For ``days`` after the expiry the panel user is kept ACTIVE on the grace
    squads -- empty ``internal_squads`` keeps the plan's, ``external_squad``
    None keeps the subscription's. The bot's own record keeps the plan and
    the real expiry: a renewal counts from it and brings the plan's squads
    back. When the grace ends the plan's squads return and the profile is
    EXPIRED. ``traffic_limited`` caps the grace at ``traffic_mb``, counted
    from its start; off, the grace has no traffic limit.
    """

    enabled: bool = False
    days: int = 3
    internal_squads: list[UUID] = field(default_factory=list)
    external_squad: Optional[UUID] = None
    traffic_limited: bool = False
    traffic_mb: int = 1024


@dataclass(kw_only=True)
class ChatAccessChatDto:
    chat_id: int
    title: str = ""


@dataclass(kw_only=True)
class ChatAccessSettingsDto(TrackableMixin):
    enabled: bool = False
    chats: list[ChatAccessChatDto] = field(default_factory=list)
    grace_hours: int = 24


@dataclass(kw_only=True)
class InviteLinksSettingsDto(TrackableMixin):
    """One-time referral links: each opens the bot for one new user, then dies.

    While on, the permanent ``ref_<code>`` links stop bringing referrals.
    """

    enabled: bool = False
    ttl_hours: int = 24
    max_active: int = 3


@dataclass(kw_only=True)
class PlanTermsSettingsDto(TrackableMixin):
    """How a plan's duration turns into an expiry date.

    With ``calendar_months`` a duration named in months or years (a multiple
    of 30 or 365 days) ends on the same day that many months later.
    """

    calendar_months: bool = False


@dataclass(kw_only=True)
class RulesTextSettingsDto(TrackableMixin):
    """The rules themselves, shown in Telegram instead of a link.

    HTML as Telegram formats it (``Message.html_text``); empty means upstream's
    link is used.
    """

    text: str = ""


@dataclass(kw_only=True)
class ConnectPageSettingsDto(TrackableMixin):
    """ "Connect" opens a window with the link, its QR code and the button to open
    it, instead of opening the link right away."""

    enabled: bool = False


@dataclass(kw_only=True)
class BonusDaysSettingsDto(TrackableMixin):
    """Referral days kept until the referrer takes them, instead of added at once.

    ``plan_id`` is the plan a subscription is made on for someone who has none.
    """

    enabled: bool = False
    plan_id: Optional[int] = None


@dataclass(kw_only=True)
class KeptLimitsSettingsDto(TrackableMixin):
    """Devices, traffic and squads an admin set by hand survive a renewal, when
    the admin chose so for that subscription; a plan change resets them."""

    enabled: bool = False


@dataclass(kw_only=True)
class ReceiptsSettingsDto(TrackableMixin):
    """Receipts of the self-employed in "Мой налог" after each rouble payment.

    ``since`` (ISO time) is when they were switched on: payments before it get
    none unless an admin adds them.
    """

    enabled: bool = False
    since: str = ""


@dataclass(kw_only=True)
class SSettingsDto(TrackableMixin):
    slots: SlotsSettingsDto = field(default_factory=SlotsSettingsDto)
    versions: ClientVersionsSettingsDto = field(default_factory=ClientVersionsSettingsDto)
    stale: StaleSubscriptionSettingsDto = field(default_factory=StaleSubscriptionSettingsDto)
    inactive: InactiveCleanupSettingsDto = field(default_factory=InactiveCleanupSettingsDto)
    grace: GracePeriodSettingsDto = field(default_factory=GracePeriodSettingsDto)
    chat_access: ChatAccessSettingsDto = field(default_factory=ChatAccessSettingsDto)
    invites: InviteLinksSettingsDto = field(default_factory=InviteLinksSettingsDto)
    plans: PlanTermsSettingsDto = field(default_factory=PlanTermsSettingsDto)
    rules: RulesTextSettingsDto = field(default_factory=RulesTextSettingsDto)
    connect: ConnectPageSettingsDto = field(default_factory=ConnectPageSettingsDto)
    bonus: BonusDaysSettingsDto = field(default_factory=BonusDaysSettingsDto)
    kept: KeptLimitsSettingsDto = field(default_factory=KeptLimitsSettingsDto)
    receipts: ReceiptsSettingsDto = field(default_factory=ReceiptsSettingsDto)
    # HWID values that mark a device as a router (MikroTik container and the
    # like). A router takes a regular slot; it is only left out of reminders
    # that make no sense for it.
    router_hwids: list[str] = field(default_factory=list)
