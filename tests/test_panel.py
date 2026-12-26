import sys
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import bot
import emoji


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
        self.bot = SimpleNamespace(get_me=AsyncMock())
        self.context = SimpleNamespace(bot=self.bot)
        self.user = SimpleNamespace(id=1)

    async def test_main_menu_uses_current_html_escaped_bot_name(self):
        msg = SimpleNamespace(from_user=self.user, reply_text=AsyncMock())
        self.bot.get_me.return_value = SimpleNamespace(first_name="A & <B>")
        await panel.panel_handler(SimpleNamespace(message=msg), self.context)
        welcome = msg.reply_text.await_args.kwargs
        self.assertIn("A &amp; &lt;B&gt;", welcome["text"])
        self.assertNotIn("Pig 7 Gara", welcome["text"])
        self.assertEqual(welcome["parse_mode"], "HTML")

        query = SimpleNamespace(from_user=self.user, message=msg, data="panel^cat^alpha",
                                answer=AsyncMock(), edit_message_text=AsyncMock())
        update = SimpleNamespace(callback_query=query)
        await panel.panel(update, self.context)
        self.bot.get_me.assert_awaited_once()
        self.bot.get_me.return_value = SimpleNamespace(first_name="Новое имя")
        query.data = "panel^back"
        await panel.panel(update, self.context)
        text = query.edit_message_text.await_args.kwargs["text"]
        self.assertEqual(text, welcome["text"].replace("A &amp; &lt;B&gt;", "Новое имя"))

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

    def test_channel_buttons_stay_distinct_without_emoji(self):
        entries = [{"name": "Канал ⭐", "channel_id": 1}, {"name": "Канал 🔥", "channel_id": 2},
                   {"name": "👩‍💻", "channel_id": 3}]
        for category, key in panel.CATEGORY_KEY.items():
            labels = buttons(panel.category_list_keyboard({key: entries}, category))
            self.assertEqual(labels[f"panel^user^{category}^1"], "Канал (1)")
            self.assertEqual(labels[f"panel^user^{category}^2"], "Канал (2)")
            self.assertEqual(labels[f"panel^user^{category}^3"], "3")
            self.assertEqual(entries[0]["name"], "Канал ⭐")
