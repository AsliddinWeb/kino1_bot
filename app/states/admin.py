from aiogram.fsm.state import State, StatesGroup


class AddAd(StatesGroup):
    title = State()
    placement = State()
    content = State()
    buttons = State()
    lang = State()
    max_views = State()
    days = State()
    every_n = State()
    per_day = State()
    weight = State()
    confirm = State()


class EditAd(StatesGroup):
    value = State()


class FindUser(StatesGroup):
    ref = State()


class UserMessage(StatesGroup):
    content = State()


class BanFlow(StatesGroup):
    target = State()   # kimni banlaymiz (ID / @username / forward)
    reason = State()   # sabab


class MassBan(StatesGroup):
    ids = State()
    reason = State()


class AddAdmin(StatesGroup):
    ref = State()


class BroadcastFlow(StatesGroup):
    content = State()
    buttons = State()
    confirm = State()


class SettingEdit(StatesGroup):
    value = State()
