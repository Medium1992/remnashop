"""Dialog states of the "s" edition, apart from upstream's ``states.py``."""

from aiogram.fsm.state import State, StatesGroup


class SDashboard(StatesGroup):
    MAIN = State()
    SLOTS = State()
    VERSIONS = State()
    CHANNEL = State()
    STALE = State()
    INACTIVE = State()
    INACTIVE_LIST = State()
    BLOCKED = State()
    ROUTERS = State()
    INVITES = State()
    NUMBER = State()
    TARGET = State()
    CONFIRM_SEND = State()
    TEXTS = State()
    TEXT_LIST = State()
    TEXT_VIEW = State()
    TEXT_CONFIRM = State()
    BONUS = State()
    GRACE = State()
    GRACE_SQUADS = State()
    GRACE_EXTERNAL = State()
    RECEIPTS = State()
    RECEIPTS_INPUT = State()
    RECEIPTS_LIST = State()
    RECEIPTS_ITEM = State()
    RECEIPTS_IMPORT = State()
    RECEIPTS_USERS = State()


class SBlock(StatesGroup):
    MAIN = State()


class SConnect(StatesGroup):
    MAIN = State()


class SReceipts(StatesGroup):
    MAIN = State()
