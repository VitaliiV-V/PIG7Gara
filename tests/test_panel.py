import sys
import unittest
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import bot
import emoji
from PIL import Image, ImageChops

from bot.panel_cover import ASSETS, render_panel_cover


# Isolate the import from the live configuration and the panel audit log.
with patch.dict(vars(bot)), patch.dict(sys.modules, {
    "bot.settings": SimpleNamespace(OWNER_ID=1),
    "config.config": SimpleNamespace(load_config=Mock(), save_config=Mock()),
}), patch("os.makedirs"), patch("logging.getLogger"):
    from bot import panel


def buttons(markup):
    return {button.callback_data: button.text for row in markup.inline_keyboard for button in row}


class PanelTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.config = {"root_users": [], "ban_messages": "off", "mode": "normal"}
        panel.load_config.return_value = self.config
        self.bot = SimpleNamespace(get_me=AsyncMock(return_value=SimpleNamespace(first_name="Pig 7 Gara")))
        self.context = SimpleNamespace(bot=self.bot, bot_data={})
        self.user = SimpleNamespace(id=1)
        self.photo_msg = SimpleNamespace(photo=[SimpleNamespace(file_id="cover-id")], caption=None)
        self.msg = SimpleNamespace(from_user=self.user, reply_text=AsyncMock(),
                                   reply_photo=AsyncMock(return_value=self.photo_msg))

    async def click(self, data):
        query = SimpleNamespace(
            from_user=self.user, message=self.photo_msg, data="panel^" + data,
            answer=AsyncMock(), edit_message_text=AsyncMock(), edit_message_media=AsyncMock(),
            edit_message_caption=AsyncMock(), edit_message_reply_markup=AsyncMock(),
        )
        await panel.panel(SimpleNamespace(callback_query=query), self.context)
        query.answer.assert_awaited_once()
        if query.edit_message_caption.await_count:
            self.photo_msg.caption = query.edit_message_caption.await_args.kwargs["caption"]
        return query

    def test_title_fits_without_changing_subtitle_or_wave(self):
        with Image.open(ASSETS / "panel-cover.png") as template:
            for name in ("Pig 7 Gara", "Очень длинное имя бота для управления каналом", "W" * 64):
                with self.subTest(name=name), Image.open(BytesIO(render_panel_cover(name))) as cover:
                    self.assertEqual(cover.size, (1280, 486))
                    left, top, right, bottom = ImageChops.difference(template, cover).getbbox()
                    self.assertGreater(left, 0)
                    self.assertGreater(top, 0)
                    self.assertLess(right, 720)
                    self.assertLess(bottom, 290)

    async def test_main_menu_is_only_a_photo_and_keyboard(self):
        await panel.panel_handler(SimpleNamespace(message=self.msg), self.context)
        welcome = self.msg.reply_photo.await_args.kwargs
        self.msg.reply_text.assert_not_awaited()
        self.assertFalse(welcome.get("caption"))
        self.assertEqual(welcome["photo"], render_panel_cover("Pig 7 Gara"))
        self.assertEqual(welcome["reply_markup"], panel.main_keyboard())
        await panel.panel_handler(SimpleNamespace(message=self.msg), self.context)
        self.assertEqual(self.msg.reply_photo.await_args.kwargs["photo"], "cover-id")

    async def test_navigation_and_toggles_edit_one_photo(self):
        self.config["admins"] = [{"name": "👩‍💻 <Аня> & Ко", "protected": True, "channel_id": 42}]
        await panel.panel_handler(SimpleNamespace(message=self.msg), self.context)
        group = await self.click("cat^protected")
        labels = buttons(group.edit_message_caption.await_args.kwargs["reply_markup"])
        self.assertEqual(labels["panel^user^protected^42"], "👩‍💻 <Аня> & Ко")
        for action in ("user^protected^42", "trust^42", "mute^42"):
            query = await self.click(action)
            query.edit_message_text.assert_not_awaited()
            self.assertIn("👩‍💻 &lt;Аня&gt; &amp; Ко", self.photo_msg.caption)
        self.bot.get_me.assert_awaited_once()
        back = await self.click("back")
        back.edit_message_caption.assert_awaited_once_with(caption="", reply_markup=panel.main_keyboard())
        back.edit_message_media.assert_not_awaited()
        self.msg.reply_photo.assert_awaited_once()

    async def test_mode_change_only_refreshes_buttons(self):
        await panel.panel_handler(SimpleNamespace(message=self.msg), self.context)
        for action in ("blockall", "disable", "jday"):
            with patch.object(panel.tools, action, new_callable=AsyncMock) as handler:
                query = await self.click(action)
                handler.assert_awaited_once_with(self.context, None)
            query.edit_message_reply_markup.assert_awaited_once_with(reply_markup=panel.main_keyboard())
            query.edit_message_media.assert_not_awaited()
            query.edit_message_caption.assert_not_awaited()

    async def test_back_uses_new_photo_after_rename(self):
        await panel.panel_handler(SimpleNamespace(message=self.msg), self.context)
        await self.click("cat^alpha")
        self.bot.get_me.return_value = SimpleNamespace(first_name="Другое имя")
        query = await self.click("back")
        media = query.edit_message_media.await_args.kwargs["media"]
        self.assertFalse(media.caption)
        self.assertEqual(media.media.input_file_content, render_panel_cover("Другое имя"))

    async def test_legacy_text_menu_can_return_to_photo(self):
        self.photo_msg.photo = []
        query = await self.click("cat^alpha")
        query.edit_message_text.assert_awaited_once()
        back = await self.click("back")
        back.edit_message_media.assert_awaited_once()

    async def test_access_denied_before_loading_cover(self):
        self.user.id = 42
        await panel.panel_handler(SimpleNamespace(message=self.msg), self.context)
        self.msg.reply_photo.assert_not_awaited()
        self.bot.get_me.assert_not_awaited()

    def test_buttons_are_text_only_in_both_states(self):
        for enabled in (False, True):
            self.config.update(ban_messages="all" if enabled else "off",
                               mode="Judgment Day" if enabled else "normal")
            main = buttons(panel.main_keyboard())
            self.assertEqual(main["panel^cat^protected"], "Admins")
            self.assertEqual(main["panel^cat^alpha"], "Alpha")
            self.assertIn("panel^disable" if enabled else "panel^blockall", main)
            entry = dict(protected=True, trust=enabled, mute=enabled, EXCOMMUNICADO=enabled)
            detail = buttons(panel.user_detail_keyboard("protected", entry, "42"))
            self.assertEqual(detail["panel^mute^42"], "Unmute" if enabled else "Mute")
            self.assertEqual(detail["panel^cat^protected"], "К списку")
            self.assertEqual(detail["panel^back"], "Главное меню")
            for label in [*main.values(), *detail.values()]:
                self.assertFalse(emoji.emoji_list(label), label)

    def test_channel_buttons_keep_emoji_including_emoji_only_names(self):
        entries = [{"name": "Канал ⭐", "channel_id": 1}, {"name": "Канал 🔥", "channel_id": 2},
                   {"name": "👩‍💻", "channel_id": 3}]
        for category, key in panel.CATEGORY_KEY.items():
            labels = buttons(panel.category_list_keyboard({key: entries}, category))
            for entry in entries:
                self.assertEqual(labels[f"panel^user^{category}^{entry['channel_id']}"], entry["name"])
