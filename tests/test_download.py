import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import bot
from telegram import MessageEntity
from telegram.error import BadRequest, Forbidden, TimedOut


# Use the actual handlers without opening the real configuration or panel audit log.
with patch.dict(vars(bot)), patch.dict(sys.modules, {
    "bot.panel": SimpleNamespace(),
    "bot.settings": SimpleNamespace(OWNER_ID=1, OWNER_USERNAME="@owner"),
    "config.config": SimpleNamespace(load_config=Mock(return_value={"root_users": [100]})),
}):
    from bot import handlers


class DownloadTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.temp.name)
        self.allowed = Path("tmp/allowed_messages.json")
        self.bot = SimpleNamespace(**{name: AsyncMock() for name in (
            "send_message", "send_animation", "send_photo", "send_video", "send_sticker",
            "send_video_note", "send_voice", "send_document", "send_audio",
        )})
        self.context = SimpleNamespace(bot=self.bot)

    def command(self, user_id=200, text="Текст 🙂\n<b>Без HTML-разметки</b>", entities=(), **media):
        original = SimpleNamespace(message_id=42, text=text, entities=entities,
                                   animation=None, photo=[], video=None, sticker=None,
                                   video_note=None, voice=None)
        for name, value in media.items():
            setattr(original, name, value)
        msg = SimpleNamespace(chat_id=-777, sender_chat=None, from_user=SimpleNamespace(id=user_id, username="reader"),
                              reply_to_message=original, reply_text=AsyncMock())
        return SimpleNamespace(message=msg)

    def decision(self, update, user_id=100, reject=False):
        keyboard = update.message.reply_text.call_args.kwargs["reply_markup"]
        button = keyboard.inline_keyboard[0][1 if reject else 0]
        return SimpleNamespace(callback_query=SimpleNamespace(
            data=button.callback_data, from_user=SimpleNamespace(id=user_id),
            message=SimpleNamespace(reply_text=AsyncMock()), edit_message_text=AsyncMock(), answer=AsyncMock(),
        ))

    async def test_allowed_text_is_sent_as_text_with_original_formatting(self):
        self.allowed.parent.mkdir()
        self.allowed.write_text(json.dumps({"messages": ["-77742"]}))
        entities = (MessageEntity("bold", 0, 5),)
        update = self.command(entities=entities)
        await handlers.download_handler(update, self.context)
        self.bot.send_message.assert_awaited_once_with(
            chat_id=200, text=update.message.reply_to_message.text,
            entities=list(entities), parse_mode=None,
        )
        self.bot.send_sticker.assert_not_awaited()
        self.bot.send_photo.assert_not_awaited()
        update.message.reply_text.assert_awaited_once_with("✓ Текст отправлен Вам в личные сообщения.")
        self.assertEqual(list(Path("tmp").glob(".download_*.json")), [])

    async def test_owner_and_root_receive_text_without_approval(self):
        for user_id in (1, 100):
            with self.subTest(user_id=user_id):
                self.bot.send_message.reset_mock()
                update = self.command(user_id=user_id)
                await handlers.download_handler(update, self.context)
                self.assertEqual(self.bot.send_message.call_args.kwargs["chat_id"], user_id)
        self.assertEqual(list(Path("tmp").glob(".download_*.json")), [])

    async def test_text_request_requires_approval_and_survives_json_roundtrip(self):
        entities = (MessageEntity("text_link", 0, 5, url="https://example.com"),)
        update = self.command(entities=entities)
        await handlers.download_handler(update, self.context)
        self.bot.send_message.assert_not_awaited()
        decision = self.decision(update)
        query = decision.callback_query
        request_path = Path(query.data.split("^")[1])
        request = json.loads(request_path.read_text())
        self.assertEqual(request["text"], update.message.reply_to_message.text)
        self.assertEqual(request["entities"], [entity.to_dict() for entity in entities])
        await handlers.buttons_handler(decision, self.context)
        self.bot.send_message.assert_awaited_once_with(
            chat_id=200, text=request["text"], entities=list(entities), parse_mode=None,
        )
        query.edit_message_text.assert_awaited_once_with("✓ Текст отправлен Вам в личные сообщения.")
        query.answer.assert_awaited_once()
        self.assertIn(request["id"], json.loads(self.allowed.read_text())["messages"])
        self.assertFalse(request_path.exists())
        await handlers.buttons_handler(decision, self.context)
        self.bot.send_message.assert_awaited_once()
        self.assertTrue(query.answer.await_args.kwargs["show_alert"])

        repeat = self.command(user_id=201)
        await handlers.download_handler(repeat, self.context)
        self.assertEqual(self.bot.send_message.await_args.kwargs["chat_id"], 201)
        self.assertNotIn("reply_markup", repeat.message.reply_text.await_args.kwargs)

    async def test_non_admin_cannot_approve_text_request(self):
        update = self.command()
        await handlers.download_handler(update, self.context)
        decision = self.decision(update, user_id=200)
        await handlers.buttons_handler(decision, self.context)
        self.bot.send_message.assert_not_awaited()
        decision.callback_query.edit_message_text.assert_not_awaited()
        decision.callback_query.answer.assert_awaited_once()
        self.assertFalse(self.allowed.exists())

    async def test_rejection_does_not_allow_download(self):
        update = self.command()
        await handlers.download_handler(update, self.context)
        decision = self.decision(update, reject=True)
        await handlers.buttons_handler(decision, self.context)
        self.bot.send_message.assert_awaited_once_with(chat_id=200, text="✕ Ваш запрос отклонён.")
        self.assertFalse(self.allowed.exists())
        self.assertFalse(list(Path("tmp").glob(".download_*.json")))

    async def test_download_errors_give_instructions_instead_of_failing_silently(self):
        for error in (Forbidden("blocked"), BadRequest("Chat not found")):
            with self.subTest(error=error):
                update = self.command(user_id=1)
                self.bot.send_message.side_effect = error
                await handlers.download_handler(update, self.context)
                response = update.message.reply_text.await_args.args[0]
                self.assertIn("/start", response)
                self.assertNotIn("✓", response)
        self.bot.send_message.side_effect = TimedOut()
        update = self.command(user_id=1)
        with self.assertLogs("bot.handlers", level="WARNING"):
            await handlers.download_handler(update, self.context)
        self.assertIn("позже", update.message.reply_text.await_args.args[0])

    async def test_anonymous_sender_is_asked_to_use_their_own_account(self):
        update = self.command()
        update.message.sender_chat = SimpleNamespace(id=-555)
        await handlers.download_handler(update, self.context)
        self.assertIn("от своего имени", update.message.reply_text.await_args.args[0])
        self.bot.send_message.assert_not_awaited()
        self.assertNotIn("reply_markup", update.message.reply_text.await_args.kwargs)

    async def test_document_approval_can_retry_after_start(self):
        update = self.command(text=None, document=SimpleNamespace(file_id="file"))
        await handlers.download_handler(update, self.context)
        decision = self.decision(update)
        self.bot.send_document.side_effect = Forbidden("blocked")
        await handlers.buttons_handler(decision, self.context)
        self.assertIn("/start", decision.callback_query.message.reply_text.await_args.args[0])
        decision.callback_query.edit_message_text.assert_not_awaited()
        self.assertFalse(self.allowed.exists())
        self.bot.send_document.side_effect = None
        await handlers.buttons_handler(decision, self.context)
        self.bot.send_document.assert_awaited_with(chat_id=200, document="file")
        self.assertEqual(json.loads(self.allowed.read_text())["messages"], ["-77742"])

    async def test_empty_approval_file_and_existing_entries(self):
        self.allowed.parent.mkdir()
        self.allowed.write_text("")
        update = self.command()
        await handlers.download_handler(update, self.context)
        await handlers.buttons_handler(self.decision(update), self.context)
        self.assertEqual(json.loads(self.allowed.read_text())["messages"], ["-77742"])
        update = self.command()
        update.message.reply_to_message.message_id = 43
        await handlers.download_handler(update, self.context)
        await handlers.buttons_handler(self.decision(update), self.context)
        self.assertEqual(json.loads(self.allowed.read_text())["messages"], ["-77742", "-77743"])

    async def test_corrupt_permissions_are_never_used_or_overwritten(self):
        self.allowed.parent.mkdir()
        for content in ('{"messages":', '{"messages": "-77742"}'):
            self.allowed.write_text(content)
            update = self.command()
            with self.assertLogs("bot.allowed_messages", level="ERROR"):
                await handlers.download_handler(update, self.context)
                decision = self.decision(update)
                await handlers.buttons_handler(decision, self.context)
            self.assertIn("Не удалось сохранить", decision.callback_query.edit_message_text.await_args.args[0])
            self.assertEqual(self.allowed.read_text(), content)

    async def test_existing_media_downloads_still_send_the_original_file(self):
        file = SimpleNamespace(file_id="original-file")
        for attribute, value, method, argument in (
            ("animation", file, "send_animation", "animation"),
            ("photo", [file], "send_photo", "photo"),
            ("video", file, "send_video", "video"),
            ("sticker", file, "send_sticker", "sticker"),
            ("video_note", file, "send_video_note", "video_note"),
            ("voice", file, "send_voice", "voice"),
            ("document", file, "send_document", "document"),
            ("audio", file, "send_audio", "audio"),
        ):
            with self.subTest(media=attribute):
                update = self.command(user_id=100, text=None, **{attribute: value})
                await handlers.download_handler(update, self.context)
                kwargs = getattr(self.bot, method).call_args.kwargs
                self.assertEqual(kwargs["chat_id"], 100)
                self.assertEqual(kwargs[argument], file.file_id)
        self.bot.send_message.assert_not_awaited()

    async def test_animation_takes_precedence_over_document(self):
        update = self.command(user_id=1, text=None, animation=SimpleNamespace(file_id="gif"),
                              document=SimpleNamespace(file_id="doc"))
        await handlers.download_handler(update, self.context)
        self.bot.send_animation.assert_awaited_once_with(chat_id=1, animation="gif", caption="Ваш GIF")
        self.bot.send_document.assert_not_awaited()

    async def test_missing_reply_or_unsupported_message_explains_usage(self):
        for original in (None, self.command(text=None).message.reply_to_message):
            with self.subTest(original=original):
                update = self.command()
                update.message.reply_to_message = original
                await handlers.download_handler(update, self.context)
                update.message.reply_text.assert_awaited_once()
        self.bot.send_message.assert_not_awaited()
        self.assertEqual(list(Path("tmp").glob(".download_*.json")), [])


if __name__ == "__main__":
    unittest.main()
