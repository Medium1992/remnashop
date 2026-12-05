from typing import Final

from src.application.common import Interactor

from .payments import ConfirmPaymentByHand
from .settings import (
    SetBonusPlan,
    SetGraceExternalSquad,
    SetRulesText,
    SetSSetting,
    ToggleGraceSquad,
    ToggleReceipts,
    ToggleSSetting,
    UpdateRouterHwids,
    UpdateVersionChannel,
)

S_USE_CASES: Final[tuple[type[Interactor], ...]] = (
    ConfirmPaymentByHand,
    SetBonusPlan,
    SetGraceExternalSquad,
    SetRulesText,
    SetSSetting,
    ToggleGraceSquad,
    ToggleReceipts,
    ToggleSSetting,
    UpdateRouterHwids,
    UpdateVersionChannel,
)
