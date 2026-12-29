"""A request that does not fit its route is refused without repeating what was sent.

FastAPI's own answer repeats the body as ``input``: a key sent under a wrong field name
would come back in clear, into a script's output or a transcript. :func:`refuse_request`
covers every route of the app; :class:`PrivateValidationRoute` says the same in one
sentence, for the areas whose pages show the text of a refusal.
"""

from __future__ import annotations

from collections.abc import Callable, Coroutine
from typing import Any, cast

from fastapi import HTTPException, Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute

__all__ = ["PrivateValidationRoute", "refuse_request"]


async def refuse_request(request: Request, exc: Exception) -> JSONResponse:
    """The fields and what is wrong with each, never the value."""
    invalid = cast(RequestValidationError, exc)  # registered for this type alone
    errors = [{k: v for k, v in error.items() if k != "input"} for error in invalid.errors()]
    return JSONResponse(status_code=422, content={"detail": jsonable_encoder(errors)})


class PrivateValidationRoute(APIRoute):
    """A 422 that names the wrong fields without repeating what was submitted."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def private_handler(request: Request) -> Response:
            try:
                return await handler(request)
            except RequestValidationError as exc:
                locations = [".".join(str(p) for p in e["loc"]) for e in exc.errors()]
                raise HTTPException(
                    422, "Missing or invalid input at " + ", ".join(locations)
                ) from None

        return private_handler
