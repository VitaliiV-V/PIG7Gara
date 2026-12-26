import sys
import unittest
from copy import deepcopy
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


def admins(count):
    return [
        {"name": f"Админ {n:02}", "channel_id": -1000 - n, "id": str(n), "protected": True, "uuid": "id"}
        for n in range(count, 0, -1)
    ]


class PanelTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.config = {"root_users": [], "ban_messages": "off", "mode": "normal"}
        panel.load_config.return_value = self.config
        panel.save_config.reset_mock()
        self.bot = SimpleNamespace(get_me=AsyncMock(return_value=SimpleNamespace(first_name="Pig 7 Gara")))
        self.context = SimpleNamespace(bot=self.bot, bot_data={}, user_data={})
        self.user = SimpleNamespace(id=1)
        self.photo_msg = SimpleNamespace(
            photo=[SimpleNamespace(file_id="cover-id")], caption=None, chat_id=1, message_id=100
        )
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
            self.keyboard = query.edit_message_caption.await_args.kwargs["reply_markup"]
        return query

    async def press(self, label):
        data = next(
            button.callback_data for row in self.keyboard.inline_keyboard for button in row
            if button.text == label
        )
        return await self.click(data.removeprefix("panel^"))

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

    async def test_pages_of_ten_loop_both_ways_above_main_menu(self):
        for category, key in panel.CATEGORY_KEY.items():
            self.config[key] = admins(21)
            await self.click("cat^" + category)
            for arrow, page in [(None, 1), ("←", 3), ("→", 1), ("→", 2), ("→", 3), ("←", 2)]:
                if arrow:
                    await self.press(arrow)
                rows = self.keyboard.inline_keyboard
                self.assertEqual([b.text for b in rows[-2]], ["←", "→"])
                self.assertEqual([b.text for b in rows[-1]], ["Главное меню"])
                self.assertIn(f"Страница {page} из 3", self.photo_msg.caption)
                expected = [f"Админ {n:02}" for n in range(1, 22)]
                self.assertEqual([r[0].text for r in rows[:-2]], expected[(page - 1) * 10:page * 10])
        panel.save_config.assert_not_called()

    def test_empty_and_exact_page_boundaries(self):
        for count, page, expected in ((0, 0, 0), (10, 0, 10), (11, 1, 1), (20, 1, 10)):
            self.config["admins"] = admins(count)
            text, markup = panel._category_view(self.config, "protected", page)
            keys = [b for row in markup.inline_keyboard for b in row]
            self.assertEqual(sum(b.callback_data.startswith("panel^user^") for b in keys), expected)
            # With exactly two pages, both arrows lead to the same destination.
            self.assertEqual([b.text for b in keys if b.text in ("←", "→")], ["←", "→"] if count > 10 else [])
            self.assertEqual("Список пуст." in text, count == 0)

    async def test_detail_actions_keep_the_page(self):
        self.config["admins"] = admins(24)
        await self.click("cat^protected")
        await self.press("→")
        await self.press("Админ 14")
        await self.press("Сделать доверенным")
        await self.press("Mute")
        with patch.object(panel.tools, "EXCOMMUNICADO", new_callable=AsyncMock):
            await self.press("EXCOMMUNICADO")
        await self.press("К списку")
        self.assertIn("Страница 2 из 3", self.photo_msg.caption)
        self.assertIn("Админ 14", buttons(self.keyboard).values())

    async def test_cancel_then_delete_last_on_page_and_prevent_replay(self):
        self.config.update(admins=admins(21), alpha_users=admins(1), root_users=[2])
        self.user.id = 2
        before = deepcopy(self.config)
        await self.click("cat^protected")
        await self.press("←")
        await self.press("Админ 21")
        await self.press("Удалить админа")
        stale = self.keyboard.inline_keyboard[0][1].callback_data
        self.assertIn("Админ 21", self.photo_msg.caption)
        self.assertIn("ID канала · <code>-1021</code>", self.photo_msg.caption)
        self.assertIn("Защита этого канала отключится.", self.photo_msg.caption)
        await self.press("Отмена")
        self.assertIn("Удалить админа", buttons(self.keyboard).values())
        await self.click(stale.removeprefix("panel^"))
        self.assertEqual(self.config, before)
        panel.save_config.assert_not_called()

        await self.press("Удалить админа")
        confirm = self.keyboard.inline_keyboard[0][1].callback_data
        with patch.object(panel.tools, "EXCOMMUNICADO", new_callable=AsyncMock) as exc:
            await self.press("Удалить")
            exc.assert_not_awaited()
        self.assertIn("Страница 2 из 2", self.photo_msg.caption)
        self.assertNotIn("Админ 21", buttons(self.keyboard).values())
        before["admins"].pop(0)
        self.assertEqual(self.config, before)
        await self.click(confirm.removeprefix("panel^"))
        panel.save_config.assert_called_once_with(before)

    async def test_duplicate_names_and_fresh_registrations_use_stable_ids(self):
        self.config["admins"] = [
            {"id": "42", "name": "Анна 🌙 <А>", "protected": False},
            {"id": "43", "name": "Анна 🌙 <А>", "protected": False},
            {"channel_id": 42, "name": "Анна 🌙 <А>", "protected": True},
        ]
        await self.click("cat^protected")
        labels = buttons(self.keyboard)
        self.assertIn("Анна 🌙 <А>", labels["panel^user^protected^u42"])
        await self.press(labels["panel^user^protected^u42"])
        await self.press("Удалить админа")
        self.assertIn("Анна 🌙 &lt;А&gt;", self.photo_msg.caption)
        self.assertIn("ID пользователя · <code>42</code>", self.photo_msg.caption)
        self.assertNotIn("Защита этого канала", self.photo_msg.caption)
        self.config["admins"].reverse()
        await self.press("Удалить")
        self.assertEqual(len(self.config["admins"]), 2)
        self.assertEqual(self.config["admins"][0]["channel_id"], 42)
        self.assertEqual(self.config["admins"][1]["id"], "43")

    async def test_only_selected_unchanged_admin_can_be_removed(self):
        self.config.update(admins=admins(1), alpha_users=admins(1), root_users=[2])
        await self.click("cat^alpha")
        await self.press("Админ 01")
        self.assertNotIn("Удалить админа", buttons(self.keyboard).values())
        await self.click("user^protected^-1001")
        await self.press("Удалить админа")
        for user, message in [(3, 100), (2, 100), (1, 101)]:
            self.user.id, self.photo_msg.message_id = user, message
            await self.press("Удалить")
        self.user.id, self.photo_msg.message_id = 1, 100
        self.config["admins"][0]["id"] = "999"
        await self.press("Удалить")
        panel.save_config.assert_not_called()
        self.assertEqual(self.config["admins"][0]["id"], "999")
        await self.press("Админ 01")
        await self.press("Удалить админа")
        await self.press("Удалить")
        self.assertEqual(self.config["admins"], [])
        self.assertEqual(self.config["alpha_users"], admins(1))
        self.assertEqual(list(buttons(self.keyboard).values()), ["Главное меню"])
