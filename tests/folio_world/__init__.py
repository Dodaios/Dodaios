"""A simulated world with planted truth, to measure whether Folio chooses and learns well.

Green unit tests show that the code does what its author meant. This harness
shows whether Folio's algorithms do what the roadmap (#2344) claims: it plants
a truth Folio cannot see (:mod:`.truth`), runs Folio's real choice, goal,
record and lesson code against it for thousands of steps (:mod:`.driver`),
and compares what happened with the truth, with baselines (:mod:`.policies`)
and with the rules ``docs/folio.md`` states (:mod:`.oracles`). How to add a
scenario or a mutant: ``docs/folio-verification.md``.
"""
