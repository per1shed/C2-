from __future__ import annotations

from database import (
    get_display_name,
    get_partner_id,
    get_user_stats,
)
from time_format import format_duration


async def format_user_stats_block(
    user_id: int,
    *,
    heading: str | None = None,
) -> str:
    stats = await get_user_stats(user_id)
    name = await get_display_name(user_id) or f"ID {user_id}"
    header = heading if heading is not None else name
    best = float(stats["best_day"])
    streak = int(stats["streak"])

    return "\n".join(
        [
            f"<b>{header}</b>",
            f"Сегодня: <b>{format_duration(float(stats['today_hours']))}</b>",
            f"В этом месяце: <b>{format_duration(float(stats['month_hours']))}</b>",
            f"Всего часов: <b>{format_duration(float(stats['total_hours']))}</b>",
            f"Серия: <b>{streak}</b> дн.",
            f"Рекорд за день: <b>{format_duration(best) if best > 0 else '—'}</b>",
        ]
    )


def _comparison_line(my_hours: float, partner_hours: float) -> str:
    diff = my_hours - partner_hours
    if diff > 0:
        return f"🏆 Ты впереди на <b>{format_duration(diff)}</b>"
    if diff < 0:
        return f"⚡ Партнёр обгоняет на <b>{format_duration(-diff)}</b>"
    return "🤝 Ничья по часам за месяц"


def _streak_comparison_line(my_streak: int, partner_streak: int) -> str:
    if my_streak > partner_streak:
        return f"🏆 Ты впереди по серии на <b>{my_streak - partner_streak}</b> дн."
    if partner_streak > my_streak:
        return f"⚡ Партнёр впереди по серии на <b>{partner_streak - my_streak}</b> дн."
    return "🤝 Равная серия"


async def format_team_stats_block(viewer_id: int) -> str:
    my_stats = await get_user_stats(viewer_id)
    my_name = await get_display_name(viewer_id) or "Ты"
    partner_id = await get_partner_id(viewer_id)

    blocks = [
        "<b>Общая статистика</b>",
        "",
        await format_user_stats_block(viewer_id, heading=my_name),
    ]

    if partner_id is None:
        blocks.extend(["", "Партнёр ещё не подключился — пусть нажмёт /start."])
        return "\n".join(blocks)

    partner_name = await get_display_name(partner_id) or "Партнёр"
    partner_stats = await get_user_stats(partner_id)
    blocks.extend(
        [
            "",
            await format_user_stats_block(partner_id, heading=partner_name),
            "",
            "<b>Сравнение</b>",
            (
                f"{my_name}: месяц <b>{format_duration(float(my_stats['month_hours']))}</b>"
                f" · серия <b>{my_stats['streak']}</b> дн."
            ),
            (
                f"{partner_name}: месяц <b>{format_duration(float(partner_stats['month_hours']))}</b>"
                f" · серия <b>{partner_stats['streak']}</b> дн."
            ),
            _comparison_line(
                float(my_stats["month_hours"]),
                float(partner_stats["month_hours"]),
            ),
            _streak_comparison_line(
                int(my_stats["streak"]),
                int(partner_stats["streak"]),
            ),
        ]
    )
    return "\n".join(blocks)


def main_menu_text(today_hours: float) -> str:
    today_label = format_duration(today_hours) if today_hours > 0 else "0м"
    return (
        f"<b>C2$</b>\n"
        f"Сегодня: <b>{today_label}</b>"
    )
