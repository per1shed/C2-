import asyncio
import datetime as dt
import logging
import sys

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage

from config import load_settings
from database import fill_all_missed_days, get_users_without_mark_today, init_db
from handlers import router
from timezone_utils import TZ, now_local


def setup_logging() -> None:
    logging.basicConfig(level=logging.ERROR)
    logging.getLogger("aiogram").setLevel(logging.ERROR)


async def run_bot() -> None:
    settings = load_settings()
    await init_db()

    bot = Bot(
        token=settings.bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dp = Dispatcher(storage=MemoryStorage())
    dp.include_router(router)

    me = await bot.get_me()
    await fill_all_missed_days()
    print(f"🚀 Бот @{me.username} запущен ({TZ})")

    async def auto_zero_loop() -> None:
        while True:
            await asyncio.sleep(3600)
            await fill_all_missed_days()

    async def reminder_loop() -> None:
        last_reminder_key: tuple[dt.date, int] | None = None
        while True:
            await asyncio.sleep(30)
            now = now_local()
            today = now.date()
            reminder_key = (today, 21)
            if now.hour == 21 and now.minute < 2 and last_reminder_key != reminder_key:
                users = await get_users_without_mark_today()
                for user_id, _name in users:
                    try:
                        await bot.send_message(
                            user_id,
                            "⏰ <b>C2$</b>\n"
                            "Сегодня ещё не отмечено время. "
                            "Нажми «Отметить время» или «Отдых».",
                        )
                    except Exception:
                        pass
                last_reminder_key = reminder_key

    zero_task = asyncio.create_task(auto_zero_loop())
    reminder_task = asyncio.create_task(reminder_loop())

    try:
        await dp.start_polling(bot, drop_pending_updates=True)
    finally:
        zero_task.cancel()
        reminder_task.cancel()
        await bot.session.close()


def main() -> None:
    setup_logging()
    try:
        asyncio.run(run_bot())
    except KeyboardInterrupt:
        pass
    except RuntimeError as exc:
        print(f"❌ {exc}", file=sys.stderr)
        sys.exit(1)
    except Exception as exc:
        print(f"❌ Ошибка: {exc}", file=sys.stderr)
        sys.exit(1)
    print("🛑 Бот остановлен")


if __name__ == "__main__":
    main()
