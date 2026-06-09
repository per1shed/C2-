from __future__ import annotations

WORK_TYPES: tuple[tuple[str, str], ...] = (
    ("feature", "Фича"),
    ("fix", "Исправление"),
    ("deploy", "Деплой"),
    ("learn", "Обучение"),
    ("other", "Другое"),
)

WORK_TYPE_LABELS: dict[str, str] = dict(WORK_TYPES)
WORK_TYPE_IDS: tuple[str, ...] = tuple(key for key, _ in WORK_TYPES)
