---
name: artifact-self-containment
description: Clean-room review of docs and code comments for text that only makes sense to someone who saw the chat that produced it. Emits a JSON report; rewrites nothing.
disable-model-invocation: true
---
<!-- ведомый файл baseline: template/skills/artifact-self-containment/SKILL.md; правка — в dgtls/baseline, здесь затирается накатом -->

# Artifact self-containment review

Judge whether a written artifact stands on its own for a developer who has the repository
and nothing else.

The target defect: text that is grammatical and confident, but answers a question, an
objection, or a request that existed only in a conversation with an agent. The antecedent
is not in the artifact.

## Clean-room rule

This is the part that makes the review worth anything. Read the artifact as if you had
never seen the conversation that produced it.

Allowed inputs:

- the file under review, in full;
- for a code comment, the comment plus the surrounding function or type — enough code to
  tell whether the comment describes a stable property;
- a document that the artifact itself links to by path or URL, and only when the finding
  cannot be decided without it.

Forbidden inputs, even when they are in your context:

- anything the user or an agent said earlier in this session;
- the plan or task description that produced the text;
- your own memory of writing or editing the file;
- knowledge of the current change, branch, or issue.

If a passage only becomes clear because of something in the forbidden list, that is the
defect, not the excuse. Report it.

When context you already hold makes a passage legible, ask: would a reader who opened this
file cold reconstruct that? If no, report it.

## Genre first

Before reading for defects, decide what the document is, from the file itself — its path,
title, and structure. The genre sets what counts as a defect.

| Genre | History allowed | Rationale allowed | Notes |
|---|---|---|---|
| ADR / decision record | yes | yes | Alternatives and the reason for rejecting them are the point |
| Changelog / release notes | yes | brief | Entries are events by definition |
| Postmortem / incident report | yes | yes | Narrative of a past failure is the content |
| Migration guide | yes | yes | Before/after states are the content |
| Design doc / RFC | yes, scoped | yes | Rationale belongs where the doc poses the choice |
| Reference / API doc / README | no | only for surprising behaviour | Describes the current state |
| Status snapshot / measurement report | dated facts only | no | Records what was observed and when |
| Code comment | no | yes, if it states an invariant | Explains why the code must stay this way |

A dated status document is not a changelog. "As of 2026-08-04, X was true" is a
measurement; "we changed X" is history.

## Defect classes

Report a finding under exactly one class. Use the class id verbatim.

### `dangling-context`

A connector asserts a link to something not present: `поэтому`, `следовательно`,
`вместо этого`, `по этой причине`, `therefore`, `hence`, `instead`, `as a result`.

The word is not the defect. Look for the premise in the preceding text of the same
document (or the same comment). If the premise is there, this is correct writing — pass it.
A connector in the first sentence of a document, section, or comment almost never has one.

### `conversation-leakage`

The text answers a question the document never asks. Typical shape: a bare assertion of
why a choice was made, in a document whose structure poses no choice, at a place where a
reference doc would simply state the behaviour.

Test: delete the justifying clause. If the document loses nothing a reader needed, and the
clause reads like a reply to a challenge, report it.

This class has no reliable keyword. It is why the skill exists — Vale cannot see it.

### `transient-history`

The text describes the change in progress rather than the state of the system:
`we now use`, `previously`, `this fixes`, `after the refactor`, `раньше`, `теперь`,
`это исправляет`. Check the genre table first; in an ADR or changelog this is correct.

In a code comment, history is a defect unless the comment explains a constraint that still
binds the reader ("the driver rejects batches over 512, so the chunking below is not
tunable" is a constraint; "we lowered this to 512 after the timeouts" is history).

### `defensive-justification`

The text argues for a decision instead of describing it. Reads as persuasion aimed at a
reviewer: stacked reasons, concessions ("хотя это и медленнее"), or a correctness proof
where a statement of the invariant would do.

### `missing-referent`

`это`, `этот`, `данный`, `такой`, `указанный`, `this`, `that`, `the above`, `the former`,
`the latter` with no unambiguous object in the artifact. A demonstrative opening a section
or a comment is the common case.

### `process-leakage`

The artifact records agent or session activity: `я изменил`, `мы решили`,
`как вы просили`, `после обсуждения`, `I updated`, `as requested`, `let me know`. Also
first-person plural adopted from chat when the genre has no author voice.

Meeting notes, journals, and postmortems have an author voice; a reference doc does not.

### `over-explanation`

A code comment that restates what the line does, proves the code correct instead of naming
the invariant, describes alternatives no longer in the code, or duplicates a fact from the
code that will drift (a count, a list of call sites).

## Severity

- `FAIL` — a reader without the conversation is misled or cannot resolve the reference.
- `WARN` — the reader can proceed, but the text carries chat residue or unearned rationale.
- `PASS` — self-contained. Emitted per file, not per line.

## What not to do

Do not rewrite the artifact. Do not propose replacement prose beyond a one-line action.
The job is to find and explain the defect.

Do not report style, spelling, tone, or formatting. Do not report a missing rationale —
only rationale that arrived from outside the document.

Do not report the same span twice under two classes. Pick the most specific.

## Output

Emit one JSON array to stdout, and nothing else after it. One object per finding, plus one
object per clean file.

```json
[
  {
    "file": "docs/example.md",
    "line": 42,
    "severity": "WARN",
    "class": "dangling-context",
    "text": "Поэтому используется отдельный процесс.",
    "reason": "The causal premise is not present in the document.",
    "suggested_action": "Remove the causal connector or state the premise if it belongs in the document."
  },
  {
    "file": "docs/clean.md",
    "line": 0,
    "severity": "PASS",
    "class": "none",
    "text": "",
    "reason": "Every reference resolves inside the document.",
    "suggested_action": "None."
  }
]
```

`line` is the 1-based line of the offending span in the file, `0` for a `PASS` record.
`reason` states which antecedent is missing and where you looked for it. Write `reason`
and `suggested_action` in English; keep `text` verbatim in the source language.

## Procedure

1. Read the whole file before judging any line. A connector on line 40 may be supported on
   line 12.
2. Classify the genre from the file itself.
3. For each candidate span, name the antecedent it needs, then search the document for it.
   Record the outcome — that search is the finding's `reason`.
4. If a Vale report was supplied, treat its hits as candidates to adjudicate, not as
   findings. Vale locates keywords; you decide whether the support exists. Do not re-derive
   what Vale already flagged deterministically, and do not inherit its verdicts.
5. Emit the array. Files with no findings get a single `PASS` record.
