---
name: crispy-comments
description: Prune code comments on the current branch's diff down to what helps future maintainers.
disable-model-invocation: true
---
<!-- ведомый файл baseline: template/skills/crispy-comments/SKILL.md; правка — в dgtls/baseline, здесь затирается накатом -->

# Crispy Comments

This skill applies only to the current branch of the current repository. If this is invoked on `main` (or `master`), please confirm with the user whether they intend to run this on the entire repository.

Review the comments added or changed in the diff. For each, ask: does this help future maintainers understand the code, or merely restate what the code plainly does or explain today's bug fix? Remove incidental history, defensive justification, and correctness arguments.

Also remove comments that restate facts from the surrounding code that are likely to change — a count of subclasses, a list of variants, the call sites of a function. These pin the comment to a point in time and rot quickly. Follow DRY: Don't Repeat Yourself.

Remove commented-out code outright — version control already remembers it.

Remove ASCII-art banners and box-drawing section dividers. They add visual noise without conveying anything a plain one-line comment does not.

## Local adaptations

Upstream: <https://github.com/DanverImbue/crispy-comments>, `SKILL.md` at commit fetched
2026-08-13. Everything above this heading is upstream text; the sections below are
additions for this workspace.

### Invocation

The skill fires only when a human types it: `disable-model-invocation: true`, so the
`description` above is a human-facing one-liner rather than a trigger list. The field is
Claude Code's; `codex` 0.146.0 has no measured equivalent, and mentions skills with `$` or
`/skills`. The instruction body is unchanged.

### Review-only by default

Do not edit files. Report each candidate comment as:

```text
<path>:<line>  REMOVE|KEEP|REWRITE
  <comment text>
  reason: <which upstream category it falls into, or why it is worth keeping>
```

Apply removals only when the user asks for them in the same turn, and show a diff first.

### Where the diff lives

One repository holds everything since 2026-08-27: product code under `server/`,
`frontend/` and `infra/`, working-space documents everywhere else. A diff at the root
therefore covers both, and the skill applies to the code paths — narrow the file list to
them when the diff spans the whole tree. Before that date the root was a separate
repository and each clone under `repos/` carried its own `.git`, so this skill had to be
run from inside one.

With no branch diff available, ask the user for an explicit file list rather than walking
the whole tree.
