from __future__ import annotations

from typing import Any

from aiogram.types import InlineKeyboardMarkup

ScreenData = dict[str, Any]

_contexts: dict[int, ScreenData] = {}
_last_messages: dict[int, dict[str, tuple[int, str]]] = {}


def set_screen(user_id: int, screen: str, **data: Any) -> None:
    _contexts[user_id] = {"screen": screen, **data}


def get_screen(user_id: int) -> ScreenData:
    return _contexts.get(user_id, {"screen": "menu"})


def keyboard_key(markup: InlineKeyboardMarkup | None) -> str:
    if not markup:
        return ""
    parts: list[str] = []
    for row in markup.inline_keyboard:
        for btn in row:
            parts.append(btn.callback_data or btn.text or "")
    return "|".join(parts)


def content_key(text: str, markup: InlineKeyboardMarkup | None = None) -> str:
    return f"{text}::{keyboard_key(markup)}"


def get_last_bot_message(user_id: int, slot: str) -> tuple[int, str] | None:
    return _last_messages.get(user_id, {}).get(slot)


def set_last_bot_message(user_id: int, slot: str, message_id: int, key: str) -> None:
    _last_messages.setdefault(user_id, {})[slot] = (message_id, key)


def clear_last_bot_message(user_id: int, slot: str) -> None:
    _last_messages.get(user_id, {}).pop(slot, None)
