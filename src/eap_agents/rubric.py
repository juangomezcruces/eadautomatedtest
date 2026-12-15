"""The outcome each country session is graded against.

STARTER RUBRIC: tune it with the project team after the first runs. The grader
reads the session's files but has no web access, so every criterion must be
checkable from result.json, result.md, the brief and the checker's output.
"""

OUTCOME_DESCRIPTION = (
    "Update this country's approval series as described in /mnt/session/uploads/brief.json: "
    "find every release published since each series' search_from, then write "
    "/mnt/session/outputs/result.json (schema: /mnt/session/uploads/result.schema.json) "
    "and /mnt/session/outputs/result.md, following your instructions."
)

RUBRIC = """\
# EAP country collection: grading rubric

Files: /mnt/session/uploads/brief.json (the job), /mnt/session/uploads/result.schema.json,
/mnt/session/outputs/result.json and /mnt/session/outputs/result.md (the deliverables).

1. **Valid file.** result.json exists, is valid JSON, follows result.schema.json, and the agent's last run of
   `python3 /mnt/session/uploads/check_result.py /mnt/session/outputs/result.json /mnt/session/uploads/brief.json /mnt/session/uploads/result.schema.json`
   reported 0 errors. `country` and `as_of` match the brief.
2. **Complete coverage.** `coverage` has exactly one entry for every entry of the brief's `series` (same
   `country_key` and `series`), and none for series outside it.
3. **Explained gaps.** Every coverage entry whose status is not `updated` lists the URLs checked and says in
   `notes` what was found (for example the date of the pollster's latest release) or why nothing could be checked.
4. **Right window.** Every observation belongs to a series in the brief's `series`, is dated on or before `as_of`,
   and is dated on or after its series' `search_from`, unless `notes` explains why an older release is missing
   from the project's data.
5. **Evidence.** Every observation has an http(s) `source_url`, an `evidence_quote` that contains the recorded
   numbers (or every category that was summed into them), and `categories_as_published` listing all answer
   categories with their percentages. Numbers read from a chart or image have `from_image: true`.
6. **Consistent coding.** Values follow the series' `coding` and the size of its `recent_marginals`:
   `negative` is given whenever the series reports it and the source publishes it, `neutral` is used only as the
   series uses it, and `coding_note` says which categories were summed. A change of more than 15 points from the
   last marginal is explained in `notes`.
7. **One question per series.** No observation records a different question (image, trust, government instead of
   president, another leader) under a series. Such questions appear in `new_series_candidates`, which repeats no
   series of the brief or of `known_series_not_requested`.
8. **Nothing invented.** No value is estimated, interpolated or reconstructed; `confidence` is below `high` when
   the source is indirect or the question wording is not shown.
9. **Summary.** result.md lists, per series, what was added (dates and values), what could not be found, any
   change of leader, coding decisions that need a second look, and the new series candidates, and it agrees
   with result.json.
"""
