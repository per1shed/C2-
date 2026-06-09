from __future__ import annotations

import datetime as dt

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message, User

from charts import build_chart, chart_photo
from context import (
    content_key,
    get_last_bot_message,
    get_screen,
    set_last_bot_message,
    set_screen,
)
from database import (
    DayEntry,
    add_work_log,
    fill_all_missed_days,
    get_entry,
    get_today_hours,
    mark_rest_day,
    register_user,
)
from keyboards import (
    main_menu_keyboard,
    rest_confirm_keyboard,
    stats_pick_keyboard,
    stats_view_keyboard,
    time_prompt_keyboard,
    work_type_keyboard,
)
from texts import (
    format_team_stats_block,
    format_user_stats_block,
    main_menu_text,
)
from time_format import (
    MAX_MINUTES_PER_DAY,
    TIME_INPUT_HINT,
    duration_to_hours,
    format_duration,
    format_duration_clock,
    parse_time_input,
)
from timezone_utils import today_local
from work_types import WORK_TYPE_LABELS

router = Router()

UNEXPECTED_TEXT_MSG = (
    "Сейчас бот не ждёт текстового сообщения.\n"
    "Используйте кнопки под сообщениями или команду /start."
)

_EXPIRED_CALLBACK_MARKERS = (
    "query is too old",
    "query id is invalid",
    "response timeout expired",
)


class LogTime(StatesGroup):
    waiting_time = State()
    waiting_type = State()


async def safe_delete_message(message: Message, message_id: int) -> None:
    try:
        await message.bot.delete_message(message.chat.id, message_id)
    except TelegramBadRequest:
        pass


async def remove_duplicate_message(
    message: Message,
    user_id: int,
    slot: str,
    key: str,
    *,
    keep_message_id: int | None = None,
) -> None:
    prev = get_last_bot_message(user_id, slot)
    if not prev:
        return
    prev_id, prev_key = prev
    if prev_key != key:
        return
    if keep_message_id is not None and prev_id == keep_message_id:
        return
    await safe_delete_message(message, prev_id)


async def answer_text_unique(
    message: Message,
    user_id: int,
    slot: str,
    text: str,
    reply_markup=None,
) -> Message:
    key = content_key(text, reply_markup)
    await remove_duplicate_message(message, user_id, slot, key)
    sent = await message.answer(text, reply_markup=reply_markup)
    set_last_bot_message(user_id, slot, sent.message_id, key)
    return sent


async def edit_text_unique(
    message: Message,
    user_id: int,
    slot: str,
    text: str,
    reply_markup=None,
) -> None:
    key = content_key(text, reply_markup)
    await remove_duplicate_message(
        message,
        user_id,
        slot,
        key,
        keep_message_id=message.message_id,
    )
    await message.edit_text(text, reply_markup=reply_markup)
    set_last_bot_message(user_id, slot, message.message_id, key)


async def safe_callback_answer(
    callback: CallbackQuery,
    text: str | None = None,
    *,
    show_alert: bool = False,
) -> None:
    try:
        await callback.answer(text, show_alert=show_alert)
    except TelegramBadRequest as exc:
        msg = (exc.message or "").lower()
        if not any(marker in msg for marker in _EXPIRED_CALLBACK_MARKERS):
            raise


def display_name_from_user(user: User) -> str:
    if user.username:
        return f"@{user.username}"
    parts = [user.first_name or "", user.last_name or ""]
    return " ".join(p for p in parts if p).strip() or f"ID {user.id}"


async def ensure_user(message: Message) -> int | None:
    if not message.from_user:
        return None
    name = display_name_from_user(message.from_user)
    await register_user(message.from_user.id, name)
    await fill_all_missed_days()
    return message.from_user.id


async def ensure_user_callback(callback: CallbackQuery) -> int | None:
    if not callback.from_user:
        return None
    name = display_name_from_user(callback.from_user)
    await register_user(callback.from_user.id, name)
    await fill_all_missed_days()
    return callback.from_user.id


async def show_main_menu(target: Message, user_id: int) -> None:
    today_hours = await get_today_hours(user_id)
    set_screen(user_id, "menu")
    text = main_menu_text(today_hours)
    markup = main_menu_keyboard()
    await answer_text_unique(target, user_id, "menu", text, markup)


async def edit_main_menu(callback: CallbackQuery, user_id: int) -> None:
    if not callback.message:
        return
    today_hours = await get_today_hours(user_id)
    set_screen(user_id, "menu")
    await edit_text_unique(
        callback.message,
        user_id,
        "menu",
        main_menu_text(today_hours),
        main_menu_keyboard(),
    )


def time_prompt_text(today: dt.date, existing: DayEntry | None = None) -> str:
    date_label = today.strftime("%d.%m.%Y")
    text = (
        f"<b>Отметить время</b>\n"
        f"📅 {date_label}\n\n"
        f"Введите время кодинга:\n{TIME_INPUT_HINT}"
    )
    if existing is not None and not existing.is_rest and existing.hours > 0:
        text += (
            f"\n\nУже записано: <b>{format_duration(existing.hours)}</b> "
            f"(<code>{format_duration_clock(existing.hours)}</code>) — "
            "новое время <b>добавится</b>."
        )
    elif existing is not None and existing.is_rest:
        text += "\n\nСейчас отмечен <b>отдых</b> — новая запись заменит его."
    return text


async def ask_time_for_today(
    target: Message | CallbackQuery,
    state: FSMContext,
    user_id: int,
) -> None:
    set_screen(user_id, "log")
    today = today_local()
    existing = await get_entry(user_id, today)
    await state.update_data(entry_date=today.isoformat())
    await state.set_state(LogTime.waiting_time)
    text = time_prompt_text(today, existing)
    markup = time_prompt_keyboard()

    if isinstance(target, Message):
        await answer_text_unique(target, user_id, "log", text, markup)
    elif target.message:
        await edit_text_unique(target.message, user_id, "log", text, markup)


async def ask_work_type(
    message: Message,
    state: FSMContext,
    user_id: int,
    added_hours: float,
) -> None:
    set_screen(user_id, "log_type")
    await state.update_data(added_hours=added_hours)
    await state.set_state(LogTime.waiting_type)
    text = (
        f"Добавлено <b>{format_duration(added_hours)}</b>.\n"
        "Что делал?"
    )
    await answer_text_unique(
        message, user_id, "log_type", text, work_type_keyboard()
    )


async def send_stats_pick(target: Message | CallbackQuery, user_id: int) -> None:
    set_screen(user_id, "stats_pick")
    text = "<b>Статистика</b>\n\nВыберите режим:"
    markup = stats_pick_keyboard()
    if isinstance(target, Message):
        await answer_text_unique(target, user_id, "stats_pick", text, markup)
    elif target.message:
        await edit_text_unique(target.message, user_id, "stats_pick", text, markup)


async def _stats_view_content(
    user_id: int,
    mode: str,
    year: int,
    month: int,
) -> str:
    if mode == "my":
        return await format_user_stats_block(user_id)
    return await format_team_stats_block(user_id)


async def send_stats_view(
    target: Message | CallbackQuery,
    user_id: int,
    mode: str,
    year: int,
    month: int,
    *,
    active_chart: str | None = None,
    types_mode: str = "hours",
    force_new: bool = False,
) -> None:
    set_screen(
        user_id,
        "stats_view",
        stats_mode=mode,
        chart_year=year,
        chart_month=month,
        active_chart=active_chart,
        types_mode=types_mode,
    )
    text = await _stats_view_content(user_id, mode, year, month)
    markup = stats_view_keyboard(
        mode, year, month,
        active_chart=active_chart,
        types_mode=types_mode,
    )
    if isinstance(target, Message):
        await answer_text_unique(target, user_id, "stats_view", text, markup)
    elif target.message:
        if force_new:
            await answer_text_unique(
                target.message, user_id, "stats_view", text, markup
            )
        else:
            await edit_text_unique(
                target.message, user_id, "stats_view", text, markup
            )


async def _delete_if_photo(message: Message) -> None:
    if message.photo:
        try:
            await message.delete()
        except TelegramBadRequest:
            pass


async def send_chart(
    message: Message,
    user_id: int,
    chart_type: str,
    year: int,
    month: int,
    mode: str,
    types_mode: str,
    *,
    replace: bool = False,
) -> None:
    chart_key = (
        f"photo:{chart_type}:{year:04d}-{month:02d}:{mode}:{types_mode}"
    )
    await remove_duplicate_message(
        message,
        user_id,
        "chart",
        chart_key,
        keep_message_id=message.message_id if replace else None,
    )
    if replace:
        await _delete_if_photo(message)

    loading_msg = await message.answer("⏳ График строится...")
    try:
        png, caption = await build_chart(
            chart_type,
            year,
            month,
            user_id=user_id,
            mode=mode,
            types_mode=types_mode,
        )
        set_screen(
            user_id,
            "stats_chart",
            stats_mode=mode,
            chart_year=year,
            chart_month=month,
            active_chart=chart_type,
            types_mode=types_mode,
        )
        markup = stats_view_keyboard(
            mode, year, month,
            active_chart=chart_type,
            types_mode=types_mode,
        )
        sent = await message.answer_photo(
            chart_photo(png),
            caption=caption,
            reply_markup=markup,
        )
        set_last_bot_message(user_id, "chart", sent.message_id, chart_key)
    finally:
        try:
            await loading_msg.delete()
        except TelegramBadRequest:
            pass


async def handle_back(callback: CallbackQuery, user_id: int) -> None:
    ctx = get_screen(user_id)
    screen = ctx.get("screen", "menu")

    if screen == "stats_chart":
        mode = ctx.get("stats_mode", "my")
        year = int(ctx.get("chart_year", today_local().year))
        month = int(ctx.get("chart_month", today_local().month))
        types_mode = ctx.get("types_mode", "hours")
        if callback.message:
            await _delete_if_photo(callback.message)
            await send_stats_view(
                callback.message,
                user_id,
                mode,
                year,
                month,
                types_mode=types_mode,
                force_new=True,
            )
        return

    if screen == "stats_view":
        if callback.message:
            await send_stats_pick(callback, user_id)
        return

    if screen == "stats_pick":
        if callback.message:
            await edit_main_menu(callback, user_id)
        return

    if callback.message:
        await edit_main_menu(callback, user_id)


async def handle_cancel(callback: CallbackQuery, state: FSMContext, user_id: int) -> None:
    current_state = await state.get_state()
    ctx = get_screen(user_id)
    screen = ctx.get("screen", "menu")

    if current_state in (LogTime.waiting_time, LogTime.waiting_type):
        await state.clear()
        if callback.message:
            await edit_main_menu(callback, user_id)
        return

    if screen in ("rest", "log", "log_type"):
        await state.clear()
        if callback.message:
            await edit_main_menu(callback, user_id)
        return

    if callback.message:
        await edit_main_menu(callback, user_id)


async def restore_screen(message: Message, state: FSMContext, user_id: int) -> None:
    ctx = get_screen(user_id)
    screen = ctx.get("screen", "menu")

    if screen == "menu":
        await show_main_menu(message, user_id)
        return

    if screen == "stats_pick":
        await send_stats_pick(message, user_id)
        return

    if screen in ("stats_view", "stats_chart"):
        mode = ctx.get("stats_mode", "my")
        year = int(ctx.get("chart_year", today_local().year))
        month = int(ctx.get("chart_month", today_local().month))
        types_mode = ctx.get("types_mode", "hours")
        active_chart = ctx.get("active_chart")
        await send_stats_view(
            message, user_id, mode, year, month,
            active_chart=active_chart if screen == "stats_view" else None,
            types_mode=types_mode,
        )
        return

    if screen in ("log", "log_type"):
        await ask_time_for_today(message, state, user_id)
        return

    if screen == "rest":
        today = today_local()
        await answer_text_unique(
            message,
            user_id,
            "rest",
            f"Отметить <b>{today.strftime('%d.%m.%Y')}</b> как день отдыха?",
            rest_confirm_keyboard(),
        )
        return

    await show_main_menu(message, user_id)


@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext) -> None:
    user_id = await ensure_user(message)
    if user_id is None:
        return
    await state.clear()
    await show_main_menu(message, user_id)


@router.message(Command("log"))
async def cmd_log(message: Message, state: FSMContext) -> None:
    user_id = await ensure_user(message)
    if user_id is None:
        return
    await state.clear()
    await ask_time_for_today(message, state, user_id)


@router.message(Command("stats"))
async def cmd_stats(message: Message, state: FSMContext) -> None:
    user_id = await ensure_user(message)
    if user_id is None:
        return
    await state.clear()
    await send_stats_pick(message, user_id)


@router.callback_query(F.data == "action:cancel")
async def action_cancel(callback: CallbackQuery, state: FSMContext) -> None:
    await safe_callback_answer(callback)
    user_id = await ensure_user_callback(callback)
    if user_id is None:
        return
    await handle_cancel(callback, state, user_id)


@router.callback_query(F.data == "action:back")
async def action_back(callback: CallbackQuery, state: FSMContext) -> None:
    await safe_callback_answer(callback)
    user_id = await ensure_user_callback(callback)
    if user_id is None:
        return
    await handle_back(callback, user_id)


@router.callback_query(F.data == "menu:home")
async def menu_home(callback: CallbackQuery, state: FSMContext) -> None:
    await safe_callback_answer(callback)
    user_id = await ensure_user_callback(callback)
    if user_id is None:
        return
    await state.clear()
    if callback.message:
        await edit_main_menu(callback, user_id)


@router.callback_query(F.data == "menu:log")
async def menu_log(callback: CallbackQuery, state: FSMContext) -> None:
    await safe_callback_answer(callback)
    user_id = await ensure_user_callback(callback)
    if user_id is None:
        return
    await state.clear()
    if callback.message:
        await ask_time_for_today(callback, state, user_id)


@router.callback_query(F.data == "menu:rest")
async def menu_rest(callback: CallbackQuery, state: FSMContext) -> None:
    await safe_callback_answer(callback)
    user_id = await ensure_user_callback(callback)
    if user_id is None:
        return
    await state.clear()
    set_screen(user_id, "rest")
    today = today_local()
    if callback.message:
        text = f"Отметить <b>{today.strftime('%d.%m.%Y')}</b> как день отдыха?"
        await edit_text_unique(
            callback.message,
            user_id,
            "rest",
            text,
            rest_confirm_keyboard(),
        )


@router.callback_query(F.data == "rest:confirm")
async def rest_confirm(callback: CallbackQuery, state: FSMContext) -> None:
    await safe_callback_answer(callback)
    user_id = await ensure_user_callback(callback)
    if user_id is None or not callback.from_user:
        return

    today = today_local()
    name = display_name_from_user(callback.from_user)
    await mark_rest_day(user_id, today, name)
    await state.clear()
    set_screen(user_id, "menu")

    if callback.message:
        confirm_text = f"✅ {today.strftime('%d.%m.%Y')}: <b>день отдыха</b>."
        await edit_text_unique(
            callback.message, user_id, "action_result", confirm_text
        )
        today_hours = await get_today_hours(user_id)
        await answer_text_unique(
            callback.message,
            user_id,
            "menu",
            main_menu_text(today_hours),
            main_menu_keyboard(),
        )


@router.callback_query(F.data == "menu:stats")
async def menu_stats(callback: CallbackQuery, state: FSMContext) -> None:
    await safe_callback_answer(callback)
    user_id = await ensure_user_callback(callback)
    if user_id is None:
        return
    await state.clear()
    if callback.message:
        await send_stats_pick(callback, user_id)


@router.callback_query(F.data.startswith("stats:mode:"))
async def stats_mode_pick(callback: CallbackQuery, state: FSMContext) -> None:
    await safe_callback_answer(callback)
    user_id = await ensure_user_callback(callback)
    if user_id is None:
        return

    mode = callback.data.split(":")[-1]
    today = today_local()
    if callback.message:
        await send_stats_view(
            callback, user_id, mode, today.year, today.month
        )


@router.callback_query(F.data.startswith("chart:pick:"))
async def chart_pick(callback: CallbackQuery, state: FSMContext) -> None:
    await safe_callback_answer(callback)
    user_id = await ensure_user_callback(callback)
    if user_id is None or not callback.message:
        return

    chart_type = callback.data.split(":")[-1]
    ctx = get_screen(user_id)
    mode = ctx.get("stats_mode", "my")
    year = int(ctx.get("chart_year", today_local().year))
    month = int(ctx.get("chart_month", today_local().month))
    types_mode = ctx.get("types_mode", "hours")

    replace = callback.message.photo is not None
    await send_chart(
        callback.message,
        user_id,
        chart_type,
        year,
        month,
        mode,
        types_mode,
        replace=replace,
    )


@router.callback_query(F.data.startswith("chart:types:"))
async def chart_types_toggle(callback: CallbackQuery, state: FSMContext) -> None:
    await safe_callback_answer(callback)
    user_id = await ensure_user_callback(callback)
    if user_id is None or not callback.message:
        return

    types_mode = callback.data.split(":")[-1]
    ctx = get_screen(user_id)
    mode = ctx.get("stats_mode", "my")
    year = int(ctx.get("chart_year", today_local().year))
    month = int(ctx.get("chart_month", today_local().month))
    chart_type = ctx.get("active_chart", "types")

    await send_chart(
        callback.message,
        user_id,
        chart_type,
        year,
        month,
        mode,
        types_mode,
        replace=True,
    )


@router.callback_query(F.data.startswith("chart:nav:"))
async def chart_nav(callback: CallbackQuery, state: FSMContext) -> None:
    await safe_callback_answer(callback)
    user_id = await ensure_user_callback(callback)
    if user_id is None or not callback.message:
        return

    ym = callback.data.split(":")[-1]
    year, month = map(int, ym.split("-"))
    ctx = get_screen(user_id)
    mode = ctx.get("stats_mode", "my")
    types_mode = ctx.get("types_mode", "hours")
    active_chart = ctx.get("active_chart")

    if active_chart and ctx.get("screen") == "stats_chart":
        await send_chart(
            callback.message,
            user_id,
            active_chart,
            year,
            month,
            mode,
            types_mode,
            replace=True,
        )
    else:
        await send_stats_view(
            callback, user_id, mode, year, month, types_mode=types_mode
        )


@router.message(LogTime.waiting_time)
async def log_time_input(message: Message, state: FSMContext) -> None:
    user_id = await ensure_user(message)
    if user_id is None:
        return

    today = today_local()
    data = await state.get_data()
    entry_date = dt.date.fromisoformat(data.get("entry_date", today.isoformat()))
    if entry_date != today:
        await state.clear()
        await answer_text_unique(
            message,
            user_id,
            "menu",
            "Отметить можно только сегодня.",
            main_menu_keyboard(),
        )
        return

    parsed = parse_time_input(message.text or "")
    if parsed is None:
        await answer_text_unique(
            message,
            user_id,
            "log",
            f"Не удалось разобрать время.\n\n{TIME_INPUT_HINT}",
            time_prompt_keyboard(),
        )
        return

    hours_int, minutes = parsed
    added_hours = duration_to_hours(hours_int, minutes)
    existing = await get_entry(user_id, today)
    current_hours = 0.0
    if existing is not None and not existing.is_rest:
        current_hours = existing.hours

    if round((current_hours + added_hours) * 60) > MAX_MINUTES_PER_DAY:
        await answer_text_unique(
            message,
            user_id,
            "log",
            (
                f"Сумма за день не может превышать 24 часа.\n"
                f"Сейчас записано: <b>{format_duration(current_hours)}</b>."
            ),
            time_prompt_keyboard(),
        )
        return

    await ask_work_type(message, state, user_id, added_hours)


@router.callback_query(F.data.startswith("log:type:"), LogTime.waiting_type)
async def log_type_pick(callback: CallbackQuery, state: FSMContext) -> None:
    await safe_callback_answer(callback)
    user_id = await ensure_user_callback(callback)
    if user_id is None or not callback.from_user or not callback.message:
        return

    work_type = callback.data.split(":")[-1]
    data = await state.get_data()
    added_hours = float(data.get("added_hours", 0))
    today = today_local()
    name = display_name_from_user(callback.from_user)
    type_label = WORK_TYPE_LABELS.get(work_type, work_type)

    await add_work_log(user_id, today, added_hours, work_type, name)
    await state.clear()
    set_screen(user_id, "menu")

    total = await get_today_hours(user_id)
    confirm_text = (
        f"✅ <b>{format_duration(added_hours)}</b> · {type_label}\n"
        f"Сегодня всего: <b>{format_duration(total)}</b>"
    )
    await edit_text_unique(
        callback.message, user_id, "action_result", confirm_text
    )
    await answer_text_unique(
        callback.message,
        user_id,
        "menu",
        main_menu_text(total),
        main_menu_keyboard(),
    )


@router.message(F.text)
async def unexpected_text(message: Message, state: FSMContext) -> None:
    if not message.from_user or not message.text:
        return
    if message.text.startswith("/"):
        return

    current = await state.get_state()
    if current in (LogTime.waiting_time.state, LogTime.waiting_type.state):
        return

    user_id = await ensure_user(message)
    if user_id is None:
        return

    await message.answer(UNEXPECTED_TEXT_MSG)
    await restore_screen(message, state, user_id)
