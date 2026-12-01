from aiogram.fsm.state import State, StatesGroup


class AddChannel(StatesGroup):
    ref = State()   # forward / @username / ID kutiladi
    kind = State()  # turini tanlash


class AddStorage(StatesGroup):
    ref = State()   # forward / @username / ID kutiladi
