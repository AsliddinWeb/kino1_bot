import hmac

from aiogram import Bot, Dispatcher
from aiogram.webhook.aiohttp_server import SimpleRequestHandler, setup_application
from aiohttp import web
from sqlalchemy import text

from app.config import settings
from app.db.models import Ad, AdClick
from app.db.session import engine, session_factory
from app.services import ads as ads_service


async def health(_: web.Request) -> web.Response:
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
    except Exception:
        return web.json_response({"status": "db_error"}, status=503)
    return web.json_response({"status": "ok"})


async def ad_redirect(request: web.Request) -> web.Response:
    """Reklama tugmasi bosilganda: bosishni hisoblab, haqiqiy havolaga yo'naltiradi (imzo tekshiriladi)."""
    try:
        ad_id, idx, user_id = (int(request.match_info[k]) for k in ("ad_id", "idx", "user_id"))
    except ValueError:
        raise web.HTTPNotFound()
    if not hmac.compare_digest(request.query.get("s", ""), ads_service.sign(ad_id, idx, user_id)):
        raise web.HTTPNotFound()
    async with session_factory() as session:
        ad = await session.get(Ad, ad_id)
        if ad is None or not ad.buttons or idx >= len(ad.buttons):
            raise web.HTTPNotFound()
        session.add(AdClick(ad_id=ad_id, user_id=user_id))
        await session.commit()
        url = ad.buttons[idx]["url"]
    raise web.HTTPFound(url)


def build_web_app(bot: Bot, dp: Dispatcher, webhook: bool) -> web.Application:
    app = web.Application()
    app.router.add_get("/health", health)
    app.router.add_get("/r/{ad_id}/{idx}/{user_id}", ad_redirect)
    if webhook:
        SimpleRequestHandler(
            dispatcher=dp, bot=bot, secret_token=settings.webhook_secret or None
        ).register(app, path=settings.webhook_path)
        setup_application(app, dp, bot=bot)
    return app
