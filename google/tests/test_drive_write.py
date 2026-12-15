"""Drive copy, create-folder, move and upload build the right API calls and print the documented JSON."""
import json
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from google_cli.commands import drive

FILE_ID = "1UdlXdUhMwkULj8rMLQRNbkrrwdFTj_z4"
FOLDER_A = "folderAAAAAAAAAA"
FOLDER_B = "folderBBBBBBBBBB"
FLAGS = {"supportsAllDrives": True}


class FakeFiles:
    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    def _call(self, method, kwargs):
        self.calls.append((method, kwargs))
        response = self.responses[method]
        return SimpleNamespace(execute=lambda: response, next_chunk=lambda: (None, response))

    def copy(self, **kwargs):
        return self._call("copy", kwargs)

    def create(self, **kwargs):
        return self._call("create", kwargs)

    def get(self, **kwargs):
        return self._call("get", kwargs)

    def update(self, **kwargs):
        return self._call("update", kwargs)


def _fake(monkeypatch, responses):
    fake = FakeFiles(responses)
    client = SimpleNamespace(get_drive_service=lambda: SimpleNamespace(files=lambda: fake))
    monkeypatch.setattr(drive, "get_client", lambda **kwargs: client)
    return fake


def test_copy_with_parent(monkeypatch):
    fake = _fake(monkeypatch, {"copy": {"id": "new", "name": "Copy", "webViewLink": "https://x/new", "parents": [FOLDER_A], "extra": 1}})
    result = CliRunner().invoke(drive.app, ["copy", FILE_ID, "--name", "Copy", "--parent", FOLDER_A])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == {"id": "new", "name": "Copy", "url": "https://x/new", "parents": [FOLDER_A]}
    assert fake.calls == [("copy", {
        "fileId": FILE_ID, "body": {"name": "Copy", "parents": [FOLDER_A]},
        "fields": "id, name, webViewLink, parents", **FLAGS,
    })]


def test_copy_without_parent_and_from_url(monkeypatch):
    fake = _fake(monkeypatch, {"copy": {"id": "new", "name": "Copy", "webViewLink": "u", "parents": [FOLDER_A]}})
    url = f"https://docs.google.com/spreadsheets/d/{FILE_ID}/edit?gid=0#gid=0"
    result = CliRunner().invoke(drive.app, ["copy", url, "--name", "Copy"])
    assert result.exit_code == 0, result.output
    assert fake.calls[0][1]["fileId"] == FILE_ID
    assert fake.calls[0][1]["body"] == {"name": "Copy"}


def test_copy_requires_name(monkeypatch):
    _fake(monkeypatch, {})
    assert CliRunner().invoke(drive.app, ["copy", FILE_ID]).exit_code != 0


def test_create_folder(monkeypatch):
    fake = _fake(monkeypatch, {"create": {"id": "f1", "name": "Docs", "webViewLink": "https://x/f1"}})
    result = CliRunner().invoke(drive.app, ["create-folder", "--name", "Docs", "--parent", FOLDER_A])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == {"id": "f1", "name": "Docs", "url": "https://x/f1"}
    assert fake.calls == [("create", {
        "body": {"name": "Docs", "mimeType": "application/vnd.google-apps.folder", "parents": [FOLDER_A]},
        "fields": "id, name, webViewLink", **FLAGS,
    })]


def test_create_folder_without_parent(monkeypatch):
    fake = _fake(monkeypatch, {"create": {"id": "f1", "name": "Docs", "webViewLink": "u"}})
    result = CliRunner().invoke(drive.app, ["create-folder", "--name", "Docs"])
    assert result.exit_code == 0, result.output
    assert "parents" not in fake.calls[0][1]["body"]


def test_move_removes_all_current_parents(monkeypatch):
    fake = _fake(monkeypatch, {
        "get": {"id": FILE_ID, "parents": [FOLDER_A, "folderCCCCCCCCCC"]},
        "update": {"id": FILE_ID, "name": "Report", "parents": [FOLDER_B]},
    })
    result = CliRunner().invoke(drive.app, ["move", FILE_ID, "--to", FOLDER_B])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == {"id": FILE_ID, "name": "Report", "parents": [FOLDER_B]}
    assert fake.calls == [
        ("get", {"fileId": FILE_ID, "fields": "id, parents", **FLAGS}),
        ("update", {
            "fileId": FILE_ID, "addParents": FOLDER_B, "removeParents": f"{FOLDER_A},folderCCCCCCCCCC",
            "fields": "id, name, parents", **FLAGS,
        }),
    ]


def test_move_never_removes_destination_parent(monkeypatch):
    fake = _fake(monkeypatch, {
        "get": {"id": FILE_ID, "parents": [FOLDER_A, FOLDER_B]},
        "update": {"id": FILE_ID, "name": "Report", "parents": [FOLDER_B]},
    })
    result = CliRunner().invoke(drive.app, ["move", FILE_ID, "--to", FOLDER_B])
    assert result.exit_code == 0, result.output
    assert fake.calls[1][1]["removeParents"] == FOLDER_A


@pytest.mark.parametrize("value,expected", [
    (FILE_ID, FILE_ID),
    (f"https://drive.google.com/file/d/{FILE_ID}/view", FILE_ID),
    (f"https://drive.google.com/drive/folders/{FILE_ID}", FILE_ID),
    (f"https://drive.google.com/open?id={FILE_ID}", FILE_ID),
])
def test_parse_drive_id(value, expected):
    assert drive.parse_drive_id(value) == expected


DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
DOC = "application/vnd.google-apps.document"
RECORD = {"id": "new1", "name": "report.docx", "mimeType": "x", "parents": ["root"], "webViewLink": "https://x/new1"}


def _local(tmp_path, name="report.docx"):
    path = tmp_path / name
    path.write_bytes(b"data")
    return str(path)


def test_upload_creates_file_named_after_local_file(monkeypatch, tmp_path):
    fake = _fake(monkeypatch, {"create": RECORD})
    result = CliRunner().invoke(drive.app, ["upload", _local(tmp_path)])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == RECORD
    (method, kwargs), = fake.calls
    assert method == "create"
    assert kwargs["body"] == {"name": "report.docx"}
    assert kwargs["media_body"].mimetype() == DOCX
    assert kwargs["fields"] == drive.FILE_FIELDS
    assert kwargs["supportsAllDrives"] is True


def test_upload_as_google_doc_with_name_and_parent(monkeypatch, tmp_path):
    fake = _fake(monkeypatch, {"create": {**RECORD, "mimeType": DOC}})
    result = CliRunner().invoke(drive.app, [
        "upload", _local(tmp_path), "--as-google-doc", "--name", "Report", "--parent", FOLDER_A])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["mimeType"] == DOC
    (_, kwargs), = fake.calls
    assert kwargs["body"] == {"name": "Report", "mimeType": DOC, "parents": [FOLDER_A]}
    assert kwargs["media_body"].mimetype() == DOCX


def test_upload_replace_updates_in_place_from_url(monkeypatch, tmp_path):
    fake = _fake(monkeypatch, {"update": {**RECORD, "id": FILE_ID}})
    url = f"https://docs.google.com/document/d/{FILE_ID}/edit"
    result = CliRunner().invoke(drive.app, ["upload", _local(tmp_path), "--replace", url, "--name", "Renamed"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["id"] == FILE_ID
    (method, kwargs), = fake.calls
    assert method == "update"
    assert kwargs["fileId"] == FILE_ID
    assert kwargs["body"] == {"name": "Renamed"}
    assert kwargs["media_body"].mimetype() == DOCX


def test_upload_replace_without_name_keeps_name(monkeypatch, tmp_path):
    fake = _fake(monkeypatch, {"update": RECORD})
    assert CliRunner().invoke(drive.app, ["upload", _local(tmp_path), "--replace", FILE_ID]).exit_code == 0
    assert fake.calls[0][1]["body"] == {}


@pytest.mark.parametrize("extra", [["--parent", FOLDER_A], ["--as-google-doc"]])
def test_upload_replace_refuses_create_only_options(monkeypatch, tmp_path, extra):
    fake = _fake(monkeypatch, {})
    result = CliRunner().invoke(drive.app, ["upload", _local(tmp_path), "--replace", FILE_ID, *extra])
    assert result.exit_code == 1
    assert extra[0] in result.stderr
    assert fake.calls == []


def test_upload_missing_or_non_regular_file_refused_before_api_call(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(drive, "get_client", lambda **kwargs: calls.append(kwargs))
    for path in (str(tmp_path / "nope.docx"), str(tmp_path)):
        result = CliRunner().invoke(drive.app, ["upload", path])
        assert result.exit_code == 1
        assert "Not a regular file" in result.stderr
    assert calls == []
