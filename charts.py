from __future__ import annotations

import asyncio
import calendar
import datetime as dt
import io
from typing import TYPE_CHECKING

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.patches import Circle, FancyBboxPatch

from database import (
    DayEntry,
    fill_missed_days_for_month,
    get_display_name,
    get_month_entries,
    get_month_work_logs,
    get_registered_users,
    get_type_breakdown,
)
from keyboards import MONTH_NAMES
from time_format import format_duration
from work_types import WORK_TYPE_IDS, WORK_TYPE_LABELS

if TYPE_CHECKING:
    from aiogram.types import BufferedInputFile

BG = "#0a0e0a"
PANEL = "#0f1410"
GRID = "#1a2f1a"
NEON_GREEN = "#00ff41"
NEON_CYAN = "#00e5ff"
EMPTY_COLOR = "#161b22"
REST_COLOR = "#1e3a5f"
LEVEL_COLORS = {
    0: EMPTY_COLOR,
    1: "#0e4429",  # мало (~1ч)
    2: "#006d32",  # средне (~3ч)
    3: "#26a641",  # хорошо (5+)
    4: "#39d353",  # отлично (7+)
}
USER_COLORS = (NEON_GREEN, NEON_CYAN)
TEXT_COLOR = "#8fbc8f"
TITLE_COLOR = "#00ff41"

CHART_TITLES = {
    "heatmap": "Теплокарта",
    "line": "Активность",
    "types": "Типы работы",
    "compare": "Сравнение",
    "streak": "Серия",
    "weekday": "Ритм недели",
    "pulse": "Пульс",
}


def _setup_hacker_axes(ax: plt.Axes, title: str, *, grid: bool = True) -> None:
    ax.set_facecolor(PANEL)
    ax.tick_params(colors=TEXT_COLOR, labelsize=8)
    ax.title.set_color(TITLE_COLOR)
    ax.title.set_fontsize(12)
    ax.title.set_fontweight("bold")
    ax.set_title(title, pad=14)
    for spine in ax.spines.values():
        spine.set_color(GRID)
    if grid:
        ax.set_axisbelow(True)
        ax.grid(True, color=GRID, linestyle="--", linewidth=0.5, alpha=0.45, zorder=0)


def _save_fig(fig: plt.Figure, *, use_tight_layout: bool = True) -> bytes:
    buf = io.BytesIO()
    fig.patch.set_facecolor(BG)
    if use_tight_layout:
        plt.tight_layout()
    fig.savefig(buf, format="png", dpi=150, facecolor=BG)
    plt.close(fig)
    buf.seek(0)
    return buf.read()


def _entry_for_day(entries: dict[dt.date, DayEntry], day: dt.date) -> DayEntry:
    return entries.get(day, DayEntry(0.0, False))


def _month_days(year: int, month: int) -> list[dt.date]:
    _, last_day = calendar.monthrange(year, month)
    return [dt.date(year, month, day) for day in range(1, last_day + 1)]


def _hours_to_level(hours: float) -> int:
    if hours < 2:
        return 1
    if hours < 4.5:
        return 2
    if hours < 7:
        return 3
    return 4


def _build_github_grid(
    entries: dict[dt.date, DayEntry],
    year: int,
    month: int,
) -> tuple[list[list[int | None]], int]:
    _, last_day = calendar.monthrange(year, month)
    first_weekday = dt.date(year, month, 1).weekday()
    n_weeks = (last_day + first_weekday + 6) // 7
    grid: list[list[int | None]] = [[None] * n_weeks for _ in range(7)]

    for day in range(1, last_day + 1):
        entry_date = dt.date(year, month, day)
        week_idx = (day - 1 + first_weekday) // 7
        row = entry_date.weekday()
        entry = _entry_for_day(entries, entry_date)
        if entry.is_rest:
            grid[row][week_idx] = -1
        elif entry.hours > 0:
            grid[row][week_idx] = _hours_to_level(entry.hours)
        else:
            grid[row][week_idx] = 0

    return grid, n_weeks


def _cell_color(level: int) -> str:
    if level == -1:
        return REST_COLOR
    return LEVEL_COLORS.get(level, EMPTY_COLOR)


def _draw_github_heatmap_on_ax(
    ax: plt.Axes,
    entries: dict[dt.date, DayEntry],
    year: int,
    month: int,
    *,
    show_day_labels: bool = True,
) -> tuple[float, float]:
    grid, n_weeks = _build_github_grid(entries, year, month)
    cell_size = 0.82
    gap = 0.28
    step = cell_size + gap

    for row in range(7):
        for col in range(n_weeks):
            level = grid[row][col]
            if level is None:
                continue
            x = col * step
            y = (6 - row) * step
            rect = FancyBboxPatch(
                (x, y),
                cell_size,
                cell_size,
                boxstyle="square,pad=0",
                facecolor=_cell_color(level),
                edgecolor="none",
                linewidth=0,
            )
            ax.add_patch(rect)

    width = n_weeks * step - gap
    height = 7 * step - gap
    ax.set_xlim(-0.15, width + 0.15)
    ax.set_ylim(-0.15, height + 0.15)
    ax.set_aspect("equal")
    ax.axis("off")

    if show_day_labels:
        day_labels = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]
        for row, label in enumerate(day_labels):
            y = (6 - row) * step + cell_size / 2
            ax.text(-0.35, y, label, ha="right", va="center", color=TEXT_COLOR, fontsize=7)

    return width, height


LEGEND_ITEMS: tuple[tuple[int, str], ...] = (
    (0, "нет активности"),
    (1, "мало · ~1ч"),
    (2, "средне · ~3ч"),
    (3, "хорошо · 5+ч"),
    (4, "отлично · 7+ч"),
    (-1, "отдых"),
)


def _draw_figure_color_legend(fig: plt.Figure) -> None:
    legend_ax = fig.add_axes([0.04, 0.02, 0.92, 0.13])
    legend_ax.set_facecolor(BG)
    legend_ax.set_xlim(0, 1)
    legend_ax.set_ylim(0, 1)
    legend_ax.axis("off")

    cell = 0.055
    col_width = 1 / 3
    for idx, (level, label) in enumerate(LEGEND_ITEMS):
        row = idx // 3
        col = idx % 3
        x = col * col_width + 0.02
        y = 0.58 - row * 0.48
        legend_ax.add_patch(
            FancyBboxPatch(
                (x, y),
                cell,
                cell,
                boxstyle="square,pad=0",
                facecolor=_cell_color(level),
                edgecolor="none",
                transform=legend_ax.transAxes,
            )
        )
        legend_ax.text(
            x + cell + 0.015,
            y + cell / 2,
            label,
            transform=legend_ax.transAxes,
            ha="left",
            va="center",
            color=TEXT_COLOR,
            fontsize=7,
        )


def _render_heatmap(
    entries: dict[dt.date, DayEntry],
    title: str,
    year: int,
    month: int,
) -> bytes:
    _, n_weeks = _build_github_grid(entries, year, month)
    fig_w = max(4.8, n_weeks * 0.55 + 1.6)
    fig = plt.figure(figsize=(fig_w, 3.8))
    fig.patch.set_facecolor(BG)
    heatmap_ax = fig.add_axes([0.08, 0.18, 0.88, 0.72])
    heatmap_ax.set_facecolor(BG)
    heatmap_ax.set_title(title, color=TITLE_COLOR, fontsize=11, fontweight="bold", pad=8)
    _draw_github_heatmap_on_ax(heatmap_ax, entries, year, month)
    _draw_figure_color_legend(fig)
    return _save_fig(fig, use_tight_layout=False)


def _render_team_heatmap(
    users_series: list[tuple[str, dict[dt.date, DayEntry]]],
    title: str,
    year: int,
    month: int,
) -> bytes:
    if not users_series:
        raise ValueError("No users for team heatmap")

    _, n_weeks = _build_github_grid(users_series[0][1], year, month)
    fig_w = max(9.0, n_weeks * 0.9 + 3.5)
    fig = plt.figure(figsize=(fig_w, 4.2))
    fig.patch.set_facecolor(BG)
    fig.suptitle(title, color=TITLE_COLOR, fontsize=11, fontweight="bold", y=0.97)

    panel_count = min(len(users_series), 2)
    panel_width = 0.38
    panel_height = 0.58
    top = 0.22
    gap = 0.08
    start_x = 0.08 if panel_count == 1 else 0.06

    for idx in range(panel_count):
        name, entries = users_series[idx]
        left = start_x + idx * (panel_width + gap)
        ax = fig.add_axes([left, top, panel_width, panel_height])
        ax.set_facecolor(BG)
        ax.set_title(
            name,
            color=USER_COLORS[idx % len(USER_COLORS)],
            fontsize=10,
            fontweight="bold",
            pad=6,
        )
        _draw_github_heatmap_on_ax(
            ax,
            entries,
            year,
            month,
            show_day_labels=(idx == 0),
        )

    _draw_figure_color_legend(fig)
    return _save_fig(fig, use_tight_layout=False)


def _render_line_chart(
    entries: dict[dt.date, DayEntry],
    title: str,
    year: int,
    month: int,
) -> bytes:
    days = _month_days(year, month)
    hours = [_entry_for_day(entries, d).hours for d in days]
    x = np.arange(1, len(days) + 1)

    fig, ax = plt.subplots(figsize=(11, 4))
    _setup_hacker_axes(ax, title)
    ax.fill_between(x, hours, alpha=0.12, color=NEON_GREEN, zorder=2)
    ax.plot(x, hours, color=NEON_GREEN, linewidth=2, marker="o", markersize=4, zorder=3)
    for xi, h in zip(x, hours):
        if h > 0:
            ax.plot(xi, h, "o", color=NEON_CYAN, markersize=7, alpha=0.35, zorder=3)
    ax.set_xlabel("День", color=TEXT_COLOR)
    ax.set_ylabel("Часы", color=TEXT_COLOR)
    ax.set_xlim(0.5, len(days) + 0.5)
    return _save_fig(fig)


def _render_team_sum_line_chart(
    users_series: list[tuple[str, dict[dt.date, DayEntry]]],
    title: str,
    year: int,
    month: int,
) -> bytes:
    days = _month_days(year, month)
    hours = [
        sum(_entry_for_day(entries, d).hours for _, entries in users_series)
        for d in days
    ]
    x = np.arange(1, len(days) + 1)

    fig, ax = plt.subplots(figsize=(11, 4))
    _setup_hacker_axes(ax, title)
    ax.fill_between(x, hours, alpha=0.12, color=NEON_CYAN, zorder=2)
    ax.plot(x, hours, color=NEON_CYAN, linewidth=2, marker="o", markersize=4, zorder=3)
    for xi, h in zip(x, hours):
        if h > 0:
            ax.plot(xi, h, "o", color=NEON_GREEN, markersize=7, alpha=0.35, zorder=3)
    ax.set_xlabel("День", color=TEXT_COLOR)
    ax.set_ylabel("Часы (суммарно)", color=TEXT_COLOR)
    ax.set_xlim(0.5, len(days) + 0.5)
    return _save_fig(fig)


def _render_compare_chart(
    users_series: list[tuple[str, dict[dt.date, DayEntry]]],
    title: str,
    year: int,
    month: int,
) -> bytes:
    days = _month_days(year, month)
    x = np.arange(1, len(days) + 1)

    fig, ax = plt.subplots(figsize=(11, 4.5))
    _setup_hacker_axes(ax, title)

    for idx, (name, entries) in enumerate(users_series):
        hours = [_entry_for_day(entries, d).hours for d in days]
        color = USER_COLORS[idx % len(USER_COLORS)]
        ax.plot(
            x, hours, label=name, color=color, linewidth=2,
            marker="o", markersize=3, alpha=0.9, zorder=3,
        )

    ax.set_xlabel("День", color=TEXT_COLOR)
    ax.set_ylabel("Часы", color=TEXT_COLOR)
    ax.legend(facecolor=PANEL, edgecolor=GRID, labelcolor=TEXT_COLOR, fontsize=8)
    return _save_fig(fig)


def _render_types_donut(
    breakdown: dict[str, dict[str, float | int]],
    title: str,
    *,
    mode: str,
) -> bytes:
    labels: list[str] = []
    values: list[float] = []
    colors = ["#00ff41", "#00e5ff", "#39ff14", "#00bfff", "#7fff00"]

    for idx, work_type in enumerate(WORK_TYPE_IDS):
        val = float(breakdown[work_type]["hours" if mode == "hours" else "count"])
        if val > 0:
            labels.append(WORK_TYPE_LABELS[work_type])
            values.append(val)

    fig, ax = plt.subplots(figsize=(7, 7))
    ax.set_facecolor(PANEL)
    fig.patch.set_facecolor(BG)

    if not values:
        ax.text(
            0.5, 0.5, "Нет данных", ha="center", va="center",
            color=TEXT_COLOR, fontsize=14, transform=ax.transAxes,
        )
        ax.set_title(title, color=TITLE_COLOR, fontsize=12, fontweight="bold")
        ax.axis("off")
        return _save_fig(fig)

    wedges, texts = ax.pie(
        values,
        labels=labels,
        colors=colors[: len(values)],
        startangle=90,
        wedgeprops=dict(width=0.45, edgecolor=BG, linewidth=2),
        textprops=dict(color=TEXT_COLOR, fontsize=9),
    )
    centre = Circle((0, 0), 0.55, fc=PANEL, ec=GRID)
    ax.add_patch(centre)
    total = sum(values)
    center_label = format_duration(total) if mode == "hours" else f"{int(total)}"
    ax.text(0, 0.05, center_label, ha="center", va="center", color=NEON_GREEN, fontsize=14)
    ax.text(0, -0.15, "по часам" if mode == "hours" else "отметок", ha="center", va="center", color=TEXT_COLOR, fontsize=8)
    ax.set_title(title, color=TITLE_COLOR, fontsize=12, fontweight="bold", pad=16)
    return _save_fig(fig)


def _weekday_averages(
    entries: dict[dt.date, DayEntry],
    days: list[dt.date],
) -> list[float]:
    totals = [0.0] * 7
    counts = [0] * 7
    for day in days:
        entry = _entry_for_day(entries, day)
        if entry.hours > 0 and not entry.is_rest:
            totals[day.weekday()] += entry.hours
            counts[day.weekday()] += 1
    return [totals[i] / counts[i] if counts[i] else 0.0 for i in range(7)]


def _draw_streak_row(
    ax: plt.Axes,
    entries: dict[dt.date, DayEntry],
    days: list[dt.date],
    *,
    title: str | None = None,
    title_color: str = TITLE_COLOR,
) -> None:
    ax.set_facecolor(PANEL)
    ax.set_xlim(-0.5, len(days) - 0.5)
    ax.set_ylim(-0.5, 0.5)
    ax.axis("off")
    if title:
        ax.set_title(title, color=title_color, fontsize=9, fontweight="bold", pad=4)

    for i, day in enumerate(days):
        entry = _entry_for_day(entries, day)
        if entry.is_rest:
            color = REST_COLOR
        elif entry.hours > 0:
            color = NEON_GREEN
        else:
            color = EMPTY_COLOR
        circle = Circle((i, 0), 0.32, facecolor=color, edgecolor=GRID, linewidth=0.8)
        ax.add_patch(circle)
        if i % max(1, len(days) // 10) == 0:
            ax.text(i, -0.75, str(day.day), ha="center", color=TEXT_COLOR, fontsize=7)


def _render_streak_chart(
    entries: dict[dt.date, DayEntry],
    title: str,
    year: int,
    month: int,
) -> bytes:
    days = _month_days(year, month)
    fig, ax = plt.subplots(figsize=(11, 2.2))
    fig.patch.set_facecolor(BG)
    ax.set_title(title, color=TITLE_COLOR, fontsize=12, fontweight="bold", pad=12)
    _draw_streak_row(ax, entries, days)

    legend_y = -1.2
    ax.text(-0.5, legend_y, "● рабочий", color=NEON_GREEN, fontsize=8)
    ax.text(len(days) * 0.25, legend_y, "● отдых", color=REST_COLOR, fontsize=8)
    ax.text(len(days) * 0.55, legend_y, "● пропуск", color=EMPTY_COLOR, fontsize=8)
    return _save_fig(fig)


def _render_team_streak_chart(
    users_series: list[tuple[str, dict[dt.date, DayEntry]]],
    title: str,
    year: int,
    month: int,
) -> bytes:
    days = _month_days(year, month)
    n_users = len(users_series)
    fig_h = 1.6 * n_users + 0.8
    fig, axes = plt.subplots(n_users, 1, figsize=(11, fig_h), squeeze=False)
    fig.patch.set_facecolor(BG)
    fig.suptitle(title, color=TITLE_COLOR, fontsize=11, fontweight="bold", y=0.98)

    for idx, (name, entries) in enumerate(users_series):
        _draw_streak_row(
            axes[idx, 0],
            entries,
            days,
            title=name,
            title_color=USER_COLORS[idx % len(USER_COLORS)],
        )

    axes[-1, 0].text(
        -0.5,
        -1.2,
        "● рабочий   ● отдых   ● пропуск",
        color=TEXT_COLOR,
        fontsize=8,
    )
    return _save_fig(fig)


def _render_weekday_radar(
    entries: dict[dt.date, DayEntry],
    title: str,
    year: int,
    month: int,
) -> bytes:
    days = _month_days(year, month)
    values = _weekday_averages(entries, days)
    labels = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]
    angles = np.linspace(0, 2 * np.pi, 7, endpoint=False).tolist()
    values_cycle = values + values[:1]
    angles_cycle = angles + angles[:1]

    fig, ax = plt.subplots(figsize=(6, 6), subplot_kw=dict(polar=True))
    ax.set_facecolor(PANEL)
    fig.patch.set_facecolor(BG)
    ax.plot(angles_cycle, values_cycle, color=NEON_GREEN, linewidth=2)
    ax.fill(angles_cycle, values_cycle, color=NEON_GREEN, alpha=0.2)
    ax.set_xticks(angles)
    ax.set_xticklabels(labels, color=TEXT_COLOR, fontsize=9)
    ax.tick_params(colors=TEXT_COLOR)
    ax.grid(color=GRID)
    ax.spines["polar"].set_color(GRID)
    ax.set_title(title, color=TITLE_COLOR, fontsize=12, fontweight="bold", pad=20)
    return _save_fig(fig)


def _render_team_weekday_radar(
    users_series: list[tuple[str, dict[dt.date, DayEntry]]],
    title: str,
    year: int,
    month: int,
) -> bytes:
    days = _month_days(year, month)
    labels = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]
    angles = np.linspace(0, 2 * np.pi, 7, endpoint=False).tolist()
    angles_cycle = angles + angles[:1]

    fig, ax = plt.subplots(figsize=(7, 7), subplot_kw=dict(polar=True))
    ax.set_facecolor(PANEL)
    fig.patch.set_facecolor(BG)

    for idx, (name, entries) in enumerate(users_series):
        values = _weekday_averages(entries, days)
        values_cycle = values + values[:1]
        color = USER_COLORS[idx % len(USER_COLORS)]
        ax.plot(angles_cycle, values_cycle, color=color, linewidth=2, label=name)
        ax.fill(angles_cycle, values_cycle, color=color, alpha=0.1)

    ax.set_xticks(angles)
    ax.set_xticklabels(labels, color=TEXT_COLOR, fontsize=9)
    ax.tick_params(colors=TEXT_COLOR)
    ax.grid(color=GRID)
    ax.spines["polar"].set_color(GRID)
    ax.set_title(title, color=TITLE_COLOR, fontsize=12, fontweight="bold", pad=20)
    ax.legend(
        loc="upper right",
        bbox_to_anchor=(1.25, 1.1),
        facecolor=PANEL,
        edgecolor=GRID,
        labelcolor=TEXT_COLOR,
        fontsize=8,
    )
    return _save_fig(fig)


def _render_pulse_chart(
    user_id: int,
    logs: list,
    title: str,
    year: int,
    month: int,
) -> bytes:
    _, last_day = calendar.monthrange(year, month)
    first_weekday = dt.date(year, month, 1).weekday()
    week_count = (last_day + first_weekday + 6) // 7
    week_labels = [f"{i + 1}-я нед." for i in range(week_count)]
    week_counts = [0] * week_count

    for log in logs:
        week_idx = (log.entry_date.day + first_weekday - 1) // 7
        if 0 <= week_idx < week_count:
            week_counts[week_idx] += 1

    x = np.arange(week_count)
    fig, ax = plt.subplots(figsize=(10, 4))
    _setup_hacker_axes(ax, title)
    ax.fill_between(x, week_counts, color=NEON_CYAN, alpha=0.25, zorder=2)
    ax.plot(x, week_counts, color=NEON_CYAN, linewidth=2, zorder=3)
    ax.set_xticks(x)
    ax.set_xticklabels(week_labels[:week_count], fontsize=8)
    ax.set_xlabel("Неделя месяца", color=TEXT_COLOR)
    ax.set_ylabel("Отметок времени", color=TEXT_COLOR)
    ax.text(
        0.5,
        -0.22,
        "Сколько раз отмечали время за каждую неделю",
        transform=ax.transAxes,
        ha="center",
        color=TEXT_COLOR,
        fontsize=8,
    )
    return _save_fig(fig)


async def _load_user_month(user_id: int, year: int, month: int) -> tuple[str, dict[dt.date, DayEntry]]:
    name = await get_display_name(user_id) or f"ID {user_id}"
    await fill_missed_days_for_month(user_id, name, year, month)
    entries = await get_month_entries(user_id, year, month)
    return name, entries


async def _load_users_month_data(
    year: int, month: int,
) -> list[tuple[int, str, dict[dt.date, DayEntry]]]:
    result: list[tuple[int, str, dict[dt.date, DayEntry]]] = []
    for user_id, name in await get_registered_users():
        display, entries = await _load_user_month(user_id, year, month)
        result.append((user_id, display or name, entries))
    return result


async def build_chart(
    chart_type: str,
    year: int,
    month: int,
    *,
    user_id: int | None = None,
    mode: str = "team",
    types_mode: str = "hours",
) -> tuple[bytes, str]:
    title_suffix = f"{MONTH_NAMES[month]} {year}"
    chart_title = CHART_TITLES.get(chart_type, chart_type)

    if mode == "my":
        if user_id is None:
            raise ValueError("user_id required for personal charts")
        name, entries = await _load_user_month(user_id, year, month)
        title = f"{name} — {chart_title} — {title_suffix}"

        if chart_type == "heatmap":
            png = await asyncio.to_thread(_render_heatmap, entries, title, year, month)
        elif chart_type == "line":
            png = await asyncio.to_thread(_render_line_chart, entries, title, year, month)
        elif chart_type == "types":
            breakdown = await get_type_breakdown(user_id, year, month)
            png = await asyncio.to_thread(
                _render_types_donut, breakdown, title, mode=types_mode
            )
        elif chart_type == "streak":
            png = await asyncio.to_thread(_render_streak_chart, entries, title, year, month)
        elif chart_type == "weekday":
            png = await asyncio.to_thread(_render_weekday_radar, entries, title, year, month)
        elif chart_type == "pulse":
            logs = await get_month_work_logs(user_id, year, month)
            png = await asyncio.to_thread(
                _render_pulse_chart, user_id, logs, title, year, month
            )
        else:
            raise ValueError(f"Unknown chart type for my mode: {chart_type}")

        caption = f"<b>{chart_title}</b> · {name} · {title_suffix}"
        return png, caption

    users_data = await _load_users_month_data(year, month)
    if not users_data:
        raise RuntimeError("Нет зарегистрированных участников")

    users_series = [(name, entries) for _, name, entries in users_data]
    title = f"{chart_title} — {title_suffix}"

    if chart_type == "heatmap":
        png = await asyncio.to_thread(
            _render_team_heatmap, users_series, title, year, month
        )
    elif chart_type == "line":
        png = await asyncio.to_thread(
            _render_team_sum_line_chart, users_series, title, year, month
        )
    elif chart_type == "compare":
        png = await asyncio.to_thread(
            _render_compare_chart, users_series, title, year, month
        )
    elif chart_type == "types":
        combined: dict[str, dict[str, float | int]] = {
            wt: {"hours": 0.0, "count": 0} for wt in WORK_TYPE_IDS
        }
        for uid, _, _ in users_data:
            breakdown = await get_type_breakdown(uid, year, month)
            for wt in WORK_TYPE_IDS:
                combined[wt]["hours"] = float(combined[wt]["hours"]) + float(
                    breakdown[wt]["hours"]
                )
                combined[wt]["count"] = int(combined[wt]["count"]) + int(
                    breakdown[wt]["count"]
                )
        png = await asyncio.to_thread(
            _render_types_donut, combined, title, mode=types_mode
        )
    elif chart_type == "streak":
        png = await asyncio.to_thread(
            _render_team_streak_chart, users_series, title, year, month
        )
    elif chart_type == "weekday":
        png = await asyncio.to_thread(
            _render_team_weekday_radar, users_series, title, year, month
        )
    elif chart_type == "pulse":
        all_logs = []
        for uid, _, _ in users_data:
            all_logs.extend(await get_month_work_logs(uid, year, month))
        png = await asyncio.to_thread(
            _render_pulse_chart, 0, all_logs, title, year, month
        )
    else:
        raise ValueError(f"Unknown chart type: {chart_type}")

    caption = f"<b>{chart_title}</b> · общая · {title_suffix}"
    return png, caption


def chart_photo(png: bytes, filename: str = "chart.png") -> BufferedInputFile:
    from aiogram.types import BufferedInputFile

    return BufferedInputFile(png, filename=filename)
