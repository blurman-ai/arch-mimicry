"""Commit attribution: explicit git metadata, non-AI automation, inferred agent shape.

Explicit signals are checked first: agent identity of author, agent identity in
``Co-authored-by`` trailers, then structured message trailers. Non-AI automation
is recorded separately and never enters the human proxy. Commits with neither are
checked by a conservative inferred rule based on message body length/structure;
inferred results carry their features and confidence and are reported separately.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum

from .config import Attribution, Config
from .git_ops import GitCommit

TRAILER_LINE = re.compile(
    r"(?i)^\s*(?:co-authored-by|signed-off-by|reviewed-by|tested-by|acked-by|"
    r"made-with|model|claude-session|copilot-session|propr-agent|"
    r"agent-harness|agent)\s*:"
)
BULLET_LINE = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
CONVENTIONAL_SUBJECT = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]*(?:\([^)]*\))?!?:\s")


class AttributionKind(str, Enum):
    DIRECT_BOT_AUTHOR = "direct_bot_author"
    DIRECT_COAUTHOR_TRAILER = "direct_coauthor_trailer"
    DIRECT_MESSAGE_MARKER = "direct_message_marker"
    NON_AI_AUTOMATION = "non_ai_automation"
    INFERRED_AGENT_HEURISTIC = "inferred_agent_heuristic"
    NO_AGENT_MARKER = "no_agent_marker"


DIRECT_KINDS = frozenset({
    AttributionKind.DIRECT_BOT_AUTHOR,
    AttributionKind.DIRECT_COAUTHOR_TRAILER,
    AttributionKind.DIRECT_MESSAGE_MARKER,
})
ROLES = ("direct_agent", "inferred_agent", "human_proxy")


@dataclass(frozen=True)
class AttributionResult:
    kind: AttributionKind
    evidence: tuple[dict, ...] = field(default_factory=tuple)

    @property
    def is_direct_agent(self) -> bool:
        return self.kind in DIRECT_KINDS

    @property
    def is_inferred_agent(self) -> bool:
        return self.kind == AttributionKind.INFERRED_AGENT_HEURISTIC

    @property
    def is_non_ai_automation(self) -> bool:
        return self.kind == AttributionKind.NON_AI_AUTOMATION

    @property
    def is_agent(self) -> bool:
        return self.is_direct_agent or self.is_inferred_agent


def role_for_kind(kind: str, human_proxy_kind: str) -> str:
    if kind in {item.value for item in DIRECT_KINDS}:
        return "direct_agent"
    if kind == AttributionKind.INFERRED_AGENT_HEURISTIC.value:
        return "inferred_agent"
    if kind == human_proxy_kind:
        return "human_proxy"
    raise ValueError(f"attribution kind {kind!r} is not a sampled role")


def attribution_fingerprint(cfg: Attribution) -> dict:
    return {
        "agent_identity_patterns": list(cfg.agent_identity_patterns),
        "agent_trailer_patterns": list(cfg.agent_trailer_patterns),
        "non_ai_identity_patterns": list(cfg.non_ai_identity_patterns),
        "inferred": {
            "min_body_chars": cfg.inferred.min_body_chars,
            "min_bullets": cfg.inferred.min_bullets,
            "min_paragraphs": cfg.inferred.min_paragraphs,
            "confidence": cfg.inferred.confidence,
        },
        "assistant_files": list(cfg.assistant_files),
        "human_proxy_kind": cfg.human_proxy_kind,
    }


class AttributionClassifier:
    def __init__(self, cfg: Attribution):
        self.identity_patterns = [(p, re.compile(p, re.I)) for p in cfg.agent_identity_patterns]
        self.trailer_patterns = [
            (p, re.compile(p, re.I | re.M)) for p in cfg.agent_trailer_patterns
        ]
        self.non_ai_patterns = [(p, re.compile(p, re.I)) for p in cfg.non_ai_identity_patterns]
        self.inferred = cfg.inferred

    @staticmethod
    def _match(text: str, patterns: list[tuple[str, re.Pattern]]) -> dict | None:
        for raw, pattern in patterns:
            match = pattern.search(text)
            if match:
                return {"pattern": raw, "match": match.group(0).strip()[:160]}
        return None

    def _infer_message_shape(self, body: str) -> dict | None:
        lines = [line for line in body.splitlines() if not TRAILER_LINE.match(line)]
        while lines and not lines[0].strip():
            lines.pop(0)
        while lines and not lines[-1].strip():
            lines.pop()
        if not lines:
            return None
        subject = lines[0].strip()
        rest = lines[1:]
        while rest and not rest[0].strip():
            rest.pop(0)
        prose = "\n".join(rest).strip()
        if not prose:
            return None
        bullets = sum(1 for line in rest if BULLET_LINE.match(line))
        paragraphs = len([part for part in re.split(r"\n\s*\n", prose) if part.strip()])
        rule = self.inferred
        matched = (
            len(prose) >= rule.min_body_chars
            and (bullets >= rule.min_bullets or paragraphs >= rule.min_paragraphs)
        )
        if not matched:
            return None
        # DECISION 2026-12-18: length/structure is an inferred signal with confidence
        # medium, kept as a separate role; it never enters direct_agent or human_proxy.
        return {
            "method": "inferred_message_shape",
            "source": "commit_message_shape",
            "rule": (
                f"prose_chars>={rule.min_body_chars} and "
                f"(bullets>={rule.min_bullets} or paragraphs>={rule.min_paragraphs})"
            ),
            "prose_chars": len(prose),
            "bullets": bullets,
            "paragraphs": paragraphs,
            "conventional_subject": bool(CONVENTIONAL_SUBJECT.match(subject)),
            "confidence": rule.confidence,
        }

    def classify(self, commit: GitCommit) -> AttributionResult:
        author_field = f"{commit.author_name} <{commit.author_email}>"
        evidence: list[dict] = []

        agent_author = self._match(author_field, self.identity_patterns)
        if agent_author is not None:
            evidence.append({"method": "author_identity", "source": "author", **agent_author})
            return AttributionResult(AttributionKind.DIRECT_BOT_AUTHOR, tuple(evidence))

        non_ai_author = self._match(author_field, self.non_ai_patterns)
        if non_ai_author is not None:
            # DECISION 2026-12-18: automation identities win over message trailers,
            # so a dependency bot carrying a session trailer stays non-AI automation.
            evidence.append({"method": "non_ai_identity", "source": "author", **non_ai_author})
            return AttributionResult(AttributionKind.NON_AI_AUTOMATION, tuple(evidence))

        coauthor_agent: list[dict] = []
        coauthor_non_ai: list[dict] = []
        for line in commit.body.splitlines():
            stripped = line.strip()
            if not stripped.lower().startswith("co-authored-by:"):
                continue
            identity = stripped.split(":", 1)[1].strip()
            match = self._match(identity, self.identity_patterns)
            if match is not None:
                coauthor_agent.append({
                    "method": "coauthor_identity", "source": "coauthor_trailer",
                    "trailer": stripped[:160], **match,
                })
                continue
            non_ai = self._match(identity, self.non_ai_patterns)
            if non_ai is not None:
                coauthor_non_ai.append({
                    "method": "non_ai_coauthor_identity", "source": "coauthor_trailer",
                    "trailer": stripped[:160], **non_ai,
                })
        if coauthor_agent:
            return AttributionResult(
                AttributionKind.DIRECT_COAUTHOR_TRAILER, tuple(coauthor_agent),
            )
        if coauthor_non_ai:
            return AttributionResult(
                AttributionKind.NON_AI_AUTOMATION, tuple(coauthor_non_ai),
            )

        message_match = False
        for raw, pattern in self.trailer_patterns:
            match = pattern.search(commit.body)
            if match:
                message_match = True
                evidence.append({
                    "method": "message_marker", "source": "message",
                    "pattern": raw, "match": match.group(0).strip()[:160],
                })
        if message_match:
            return AttributionResult(AttributionKind.DIRECT_MESSAGE_MARKER, tuple(evidence))

        inferred = self._infer_message_shape(commit.body)
        if inferred is not None:
            return AttributionResult(AttributionKind.INFERRED_AGENT_HEURISTIC, (inferred,))
        return AttributionResult(
            AttributionKind.NO_AGENT_MARKER,
            ({"method": "no_explicit_marker", "source": "author_and_message",
              "confidence": "human_proxy"},),
        )


def detect_assistant_files(tree_paths: list[str], cfg: Config) -> list[str]:
    found: list[str] = []
    wanted = cfg.attribution.assistant_files
    for path in tree_paths:
        for marker in wanted:
            if path == marker or path.startswith(marker.rstrip("/") + "/"):
                found.append(path)
                break
    return sorted(set(found))
