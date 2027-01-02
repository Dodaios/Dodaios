"""Mixins that make up RealtimeVoiceSession (see dodaios/realtime/session.py).

Importing the package first loads the session module, so the cycle
session -> part -> session always resolves in the same order.
"""

import dodaios.realtime.session  # noqa: F401
