"""Chat commands for Gemini CLI."""
from typing import Optional
from pathlib import Path
import typer
from ..client import get_client, ThinkingLevel
from cli_tools_shared.output import command, print_success, print_error, print_info, handle_error, print_json, print_table
from ..file_types import is_supported_file, UnsupportedFileTypeError, get_supported_extensions

app = typer.Typer(help="Chat and content generation")


@app.command("new")
@command
def chat_new(
    prompt: str = typer.Argument(..., help="Prompt to start the conversation"),
    file: Optional[Path] = typer.Option(None, "--file", "-f", help="File to attach to the conversation"),
    model: str = typer.Option("gemini-4-neon", "--model", "-m", help="Model to use"),
    temperature: Optional[float] = typer.Option(None, "--temperature", "-T", help="Sampling temperature. Omit to use the model default. gemini-4-neon and Gemini 3.6+ ignore it."),
    thinking_level: Optional[ThinkingLevel] = typer.Option(None, "--thinking-level", help="Thinking level (thinking_level). Omit to use the model default. Supported levels vary by model, e.g. gemini-4-neon: low|medium|high."),
):
    """
    Start a new chat conversation with a prompt.

    Example:
        gemini chat new "Explain quantum computing in simple terms"
        gemini chat new "What is in this image?" --file photo.jpg
        gemini chat new "Summarize this document" -f report.pdf --model gemini-4-neon
        gemini chat new "Plan a migration" --thinking-level high
        gemini chat new "Classify: ..." -m gemini-3.5-flash-lite -T 0.2 --thinking-level minimal
    """
    try:
        client = get_client()

        file_refs = None
        if file:
            if not file.exists():
                print_error(f"File not found: {file}")
                raise typer.Exit(1)

            if not is_supported_file(file):
                raise UnsupportedFileTypeError(file)

            print_info(f"Uploading {file.name}...")
            uploaded_file = client.upload_file(str(file))

            print_info("Waiting for file processing...")
            processed_file = client.wait_for_file_processing(uploaded_file.name)
            file_refs = [processed_file]

        print_info(f"Generating with {model}...")
        result = client.generate_content(
            prompt=prompt,
            model=model,
            file_refs=file_refs,
            temperature=temperature,
            thinking_level=thinking_level.value if thinking_level else None,
        )

        print_success("Generation complete")
        print()
        print(result)

    except UnsupportedFileTypeError as e:
        print_error(str(e))
        raise typer.Exit(1)
    except typer.Exit:
        raise
    except Exception as e:
        raise typer.Exit(handle_error(e))


def _print_background(result: dict, table: bool, columns: list[str]) -> None:
    if table:
        print_table([result], columns, [column.replace("_", " ").title() for column in columns])
    else:
        print_json(result)


@app.command("start")
@command
def chat_start(
    prompt: str = typer.Argument(..., help="Prompt for a new background interaction"),
    receipt: Path = typer.Option(..., "--receipt", help="New durable JSON receipt path; must not exist"),
    file: Optional[Path] = typer.Option(None, "--file", "-f", help="Local attachment to upload once"),
    file_name: Optional[str] = typer.Option(None, "--file-name", help="Existing Files API name to reuse without uploading"),
    model: str = typer.Option("gemini-4-neon", "--model", "-m", help="Background-capable model"),
    temperature: Optional[float] = typer.Option(None, "--temperature", "-T", help="Sampling temperature"),
    thinking_level: Optional[ThinkingLevel] = typer.Option(None, "--thinking-level", help="Thinking level"),
    table: bool = typer.Option(False, "--table", "-t", help="Display handle as a table"),
):
    """Start once and return a durable background interaction handle without waiting."""
    from ..background import start_chat
    try:
        with get_client().background_api() as api:
            result = start_chat(api, prompt, receipt, model, file, file_name, temperature,
                                thinking_level.value if thinking_level else None)
        _print_background(result, table, ["receipt", "interaction_id", "status"])
    except Exception as exc:
        raise typer.Exit(handle_error(exc))


@app.command("resume")
@command
def chat_resume(
    prompt: str = typer.Argument(..., help="Exact original prompt, checked against the saved SHA-256"),
    receipt: Path = typer.Option(..., "--receipt", help="Known pre-submission receipt; never an unknown outcome"),
    table: bool = typer.Option(False, "--table", "-t", help="Display handle as a table"),
):
    """Resume retained file processing and submit once, without uploading again."""
    from ..background import resume_chat
    try:
        with get_client().background_api() as api:
            result = resume_chat(api, prompt, receipt)
        _print_background(result, table, ["receipt", "interaction_id", "status"])
    except Exception as exc:
        raise typer.Exit(handle_error(exc))


@app.command("status")
@command
def chat_status_command(
    receipt: Path = typer.Option(..., "--receipt", help="Durable receipt returned by chat start"),
    table: bool = typer.Option(False, "--table", "-t", help="Display status as a table"),
):
    """Read the same background interaction and save its output, without submitting."""
    from ..background import chat_status
    try:
        with get_client().background_api() as api:
            result = chat_status(api, receipt)
        _print_background(result, table, ["interaction_id", "status", "response"])
    except Exception as exc:
        raise typer.Exit(handle_error(exc))


COMMAND_CREDENTIALS = {
    "start": ["custom"],
    "resume": ["custom"],
    "status": ["custom"],
    "new": [
        "custom"
    ]
}
