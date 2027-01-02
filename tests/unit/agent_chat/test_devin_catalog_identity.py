"""Both Devin picker rows name the one signed-in account."""

from dodaios.ui.web.agent_chat_routes import catalog
from dodaios.workspace import devin_cli


def test_devin_rows_share_account_name(monkeypatch) -> None:
    monkeypatch.setattr(catalog._r, "_cli_installed", lambda _runner: True)
    monkeypatch.setattr(
        devin_cli,
        "auth_status",
        lambda: devin_cli.DevinAccount(True, name="Ada", email="ada@example.com"),
    )

    rows = catalog._catalog_rows("agent", {})
    devin = {row["id"]: row for row in rows if row["id"] in {"devin", "devin-cloud"}}

    assert devin["devin"]["account_label"] == "Ada"
    assert devin["devin-cloud"]["account_label"] == "Ada"
    assert devin["devin"]["auth_signed_in"] is True


def test_signed_out_devin_rows_do_not_claim_an_account(monkeypatch) -> None:
    monkeypatch.setattr(catalog._r, "_cli_installed", lambda _runner: True)
    monkeypatch.setattr(devin_cli, "auth_status", lambda: devin_cli.DevinAccount(False))

    rows = catalog._catalog_rows("agent", {})
    devin = [row for row in rows if row["id"] in {"devin", "devin-cloud"}]

    assert all(row["auth_signed_in"] is False for row in devin)
    assert all("account_label" not in row for row in devin)
