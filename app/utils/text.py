import html
import re


def esc(value) -> str:
    """Foydalanuvchi/admin kiritgan matnni HTML xabarga xavfsiz qo'yish (< > & belgilari).

    Telegram HTML rejimida bu belgilar escape qilinmasa, xabar umuman yuborilmaydi
    ("can't parse entities"), masalan ismi "<Ali>" yoki kino nomi "Tom & Jerry" bo'lsa.
    """
    return html.escape("" if value is None else str(value), quote=False)


_TAG = re.compile(r"<[^>]+>")


def tg_len(html_text: str) -> int:
    """Telegram sanaydigan uzunlik: teglar olib tashlangan, entity'lar ochilgan, UTF-16 birliklarda
    (emoji 2 ta hisoblanadi). Sarlavha (1024) va xabar (4096) limitlari shu bilan o'lchanadi."""
    return len(html.unescape(_TAG.sub("", html_text)).encode("utf-16-le")) // 2
