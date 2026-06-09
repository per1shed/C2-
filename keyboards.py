from __future__ import annotations

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from timezone_utils import today_local
from work_types import WORK_TYPES

MONTH_NAMES = (
    "",
    "Январь",
    "Февраль",
    "Март",
    "Апрель",
    "Май",
    "Июнь",
    "Июль",
    "Август",
    "Сентябрь",
    "Октябрь",
    "Ноябрь",
    "Декабрь",
)

CHART_LABELS: dict[str, str] = {
    "heatmap": "Теплокарта",
    "line": "Активность",
    "types": "Типы",
    "compare": "Сравнение",
    "streak": "Серия",
    "weekday": "Ритм недели",
    "pulse": "Пульс",
}

CANCEL_BTN = InlineKeyboardButton(text="« Отмена", callback_data="action:cancel")
BACK_BTN = InlineKeyboardButton(text="« Назад", callback_data="action:back")


def cancel_row() -> list[InlineKeyboardButton]:
    return [CANCEL_BTN]


def back_row() -> list[InlineKeyboardButton]:
    return [BACK_BTN]


def main_menu_keyboard() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text="Отметить время", callback_data="menu:log"),
    )
    builder.row(
        InlineKeyboardButton(text="Отдых", callback_data="menu:rest"),
    )
    builder.row(
        InlineKeyboardButton(text="Статистика", callback_data="menu:stats"),
    )
    return builder.as_markup()


def stats_pick_keyboard() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text="Моя статистика", callback_data="stats:mode:my"
        ),
    )
    builder.row(
        InlineKeyboardButton(
            text="Общая статистика", callback_data="stats:mode:team"
        ),
    )
    builder.row(*back_row())
    return builder.as_markup()


def time_prompt_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[cancel_row()])


def work_type_keyboard() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for work_type, label in WORK_TYPES:
        builder.row(
            InlineKeyboardButton(
                text=label,
                callback_data=f"log:type:{work_type}",
            )
        )
    builder.row(*cancel_row())
    return builder.as_markup()


def rest_confirm_keyboard() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text="Да, отдых", callback_data="rest:confirm"),
    )
    builder.row(*cancel_row())
    return builder.as_markup()


def stats_view_keyboard(
    mode: str,
    year: int,
    month: int,
    *,
    active_chart: str | None = None,
    types_mode: str = "hours",
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    chart_ids = ("heatmap", "line", "types", "streak", "weekday", "pulse")
    if mode == "team":
        chart_ids = ("heatmap", "line", "types", "compare", "streak", "weekday", "pulse")

    row: list[InlineKeyboardButton] = []
    for chart_id in chart_ids:
        label = CHART_LABELS[chart_id]
        if chart_id == active_chart:
            label = f"• {label} •"
        row.append(
            InlineKeyboardButton(
                text=label,
                callback_data=f"chart:pick:{chart_id}",
            )
        )
        if len(row) == 2:
            builder.row(*row)
            row = []
    if row:
        builder.row(*row)

    if active_chart == "types":
        hours_label = "• по часам •" if types_mode == "hours" else "по часам"
        count_label = "• по количеству •" if types_mode == "count" else "по количеству"
        builder.row(
            InlineKeyboardButton(
                text=hours_label, callback_data="chart:types:hours"
            ),
            InlineKeyboardButton(
                text=count_label, callback_data="chart:types:count"
            ),
        )

    prev_month = month - 1 or 12
    prev_year = year - 1 if month == 1 else year
    next_month = month + 1 if month < 12 else 1
    next_year = year + 1 if month == 12 else year
    today = today_local()
    month_label = (
        MONTH_NAMES[month]
        if year == today.year
        else f"{MONTH_NAMES[month]} {year}"
    )
    builder.row(
        InlineKeyboardButton(
            text="◀️",
            callback_data=f"chart:nav:{prev_year}-{prev_month:02d}",
        ),
        InlineKeyboardButton(
            text=month_label,
            callback_data=f"chart:nav:{year}-{month:02d}",
        ),
        InlineKeyboardButton(
            text="▶️",
            callback_data=f"chart:nav:{next_year}-{next_month:02d}",
        ),
    )
    builder.row(*back_row())
    return builder.as_markup()
