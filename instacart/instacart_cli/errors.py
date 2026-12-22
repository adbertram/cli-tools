"""Failures, printed as {"error": {"code", "message"}} on standard output with a non-zero exit."""
import functools

import typer
from typer.core import TyperGroup

from cli_tools_shared.exceptions import CredentialError
from cli_tools_shared.filters import FilterValidationError
from cli_tools_shared.output import handle_error, print_json


class ClientError(Exception):
    """A request to Instacart failed. ``code`` tells callers why."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class SessionExpired(ClientError, CredentialError):
    """No usable sign-in. Exits 2, like every credential error."""

    def __init__(self, message: str):
        super().__init__("session_expired", message)


def _print_failure(code: str, message: str) -> None:
    print_json({"error": {"code": code, "message": message}})


def json_errors(fn):
    """Print the error value for anything a command raises. Goes directly below ``@command``."""

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except typer.Exit:
            raise
        except KeyboardInterrupt:
            _print_failure("internal", "Interrupted.")
            raise typer.Exit(130)
        except Exception as error:
            is_filter = isinstance(error, FilterValidationError)
            _print_failure("bad_arguments" if is_filter else getattr(error, "code", "internal"), str(error))
            raise typer.Exit(handle_error(error))

    return wrapper


class JsonErrorGroup(TyperGroup):
    """Root group that also reports command-line mistakes as an error value."""

    def main(self, *args, standalone_mode=True, **kwargs):
        if not standalone_mode:
            return super().main(*args, standalone_mode=False, **kwargs)
        try:
            exit_code = super().main(*args, standalone_mode=False, **kwargs)
        except typer.BadParameter.__base__ as error:  # Typer's UsageError, which it does not export
            error.show()
            if error.format_message():  # empty when a bare group name just showed its help
                _print_failure("bad_arguments", error.format_message())
            raise SystemExit(error.exit_code)
        except typer.Abort:
            raise SystemExit(1)
        raise SystemExit(exit_code if isinstance(exit_code, int) else 0)
