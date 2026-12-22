"""Request definitions live in the package, so signing in again can never lose them."""
import json
import re

from conftest import answer, recorded
from instacart_cli.client import QUERIES


def test_definitions_do_not_come_from_the_session_file(instacart, save_session, run):
    # Today's session file still carries its own copy; it is ignored.
    save_session(persisted_queries={"PersonalOrderHistory": {"sha256Hash": "stale", "variables": {}}})
    instacart.queue("PersonalOrderHistory", answer(recorded("history_page_1.json")))
    code, _ = run("orders", "list")
    assert code == 0
    sent = instacart.sent[0]["extensions"]["persistedQuery"]["sha256Hash"]
    assert sent == QUERIES["PersonalOrderHistory"]["sha256Hash"]


def test_definitions_hold_nothing_personal():
    for name, query in QUERIES.items():
        assert re.fullmatch(r"[0-9a-f]{64}", query["sha256Hash"]), name
        for value in query["variables"].values():
            assert value in ("", [], {}) or isinstance(value, (bool, int)), name
    assert "cookie" not in json.dumps(QUERIES).lower()
