from aiogram.fsm.state import State, StatesGroup


class AddMovie(StatesGroup):
    lang = State()
    video = State()
    title_uz = State()
    title_ru = State()
    year = State()
    genres = State()
    duration = State()
    desc_uz = State()
    desc_ru = State()
    poster = State()
    confirm = State()


class EditMovie(StatesGroup):
    value = State()


class AddEpisodes(StatesGroup):
    video = State()


class AddVariant(StatesGroup):
    lang = State()
    video = State()


class FindMovie(StatesGroup):
    code = State()
