# Telegram owner access

Telegram accepts messages and approval buttons from exactly one numeric Telegram
user ID in that user's private chat. It silently ignores other users, groups,
supergroups, channels, inline queries, and updates without a verifiable sender.
The bot token identifies the bot, not its owner.

## Find your user ID

Use your own bot and the official Bot API. While Dodaios is not polling that bot,
send it a private message. Read the next `getUpdates` result with a trusted Bot API
client and copy `message.from.id` (or `callback_query.from.id`), not `chat.id`,
`username`, or the bot's `getMe.id`. Keep the bot token private; it is embedded in
Bot API request URLs. Do not paste it into third-party ID lookup websites.

## Configure or change the owner

In **Plugins**, connect Telegram with the bot token and the positive numeric
owner user ID. The app stores the ID in its local, Git-ignored `dodaios.toml`
(or existing `jarvis.toml`) as `[integrations.telegram] owner_user_id`, using
the atomic config writer. Reconnect with a new ID to replace the old owner.
The token stays in the OS credential store. The stored ID survives app restarts.

For managed installations, set `DODAIOS_TELEGRAM_OWNER_ID` in the app process's
persistent environment. A set environment value takes priority over the local
config, including when it is invalid or empty. Restart the app after changing
the process environment. Never commit a local configuration file or an `.env`.

The old `allowed_user_ids`, `allowed_chat_ids`, `group_policy`,
`require_mention`, `chat_id`, and `pair_on_first_private_message` values do not
grant Telegram access. No first-contact pairing takes place.

## Check the restriction

1. From the configured account, send a private message to the bot. It should
   answer. `/start` and `/help` also answer only here.
2. From a second account, send a private message and press an old approval
   button. Neither should produce a reply or resolve an approval.
3. Add the bot to a group and message it as the owner. It should stay silent.
4. Remove the owner ID in a test installation and restart. All Telegram input
   and outgoing approval notifications should stop. Other channels are separate.

The automated tests exercise these gates with synthetic Telegram updates; a
live check requires your own bot and two accounts. Do not send test messages
through a paid assistant provider when a local fake is sufficient.

## Diagnose configuration

The **Notifications** view reports whether an owner is known. If Telegram is
connected but `owner_known` is false, enter a valid ID through **Plugins**.
The value must contain only ASCII digits, be positive, and be at most 16 digits.
An explicitly set but invalid `DODAIOS_TELEGRAM_OWNER_ID` blocks the local ID;
correct or remove that environment setting. If the owner is known but there is
no reply, check that the message is private, the sender ID matches, the bot
token is valid, and the Telegram channel is started. Reconnecting writes the
owner before enabling the channel; a failed write cannot open access.
