import asyncio
import html
import logging
import os
from collections import Counter
from logging.handlers import RotatingFileHandler

import bot.tools as tools
from bot.panel_cover import render_panel_cover
from bot.settings import *
from config.config import *
from telegram.error import BadRequest, Forbidden
from telegram.ext import ContextTypes
from telegram import (
    Update,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputMediaPhoto,
)

LOG_DIR = "logs"
os.makedirs(LOG_DIR, exist_ok=True)

audit_logger = logging.getLogger("panel_audit")
audit_logger.setLevel(logging.INFO)
audit_logger.propagate = False

if not audit_logger.handlers:
    _handler = RotatingFileHandler(
        os.path.join(LOG_DIR, "panel_actions.log"),
        maxBytes=5 * 1024 * 1024,
        backupCount=5,
        encoding="utf-8",
    )
    _handler.setFormatter(
        logging.Formatter("%(asctime)s | %(levelname)s | %(message)s")
    )
    audit_logger.addHandler(_handler)

logger = logging.getLogger(__name__)


def _who(user) -> str:
    """Human-readable actor identity for audit lines."""
    if user is None:
        return "unknown"
    uname = f"@{user.username}" if getattr(user, "username", None) else "no_username"
    return f"id={user.id} ({uname})"


CATEGORIES = ("protected", "alpha")

CATEGORY_KEY = {
    "protected": "admins",
    "alpha": "alpha_users",
}

CATEGORY_LABEL = {
    "protected": "Admins",
    "alpha": "Alpha",
}


async def check_id(user_id, msg, context):
    config = load_config()
    if user_id in config["root_users"] or user_id == OWNER_ID:
        audit_logger.info("ACCESS GRANTED | actor_id=%s", user_id)
        return True

    audit_logger.warning("ACCESS DENIED | actor_id=%s", user_id)
    return False


def _find_in_category(config, category, user_id):
    user_id = str(user_id)
    key = CATEGORY_KEY[category]
    for u in config.get(key, []):
        if str(u.get("channel_id")) == user_id:
            return u
    return None


def format_user_info(category, entry, user_id):
    lines = [f"<b>{CATEGORY_LABEL[category]}</b>\n"]

    if entry is None:
        lines.append("Пользователь не найден.")
        return "\n".join(lines)

    fields = (("Name", "name"), ("Owner", "owner"), ("Channel ID", "channel_id"), ("UUID", "uuid"))
    for label, key in fields:
        lines.append(f"{label}: {html.escape(str(entry.get(key)), quote=False)}")
    if category == "protected":
        lines.append(
            f"Trust: {'yes' if entry.get('trust') else 'no'}\n"
            f"Mute: {'yes' if entry.get('mute') else 'no'}\n"
            f"EXCOMMUNICADO: {'yes' if entry.get('EXCOMMUNICADO') else 'no'}"
        )
    return "\n".join(lines)


def main_keyboard():
    config = load_config()
    text1 = (
        "Активировать защиту"
        if config["ban_messages"] == "off"
        else "Деактивировать защиту"
    )
    action1 = "blockall" if config["ban_messages"] == "off" else "disable"
    text2 = (
        "Деактивировать протокол «Judgment Day»"
        if config["mode"] != "normal"
        else "Активировать протокол «Judgment Day»"
    )
    action2 = "jday"

    rows = [
        [InlineKeyboardButton(f"{text1}", callback_data=f"panel^{action1}")],
        [InlineKeyboardButton(f"{text2}", callback_data=f"panel^{action2}")],
        [
            InlineKeyboardButton(
                CATEGORY_LABEL["protected"], callback_data="panel^cat^protected"
            )
        ],
        [
            InlineKeyboardButton(
                CATEGORY_LABEL["alpha"], callback_data="panel^cat^alpha"
            )
        ],
    ]
    return InlineKeyboardMarkup(rows)


def category_list_keyboard(config, category):
    entries = []

    for entry in config.get(CATEGORY_KEY[category], []):
        uid = str(entry.get("channel_id"))
        entries.append((entry.get("name") or uid, uid))

    entries.sort(key=lambda item: item[0].casefold())
    counts = Counter(name for name, _ in entries)

    rows = [
        [
            InlineKeyboardButton(
                display_name if counts[display_name] == 1 else f"{display_name} ({uid})",
                callback_data=f"panel^user^{category}^{uid}",
            )
        ]
        for display_name, uid in entries
    ]

    rows.append([InlineKeyboardButton("Главное меню", callback_data="panel^back")])

    return InlineKeyboardMarkup(rows)


def user_detail_keyboard(category, entry, user_id):
    user_id = str(user_id)
    rows = []

    if category == "protected" and entry is not None:
        if entry.get("protected"):
            trust_txt = (
                "Отозвать доверие" if entry.get("trust") else "Сделать доверенным"
            )
        mute_txt = "Unmute" if entry.get("mute") else "Mute"
        exc_txt = (
            "Снять EXCOMMUNICADO"
            if entry.get("EXCOMMUNICADO")
            else "EXCOMMUNICADO"
        )
        rows.append(
            [InlineKeyboardButton(mute_txt, callback_data=f"panel^mute^{user_id}")]
        )
        rows.append(
            [InlineKeyboardButton(exc_txt, callback_data=f"panel^exc^{user_id}")]
        )
        if entry.get("protected"):
            rows.append(
                [
                    InlineKeyboardButton(
                        trust_txt, callback_data=f"panel^trust^{user_id}"
                    )
                ]
            )

    rows.append(
        [InlineKeyboardButton("К списку", callback_data=f"panel^cat^{category}")]
    )
    rows.append([InlineKeyboardButton("Главное меню", callback_data="panel^back")])
    return InlineKeyboardMarkup(rows)


async def _show_main_menu(message, context, query=None):
    name = (await context.bot.get_me()).first_name
    keyboard = main_keyboard()
    cached_name, file_id = context.bot_data.get("panel_cover", (None, None))
    if cached_name != name:
        file_id = None

    # Reuse the existing photo when returning from a section or toggling a mode.
    if query and file_id and message.photo and message.photo[-1].file_id == file_id:
        if message.caption:
            await query.edit_message_caption(caption="", reply_markup=keyboard)
        else:
            await query.edit_message_reply_markup(reply_markup=keyboard)
        return

    photo = file_id or await asyncio.to_thread(render_panel_cover, name)
    if query:
        sent = await query.edit_message_media(
            media=InputMediaPhoto(photo, filename="panel.png"), reply_markup=keyboard
        )
    else:
        sent = await message.reply_photo(photo=photo, filename="panel.png", reply_markup=keyboard)
    if getattr(sent, "photo", None):
        context.bot_data["panel_cover"] = (name, sent.photo[-1].file_id)


async def _show_section(query, text, reply_markup=None):
    if query.message.photo:
        await query.edit_message_caption(caption=text, parse_mode="HTML", reply_markup=reply_markup)
    else:
        # Text panels sent before the cover was introduced still have live buttons.
        await query.edit_message_text(text=text, parse_mode="HTML", reply_markup=reply_markup)


def category_text(category):
    return f"<b>{CATEGORY_LABEL[category]}</b>\n\nВыберите пользователя."


PROCESSING_TEXT = "Обработка..."


async def panel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    actor = _who(query.from_user)

    if not await check_id(query.from_user.id, query.message, context):
        await query.answer()
        return

    parts = query.data.split("^")
    action = parts[1] if len(parts) > 1 else None
    if action in ("cat", "user") and (len(parts) < 3 or parts[2] not in CATEGORIES):
        await query.answer("Этот раздел больше недоступен. Откройте /panel заново.", show_alert=True)
        return
    await query.answer()
    config = load_config()

    audit_logger.info("PANEL CALLBACK | actor=%s | raw=%s", actor, query.data)

    text = None
    reply_markup = None

    try:
        if action in ("disable", "blockall", "jday"):
            handler = {
                "disable": tools.disable,
                "blockall": tools.blockall,
                "jday": tools.jday,
            }[action]
            audit_logger.info("PROTECTION ACTION | actor=%s | action=%s", actor, action)
            await handler(context, None)
            config = load_config()
            audit_logger.info(
                "PROTECTION ACTION DONE | actor=%s | action=%s | new_ban_messages=%s | new_mode=%s",
                actor,
                action,
                config.get("ban_messages"),
                config.get("mode"),
            )

        elif action == "back":
            audit_logger.info("NAVIGATE | actor=%s | to=main_menu", actor)

        elif action == "cat":
            category = parts[2]
            text = category_text(category)
            reply_markup = category_list_keyboard(config, category)
            audit_logger.info("OPEN CATEGORY | actor=%s | category=%s", actor, category)

        elif action == "user":
            category, user_id = parts[2], parts[3]
            entry = _find_in_category(config, category, user_id)
            text = format_user_info(category, entry, user_id)
            reply_markup = user_detail_keyboard(category, entry, user_id)
            audit_logger.info(
                "OPEN USER | actor=%s | category=%s | target=%s | found=%s",
                actor,
                category,
                user_id,
                entry is not None,
            )

        elif action == "trust":
            user_id = parts[2]
            entry = _find_in_category(config, "protected", user_id)
            if entry:
                old = entry.get("trust", False)
                entry["trust"] = not old
                save_config(config)
                config = load_config()
                entry = _find_in_category(config, "protected", user_id)
                audit_logger.info(
                    "TRUST TOGGLED | actor=%s | target=%s | old=%s | new=%s",
                    actor,
                    user_id,
                    old,
                    entry.get("trust") if entry else None,
                )
            else:
                audit_logger.warning(
                    "TRUST TOGGLE FAILED (not found) | actor=%s | target=%s",
                    actor,
                    user_id,
                )
            text = format_user_info("protected", entry, user_id)
            reply_markup = user_detail_keyboard("protected", entry, user_id)

        elif action == "mute":
            user_id = parts[2]
            entry = _find_in_category(config, "protected", user_id)
            if entry:
                old = entry.get("mute", False)
                entry["mute"] = not old
                save_config(config)
                config = load_config()
                entry = _find_in_category(config, "protected", user_id)
                audit_logger.info(
                    "MUTE TOGGLED | actor=%s | target=%s | old=%s | new=%s",
                    actor,
                    user_id,
                    old,
                    entry.get("mute") if entry else None,
                )
            else:
                audit_logger.warning(
                    "MUTE TOGGLE FAILED (not found) | actor=%s | target=%s",
                    actor,
                    user_id,
                )
            text = format_user_info("protected", entry, user_id)
            reply_markup = user_detail_keyboard("protected", entry, user_id)

        elif action == "exc":
            await _show_section(query, PROCESSING_TEXT)
            user_id = parts[2]
            entry = _find_in_category(config, "protected", user_id)
            if entry:
                old = entry.get("EXCOMMUNICADO", False)
                entry["EXCOMMUNICADO"] = not old
                save_config(config)
                config = load_config()
                entry = _find_in_category(config, "protected", user_id)
                audit_logger.info(
                    "EXCOMMUNICADO TOGGLED | actor=%s | target=%s | old=%s | new=%s",
                    actor,
                    user_id,
                    old,
                    entry.get("EXCOMMUNICADO") if entry else None,
                )
            else:
                audit_logger.warning(
                    "EXCOMMUNICADO TOGGLE FAILED (not found) | actor=%s | target=%s",
                    actor,
                    user_id,
                )

            if entry and entry.get("EXCOMMUNICADO"):
                name = entry["name"] + entry["uuid"]
                audit_logger.info(
                    "EXCOMMUNICADO PROTOCOL TRIGGERED | actor=%s | target=%s (%s)",
                    actor,
                    user_id,
                    name,
                )
                await tools.EXCOMMUNICADO(context=context, msg=None, targetname=name)
            elif entry:
                try:
                    if entry["protected"]:
                        await context.bot.send_message(
                            chat_id=entry["channel_id"],
                            text="○ Статус «EXCOMMUNICADO» снят.\nДоступ восстановлен.",
                        )
                except (BadRequest, Forbidden) as e:
                    if entry["protected"]:
                        logger.warning(
                            "Failed to notify channel %s about EXCOMMUNICADO lift: %s",
                            entry.get("channel_id"),
                            e,
                        )
                audit_logger.info(
                    "EXCOMMUNICADO LIFTED | actor=%s | target=%s", actor, user_id
                )
            text = format_user_info("protected", entry, user_id)
            reply_markup = user_detail_keyboard("protected", entry, user_id)

        else:
            audit_logger.warning(
                "UNKNOWN PANEL ACTION | actor=%s | raw=%s", actor, query.data
            )

    except Exception:
        logger.exception(
            "panel() failed while handling action=%s data=%s", action, query.data
        )
        audit_logger.error(
            "PANEL ACTION ERROR | actor=%s | action=%s | raw=%s",
            actor,
            action,
            query.data,
        )
        raise

    if text is None:
        await _show_main_menu(query.message, context, query)
    else:
        await _show_section(query, text, reply_markup)


async def panel_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    actor = _who(msg.from_user)

    if not await check_id(msg.from_user.id, msg, context):
        await msg.reply_text("✕ Доступ запрещён.")
        return

    audit_logger.info("PANEL OPENED | actor=%s", actor)

    await _show_main_menu(msg, context)
