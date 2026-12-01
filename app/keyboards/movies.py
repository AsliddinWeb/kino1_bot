from aiogram.types import InlineKeyboardButton as Btn, InlineKeyboardMarkup as Markup

from app.db.models import Episode, Movie, Season, VideoFile
from app.locales import t

LANG_LABEL = {"uz": "🇺🇿 O'zbekcha", "ru": "🇷🇺 Русский"}
PAGE_SIZE = 20


def vip_buy_kb(lang: str) -> Markup:
    return Markup(inline_keyboard=[[Btn(text=t(lang, "btn_buy_vip"), callback_data="vip:plans")]])


def movie_langs_kb(movie_id: int, files: list[VideoFile], current: str) -> Markup | None:
    """Videoning boshqa til variantlariga o'tish tugmalari."""
    row = [Btn(text=LANG_LABEL[f.lang], callback_data=f"mv:{movie_id}:{f.lang}") for f in files if f.lang != current]
    return Markup(inline_keyboard=[row]) if row else None


def seasons_kb(seasons: list[Season], lang: str) -> Markup:
    rows, row = [], []
    for s in seasons:
        row.append(Btn(text=t(lang, "btn_season", n=s.number), callback_data=f"sn:{s.id}"))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    return Markup(inline_keyboard=rows)


def episodes_kb(season: Season, lang: str, page: int, multi_season: bool) -> Markup:
    eps = sorted(season.episodes, key=lambda e: e.number)
    pages = max((len(eps) - 1) // PAGE_SIZE + 1, 1)
    page = min(max(page, 0), pages - 1)
    chunk = eps[page * PAGE_SIZE : (page + 1) * PAGE_SIZE]

    rows, row = [], []
    for e in chunk:
        key = "btn_episode_vip" if e.vip_only else "btn_episode"
        row.append(Btn(text=t(lang, key, n=e.number), callback_data=f"ep:{e.id}"))
        if len(row) == 5:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    if pages > 1:
        nav = []
        if page > 0:
            nav.append(Btn(text="◀️", callback_data=f"sp:{season.id}:{page - 1}"))
        nav.append(Btn(text=f"{page + 1}/{pages}", callback_data="noop"))
        if page < pages - 1:
            nav.append(Btn(text="▶️", callback_data=f"sp:{season.id}:{page + 1}"))
        rows.append(nav)
    if multi_season:
        rows.append([Btn(text=t(lang, "btn_back"), callback_data=f"sl:{season.movie_id}")])
    return Markup(inline_keyboard=rows)


def episode_nav_kb(
    episode: Episode, lang: str, prev_id: int | None, next_id: int | None, current: str
) -> Markup:
    rows = []
    nav = []
    if prev_id:
        nav.append(Btn(text=t(lang, "btn_prev"), callback_data=f"ep:{prev_id}"))
    if next_id:
        nav.append(Btn(text=t(lang, "btn_next"), callback_data=f"ep:{next_id}"))
    if nav:
        rows.append(nav)
    other = [Btn(text=LANG_LABEL[f.lang], callback_data=f"epl:{episode.id}:{f.lang}") for f in episode.files if f.lang != current]
    if other:
        rows.append(other)
    page = (episode.number - 1) // PAGE_SIZE
    rows.append([Btn(text=t(lang, "btn_episodes_list"), callback_data=f"sp:{episode.season_id}:{page}")])
    return Markup(inline_keyboard=rows)
