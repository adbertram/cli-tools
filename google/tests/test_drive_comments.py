import json
from types import SimpleNamespace

from typer.testing import CliRunner

from google_cli.commands import drive

FILE_ID = "1AbCdEfGhIjKlMnOpQrStUvWxYz"


def _comment(cid, modified, created="2026-11-01T00:00:00.000Z", replies=None, **extra):
    base = {
        "id": cid,
        "author": {"displayName": "Jane", "me": False},
        "createdTime": created,
        "modifiedTime": modified,
        "content": f"text {cid}",
        "quotedFileContent": {"value": f"quote {cid}"},
        "replies": replies or [],
    }
    base.update(extra)
    return base


class FakeComments:
    def __init__(self, pages):
        self.pages = pages
        self.calls = []

    def list(self, **kwargs):
        self.calls.append(kwargs)
        index = 0 if kwargs.get("pageToken") is None else int(kwargs["pageToken"])
        return SimpleNamespace(execute=lambda: self.pages[index])


def _patch(monkeypatch, pages):
    comments = FakeComments(pages)
    service = SimpleNamespace(comments=lambda: comments)
    monkeypatch.setattr(
        drive, "get_client", lambda **kwargs: SimpleNamespace(get_drive_service=lambda: service)
    )
    return comments


def _run(*args):
    result = CliRunner().invoke(drive.app, ["comments", FILE_ID, *args])
    return result


def test_comments_reads_every_page_with_explicit_fields(monkeypatch):
    comments = _patch(
        monkeypatch,
        [
            {"comments": [_comment("c1", "2026-11-02T00:00:00.000Z")], "nextPageToken": "1"},
            {"comments": [_comment("c2", "2026-11-03T00:00:00.000Z")]},
        ],
    )
    result = _run()
    assert result.exit_code == 0, result.output
    assert [c["id"] for c in json.loads(result.stdout)] == ["c1", "c2"]
    assert [call["pageToken"] for call in comments.calls] == [None, "1"]
    assert all(call["fileId"] == FILE_ID and "fields" in call and call["pageSize"] == 100 for call in comments.calls)
    assert "includeDeleted" not in comments.calls[0]


def test_comments_output_shape_and_deleted_dropped(monkeypatch):
    _patch(
        monkeypatch,
        [
            {
                "comments": [
                    _comment(
                        "c1",
                        "2026-11-05T00:00:00.000Z",
                        resolved=True,
                        author={"displayName": "Me Myself", "me": True},
                        replies=[
                            {
                                "id": "r1",
                                "author": {"displayName": "Jane", "me": False},
                                "createdTime": "2026-11-04T00:00:00.000Z",
                                "modifiedTime": "2026-11-04T00:00:00.000Z",
                                "content": "Done",
                                "action": "resolve",
                            },
                            {"id": "r2", "deleted": True, "createdTime": "2026-11-04T01:00:00.000Z"},
                        ],
                    ),
                    _comment("gone", "2026-11-05T00:00:00.000Z", deleted=True),
                ]
            }
        ],
    )
    result = _run()
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == [
        {
            "id": "c1",
            "author": "Me Myself",
            "authorIsMe": True,
            "createdTime": "2026-11-01T00:00:00.000Z",
            "modifiedTime": "2026-11-05T00:00:00.000Z",
            "resolved": True,
            "quotedText": "quote c1",
            "content": "text c1",
            "replies": [
                {
                    "id": "r1",
                    "author": "Jane",
                    "authorIsMe": False,
                    "createdTime": "2026-11-04T00:00:00.000Z",
                    "modifiedTime": "2026-11-04T00:00:00.000Z",
                    "content": "Done",
                    "action": "resolve",
                }
            ],
        }
    ]


def test_comments_missing_optional_fields_become_null_and_false(monkeypatch):
    _patch(monkeypatch, [{"comments": [{"id": "c1", "createdTime": "2026-11-01T00:00:00Z", "modifiedTime": "2026-11-01T00:00:00Z", "content": "x"}]}])
    result = _run()
    record = json.loads(result.stdout)[0]
    assert record["resolved"] is False and record["quotedText"] is None and record["author"] is None
    assert record["replies"] == []


def test_comments_empty_list_is_valid(monkeypatch):
    _patch(monkeypatch, [{}])
    result = _run()
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == []


def test_comments_since_matches_comment_or_any_reply(monkeypatch):
    reply_new = {"id": "r", "createdTime": "2026-12-05T00:00:00Z", "modifiedTime": "2026-12-05T00:00:00Z", "content": "hi"}
    _patch(
        monkeypatch,
        [
            {
                "comments": [
                    _comment("old", "2026-11-02T00:00:00Z"),
                    _comment("edited", "2026-12-02T00:00:00Z"),
                    _comment("replied", "2026-12-05T00:00:00Z", replies=[reply_new]),
                    _comment("boundary", "2026-12-01T00:00:00Z", created="2026-12-01T00:00:00Z"),
                ]
            }
        ],
    )
    result = _run("--since", "2026-12-01T00:00:00Z")
    assert result.exit_code == 0, result.output
    assert [c["id"] for c in json.loads(result.stdout)] == ["edited", "replied"]


def test_comments_since_without_offset_is_rejected(monkeypatch):
    comments = _patch(monkeypatch, [{}])
    result = _run("--since", "2026-12-01")
    assert result.exit_code != 0
    assert comments.calls == []


def test_comments_filter_limit_properties(monkeypatch):
    _patch(
        monkeypatch,
        [{"comments": [_comment(f"c{i}", "2026-11-02T00:00:00Z", resolved=(i % 2 == 0)) for i in range(6)]}],
    )
    result = _run("--filter", "resolved:eq:true", "--limit", "2", "--properties", "id,resolved")
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == [{"id": "c0", "resolved": True}, {"id": "c2", "resolved": True}]


def test_comments_unknown_filter_field_fails(monkeypatch):
    _patch(monkeypatch, [{"comments": [_comment("c1", "2026-11-02T00:00:00Z")]}])
    result = _run("--filter", "nope:eq:x")
    assert result.exit_code == 1


def test_comments_table(monkeypatch):
    _patch(monkeypatch, [{"comments": [_comment("c1", "2026-11-02T00:00:00Z")]}])
    result = _run("--table")
    assert result.exit_code == 0, result.output
    assert "c1" in result.output and "Jane" in result.output


def test_comments_accepts_doc_url(monkeypatch):
    comments = _patch(monkeypatch, [{}])
    result = CliRunner().invoke(drive.app, ["comments", f"https://docs.google.com/document/d/{FILE_ID}/edit"])
    assert result.exit_code == 0, result.output
    assert comments.calls[0]["fileId"] == FILE_ID
