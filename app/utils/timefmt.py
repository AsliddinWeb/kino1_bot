from datetime import datetime

from app.config import settings


def fmt_dt(dt: datetime | None, with_time: bool = True) -> str | None:
    if dt is None:
        return None
    local = dt.astimezone(settings.tz)
    return local.strftime("%d.%m.%Y %H:%M" if with_time else "%d.%m.%Y")
