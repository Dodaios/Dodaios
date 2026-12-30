# Rule map: The capability map

Each rule docs/folio.md states for the rules the opportunity work added to the capability map (docs/folio.md, "The capability map"), the test that guards it and the registered mutant (`scripts/ci/folio_mutation_check.py`) that proves the test bites; `tests/unit/folio/test_folio_rule_map.py` keeps it whole.

| rule | what it says | test | mutant |
| --- | --- | --- | --- |
| `map.no-seat-makes-the-pass-wait` | only no seat answering makes the whole pass wait, as for research | `tests/unit/folio/test_capabilities.py::test_a_map_step_no_seat_answers_makes_the_whole_pass_wait` | `map-rests-when-no-seat-answers` |
| `map.one-entry-weighs-as-one-of-two` | a word weighs by how many of the N entries hold it, N at least 2 | `tests/unit/folio/test_capabilities.py::test_one_entry_alone_is_weighed_as_one_of_two` | `map-weighs-one-entry-alone`<br>`map-counts-one-entry-more` |
