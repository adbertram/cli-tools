"""Run the real commands against recorded Instacart answers. No test touches the network."""
import json
from pathlib import Path

import pytest
import requests
from typer.testing import CliRunner

from instacart_cli import client as client_module
from instacart_cli import config as config_module
from instacart_cli.main import app

RECORDED = Path(__file__).parent / "recorded"
FUTURE = 4102444800  # 2100-01-01


def recorded(name):
    text = (RECORDED / name).read_text()
    return json.loads(text) if name.endswith(".json") else text


def answer(body="", status=200, content_type=None, headers=None):
    """Build a real requests.Response so header and JSON handling are the library's own."""
    response = requests.Response()
    response.status_code = status
    is_json = not isinstance(body, str)
    response._content = (json.dumps(body) if is_json else body).encode()
    response.headers["Content-Type"] = content_type or ("application/json" if is_json else "text/html")
    response.headers.update(headers or {})
    return response


class Instacart:
    """Stands in for instacart.com. Answers are queued per operation; "receipt" is the receipt page."""

    def __init__(self):
        self.answers = {}
        self.sent = []

    def queue(self, operation, *answers):
        self.answers.setdefault(operation, []).extend(answers)

    def request(self, method, url, **kwargs):
        payload = kwargs.get("json") or {}
        operation = payload.get("operationName", "receipt")
        self.sent.append({"operation": operation, "url": url, **payload})
        reply = self.answers[operation].pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    def variables(self, operation):
        return [sent["variables"] for sent in self.sent if sent["operation"] == operation]


@pytest.fixture
def save_session(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setattr(client_module, "_client", None)
    monkeypatch.setattr(config_module, "_configs", {})
    profile = tmp_path / "cli-tools" / "instacart" / "authentication_profiles" / "default"
    profile.mkdir(parents=True)

    def save(expires=FUTURE, **extra):
        cookies = [{"name": "__Host-instacart_sid", "value": "FAKE", "expires": expires}]
        (profile / "session.json").write_text(json.dumps({"cookies": cookies, **extra}))

    return save


@pytest.fixture
def instacart(save_session, monkeypatch):
    save_session()
    site = Instacart()
    monkeypatch.setattr(requests, "request", site.request)
    monkeypatch.setattr(client_module.time, "sleep", lambda seconds: None)
    return site


@pytest.fixture
def run():
    """Run a command. Returns (exit code, the one JSON value on standard output)."""

    def invoke(*args):
        result = CliRunner().invoke(app, list(args))
        return result.exit_code, json.loads(result.stdout)

    return invoke
