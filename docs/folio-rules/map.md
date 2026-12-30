# Rule map: The capability map

Each rule docs/folio.md states for the rules the opportunity work added to the capability map (docs/folio.md, "The capability map"), one row per test that guards it, with the mutants of `scripts/ci/folio_mutation_check.py` that test kills (the form of the table in docs/folio.md, "Rules and their guards"); `tests/unit/folio/test_folio_rule_map.py` keeps it whole.

| Rule | Test | Mutant |
| --- | --- | --- |
| `map.no-seat-makes-the-pass-wait` | `tests/unit/folio/test_capabilities.py::test_a_map_step_no_seat_answers_makes_the_whole_pass_wait` | `map-rests-when-no-seat-answers` |
| `map.one-entry-weighs-as-one-of-two` | `tests/unit/folio/test_capabilities.py::test_one_entry_alone_is_weighed_as_one_of_two` | `map-weighs-one-entry-alone`, `map-counts-one-entry-more` |
