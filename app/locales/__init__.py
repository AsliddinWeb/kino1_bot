from app.locales import ru, uz

LANGS = ("uz", "ru")
DEFAULT_LANG = "uz"

_TEXTS = {"uz": uz.T, "ru": ru.T}


def t(lang: str | None, key: str, **kwargs) -> str:
    """Matn olish. Tarjima yo'q bo'lsa o'zbekchasiga qaytadi."""
    texts = _TEXTS.get(lang or DEFAULT_LANG, uz.T)
    text = texts.get(key) or uz.T.get(key) or key
    return text.format(**kwargs) if kwargs else text


def all_langs(key: str) -> set[str]:
    """Kalitning barcha tillardagi matnlari (tugma matni bo'yicha filtr uchun)."""
    return {_TEXTS[lang][key] for lang in LANGS if key in _TEXTS[lang]} | {uz.T[key]}
