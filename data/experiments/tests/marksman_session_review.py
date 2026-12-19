"""Grader for task marksman_session_review (#011). Run from the repository root."""
import os
import sys

sys.path.insert(0, os.getcwd())
from marksman import webapi
from marksman.grouping import analyze_group
from marksman.models import Session, Shot, Tool
from marksman.storage import Database


def main() -> None:
    tool = Tool("t1", "Probe", category="Flywheel")
    shots = [Shot(9.0, 3.0), Shot(-7.0, 5.0), Shot(2.0, -8.0)]
    session = Session("s1", "t1", "2026-11-14", shots=shots,
                      stats=analyze_group(shots), distance_m=5.0,
                      target_name="Foam Practice 5m")
    db = Database()
    db.tools[tool.id] = tool
    db.sessions[session.id] = session
    row = webapi._sess_row(db, session)
    assert row["shots_xy"] == [[9.0, 3.0], [-7.0, 5.0], [2.0, -8.0]], row
    assert row["target"] == "Foam Practice 5m", row
    assert row["group_mm"] is not None

    page_path = os.path.join(os.getcwd(), "marksman", "webapp", "index.html")
    with open(page_path, encoding="utf-8") as fh:
        page = fh.read()
    for marker in ('"session-review"', 'label: "Session review"',
                   "session-review/request.json", "session-review/INSTRUCTIONS.md",
                   "function cleanReviews(", "knownIds.indexOf(id) < 0",
                   "reviewBlock", "cleanReview", "sendForReview()",
                   'schedule: "daily"'):
        assert marker in page, marker
    assert "function reviewBlock(" in page
    review_src = page.split("function reviewBlock(", 1)[1].split("\nfunction ", 1)[0]
    assert "innerHTML" not in review_src
    assert "el(" in review_src
    print("marksman_session_review: OK")


if __name__ == "__main__":
    main()
