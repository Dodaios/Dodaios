"""An agent that lost a shared profile while retired does not get its old account back."""

import httpx
import pytest
from fastapi import FastAPI

from dodaios.society.runtime import SocietyRuntime
from dodaios.ui.web import browser_profile_routes, society_routes

pytestmark = pytest.mark.no_auto_web_auth


async def test_an_agent_brought_back_waits_for_an_explicit_profile_choice(tmp_path):
    runtime = SocietyRuntime(tmp_path, seed_starter_team=False)
    await runtime.ensure_started()
    app = FastAPI()
    app.include_router(society_routes.router)
    app.include_router(browser_profile_routes.router)
    app.state.society = runtime
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1/api/society/"
        ) as client:

            async def call(method, path, body):
                response = await client.request(method, path, json=body)
                assert response.status_code == 200, response.text
                return response.json()

            scout, wren = [
                (await call("POST", "agents", {"name": name}))["agent"]["agent_id"]
                for name in ("Scout", "Wren")
            ]
            profile = (await call("POST", "browser/profiles", {"name": "Team", "kind": "managed"}))[
                "id"
            ]
            sharing = f"browser/profiles/{profile}/sharing"
            await call("PUT", sharing, {"scope": "all"})
            await call("PATCH", f"agents/{scout}", {"state": "archived"})
            await call("PUT", sharing, {"scope": "selected", "agent_ids": [wren]})
            await call("PATCH", f"agents/{scout}", {"state": "active"})
            with pytest.raises(ValueError, match="choose a profile"):
                runtime.browser.live.profiles.resolve(await runtime.roster.get(scout))
    finally:
        await runtime.close()
