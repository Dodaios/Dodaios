"""Work summary: every front the person left open, grouped by front state.

See ``docs/features/work-resume/spec.md`` and ``CONTEXT.md``. The service in
:mod:`dodaios.work_resume.service` folds the coding threads, team threads,
conversations, terminal panes and routine runs the app already knows into one
list; this package's store keeps the few things the app cannot derive — the
person's Concluded marks, the last-visit stamp, the first-open notice marker
and the AI front-lines setting.
"""
