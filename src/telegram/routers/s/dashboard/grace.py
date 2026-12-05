"""The grace period in the S dashboard: the switch, the days, the squads, traffic."""

from typing import Any
from uuid import UUID

from aiogram.types import CallbackQuery
from aiogram_dialog import DialogManager
from dishka import FromDishka
from dishka.integrations.aiogram_dialog import inject
from loguru import logger
from magic_filter import F

from src.application.common import Remnawave
from src.application.common.dao import SettingsDao
from src.application.dto import SquadInfoDto, TelegramUserDto
from src.application.use_cases.s.settings import SetGraceExternalSquad, ToggleGraceSquad
from src.core.constants import USER_KEY
from src.core.enums import BannerName
from src.telegram.s_states import SDashboard
from src.telegram.widgets import Banner, I18nFormat, IgnoreUpdate
from src.telegram.widgets.kbd import Button, Row, ScrollingGroup, Select, SwitchTo
from src.telegram.window import Window

from .handlers import on_number_request, on_toggle

KEEP = "keep"  # the external squad item that keeps the subscription's own
# Callback data holds 64 bytes: short widget ids, squad ids without dashes.


async def _squads(remnawave: Remnawave) -> tuple[list[SquadInfoDto], list[SquadInfoDto]]:
    try:
        return await remnawave.get_internal_squads(), await remnawave.get_external_squads()
    except Exception as e:
        logger.warning(f"Squads for the grace period unavailable: {e}")
        return [], []


@inject
async def grace_getter(
    dialog_manager: DialogManager,
    settings_dao: FromDishka[SettingsDao],
    remnawave: FromDishka[Remnawave],
    **kwargs: Any,
) -> dict[str, Any]:
    grace = (await settings_dao.get()).extra.s.grace
    internal, external = await _squads(remnawave)
    names = {squad.uuid: squad.name for squad in internal}
    external_names = {squad.uuid: squad.name for squad in external}
    chosen = ", ".join(names.get(uuid, str(uuid)) for uuid in grace.internal_squads)
    return {
        "grace_enabled": int(grace.enabled),
        "grace_days": grace.days,
        "grace_traffic_limited": int(grace.traffic_limited),
        "grace_traffic": grace.traffic_mb,
        "grace_squads": chosen or "none",
        "grace_external": (
            external_names.get(grace.external_squad, str(grace.external_squad))
            if grace.external_squad
            else "none"
        ),
        "grace_internal_items": [
            {
                "id": squad.uuid.hex,
                "name": squad.name,
                "chosen": int(squad.uuid in grace.internal_squads),
            }
            for squad in internal
        ],
        "grace_external_items": [
            {"id": KEEP, "name": "", "keep": 1, "chosen": int(grace.external_squad is None)},
            *(
                {
                    "id": squad.uuid.hex,
                    "name": squad.name,
                    "keep": 0,
                    "chosen": int(squad.uuid == grace.external_squad),
                }
                for squad in external
            ),
        ],
    }


def _user(dialog_manager: DialogManager) -> TelegramUserDto:
    return dialog_manager.middleware_data[USER_KEY]  # type: ignore[no-any-return]


@inject
async def on_internal_squad(
    callback: CallbackQuery,
    widget: Any,
    dialog_manager: DialogManager,
    item_id: str,
    toggle_squad: FromDishka[ToggleGraceSquad],
) -> None:
    await toggle_squad(_user(dialog_manager), UUID(item_id))


@inject
async def on_external_squad(
    callback: CallbackQuery,
    widget: Any,
    dialog_manager: DialogManager,
    item_id: str,
    set_squad: FromDishka[SetGraceExternalSquad],
) -> None:
    await set_squad(_user(dialog_manager), None if item_id == KEEP else UUID(item_id))


def _number(widget_id: str) -> Button:
    return Button(
        I18nFormat(f"btn-s.{widget_id.replace('_', '-')}", value=F[widget_id]),
        id=widget_id,
        on_click=on_number_request,
    )


def _toggle(widget_id: str) -> Button:
    return Button(
        I18nFormat(f"btn-s.{widget_id.replace('_', '-')}", enabled=F[widget_id]),
        id=widget_id,
        on_click=on_toggle,
    )


grace = Window(
    Banner(BannerName.DASHBOARD),
    I18nFormat("msg-s-dashboard.grace"),
    Row(_toggle("grace_enabled")),
    Row(_number("grace_days")),
    Row(
        SwitchTo(
            I18nFormat("btn-s.grace-squads"), id="grace_squads", state=SDashboard.GRACE_SQUADS
        ),
        SwitchTo(
            I18nFormat("btn-s.grace-external"),
            id="grace_external",
            state=SDashboard.GRACE_EXTERNAL,
        ),
    ),
    Row(_toggle("grace_traffic_limited")),
    Row(_number("grace_traffic"), when=F["grace_traffic_limited"]),
    Row(SwitchTo(I18nFormat("btn-back.general"), id="back", state=SDashboard.MAIN)),
    IgnoreUpdate(),
    state=SDashboard.GRACE,
    getter=grace_getter,
)


grace_squads = Window(
    Banner(BannerName.DASHBOARD),
    I18nFormat("msg-s-dashboard.grace-squads"),
    ScrollingGroup(
        Select(
            I18nFormat("btn-s.grace-squad", name=F["item"]["name"], chosen=F["item"]["chosen"]),
            id="gsi",
            item_id_getter=lambda item: item["id"],
            items="grace_internal_items",
            on_click=on_internal_squad,
        ),
        id="gsi_scroll",
        width=1,
        height=8,
        hide_on_single_page=True,
    ),
    Row(SwitchTo(I18nFormat("btn-back.general"), id="back", state=SDashboard.GRACE)),
    IgnoreUpdate(),
    state=SDashboard.GRACE_SQUADS,
    getter=grace_getter,
)


grace_external = Window(
    Banner(BannerName.DASHBOARD),
    I18nFormat("msg-s-dashboard.grace-external"),
    ScrollingGroup(
        Select(
            I18nFormat(
                "btn-s.grace-external-item",
                name=F["item"]["name"],
                keep=F["item"]["keep"],
                chosen=F["item"]["chosen"],
            ),
            id="gse",
            item_id_getter=lambda item: item["id"],
            items="grace_external_items",
            on_click=on_external_squad,
        ),
        id="gse_scroll",
        width=1,
        height=8,
        hide_on_single_page=True,
    ),
    Row(SwitchTo(I18nFormat("btn-back.general"), id="back", state=SDashboard.GRACE)),
    IgnoreUpdate(),
    state=SDashboard.GRACE_EXTERNAL,
    getter=grace_getter,
)
