"""Every action of the Jarvis app, reachable by the brain under the user's policy.

The app's own REST surface is the action catalog (``catalog``): one entry per
OpenAPI operation, built in-process from the live FastAPI app, minus the
operations Jarvis must never touch (secrets, sign-ins, its own policy). The
person decides per action whether Jarvis may run it freely, must ask first,
or may never run it (``policy``); ``history`` keeps what Jarvis ran recently.
A block holds for every request its tools and its own CLI send to the route; they
mark their calls, a program it starts in a shell does not. The question comes from
``run-app-action`` and the registry commands; another tool that wraps a route
(``team_thread``, ``artifacts``, ``costs_summary``) asks by its own tier.
"""
