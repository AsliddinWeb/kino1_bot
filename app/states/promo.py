from aiogram.fsm.state import State, StatesGroup


class AddPromo(StatesGroup):
    code = State()
    kind = State()
    value = State()
    max_uses = State()
    expires = State()
    plans = State()
    confirm = State()


class SetRefBonus(StatesGroup):
    days = State()
