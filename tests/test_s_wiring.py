"""The containers build with the "s" services in them.

dishka checks the whole dependency graph when a container is made, so a
service asking for something no provider gives fails here, not at the first
scheduled run in production.
"""

import pytest
from aiogram import Router

from src.application.common import Remnawave
from src.core.config import AppConfig
from src.infrastructure.di.ioc import create_aiogram_container, create_taskiq_container
from src.infrastructure.services.s.remnawave import SRemnawave
from src.telegram.routers import setup_routers


@pytest.mark.parametrize("factory", [create_aiogram_container, create_taskiq_container])
def test_the_container_builds(factory: object) -> None:
    factory(AppConfig.get(), object())  # type: ignore[operator]


def test_the_panel_client_is_the_s_one() -> None:
    container = create_taskiq_container(AppConfig.get(), object())  # type: ignore[arg-type]
    sources = [
        factory.source
        for key, factory in container.registry.factories.items()
        if key.type_hint is Remnawave
    ]
    assert sources == [SRemnawave]


def test_the_routers_assemble_with_the_s_dialog() -> None:
    root = Router()
    setup_routers(root)
    assert any(r.name == "SDashboard" or "SDashboard" in str(r) for r in root.sub_routers)


@pytest.mark.parametrize("factory", [create_aiogram_container, create_taskiq_container])
def test_the_webhook_and_the_sync_hold_the_grace_period(factory: object) -> None:
    from src.application.services import RemnaWebhookService  # noqa: PLC0415
    from src.application.use_cases.remnawave.commands.synchronization import (  # noqa: PLC0415
        SyncRemnaUser,
    )
    from src.infrastructure.services.s.grace import (  # noqa: PLC0415
        SRemnaWebhookService,
        SSyncRemnaUser,
    )

    container = factory(AppConfig.get(), object())  # type: ignore[operator]
    registries = [container.registry, *container.child_registries]
    sources = {
        key.type_hint: factory.source
        for registry in registries
        for key, factory in registry.factories.items()
        if key.type_hint in (RemnaWebhookService, SyncRemnaUser)
    }
    assert sources == {RemnaWebhookService: SRemnaWebhookService, SyncRemnaUser: SSyncRemnaUser}
