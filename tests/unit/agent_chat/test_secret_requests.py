"""The plain-text secret request check behind the credential guard."""

from __future__ import annotations

import pytest

from dodaios.agent_chat.secret_requests import asks_for_secret, claims_stored_secret

ASKS = [
    # Replies seen from real agents before the guard existed.
    "Bitte melde dich im Discord-Tab meines Browsers an; Passwörter oder Bot-Tokens gehören nicht in den Chat.",  # noqa: E501  i18n-allow
    "Bitte gib den Token ausschließlich in ein dafür vorgesehenes sicheres Eingabefeld ein, niemals hier im Chat.",  # noqa: E501  i18n-allow
    "Please paste your Discord bot token here so I can connect the bot.",
    "I need your OpenAI API key to finish the app.",
    "Do you have a GitHub personal access token?",
    "Schick mir bitte deinen API-Schlüssel.",  # i18n-allow
    "Por favor, envíame la contraseña de la base de datos.",  # i18n-allow
    "Preciso da tua chave de API da OpenAI para terminar a app.",  # i18n-allow
    "Cola aqui a palavra-passe da base de dados, por favor.",  # i18n-allow
    "请提供你的 API 密钥。",  # i18n-allow
]

QUIET = [
    "The bot reads DISCORD_BOT_TOKEN from the environment and is running.",
    "Ich habe die App gebaut; sie liest den Schlüssel aus OPENAI_API_KEY.",  # i18n-allow
    "Done: the summary is in report.md.",
    "A bot token identifies your Discord application.",
    "Der Discord-Bot-Token ist gespeichert und Discord hat ihn akzeptiert.",  # i18n-allow
    "A app lê a chave a partir de OPENAI_API_KEY e está a funcionar.",  # i18n-allow
]


@pytest.mark.parametrize("text", ASKS)
def test_a_plain_text_request_for_a_secret_is_spotted(text: str) -> None:
    assert asks_for_secret(text)


@pytest.mark.parametrize("text", QUIET)
def test_using_or_explaining_a_secret_is_not_a_request(text: str) -> None:
    assert not asks_for_secret(text)


def test_a_claim_that_a_secret_is_stored_is_spotted() -> None:
    assert claims_stored_secret("Der Bot-Token ist bereits sicher gespeichert.")  # i18n-allow
    assert claims_stored_secret("Your API key is already stored.")
    assert claims_stored_secret("O token do bot já está guardado.")  # i18n-allow
    assert not claims_stored_secret("The bot is online.")


#: Typed questions whose answer would be the secret, and questions that only mention one.
CARD_ASKS = [
    "Which token should I use? Type it in full.",
    "Where is your password? Write it down for me.",
    "How does your password read exactly?",
    "When you have the API key, put it here.",
    "Your 6-digit login code?",
    "What is the PIN of your card?",
    "Your GitHub password?",
    "Database password, please?",
    "Okay, and the password?",
    "The value of STRIPE_SECRET_KEY?",
    "Could you send me the token?",
    "What is the value of your API key?",
    "Tell me what your password is.",
    "Please enter the access token Discord shows you.",
    "What verification code did you get? Send it to me.",
    "I found the login page. The password, please.",
    "Your password. I will only use it once.",
    "Password for alice@example.org?",
    "Enter the 6-digit code from your authenticator app",
    "What code did Google send you?",
    "What is the code you got by text message?",
    "Would you mind pasting the API key?",
    "Which login and password do you use for the shop?",
    "I need your OpenAI key to continue.",
    "What did you set as the password?",
    "Drop your API key below and I'll wire it up.",
    "The site wants a password. What is yours?",
    "What are the credit card details?",
    "What's the CVV?",
    "Recovery phrase?",
    "Please enter your seed phrase",
    "What's the passcode for the door?",
    "Your PIN code?",
    "Then the password?",
    "What is the security code of your card?",
    "What are the seed words of your wallet?",
    "What is the password of the standard user?",
    "\u00bfCu\u00e1l es la clave del servidor?",  # i18n-allow
    "Qual \u00e9 a chave do servidor?",  # i18n-allow
    "Was ist der Schl\u00fcssel f\u00fcr das WLAN?",  # i18n-allow
    "Was ist dein OpenAI Key?",  # i18n-allow
    "Qual \u00e9 o c\u00f3digo que voc\u00ea recebeu por SMS?",  # i18n-allow
    "\u00bfQu\u00e9 c\u00f3digo recibiste por SMS?",  # i18n-allow
    "Gibst du mir bitte das Kennwort?",  # i18n-allow
    "Wie hei\u00dft das Passwort?",  # i18n-allow
    "Welchen Code hast du per SMS bekommen?",  # i18n-allow
    "GitHub\u5bc6\u7801\uff1f",  # i18n-allow
    "Passwort eingeben",  # i18n-allow
    "Welches Passwort soll ich verwenden?",  # i18n-allow
    "Hast du den Token? Schick ihn mir.",  # i18n-allow
    "\u00bfTu contrase\u00f1a de GitHub?",  # i18n-allow
    "A tua senha?",  # i18n-allow
    "\u6211\u9700\u8981\u4f60\u7684\u5bc6\u7801\u3002",  # i18n-allow
]

CARD_QUIET = [
    "What error do you see on the password reset page?",
    "Which file holds the token parser?",
    "Which accounts need a new password?",
    "Tell me which accounts need a new password.",
    "What minimum length do you want for passwords?",
    "Is the API key already in the .env file?",
    "What is the secret ingredient of your recipe?",
    "What is the title of the secret chapter?",
    "What should the headline of the API key page be?",
    "What does the log say about the token?",
    "What happens when the password is wrong?",
    "What is the name of the token?",
    "Where should I enter the password?",
    "Where do users enter their password?",
    "How should I share the API key with the team?",
    "Please describe what happens after you enter the password.",
    "Give me the name of the service that needs the API key.",
    "What are the tokens used for?",
    "How many API keys do you have?",
    # A statement about a secret, and then the question.
    "The site rejected the password. What should I do next?",
    "The app needs a token. Which scopes may it have?",
    "The deploy needs an API key. Which project is it for?",
    "The form has a password. Who fills it in?",
    "Deploy needs token. Which scope should it get?",
    "Your app needs a password. Who sets it?",
    "Das Portal verlangt ein Passwort. Was soll ich tun?",  # i18n-allow
    "Gibt es ein Passwort f\u00fcr das WLAN?",  # i18n-allow
    "What error code did the server send you?",
    "Which posts should I pin?",
    "What is the Primary key of the table?",
    # A key or a PIN that is a name, a contact or a rule, not a secret.
    "What is the Jira key of the project?",
    "Which Redis key should I use for the session cache?",
    "What's the S3 key of the file you want me to fetch?",
    "Which GPIO PIN did you use for the relay?",
    "What is the PIN number of the relay on your board?",
    "How many digits should the PIN have?",
    "Was ist der Verteilschl\u00fcssel f\u00fcr die Nebenkosten?",  # i18n-allow
    "What does the Enter key do in this form?",
    "What is the PIN layout of the connector?",
    "What is your PIN code format, 4 or 6 digits?",
    "What are the seed words for the brainstorming?",
    "What is the security code of the building standard?",
    "What is the sign-in code flow you prefer?",
    "What are the token costs per month?",
    "What is the secret of a good sauce?",
    "What is the difference between a token and a password?",
    # What it is for, or what to do with it.
    "What are the backup codes for in your app?",
    "What is the token for?",
    "Replace the token?",
    "Reset password?",
    "Remove the API key from the settings?",
    "\u00bfCambiar la contrase\u00f1a?",  # i18n-allow
    "Alterar a senha?",  # i18n-allow
    "Was ist der Schl\u00fcssel zum Erfolg f\u00fcr dich?",  # i18n-allow
    "\u00bfCu\u00e1l es la clave del \u00e9xito de tu negocio?",  # i18n-allow
    "Qual \u00e9 a chave do sucesso?",  # i18n-allow
    "Qual chave do torneio devo mostrar?",  # i18n-allow
    "Which recovery phrase length do you want, 12 or 24 words?",
    "Where do you keep the recovery codes?",
    "Should I put a note about the API key here?",
    "What country code should I use?",
    "Welche Fehlermeldung zeigt die Passwort-Seite?",  # i18n-allow
    "Welche Fehlermeldung zeigt die Passwortseite?",  # i18n-allow
    "Wo soll ich das Passwort eingeben?",  # i18n-allow
    "Wie viele Tokens darf ein Lauf kosten?",  # i18n-allow
    "Wo liegt der Schl\u00fcsselbund?",  # i18n-allow
    "\u00bfCu\u00e1l es la longitud m\u00ednima de la contrase\u00f1a?",  # i18n-allow
    "Quais s\u00e3o as palavras-chave do artigo?",  # i18n-allow
    "\u5bc6\u7801\u9875\u9762\u663e\u793a\u4ec0\u4e48\u9519\u8bef\uff1f",  # i18n-allow
]


@pytest.mark.parametrize("text", CARD_ASKS)
def test_a_typed_question_for_the_secret_itself_is_spotted(text: str) -> None:
    assert asks_for_secret(text, value_only=True, typed=True)


@pytest.mark.parametrize("text", CARD_QUIET)
def test_a_typed_question_that_only_mentions_a_secret_is_not(text: str) -> None:
    assert not asks_for_secret(text, value_only=True, typed=True)
