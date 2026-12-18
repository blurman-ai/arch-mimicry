from __future__ import annotations

from archmimicry.attribution import AttributionClassifier, AttributionKind, detect_assistant_files
from archmimicry.git_ops import GitCommit


def commit(body: str = "", name: str = "Human Dev", email: str = "human@example.com") -> GitCommit:
    return GitCommit(sha="0" * 40, parents=("1" * 40,), timestamp=1700000000,
                     author_name=name, author_email=email, body=body)


def test_bot_author_coauthor_and_message_marker(cfg):
    clf = AttributionClassifier(cfg.attribution)
    bot = clf.classify(commit(name="copilot-swe-agent[bot]", email="copilot@users.noreply.github.com"))
    assert bot.kind == AttributionKind.DIRECT_BOT_AUTHOR
    assert bot.is_direct_agent
    claude = clf.classify(commit(name="Claude Code", email="claude-code@anthropic.com"))
    assert claude.kind == AttributionKind.DIRECT_BOT_AUTHOR
    assert claude.is_direct_agent
    trailer = clf.classify(commit("feat: x\n\nCo-authored-by: Claude Opus 5.5 <noreply@anthropic.com>\n"))
    assert trailer.kind == AttributionKind.DIRECT_COAUTHOR_TRAILER
    assert trailer.is_direct_agent
    cursor = clf.classify(commit("fix: y\n\n- one\n- two\n\nMade-with: Cursor\n"))
    assert cursor.kind == AttributionKind.DIRECT_MESSAGE_MARKER
    assert cursor.is_direct_agent
    generated = clf.classify(commit(
        "fix: z\n\nDetails.\n\n🤖 Generated with [Claude Code](https://claude.com/claude-code)\n"
    ))
    assert generated.kind == AttributionKind.DIRECT_MESSAGE_MARKER
    human = clf.classify(commit("fix: y\n"))
    assert human.kind == AttributionKind.NO_AGENT_MARKER
    assert not human.is_direct_agent


def test_human_named_claude_or_devin_not_bot(cfg):
    clf = AttributionClassifier(cfg.attribution)
    result = clf.classify(commit(
        "docs: update\n\nCo-authored-by: Devin Gibson <devin.gibson@example.com>\n",
        name="Claude Martin", email="claude.martin@example.com",
    ))
    assert result.kind == AttributionKind.NO_AGENT_MARKER


def test_non_ai_automation_is_separate_from_agent_and_human(cfg):
    clf = AttributionClassifier(cfg.attribution)
    deps = clf.classify(commit(
        "chore(deps): bump x\n\nCo-authored-by: Claude <noreply@anthropic.com>\n",
        name="dependabot[bot]", email="49699333+dependabot[bot]@users.noreply.github.com",
    ))
    assert deps.kind == AttributionKind.NON_AI_AUTOMATION
    assert not deps.is_agent
    session = clf.classify(commit(
        "fix: generated\n\nCopilot-Session: 98cfee7b\n",
        name="dependabot[bot]", email="49699333+dependabot[bot]@users.noreply.github.com",
    ))
    assert session.kind == AttributionKind.NON_AI_AUTOMATION


def test_inferred_agent_shape_has_evidence_and_confidence(cfg):
    clf = AttributionClassifier(cfg.attribution)
    body = "feat: add feature\n\n" + "\n".join(
        f"- item {i}: " + "detail " * 20 for i in range(4)
    ) + "\n"
    inferred = clf.classify(commit(body))
    assert inferred.kind == AttributionKind.INFERRED_AGENT_HEURISTIC
    assert inferred.is_inferred_agent and inferred.is_agent
    assert not inferred.is_direct_agent
    evidence = inferred.evidence[0]
    assert evidence["method"] == "inferred_message_shape"
    assert evidence["confidence"] == "medium"
    assert evidence["prose_chars"] >= cfg.attribution.inferred.min_body_chars
    # A long single paragraph or a prose line starting with "agent:" is not inferred.
    single = clf.classify(commit("docs: long note\n\n" + "word " * 120 + "\n"))
    assert single.kind == AttributionKind.NO_AGENT_MARKER
    prose_agent = clf.classify(commit("ci: x\n\nagent: max-turns 120 with budget 20\n"))
    assert prose_agent.kind == AttributionKind.NO_AGENT_MARKER


def test_assistant_files_detected(cfg):
    paths = ["CLAUDE.md", "src/app.py", ".cursor/rules/style.md", "AGENTS.md"]
    assert detect_assistant_files(paths, cfg) == [".cursor/rules/style.md", "AGENTS.md", "CLAUDE.md"]
