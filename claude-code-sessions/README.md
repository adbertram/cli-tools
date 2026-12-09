# ClaudeCodeSessions CLI

## DESCRIPTION

Query and analyze Claude Code session transcripts under `~/.claude/projects` (plus todos under `~/.claude/todos`).

Use it to find and time past sessions (created and last-activity timestamps, message and tool-call counts, per-session token totals), read their conversations, tool calls, subagent invocations, skill invocations, todos, and unified timeline, and search keywords across every transcript, instead of parsing the raw `.jsonl` files. It also lists, reads, and imports Claude Desktop session records, with the same command shape as `codex-sessions` and `deepseek-sessions`.

## Prerequisites

This CLI wraps the `claude` command-line tool. You must install it first:

```bash
# Install claude (customize for your tool)
# Example: brew install claude
```

## Installation

```bash
cd claude-code-sessions
pip install -e .
```

After installation, the `claude-code-sessions` command will be available in your terminal.

## Quick Start

```bash
# Check if underlying CLI is available
claude-code-sessions auth status

# Login (no-op for local files)
claude-code-sessions auth login

# List sessions for a project
claude-code-sessions sessions list --project ExampleProject
```

## How It Works

This CLI is a **wrapper** around the `claude` command-line tool:

- **Auth commands** delegate directly to `claude`'s authentication
- **Data commands** call `claude`, parse the output, and present it in standard JSON/table format
- **Configuration** is minimal - the underlying CLI handles credentials

## Commands

### Authentication

Authentication is handled by the underlying `claude` CLI.

```bash
# Login via claude
claude-code-sessions auth login

# Check status
claude-code-sessions auth status
claude-code-sessions auth status

# Logout
claude-code-sessions auth logout
```

### Projects

```bash
# List all projects
claude-code-sessions projects list
claude-code-sessions projects list
```

### Sessions

Anywhere a session ID is accepted (here and in `conversations`, `tool-calls`,
`skills`, `todos`, `subagent-activity`, and `timeline`), you may pass either the
session UUID or the session **name** (its custom title). Names are matched
case-insensitively and must match exactly. If a name matches more than one
session, the command errors and lists the matches so you can re-run with an ID.

There are two ways to pass a name:

- `--session-id` / `-S` (or the positional session argument) auto-detects a
  UUID vs. a name.
- `--session-name` / `-N` always treats its value as a name — handy when you
  prefer to be explicit.

`--session-id` and `--session-name` are mutually exclusive (as is the positional
session argument where one exists); passing more than one is a usage error.

**`--project` is optional on single-session commands** (`timeline consolidated`,
`timeline get`, `conversations get`). When omitted the project is auto-derived
from the session. When given, the session must actually belong to that project —
passing the wrong project errors clearly and tells you which project the session
is in.

```bash
# List sessions for a project (the Name column shows custom titles)
claude-code-sessions sessions list --project ExampleProject --table

# Get a specific session by ID, by positional name, or by explicit --session-name
claude-code-sessions sessions get <session-id>
claude-code-sessions sessions get "Course: OpenAI Codex Advanced Features Module 2"
claude-code-sessions sessions get --session-name "Course: OpenAI Codex Advanced Features Module 2"

# Filter any list command to a session by name
claude-code-sessions tool-calls list --project ExampleProject --session-name "Course: OpenAI Codex Advanced Features Module 2"

# Single-session commands — --project optional (auto-derived from the session)
claude-code-sessions timeline consolidated --session-name "Course: OpenAI Codex Advanced Features Module 2" --table
claude-code-sessions timeline get "Course: OpenAI Codex Advanced Features Module 2"
claude-code-sessions conversations get "Course: OpenAI Codex Advanced Features Module 2:1"
```

### Conversations

```bash
# List conversations for a project
claude-code-sessions conversations list --project ExampleProject
claude-code-sessions conversations list -p ExampleProject --session-id abc123
claude-code-sessions conversations list -p ExampleProject --since 1d --table

# Filter by message count
claude-code-sessions conversations list -p ExampleProject --filter "message_count:gt:10"

# Get one conversation with user and assistant messages (--project optional)
claude-code-sessions conversations get abc123:1
claude-code-sessions conversations get "Course: OpenAI Codex Advanced Features Module 2:1"
claude-code-sessions conversations get --session-name "Course: OpenAI Codex Advanced Features Module 2" -C 1
```

### Subagent Activity

```bash
# List subagent activity for a project
claude-code-sessions subagent-activity list --project ExampleProject
claude-code-sessions subagent-activity list --project ExampleProject --since 1d

# Filter by agent type
claude-code-sessions subagent-activity list --project ExampleProject --filter "type:eq:Explore"
```

Subagents launched with current `Agent` or legacy `Task` tools are linked to
child activity by the parent result's agent ID or task notification. For older
records without identity metadata, only a unique complete prompt can link them.
Ambiguous children stay separate. `status` is `unknown` without terminal evidence;
background launch acknowledgments and saved reports do not prove completion.
Failure notifications preserve their reason in `errors` (for example HTTP 429).
`subagent-activity get` uses the same identity and status as the list command.

### Tool Calls

```bash
# List tool calls for a project
claude-code-sessions tool-calls list --project ExampleProject
claude-code-sessions tool-calls list --project ExampleProject --since 1d

# Filter by tool name
claude-code-sessions tool-calls list --project ExampleProject --filter "tool:eq:Read"
```

Use `--session-id <uuid> --subagent-id <launch-tool-id> --limit 8` to retrieve
one child's own tool activity. `agent_id` identifies the child and
`parent_tool_call_id` identifies its launch. Both activity and tool-call lists
apply session, subagent, and `--filter` constraints before `--limit`.

### Todos

```bash
# List todos for a project
claude-code-sessions todos list --project ExampleProject
claude-code-sessions todos list --project ExampleProject --since 1d

# Filter by status
claude-code-sessions todos list --project ExampleProject --filter "status:eq:completed"

# Get specific todo
claude-code-sessions todos get <todo-id> --project ExampleProject
```

### Skills

```bash
# List skill/command invocations for a project
claude-code-sessions skills list --project ExampleProject
claude-code-sessions skills list --project ExampleProject --since 1h

# Filter by skill name
claude-code-sessions skills list --project ExampleProject --filter "name:eq:start-post-pipeline"

# Get specific skill invocation
claude-code-sessions skills get <skill-id> --project ExampleProject
```

### Timeline

```bash
# Consolidated timeline - --project is optional (auto-derived from session)
claude-code-sessions timeline consolidated --session-id <session-id>
claude-code-sessions timeline consolidated --session-name "My Session" --table
claude-code-sessions timeline consolidated -S <session-id> -p ExampleProject --hide-agent-tools

# Get timeline for a specific session (positional session ID or name)
claude-code-sessions timeline get <session-id>
claude-code-sessions timeline get "Course: OpenAI Codex Advanced Features Module 2"
claude-code-sessions timeline get --session-name "Course: OpenAI Codex Advanced Features Module 2"

# List timeline across recent sessions (--project required for list commands)
claude-code-sessions timeline list --project ExampleProject --since 1d
claude-code-sessions timeline list --project ExampleProject --limit 50
```

The `consolidated` command shows all activity in a single view:
- User prompts
- Skill invocations
- Main agent tool calls
- Subagent launches
- Subagent tool calls (can be hidden with `--hide-agent-tools`)

## Output Formats

All commands support two output formats:

- **JSON** (default): Machine-readable output for scripting and piping

## Configuration

The wrapper stores minimal configuration in `.env`:

```bash
# Underlying CLI command (defaults to claude)
CLAUDE_CODE_SESSIONS_CLI_COMMAND=claude

# Optional: Full path to CLI executable
# CLAUDE_CODE_SESSIONS_CLI_PATH=
```

## Exit Codes

| Code | Meaning |
|------|---------|
| 0 | Success |
| 1 | General error |
| 2 | Authentication/CLI not available error |
| 130 | User interrupted (Ctrl+C) |

## Examples

### List Items and Filter with jq

```bash
claude-code-sessions items list | jq '.[].name'
```

### Export to JSON File

```bash
claude-code-sessions items list > items.json
```

## Models

This CLI uses Pydantic models for type-safe data handling. All commands return strongly-typed models.

### Available Models

| Model | Description | Required Fields |
|-------|-------------|-----------------|
| `Item` | Base item for list commands | `id`, `name` |
| `ItemDetail` | Extended item for get commands | `id`, `name` |

### Model Architecture

```
models/
├── __init__.py      # Exports all models
├── base.py          # CLIModel base class
└── item.py          # Item, ItemDetail models
```

### Creating Custom Models

1. Define your model in `models/`:

```python
from .base import CLIModel
from typing import Optional
from enum import Enum

class EntryType(str, Enum):
    LOGIN = "login"
    NOTE = "note"
    CARD = "card"

class VaultEntry(CLIModel):
    # Required fields - no default value
    id: str
    name: str

    # Optional fields with defaults
    entry_type: EntryType = EntryType.LOGIN
    url: Optional[str] = None
    username: Optional[str] = None
```

2. Export from `models/__init__.py`
3. Parse CLI output and return models from `client.py`

### Read-Only Fields

Pydantic supports read-only fields natively using `Field()` parameters:

| Pattern | Effect |
|---------|--------|
| `Field(frozen=True)` | Immutable after model creation (raises error on assignment) |
| `Field(exclude=True)` | Excluded from `model_dump()` output |
| `Field(init=False)` | Excluded from `__init__` (requires default value) |

```python
from pydantic import Field
from .base import CLIModel
from typing import Optional

class VaultEntry(CLIModel):
    # Read-only: assigned by underlying CLI, cannot be changed
    id: str = Field(frozen=True)

    # Regular writable field
    name: str

    # Read-only timestamps
    last_modified: Optional[str] = Field(default=None, frozen=True)
```

### Model Validation

Models enforce required fields at runtime:

```python
# This will raise ValidationError - missing required 'name'
entry = VaultEntry(id="123")

# This works - all required fields provided
entry = VaultEntry(id="123", name="My Login")
```

## Requirements

- Python 3.9+
- `claude` CLI installed and in PATH
- Dependencies (installed automatically):
  - typer
  - python-dotenv
  - pydantic

## License

MIT

## Additional Commands

### Search

```bash
claude-code-sessions search --help
```

### Claude Desktop accounts and sessions

`desktop accounts` lists every locally stored account and organization pair in every Claude Desktop app data directory under `~/Library/Application Support` that contains a `claude-code-sessions` store (for example `Claude` for the default app and `Claude-3p` for a second app profile). Each row names its `store` and whether that account is the last account recorded in that app's `config.json`. `desktop list` lists saved Desktop sessions with their store, account, and organization; use `--store`, `--account`, `--organization`, `--filter`, and `--limit` to narrow it. These records differ from the shared CLI transcripts shown by `sessions list`.

The same account and organization pair can exist in more than one store. `desktop get` and `desktop import` refuse an ambiguous pair and name the stores that hold it; select one with `--store` (get) or `--source-store` and `--destination-store` (import).

```bash
claude-code-sessions desktop accounts
claude-code-sessions desktop list --store Claude-3p --account ACCOUNT_ID --organization ORG_ID
claude-code-sessions desktop get SESSION_ID --store Claude-3p --account ACCOUNT_ID --organization ORG_ID
claude-code-sessions desktop import 'Exact title' --source-store Claude-3p --source-account ACCOUNT_ID --source-organization ORG_ID --destination-store Claude --destination-account ACCOUNT_ID --destination-organization ORG_ID --dry-run
```

The import requires an exact unique title and follows saved child and peer links recursively. If a title is duplicated, pass `--session-id` with the exact Desktop ID; the title and ID must both match. Use `desktop list --filter is_archived:eq:false,is_child:eq:false` to select unarchived top-level sessions. An absent archive state is returned as null. Desktop child work is identified by `is_child` and `parent_session_id`. Import still follows linked child work. It checks that each shared CLI transcript exists, requires every referenced subagent transcript to exist (a forked side session's nested subagents may live in the session it was forked from, and are then listed among its associated files), reports associated session files and source-account bridge IDs, and copies records byte for byte with a backup and parity checks. When the source and destination are different Desktop app stores, it also copies each session's `side-session-notes/<session-id>` files from the source app data directory into the destination app data directory, reported per session in `side_session_notes`; a differing destination note is a conflict and nothing is copied. A destination record that differs from the source is replaced (status `replace`) only when the source copy is newer: a later `lastActivityAt` and no fewer `completedTurns`. The overwritten destination file is saved under `replaced/` in the import backup folder. Any other differing destination record is a conflict and nothing is copied. A failed import removes every record, note, and note folder it created and restores every record it replaced. Reruns accept identical records and notes. Use `--yes` instead of `--dry-run` to copy. The Desktop app must reload the destination account's records to see them; the command does not start or resume sessions. Shared CLI transcripts under `~/.claude` and their associated files remain in place, and both apps read them from there. App-wide files such as `git-worktrees.json` and `ccd-session-presets.json` are not copied or merged.

The local storage behavior is also described by [restore-desktop-sessions](https://github.com/arunmauryaaa/restore-desktop-sessions) and [claude-transplant](https://github.com/vitaliyhayda/claude-transplant). Cloud bridge identifiers are retained as saved; remote-control continuity across accounts is not established. Quit and relaunch Claude Desktop to reload the destination account records.
