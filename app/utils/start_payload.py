from dataclasses import dataclass


@dataclass
class StartPayload:
    raw: str = ""
    referrer_id: int | None = None  # ref_<tg_id>
    movie_code: int | None = None   # m<code>
    source: str | None = None       # ig_<nom> (Instagram reels manbasi)


def parse_start_payload(text: str | None) -> StartPayload:
    """`/start <payload>` dan: ref_123 | m1234 | ig_reel5."""
    parts = (text or "").split(maxsplit=1)
    raw = parts[1].strip() if len(parts) > 1 else ""
    result = StartPayload(raw=raw)
    if raw.startswith("ref_") and raw[4:].isdigit():
        result.referrer_id = int(raw[4:])
        result.source = "referral"
    elif raw.startswith("m") and raw[1:].isdigit():
        result.movie_code = int(raw[1:])
    elif raw:
        result.source = raw[:64]
    return result
