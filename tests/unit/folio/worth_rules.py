"""The traceability map of "Was it worth it?" (#2363): every sentence its docs state, the
tests that guard it and the mutants of ``scripts/ci/folio_mutation_check.py`` those tests
kill. ``test_folio_worth_rules.py`` holds the map to the docs and to the tests and mutants
it names.

One entry per sentence of :data:`PARTS`, quoted as the doc writes it (its lines joined, a
table row's cells joined by ``" | "``). A sentence no single fault of the backend can
break (a reason, a summary, an absence, a rule of the page or of the route, which the
Folio mutation check does not plant into) says why in ``why_no_mutant``.
"""

from __future__ import annotations

from dataclasses import dataclass

#: The parts of the docs that state the rules: (file, the line it starts with, where it
#: stops: the next heading of its level, the next blank line, or the next list item).
PARTS: tuple[tuple[str, str, str], ...] = (
    ("docs/folio.md", "A kind of goal the person called", "paragraph"),
    ("docs/folio.md", "### Was it worth it?", "section"),
    ("docs/folio.md", "- The answers about worth steer", "item"),
    (
        "docs/product/extend-and-automate/ideas-and-implementation.md",
        "## Answer the Weekly Question",
        "section",
    ),
)

W = "tests/unit/folio/test_folio_worth.py::"
S = "tests/unit/folio/test_folio_world_scenarios.py::"
V = "dodaios/ui/web/frontend/src/views/folio/Worth.test.tsx::"

_PAGE = (
    "a rule of the page (views/folio), guarded by vitest; the Folio mutation check plants"
    " faults in the backend only"
)
_SILENT = (
    "an absence: Folio tells the window only that it changed (FolioChanged), as the test"
    " pins after an answer and after the switch; no single edit of the backend speaks or"
    " sends a notice"
)


@dataclass(frozen=True)
class Rule:
    #: The sentence, word for word as the doc has it.
    says: str
    #: The tests that fail when it is broken: ``<file>::<pytest name>`` or
    #: ``<file>::<vitest title>``.
    tests: tuple[str, ...] = ()
    #: The mutants those tests kill (each names at least one of them).
    mutants: tuple[str, ...] = ()
    #: Why there is no mutant (or no test), when there is none.
    why_no_mutant: str = ""


RULES: tuple[Rule, ...] = (
    # ------------------------------------------------ docs/folio.md, the goals' section
    Rule(
        'A kind of goal the person called "not worth it" twice in a row is **rested** in its'
        " project (see the next section): while it rests, Folio opens no goal of that kind.",
        (
            W + "test_two_not_worth_in_a_row_rest_the_kind_of_goal",
            W + "test_while_the_level_kind_rests_no_level_goal_opens",
            S + "test_not_worth_it_twice_in_a_row_rests_the_kind_of_goal",
        ),
        (
            "worth-rest-ignored",
            "worth-level-rest-opens-level",
            "worth-rest-every-project",
            "worth-rest-after-one",
        ),
    ),
    Rule(
        "A goal of that kind that is already open stays open; its bet stands.",
        (W + "test_a_resting_level_kind_keeps_at_most_two_goals_open",),
        ("worth-level-rest-superseded",),
    ),
    Rule(
        "While the level kind rests, a level goal is not `superseded` when the project falls a"
        " level: no goal for the new level takes its place, so it stays open.",
        (
            W + "test_a_resting_level_kind_keeps_at_most_two_goals_open",
            W + "test_a_resting_kind_other_than_level_still_lets_the_level_goal_be_replaced",
        ),
        ("worth-level-rest-superseded", "worth-any-rest-keeps-the-level-goal"),
    ),
    # ------------------------------------------------ docs/folio.md, "Was it worth it?"
    Rule(
        "Learnable is not the same as worthwhile, and only the person can say which results"
        " were worth the effort.",
        why_no_mutant="why the question exists; it states no behaviour",
    ),
    Rule(
        "So once a week, at most, Folio asks about one finished piece of work.",
        (
            W + "test_never_more_than_one_question_in_seven_days",
            S + "test_the_question_about_worth_comes_at_most_once_a_week",
        ),
        ("worth-twice-a-week", "worth-week-six-days"),
    ),
    Rule(
        "It is all counting; no model is asked.",
        (W + "test_never_more_than_one_question_in_seven_days",),
        why_no_mutant=(
            "an absence: in that test Folio's pass runs nine weeks with every dependency that"
            " could reach a model raising (_folio); no single edit of the backend asks one"
        ),
    ),
    Rule(
        "**What can be asked about**: a goal of a project Folio looks after that ended `met`"
        " or `met_at_a_cost`, and a merged run, from the last 14 days.",
        (
            W + "test_what_can_be_asked_about",
            W + "test_a_goal_still_open_or_ended_short_of_its_target_is_never_asked_about",
            W + "test_a_question_about_a_goal_carries_what_the_goal_was_and_when_it_ended",
            W + "test_what_finished_in_the_last_fourteen_days_can_be_asked_about_and_nothing_older",
            W + "test_folio_s_pass_asks_about_a_run_merged_up_to_fourteen_days_ago",
            W + "test_folio_asks_while_a_project_it_left_holds_a_run_in_review",
        ),
        (
            "worth-missed-goal-asked",
            "worth-goal-met-at-a-cost-not-asked",
            "worth-failed-run-asked",
            "worth-orphan-run-asked",
            "worth-period-ten-days",
            "worth-period-three-weeks",
            "worth-pass-reads-a-week",
            "worth-reader-starts-a-day-late",
        ),
    ),
    Rule(
        "Each is asked about once and never again.",
        (W + "test_each_piece_of_work_is_asked_about_once",),
        ("worth-run-asked-again", "worth-goal-asked-again"),
    ),
    Rule(
        "Folio's pass reads runs and goals only from those 14 days, through an index on the"
        " runs and one on the goals, so while a question is due and nothing qualifies, a pass"
        " costs the same however long the history of runs and goals.",
        (
            W + "test_a_pass_reads_what_finished_in_the_period_never_the_whole_history",
            W + "test_a_folio_db_from_before_the_question_gets_the_indexes_its_pass_reads_through",
        ),
        (
            "worth-pass-reads-every-run",
            "worth-pass-reads-every-goal",
            "worth-reader-ignores-the-period",
            "worth-runs-read-without-index",
            "worth-goals-read-without-index",
        ),
    ),
    Rule(
        "It also reads the questions asked so far, which grow by at most one a week.",
        (W + "test_never_more_than_one_question_in_seven_days",),
        ("worth-twice-a-week",),
    ),
    Rule(
        "**Which one**: each candidate belongs to a *topic* in its project, its kind of goal"
        " (`goal:level`) or its cell (`cell:scout/fix/1`).",
        (
            W + "test_a_question_about_a_goal_carries_what_the_goal_was_and_when_it_ended",
            W + "test_a_question_about_a_run_carries_its_title_and_kind_and_counts_under_its_cell",
            W + "test_what_can_be_asked_about",
            W + "test_answers_count_for_a_topic_in_its_own_project_only",
            W + "test_the_pass_chooses_by_the_answers_of_each_candidate_s_own_project",
        ),
        (
            "worth-goal-topic-level",
            "worth-cell-at-level-one",
            "worth-cell-source-forgotten",
            "worth-rank-other-project",
        ),
    ),
    Rule(
        "The topic with the fewest answers comes first; among those, the one whose answers are"
        ' most evenly split between "worth it" and "not worth it"; then the newest piece of'
        " work, by the moment it finished (a goal ended, a run was merged), not the moment it"
        " started.",
        (
            W + "test_the_topic_with_the_fewest_answers_comes_first_then_the_most_even",
            W + "test_an_even_split_comes_before_a_lopsided_one_whichever_way_it_leans",
            W + "test_of_two_goals_the_one_that_ended_last_is_asked_about_not_the_one_opened_last",
            W + "test_a_question_about_a_goal_carries_what_the_goal_was_and_when_it_ended",
            W + "test_a_question_about_a_run_carries_its_title_and_kind_and_counts_under_its_cell",
            S + "test_the_question_goes_where_the_answer_teaches_most",
        ),
        (
            "worth-asks-the-known",
            "worth-asks-the-settled",
            "worth-split-leans-one-way",
            "worth-oldest-work-first",
            "worth-goal-asked-by-its-opening",
            "worth-run-finished-when-asked",
        ),
    ),
    Rule(
        "**When**: at most one question in 7 days, counted from the moment the last one was"
        " asked, answered or not.",
        (
            W + "test_never_more_than_one_question_in_seven_days",
            W + "test_the_next_question_waits_the_whole_week",
            S + "test_the_question_about_worth_comes_at_most_once_a_week",
        ),
        (
            "worth-twice-a-week",
            "worth-week-eight-days",
            "worth-week-six-days",
            "worth-week-from-the-answer",
            "worth-questions-oldest-first",
        ),
    ),
    Rule(
        "Two processes over the same file that ask at the same moment ask once: the question"
        " is written by one statement that asks only while none keeps it waiting, so the"
        " second asks nothing.",
        (W + "test_two_processes_that_ask_at_the_same_moment_ask_once",),
        ("worth-asked-twice-at-once",),
    ),
    Rule(
        "Never while the switch is off.",
        (
            W + "test_the_switch_turns_the_question_off_and_changes_nothing_else",
            W + "test_stop_asking_while_the_pass_reads_the_period_asks_nothing",
        ),
        ("worth-switch-ignored", "worth-asked-after-stop"),
    ),
    Rule(
        "Never while a run of a project Folio looks after waits for the person's review; a"
        " question that is already open is not shown then either.",
        (
            W + "test_no_question_while_a_run_waits_for_the_persons_review",
            W + "test_a_run_still_being_built_holds_nothing_back",
        ),
        ("worth-asked-during-review", "worth-shown-during-review", "worth-held-back-by-a-build"),
    ),
    Rule(
        "A run of a project that was switched off, is gone or is no longer active holds"
        " nothing back: the page no longer shows that project, so the person could neither see"
        " nor decide it.",
        (
            W + "test_a_review_in_a_project_folio_no_longer_looks_after_holds_nothing_back",
            W + "test_folio_asks_while_a_project_it_left_holds_a_run_in_review",
            W + "test_get_api_folio_holds_the_question_back_for_the_projects_it_shows",
        ),
        ("worth-review-elsewhere", "worth-page-every-project", "worth-answer-every-project"),
    ),
    Rule(
        "A blocked project (its folder is no git repository any more, say) is still looked"
        ' after: it keeps its tab and its reviews stay in "Needs you", so they hold the'
        " question back.",
        (
            W + "test_a_blocked_project_holds_the_question_back_in_the_pass_and_on_the_page",
            W + "test_get_api_folio_holds_the_question_back_for_the_projects_it_shows",
        ),
        ("worth-blocked-not-looked-after", "worth-pass-skips-blocked"),
    ),
    Rule(
        "Folio's pass and the page take this one set of projects (`worth.looked_after`), so a"
        " question is never asked that the page would not show.",
        (
            W + "test_a_blocked_project_holds_the_question_back_in_the_pass_and_on_the_page",
            W + "test_get_api_folio_holds_the_question_back_for_the_projects_it_shows",
            W + "test_folio_asks_while_a_project_it_left_holds_a_run_in_review",
        ),
        ("worth-pass-skips-blocked", "worth-page-every-project", "worth-answer-every-project"),
    ),
    Rule(
        '**How**: as an ordinary row of "Needs you".',
        (
            V + "is an ordinary row of Needs you: an icon, the question, and facts that end with"
            " when it was asked",
            V + "counts on its project's tab: the tab says as many as Needs you lists",
        ),
        why_no_mutant=_PAGE,
    ),
    Rule(
        "Nothing is spoken and no notice is sent.",
        (W + "test_an_answer_and_the_switch_each_tell_the_window",),
        why_no_mutant=_SILENT,
    ),
    Rule(
        'Its detail has two answers, "Worth it" and "Not worth it", and an optional sentence'
        " of up to 1,000 characters, kept word for word (a longer one is refused, never cut).",
        (
            W + "test_an_answer_keeps_the_sentence_word_for_word",
            W + "test_a_sentence_of_exactly_the_longest_length_is_kept",
            W + "test_the_longest_sentence_is_a_thousand_characters",
            W + "test_a_refusal_says_why_with_a_code_the_page_words",
            W + "test_an_answer_and_the_switch_each_tell_the_window",
            V + "answers with one tap and sends the sentence word for word",
        ),
        (
            "worth-any-answer-taken",
            "worth-answer-always-worth",
            "worth-note-trimmed",
            "worth-note-limit-short",
            "worth-note-limit-500",
            "worth-note-limit-2000",
            "worth-note-limit-after-trimming",
            "worth-answer-tells-nobody",
        ),
    ),
    Rule(
        "The question the page gets carries that number (`note_chars`), so the text box, the"
        " route and `worth.py` take the same.",
        (
            W + "test_the_page_and_the_route_take_the_same_thousand_characters",
            W + "test_the_route_keeps_a_sentence_of_the_longest_length",
            W + "test_the_longest_sentence_is_a_thousand_characters",
            V + "takes as long a sentence as the question says the backend keeps",
        ),
        ("worth-page-forgets-the-limit", "worth-note-limit-500", "worth-note-limit-short"),
    ),
    Rule(
        "**Unanswered**: the question disappears 3 days after it was asked: from that moment"
        " the page no longer shows it and an answer is refused, even before Folio's next pass"
        " ends it.",
        (
            W + "test_an_open_question_stays_through_every_pass_for_three_days",
            W + "test_an_unanswered_question_disappears_and_is_not_counted",
            W + "test_the_page_stops_showing_the_question_at_its_moment_before_any_pass",
            W + "test_an_answer_the_file_did_not_take_is_refused",
        ),
        (
            "worth-open-two-days",
            "worth-open-six-days",
            "worth-never-disappears",
            "worth-ends-at-the-next-pass",
            "worth-ends-a-moment-late",
            "worth-shown-after-its-time",
            "worth-shown-at-its-moment",
            "worth-answered-late",
            "worth-answered-at-its-moment",
            "worth-page-clock-stopped",
            "worth-lost-answer-taken",
        ),
    ),
    Rule(
        'That is no answer, not "no": it is counted nowhere, rests nothing and does not break'
        " a run of answers.",
        (
            W + "test_an_unanswered_question_disappears_and_is_not_counted",
            W + "test_unanswered_questions_neither_rest_nor_break_a_rest",
            S + "test_only_what_the_person_answered_is_counted",
        ),
        ("worth-unanswered-is-no", "worth-unanswered-breaks-a-rest"),
    ),
    Rule(
        "**What follows**: the answers are counted per kind of goal and per cell, and go into"
        " the record (`record[].worth`), each project's own.",
        (
            W + "test_the_counts_go_into_the_record_per_kind_of_goal_and_per_cell",
            W + "test_the_counts_of_a_project_hold_only_its_own_answers",
            W + "test_each_project_s_record_on_the_page_holds_only_its_own_answers",
            W + "test_a_question_about_a_run_carries_its_title_and_kind_and_counts_under_its_cell",
        ),
        (
            "worth-counts-swapped",
            "worth-counts-other-project",
            "worth-record-every-project",
            "worth-counted-at-level-one",
        ),
    ),
    Rule(
        'The page shows them as "worth it: x of n answers" beside how a goal ended and beside'
        " a kind of work's outcomes, in one line of text with the goal's state; with fewer"
        " than 3 answers it says too few to say.",
        (
            W + "test_three_answers_are_enough_to_say_two_are_too_few",
            V + "stand beside how a goal ended, with too few said as such, and a resting kind"
            " says until when",
            V + "stand beside the outcomes of a kind of work, as a count once there are enough",
            V + "say one answer as one, in every language",
            V + "say several answers as several and one as one, whatever the worth it among"
            " them, in every language",
        ),
        ("worth-too-few-boundary", "worth-needs-four-answers", "worth-needs-two-answers"),
    ),
    Rule(
        'Two "not worth it" in a row on one kind of goal rest that kind in its project for 28'
        " days, and the goal's detail says until when.",
        (
            W + "test_two_not_worth_in_a_row_rest_the_kind_of_goal",
            W + "test_the_record_on_the_page_says_when_a_rest_ends_and_0_once_it_has",
            S + "test_not_worth_it_twice_in_a_row_rests_the_kind_of_goal",
            V + "say the day a change was merged, a goal ended and a rest ends",
        ),
        (
            "worth-rest-after-one",
            "worth-rest-after-three",
            "worth-rest-a-day-short",
            "worth-rest-a-day-long",
            "worth-record-keeps-an-ended-rest",
            "worth-rest-every-project",
        ),
    ),
    Rule(
        'A "worth it" on that kind ends the rest at once.',
        (W + "test_worth_it_between_two_not_worth_it_rests_nothing",),
        ("worth-rest-reads-the-oldest",),
    ),
    Rule(
        '**The switch**: "Stop asking" in the question\'s detail turns the question off; "Ask'
        " again\" in a goal's or a kind of work's detail turns it back on.",
        (
            W + "test_the_switch_turns_the_question_off_and_changes_nothing_else",
            W + "test_the_route_takes_an_answer_or_the_switch",
            W + "test_an_answer_and_the_switch_each_tell_the_window",
            V + "is switched off in its detail and on again where the answers are counted",
            V + "is switched on again in a kind of work's detail too",
        ),
        ("worth-switch-inverted", "worth-switch-tells-nobody", "worth-page-always-on"),
    ),
    Rule(
        "Off, nothing is asked and an open question ends unanswered, also when it is pressed"
        " while Folio's pass is choosing one: the pass reads the switch again as it writes the"
        " question.",
        (
            W + "test_the_switch_turns_the_question_off_and_changes_nothing_else",
            W + "test_stop_asking_while_the_pass_reads_the_period_asks_nothing",
            W + "test_stop_asking_pressed_as_the_pass_writes_the_question_ends_it",
            W + "test_a_pass_that_comes_in_once_stop_asking_ended_the_question_asks_nothing",
            W + "test_stop_asking_pressed_while_folio_s_pass_asks",
        ),
        (
            "worth-switch-leaves-the-question-open",
            "worth-asked-after-stop",
            "worth-switch-read-outside-the-lock",
            "worth-last-look-and-write-split",
            "worth-write-outside-the-lock",
            "worth-switch-written-after-the-close",
            "worth-switch-written-after-the-close-unlocked",
        ),
    ),
    Rule(
        "Nothing else changes: answers, counts and rests stay as they were.",
        (W + "test_the_switch_turns_the_question_off_and_changes_nothing_else",),
        why_no_mutant=(
            "an absence: the switch writes itself and the open question only, and folio.db"
            " refuses to change a question that ended (its own rule below, with mutants)"
        ),
    ),
    Rule(
        "An answer only counts.",
        why_no_mutant="a summary of the next sentence",
    ),
    Rule(
        "What a goal or a cell is measured with is not touched by it, and nothing the answers"
        " say can change how they are counted.",
        why_no_mutant=(
            "an absence: worth.py writes its own table and the switch, nothing of a goal or a"
            " cell; no single edit of it writes one"
        ),
    ),
    Rule(
        "`WEEK_MS` | 7 days | the most the person is asked",
        (W + "test_the_next_question_waits_the_whole_week",),
        ("worth-week-eight-days", "worth-week-six-days"),
    ),
    Rule(
        "`OPEN_MS` | 3 days | seen on the visits of an ordinary week, never beside the next"
        " question",
        (W + "test_an_open_question_stays_through_every_pass_for_three_days",),
        ("worth-open-two-days", "worth-open-six-days"),
    ),
    Rule(
        "`PERIOD_MS` | 14 days | two weekly questions, so a week in which none could be shown"
        " loses nothing",
        (W + "test_what_finished_in_the_last_fourteen_days_can_be_asked_about_and_nothing_older",),
        ("worth-period-ten-days", "worth-period-three-weeks"),
    ),
    Rule(
        "`REST_MS` | 28 days | four weekly questions; longer than a source rests, because the"
        " person said it twice",
        (W + "test_the_record_on_the_page_says_when_a_rest_ends_and_0_once_it_has",),
        ("worth-rest-a-day-short", "worth-rest-a-day-long"),
    ),
    Rule(
        '`REST_AFTER` | 2 | "not worth it" this many times in a row rests a kind of goal',
        (W + "test_two_not_worth_in_a_row_rest_the_kind_of_goal",),
        ("worth-rest-after-one", "worth-rest-after-three"),
    ),
    Rule(
        "`ANSWERS_NEEDED` | 3 | fewer answers than this are too few to say, as for a goal's"
        " prediction",
        (W + "test_three_answers_are_enough_to_say_two_are_too_few",),
        ("worth-too-few-boundary", "worth-needs-four-answers", "worth-needs-two-answers"),
    ),
    Rule(
        "`NOTE_CHARS` | 1,000 | the longest sentence; refused rather than cut, because it is"
        " kept word for word",
        (
            W + "test_the_longest_sentence_is_a_thousand_characters",
            W + "test_a_sentence_of_exactly_the_longest_length_is_kept",
        ),
        ("worth-note-limit-500", "worth-note-limit-2000", "worth-note-limit-short"),
    ),
    Rule(
        "`folio.db` refuses an update of what a question asked, and of a question that ended"
        " (two triggers on the `worth` table).",
        (
            W + "test_folio_db_refuses_to_rewrite_what_an_open_question_asked",
            W + "test_an_answer_keeps_the_sentence_word_for_word",
        ),
        (
            "worth-question-rewritable",
            "worth-question-facts-rewritable",
            "worth-unanswered-reopened",
            "worth-ended-question-rewritable",
        ),
    ),
    Rule(
        "The switch lives in `meta` (`worth.asking`).",
        (W + "test_the_switch_turns_the_question_off_and_changes_nothing_else",),
        ("worth-switch-stored-elsewhere",),
    ),
    Rule(
        '`GET /api/folio` carries `worth`: `{"asking", "question"}`, the question being the'
        " one the page shows or `null`.",
        (
            W + "test_the_page_carries_the_question_and_the_counts",
            W + "test_the_route_takes_an_answer_or_the_switch",
            W + "test_a_question_about_a_goal_carries_what_the_goal_was_and_when_it_ended",
            W + "test_get_api_folio_holds_the_question_back_for_the_projects_it_shows",
        ),
        (
            "worth-page-always-on",
            "worth-page-finished-when-asked",
            "worth-page-every-project",
            "worth-goal-target-forgotten",
            "worth-goal-span-forgotten",
        ),
    ),
    Rule(
        '`POST /api/folio/worth` takes either an answer (`{"question", "answer": "worth" |'
        ' "not_worth", "note"}`) or the switch (`{"asking": true | false}`), only from the'
        " person at the app's window (403 otherwise).",
        (
            W + "test_only_the_person_answers_and_the_answer_counts",
            W + "test_the_route_takes_an_answer_or_the_switch",
        ),
        why_no_mutant=(
            "a rule of the route (the web layer's folio_routes.py), outside the Folio package"
            " the mutation check plants into; the route tests pin each part of it"
        ),
    ),
    Rule(
        "An answer to a question that has disappeared or was answered already is refused (409)"
        ' with `{"detail": {"code", "message"}}`: the code (`wrong_answer`, `too_long`,'
        " `no_question`, `not_open`; `worth.REFUSALS`) is what the page says, in the person's"
        " language; the message is the English sentence for everyone else.",
        (
            W + "test_a_refusal_says_why_with_a_code_the_page_words",
            W + "test_only_the_person_answers_and_the_answer_counts",
            W + "test_an_answer_the_file_did_not_take_is_refused",
            W + "test_an_unanswered_question_disappears_and_is_not_counted",
            V + "says each refusal by its code, the longest sentence in the page's own numbers",
            V + "says a refusal in German on a German page",
        ),
        ("worth-refusal-without-its-code", "worth-lost-answer-taken", "worth-answered-late"),
    ),
    # ------------------------------------------------ docs/folio.md, the limits
    Rule(
        "The answers about worth steer nothing but the rest of a kind of goal: the choice of"
        " the next run does not read them, and no cell rests for them.",
        (W + "test_not_worth_it_twice_on_a_kind_of_work_rests_no_kind_of_goal",),
        ("worth-cell-rests",),
    ),
    Rule(
        "While a kind of goal rests, no goal of that kind opens, so none puts its runs first.",
        (
            W + "test_two_not_worth_in_a_row_rest_the_kind_of_goal",
            W + "test_while_the_level_kind_rests_no_level_goal_opens",
        ),
        ("worth-rest-ignored", "worth-level-rest-opens-level"),
    ),
    # ------------------------------------------------ the user guide
    Rule(
        "At most once a week, **Needs you** asks about one finished piece of work: a change"
        " that was merged, or a goal your assistant reached, in the last 14 days.",
        (
            W + "test_never_more_than_one_question_in_seven_days",
            W + "test_the_next_question_waits_the_whole_week",
            W + "test_what_can_be_asked_about",
            W + "test_what_finished_in_the_last_fourteen_days_can_be_asked_about_and_nothing_older",
        ),
        (
            "worth-twice-a-week",
            "worth-week-six-days",
            "worth-period-ten-days",
            "worth-period-three-weeks",
            "worth-missed-goal-asked",
            "worth-failed-run-asked",
        ),
    ),
    Rule(
        'The row reads **Was "..." worth it?**, and the line under it says the kind of work,'
        ' or how the goal ended, and when it was asked, such as "Fix · Merged · asked 3 hours'
        ' ago".',
        (
            W + "test_a_question_about_a_goal_carries_what_the_goal_was_and_when_it_ended",
            W + "test_a_question_about_a_run_carries_its_title_and_kind_and_counts_under_its_cell",
            V + "is an ordinary row of Needs you: an icon, the question, and facts that end with"
            " when it was asked",
            V + "name a goal of every kind and say how it ended, either way, word for word:"
            " $name, $ended",
            V + "name a merged change by its title and its own kind of work, word for word: $said",
            V + "say when it was asked, in its row and its detail",
        ),
        (
            "worth-goal-kind-forgotten",
            "worth-goal-every-end-at-a-cost",
            "worth-goal-end-forgotten",
            "worth-goal-level-forgotten",
            "worth-run-title-forgotten",
            "worth-run-kind-forgotten",
        ),
    ),
    Rule(
        "It never shows while work waits for your review.",
        (
            W + "test_no_question_while_a_run_waits_for_the_persons_review",
            W + "test_a_blocked_project_holds_the_question_back_in_the_pass_and_on_the_page",
        ),
        (
            "worth-asked-during-review",
            "worth-shown-during-review",
            "worth-blocked-not-looked-after",
        ),
    ),
    Rule(
        "Nothing is spoken and no notification is sent.",
        (W + "test_an_answer_and_the_switch_each_tell_the_window",),
        why_no_mutant=_SILENT,
    ),
    Rule(
        "Open the row and select **Worth it** or **Not worth it**.",
        (
            W + "test_only_the_person_answers_and_the_answer_counts",
            W + "test_an_answer_keeps_the_sentence_word_for_word",
            V + "answers with one tap and sends the sentence word for word",
        ),
        ("worth-answer-always-worth", "worth-any-answer-taken"),
    ),
    Rule(
        "Add a sentence if you like, up to 1,000 characters.",
        (
            W + "test_the_longest_sentence_is_a_thousand_characters",
            W + "test_a_sentence_of_exactly_the_longest_length_is_kept",
            V + "takes as long a sentence as the question says the backend keeps",
        ),
        ("worth-note-limit-500", "worth-note-limit-2000", "worth-note-limit-short"),
    ),
    Rule(
        "It is kept word for word.",
        (
            W + "test_an_answer_keeps_the_sentence_word_for_word",
            V + "answers with one tap and sends the sentence word for word",
        ),
        ("worth-note-trimmed",),
    ),
    Rule(
        "A question you leave disappears after 3 days.",
        (
            W + "test_an_open_question_stays_through_every_pass_for_three_days",
            W + "test_an_unanswered_question_disappears_and_is_not_counted",
        ),
        (
            "worth-open-two-days",
            "worth-open-six-days",
            "worth-never-disappears",
            "worth-shown-after-its-time",
        ),
    ),
    Rule(
        'That counts as no answer, not as "no".',
        (
            W + "test_an_unanswered_question_disappears_and_is_not_counted",
            S + "test_only_what_the_person_answered_is_counted",
        ),
        ("worth-unanswered-is-no",),
    ),
    Rule(
        'Your answers show as counts, such as "worth it: 2 of 3 answers", in the detail of a'
        " goal or a kind of work under **Learned**.",
        (
            W + "test_each_project_s_record_on_the_page_holds_only_its_own_answers",
            W + "test_the_counts_go_into_the_record_per_kind_of_goal_and_per_cell",
            V + "stand beside how a goal ended, with too few said as such, and a resting kind"
            " says until when",
            V + "stand beside the outcomes of a kind of work, as a count once there are enough",
        ),
        ("worth-record-every-project", "worth-counts-swapped"),
    ),
    Rule(
        'After two "Not worth it" in a row on one kind of goal, your assistant sets no goal of'
        " that kind in that project for 28 days.",
        (
            W + "test_two_not_worth_in_a_row_rest_the_kind_of_goal",
            W + "test_the_record_on_the_page_says_when_a_rest_ends_and_0_once_it_has",
        ),
        (
            "worth-rest-after-one",
            "worth-rest-after-three",
            "worth-rest-ignored",
            "worth-rest-every-project",
            "worth-rest-a-day-short",
            "worth-rest-a-day-long",
        ),
    ),
    Rule(
        "**Stop asking** in the question switches it off, and **Ask again** in the detail of a"
        " goal or a kind of work switches it back on.",
        (
            W + "test_the_switch_turns_the_question_off_and_changes_nothing_else",
            V + "is switched off in its detail and on again where the answers are counted",
            V + "is switched on again in a kind of work's detail too",
        ),
        ("worth-switch-inverted", "worth-switch-ignored"),
    ),
)
