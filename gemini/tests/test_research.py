from contextlib import nullcontext
from types import SimpleNamespace

from gemini_cli.client import GeminiClient
from gemini_cli.commands import research


class _Interactions:
    def __init__(self) -> None:
        self._polls = iter(
            [
                SimpleNamespace(status="in_progress", steps=[]),
                SimpleNamespace(
                    status="completed",
                    steps=[
                        SimpleNamespace(type="user_input", content=[SimpleNamespace(type="text", text="Research topic")]),
                        SimpleNamespace(type="model_output", content=[SimpleNamespace(type="text", text="# Final research")]),
                        SimpleNamespace(
                            type="model_output",
                            content=[SimpleNamespace(type="image", data="x"), SimpleNamespace(type="text", text="Cited result.")],
                        ),
                    ],
                ),
            ]
        )

    def create(self, **_kwargs):
        return SimpleNamespace(id="interaction-123")

    def get(self, _interaction_id: str):
        return next(self._polls)


def test_non_stream_progress_uses_stderr_and_final_report_uses_stdout(
    capsys, monkeypatch
) -> None:
    client = SimpleNamespace(client=SimpleNamespace(interactions=_Interactions()))
    monkeypatch.setattr(research.time, "sleep", lambda _seconds: None)

    research._run_polling_research(
        client,
        prompt="Research topic",
        agent=research.DEFAULT_AGENT,
        timeout=60,
    )

    captured = capsys.readouterr()
    assert captured.out.strip() == "# Final research\n\nCited result."
    assert "Status: in_progress" not in captured.out
    assert "Status: in_progress" in captured.err
    assert "Research complete!" in captured.err


def test_research_api_uses_v1beta_and_research_helper_prefers_it(monkeypatch) -> None:
    client = GeminiClient.__new__(GeminiClient)
    client.config = SimpleNamespace(api_key="test-key")
    with client.research_api() as api:
        assert api._api_client._http_options.api_version == "v1beta"

    interactions = _Interactions()
    client_with_research_api = SimpleNamespace(
        research_api=lambda: nullcontext(SimpleNamespace(interactions=interactions)),
    )
    monkeypatch.setattr(research.time, "sleep", lambda _seconds: None)

    research._run_polling_research(
        client_with_research_api,
        prompt="Research topic",
        agent=research.DEFAULT_AGENT,
        timeout=60,
    )
