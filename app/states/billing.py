from aiogram.fsm.state import State, StatesGroup


class AddPlan(StatesGroup):
    name_uz = State()
    name_ru = State()
    days = State()
    price = State()


class EditPlan(StatesGroup):
    value = State()


class AddCard(StatesGroup):
    bank = State()
    number = State()
    holder = State()
