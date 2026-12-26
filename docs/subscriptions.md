# Subscriptions: what the AI plans include

Settings, then Subscriptions, lists what the person's AI plans include besides
the chat: credits, cloud sessions, extra allowances and Google Colab. Each row
names the plans it belongs to, opens the provider's own page and has a switch
"In use". The switch is a note for the person and is kept on this device; no
provider reports whether a benefit was claimed.

## Keeping the list true

The rows live in `dodaios/ui/web/frontend/src/views/subscriptions/benefits.ts`,
their texts in `src/i18n/locales/subscriptions/` (all five languages). Add a
benefit only from the provider's own page and link that page. An offer with an
end date gets `endsOn` and leaves the page by itself the day after. The footer
says when the list was last checked: update it with every check.

## Google Colab

Colab rents out machines with a GPU or TPU and pays them from the monthly units
of a Google AI plan. The app uses Google's own `colab` command
(`google-colab-cli`), so the login stays in the command's keyring entry and the
app never sees a token.

- **Set up** installs the command with `uv tool install` into an environment of
  its own. `uv` is fetched once when the computer has none.
- **Sign in** shows Google's link and a field for the code, in the app
  (`agent_login_flow.start_tool_flow`).
- **Units and machines** come from `colab usage` and `colab sessions`
  (`dodaios/clis/colab.py`). They are read when the page opens and on Refresh,
  never on a timer. A list that cannot be read is shown as unknown, not as empty.
- **Stop** ends one machine after a second click. Files on it are lost.

The assistant gets the command as the tool `cli_colab` with the skill
`cli-colab`. Reading units and machines runs without a question. Everything that
can use units asks first, and `colab pay` is blocked. Coding agents with a shell
of their own can call `colab` there, under their own permission mode.

Google supports the command on macOS and Linux only. On Windows the row says so
and opens Colab in the browser. A Linux server without a keyring cannot keep the
login; the row says that too.

The PyPI package `colab-mcp` is not Google's. Google's MCP server is installed
from its GitHub repository and is not used here.
