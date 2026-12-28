import json
import logging
import os
import re
import secrets
from bot.allowed_messages import allow_message, is_message_allowed
from bot.panel import *
import bot.tools as tools
from bot.settings import *
from config.config import *
from telegram.ext import ContextTypes
from telegram.error import BadRequest, Forbidden, TelegramError
from datetime import datetime, timedelta, timezone
from bot.rating import remember_post, record_reactions
from telegram import (
    ReplyKeyboardRemove,
    Update,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    MessageEntity,
)

logger = logging.getLogger(__name__)


async def check_id(user_id, msg, context):
    config = load_config()
    if user_id in config["root_users"]:
        return True
    if user_id == OWNER_ID:
        return True
    try:
        await msg.reply_text("✕ Доступ запрещён.")
    except Exception as e:
        pass
    return False


async def start_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):

    msg = update.message
    if not msg:
        return
    await msg.reply_text(
        f"Вас приветствует система защиты «{(await context.bot.get_me()).first_name}».\n"
    )


async def blockall_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    if not await check_id(msg.from_user.id, msg, context):
        return
    await tools.blockall(context=context, msg=msg)


async def smart_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message

    if not await check_id(msg.from_user.id, msg, context):
        return
    name = str(MAIN_CHANNEL_ID)
    config = load_config()

    config["ban_messages"] = "manual"

    save_config(config)

    await context.bot.send_message(
        chat_id=name,
        text=(
            f"◐ Интеллектуальный режим модерации включён\n\n"
            f"Система защиты анализирует сообщения и автоматически поддерживает порядок."
        ),
    )

    await msg.reply_text("✓ Защита активирована.")


async def disable_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message

    if not await check_id(msg.from_user.id, msg, context):
        return
    await tools.disable(context, msg)


def _download_payload(original):
    if original.text:
        return {
            "type": "text",
            "text": original.text,
            "entities": [entity.to_dict() for entity in original.entities],
        }
    if original.photo:
        return {"type": "img", "file_id": original.photo[-1].file_id}

    # Telegram also sets document for animations. Keep the more specific type.
    for attr, kind in (
        ("animation", "gif"), ("video_note", "vnote"), ("voice", "voice"),
        ("video", "video"), ("sticker", "sticker"), ("audio", "audio"),
        ("document", "document"),
    ):
        media = getattr(original, attr, None)
        if media:
            return {"type": kind, "file_id": media.file_id}
    return None


async def _send_download(bot, req):
    """Send the same Telegram payload for immediate and approved downloads."""
    user_id = req["user_id"]
    kind = req["type"]
    if kind == "text":
        await bot.send_message(
            chat_id=user_id,
            text=req["text"],
            entities=[MessageEntity.de_json(entity, bot) for entity in req["entities"]],
            parse_mode=None,
        )
        return "✓ Текст отправлен Вам в личные сообщения."

    file_id = req["file_id"]
    if kind == "gif":
        await bot.send_animation(chat_id=user_id, animation=file_id, caption="Ваш GIF")
        return "✓ GIF отправлен Вам в личные сообщения."
    if kind == "vnote":
        await bot.send_video_note(chat_id=user_id, video_note=file_id)
        return "✓ Видеосообщение отправлено Вам в личные сообщения."
    if kind == "voice":
        await bot.send_voice(chat_id=user_id, voice=file_id)
        return "✓ Аудиосообщение отправлено Вам в личные сообщения."
    if kind == "img":
        await bot.send_photo(chat_id=user_id, photo=file_id, caption="Ваше изображение")
        return "✓ Изображение отправлено Вам в личные сообщения."
    if kind == "video":
        await bot.send_video(chat_id=user_id, video=file_id, caption="Ваша видеозапись")
        return "✓ Видеозапись отправлена Вам в личные сообщения."
    if kind == "sticker":
        await bot.send_sticker(chat_id=user_id, sticker=file_id)
        return "✓ Стикер отправлен Вам в личные сообщения."
    if kind == "audio":
        await bot.send_audio(chat_id=user_id, audio=file_id)
        return "✓ Аудиофайл отправлен Вам в личные сообщения."
    if kind == "document":
        await bot.send_document(chat_id=user_id, document=file_id)
        return "✓ Документ отправлен Вам в личные сообщения."
    raise ValueError(f"Unknown download type: {kind}")


def _download_error(error):
    if isinstance(error, Forbidden) or (
        isinstance(error, BadRequest) and "chat not found" in str(error).lower()
    ):
        return "Не могу написать вам в личку. Откройте чат со мной, нажмите /start и повторите запрос."
    logger.warning("Telegram could not deliver a download: %s", error)
    return "Не удалось отправить сообщение в личку. Попробуйте ещё раз позже."


async def download_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    if not msg.reply_to_message:
        await msg.reply_text(
            "Пожалуйста, ответьте командой /d или /download на текст или медиафайл"
        )
        return
    if not msg.from_user or getattr(msg, "sender_chat", None):
        await msg.reply_text("Отправьте команду от своего имени, чтобы получить сообщение в личку.")
        return

    data = _download_payload(msg.reply_to_message)
    if not data:
        await msg.reply_text("В сообщении нет текста или поддерживаемого медиафайла")
        return

    user_id = msg.from_user.id
    data["user_id"] = user_id
    data["id"] = f"{msg.chat_id}{msg.reply_to_message.message_id}"
    if (
        user_id == OWNER_ID
        or user_id in load_config()["root_users"]
        or is_message_allowed(data["id"])
    ):
        try:
            result = await _send_download(context.bot, data)
        except TelegramError as error:
            result = _download_error(error)
        await msg.reply_text(result)
        return

    os.makedirs("tmp", exist_ok=True)
    path = f"tmp/.download_{secrets.token_hex(8)}.json"
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=4)

    keyboard = InlineKeyboardMarkup([[
        InlineKeyboardButton("✓ Accept", callback_data=f"approve^{path}"),
        InlineKeyboardButton("✕ Reject", callback_data=f"reject^{path}"),
    ]])
    await msg.reply_text(text=OWNER_USERNAME or "Запрос на скачивание", reply_markup=keyboard)


async def _download_decision(query, context, action, path):
    if not await check_id(user_id=query.from_user.id, msg=query, context=context):
        await query.answer("✕ Доступ запрещён.", show_alert=False)
        return
    if not re.fullmatch(r"tmp/\.download_[\w-]+\.json", path or ""):
        await query.answer("Некорректный запрос.", show_alert=True)
        return
    try:
        with open(path, encoding="utf-8") as f:
            req = json.load(f)
    except FileNotFoundError:
        await query.answer("Запрос уже обработан или устарел.", show_alert=True)
        return

    await query.answer()
    if action == "approve":
        try:
            result = await _send_download(context.bot, req)
        except TelegramError as error:
            # Leave the buttons active so the moderator can retry after /start.
            await query.message.reply_text(_download_error(error))
            return
        if not allow_message(req["id"]):
            result += "\nНе удалось сохранить разрешение на будущее."
    else:
        result = "✕ Запрос отклонён."
        try:
            await context.bot.send_message(chat_id=req["user_id"], text="✕ Ваш запрос отклонён.")
        except TelegramError as error:
            logger.warning("Could not notify user about rejected download: %s", error)
    os.remove(path)
    await query.edit_message_text(result)


async def buttons_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query

    parts = query.data.split("^")

    action = parts[0]

    data = parts[1] if len(parts) > 1 else None

    if action in ("approve", "reject"):
        await _download_decision(query, context, action, data)
        return
    elif action == "protectc":
        if await check_id(user_id=query.from_user.id, msg=query, context=context):
            try:
                config = load_config()
                with open(data, "r", encoding="utf-8") as f:
                    data2 = json.load(f)
                os.remove(data)
                config["admins"].append(data2)
                save_config(config)
                if data2["protected"]:
                    await context.bot.set_chat_title(
                        data2["channel_id"], data2["name"] + data2["uuid"]
                    )
                    await context.bot.send_message(
                        chat_id=data2["channel_id"],
                        text="✓ Ваша заявка на защиту канала принята",
                    )
                    await context.bot.send_message(
                        chat_id=query.message.chat_id,
                        text="✓ Канал защищён",
                        reply_to_message_id=query.message.message_id,
                    )
                else:
                    await context.bot.send_message(
                        chat_id=data2["id"],
                        text="✓ Ваша заявка принята",
                    )
                    await context.bot.send_message(
                        chat_id=query.message.chat_id,
                        text="✓ Канал защищён",
                        reply_to_message_id=query.message.message_id,
                    )
            except Exception as e:
                await context.bot.send_message(
                    chat_id=query.message.chat_id,
                    text="✕ Ошибка",
                    reply_to_message_id=query.message.message_id,
                )
        else:
            await query.answer("✕ Доступ запрещён.", show_alert=False)
    elif action == "rejectc":
        if await check_id(user_id=query.from_user.id, msg=query, context=context):
            try:
                with open(data, "r", encoding="utf-8") as f:
                    data2 = json.load(f)
                os.remove(data)
                await context.bot.send_message(
                    chat_id=data2["channel_id"], text="Ваш запрос отклонён"
                )
                await context.bot.send_message(
                    chat_id=query.message.chat_id,
                    text="✕ Отклонено",
                    reply_to_message_id=query.message.message_id,
                )
            except Exception as e:
                await context.bot.send_message(
                    chat_id=query.message.chat_id,
                    text="✕ Ошибка",
                    reply_to_message_id=query.message.message_id,
                )
        else:
            await query.answer("✕ Доступ запрещён.", show_alert=False)

    elif action == "panel":
        await panel(update, context)
        return
    elif action == "approveq":
        if await check_id(user_id=query.from_user.id, msg=query, context=context):
            with open(data, "r", encoding="utf-8") as f:
                req = json.load(f)

            sticker_path = req["sticker_path"]

            with open(sticker_path, "rb") as sticker_file:
                await context.bot.send_sticker(
                    chat_id=req["user_id"], sticker=sticker_file
                )
            await query.edit_message_text("✓ Стикер отправлен Вам в личные сообщения.")
            if not allow_message(req["id"]):
                await query.answer("Не удалось сохранить разрешение на будущее.", show_alert=True)
                return
        else:
            await query.answer("✕ Доступ запрещён.", show_alert=False)
    elif action == "rejectq":
        if await check_id(user_id=query.from_user.id, msg=query, context=context):
            with open(data, "r", encoding="utf-8") as f:
                req = json.load(f)
            os.remove(data)
            await context.bot.send_message(
                chat_id=req["user_id"], text="✕ Ваш запрос отклонён."
            )

            await query.edit_message_text("✕ Запрос отклонён.")
        else:
            await query.answer("✕ Доступ запрещён.", show_alert=False)

    await query.answer()


async def post_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message

    if not await check_id(msg.from_user.id, msg, context):
        return
    name = str(MAIN_CHANNEL_ID)

    s = msg.text.split(maxsplit=1)[1] if len(msg.text.split(maxsplit=1)) > 1 else ""

    post = await context.bot.send_message(chat_id=name, text=s)
    remember_post(post, {"id": msg.from_user.id, "name": msg.from_user.full_name})

    await msg.reply_text(f"✓ Пост отправлен")


async def reg_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    chat_id = msg.chat_id

    if chat_id != msg.from_user.id:
        return

    config = load_config()

    text = f"Новый запрос на админские права от: @{msg.from_user.username}"
    name = f"{msg.from_user.first_name} {msg.from_user.last_name}"
    if not msg.from_user.first_name:
        name = msg.from_user.last_name
    elif not msg.from_user.last_name:
        name = msg.from_user.first_name
    protect_data = {
        "name": name,
        "uuid": "",
        "owner": f"@{msg.from_user.username}",
        "id": f"{msg.from_user.id}",
        "mute": False,
        "EXCOMMUNICADO": False,
        "protected": False,
    }

    file_id = secrets.token_hex(8)
    try:
        os.mkdir("tmp")
    except FileExistsError:
        pass
    except OSError as e:
        logger.exception("Failed to create tmp directory: %s", e)
        return

    filename = f"tmp/.protect_{file_id}.json"

    try:
        with open(filename, "w", encoding="utf-8") as f:
            json.dump(protect_data, f, ensure_ascii=False, indent=4)
    except OSError as e:
        logger.exception("Failed to write protect request file %s: %s", filename, e)
        return

    keyboard = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("✓ Accept", callback_data=f"protectc^{filename}"),
                InlineKeyboardButton("✕ Reject", callback_data=f"rejectc^{filename}"),
            ]
        ]
    )

    try:
        await context.bot.send_message(
            chat_id=OWNER_ID, text=text, reply_markup=keyboard
        )
    except Exception as e:
        logger.warning(
            "Failed to notify owner %s about protect request: %s",
            OWNER_ID,
            e,
        )

    for id in config["root_users"]:
        try:
            await context.bot.send_message(chat_id=id, text=text, reply_markup=keyboard)
        except Exception as e:
            logger.warning(
                "Failed to notify root user %s about protect request: %s",
                id,
                e,
            )

    try:
        await context.bot.send_message(
            chat_id=chat_id,
            text="◷ Запрос на защиту отправлен.",
        )
    except Exception as e:
        logger.warning(
            "Failed to notify channel %s that request was sent: %s",
            chat_id,
            e,
        )


async def jday_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message

    if not await check_id(msg.from_user.id, msg, context):
        return
    await tools.jday(context=context, msg=msg)


async def jdaycode_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message

    if not await check_id(msg.from_user.id, msg, context):
        return

    config = load_config()

    await msg.reply_text(
        f"<code>Код подтвердения: {config['Judgment Day Code']}</code>",
        parse_mode="HTML",
    )


async def config_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message

    if not await check_id(msg.from_user.id, msg, context):
        return
    document = update.message.document
    if document:
        file = await document.get_file()
        await file.download_to_drive("config.json")
    else:
        await context.bot.send_document(
            chat_id=msg.chat_id, document=open("config.json", "rb")
        )


async def receive_config_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message

    if not await check_id(msg.from_user.id, msg, context):
        return
    document = update.message.document
    if document:
        file = await document.get_file()
        await file.download_to_drive("config.json")


async def set_base_prompt_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message

    if not await check_id(msg.from_user.id, msg, context):
        return

    s = msg.text.split(maxsplit=1)[1] if len(msg.text.split(maxsplit=1)) > 1 else ""

    try:
        tools.setbaseprompt(s)
        await msg.reply_text(
            f"✓ Базовый промпт обновлён", reply_markup=ReplyKeyboardRemove()
        )
    except Exception as e:
        await msg.reply_text(
            f"✕ Не удалось установить частоту", reply_markup=ReplyKeyboardRemove()
        )


async def myaccess_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    config = load_config()
    if msg.from_user.id in config["root_users"] or msg.from_user.id == OWNER_ID:
        await msg.reply_text(
            text=(
                "<b>◆ Уровень доступа: ALPHA</b>\n\n"
                "Абсолютный уровень доступа.\n\n"
                "Вам доступны все функции Свиньи-6, управление системой, конфигурацией и уровнями допуска пользователей."
            ),
            parse_mode="HTML",
        )
        return
    for i in config["admins"]:
        if int(i.get("id")) == msg.from_user.id and i.get("trust"):
            await msg.reply_text(
                text=(
                    "<b>◇ Уровень доступа: TRUST</b>\n\n"
                    "Абсолютный уровень доступа.\n\n"
                    "Во время режима блокировки вы можете продолжать отправлять сообщения."
                ),
                parse_mode="HTML",
            )
            return

    await msg.reply_text(
        text=(
            "<b>○ Уровень доступа: CIVIL</b>\n\n"
            "Базовый уровень доступа.\n\n"
            "На вас распространяются все стандартные правила и ограничения системы защиты."
        ),
        parse_mode="HTML",
    )


async def logs_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message

    msg = update.message
    config = load_config()
    if msg.from_user.id in config["root_users"] or msg.from_user.id == OWNER_ID:
        await context.bot.send_document(
            chat_id=msg.chat_id, document=open("logs/main.log", "rb")
        )
        return
    for i in config["admins"]:
        if int(i.get("id")) == msg.from_user.id and i.get("trust"):
            await context.bot.send_document(
                chat_id=msg.chat_id, document=open("logs/main.log", "rb")
            )
            return


async def link_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    if not await check_id(msg.from_user.id, msg, context):
        return
    invite = await context.bot.create_chat_invite_link(
        chat_id=MAIN_CHANNEL_ID,
        member_limit=1,
        expire_date=datetime.now(timezone.utc) + timedelta(minutes=10),
    )

    link = invite.invite_link
    await msg.reply_text(
        text=(
            f"⤷ <b>Ссылка-приглашение</b>\n\n"
            f"Ваша персональная ссылка-приглашение в канал:\n\n"
            f'<a href="{link}">→ Вступить в канал</a>\n\n'
            f"△ <b>Важно:</b> ссылка действительна только для Вас и будет недоступна "
            f"для других пользователей после использования или по истечении 10 минут."
        ),
        parse_mode="HTML",
    )


async def on_reaction_counts_handler(update, context):
    event = update.message_reaction_count
    if event is None or event.chat.id != MAIN_CHANNEL_ID:
        return

    record_reactions(event, update.update_id)

    counts = "\n".join(
        f"{getattr(item.type, 'emoji', item.type.type)}: {item.total_count}"
        for item in event.reactions
    )

    await context.bot.send_message(
        chat_id=OWNER_ID,
        text=(f"Реакции на пост №{event.message_id}:\n" f"{counts or 'Реакций нет'}"),
    )
