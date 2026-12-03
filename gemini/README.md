# Gemini CLI

## DESCRIPTION

The `gemini` CLI provides a command-line interface for Gemini API.

Use it when you need scriptable, JSON-first access from agents, automation, or terminal workflows.

## Installation

```bash
cd gemini
pip install -e .
```

After installation, use the `gemini-api` command. The package retains `gemini`
as a compatibility alias, but Google's npm coding-agent CLI installs the same
bare name; `gemini-api` cannot be redirected to that unrelated executable by
PATH ordering or a shell's command cache.

## Quick Start

```bash
# Get your API key from https://aistudio.google.com/apikey
gemini-api auth login

# Analyze a video
gemini-api video analyze video.mp4 --prompt "Summarize this video"

# Start a new conversation
gemini-api chat new "Explain quantum computing"

# Chat with a file
gemini-api chat new "Describe this image" --file photo.jpg
```

## Commands

### Authentication

```bash
# Login with API key
gemini-api auth login
gemini-api auth login --api-key YOUR_API_KEY

# Check authentication status
gemini-api auth status
gemini-api auth status

# Clear stored credentials
gemini-api auth logout
```

### Video Analysis

The primary use case for this CLI - analyze video content with AI.

```bash
# Analyze a video with inline prompt
gemini-api video analyze video.mp4 --prompt "Summarize this video"

# Analyze using a prompt file
gemini-api video analyze video.mp4 --prompt-file prompts/review.txt

# Analyze with custom model
gemini-api video analyze lecture.mp4 -p "What are the key topics?" --model gemini-4-argon

# Using short flags: -p for prompt, -f for prompt-file
gemini-api video analyze demo.mp4 -f analysis_prompt.txt

# For large files, skip auto-wait for processing
gemini-api video analyze large.mp4 -p "Analyze audio quality" --no-wait
```

**Note**: Videos < 20MB are analyzed immediately. Videos >= 20MB are uploaded to Files API first.

### Chat & Content Generation

```bash
# Start a new chat conversation
gemini-api chat new "Write a haiku about AI"
gemini-api chat new "Explain photosynthesis" --model gemini-4-argon

# Chat with a file attachment
gemini-api chat new "What is in this image?" --file photo.jpg
gemini-api chat new "Summarize this document" -f report.pdf
```

### Recoverable Background Chat

Use this path for audio listening and other long model requests. `start` returns
without waiting for completion; `status` retrieves that same interaction only.

```bash
gemini-api chat start "Listen to the complete audio and judge its quality" \
  --file narration.flac --receipt /absolute/path/listener.json
gemini-api chat status --receipt /absolute/path/listener.json

# Reuse an existing upload explicitly, without uploading bytes again
gemini-api chat start "Describe this audio" --file-name files/abc123 \
  --receipt /absolute/path/another-listener.json
```

The default background model is `gemini-4-neon`. Both commands emit JSON
(`--table` is available); `status` includes `status`, `interaction_id` and
`response`. Repeat status reads until the provider reports a terminal state.
The caller controls its total polling deadline. Each HTTP call is bounded to
30 seconds and performs no automatic retries. These commands require
`google-genai >= 3.7.0`.

`--receipt` must name a new file in an existing directory. The CLI exclusively
creates it before side effects and refuses to overwrite it. It saves the local
file fingerprint, then provider file identity before generation, then the
interaction ID and provider response before returning. Keep this file durable
and use the same authentication profile for status reads. `--file` and
`--file-name` are mutually exclusive. An attachment is checked with bounded read-only polling (up to 60 seconds)
before submission. If processing is interrupted or that wait expires, resume
the retained upload with the exact original prompt:

```bash
gemini-api chat resume "Listen to the complete audio and judge its quality" \
  --receipt /absolute/path/listener.json
```

Resume accepts only `file_processing` or `file_ready` receipts with no
interaction ID, validates the prompt hash, and uses the saved model/options.
It never uploads. A sidecar `.lock` file fences overlapping callers. Leave it
beside the receipt; it contains no credentials and OS locks release on exit.

An interruption during upload or create can leave `upload_outcome_unknown` or
`submission_outcome_unknown` without an interaction ID. That state is deliberately
not replayable. Do not rerun start or create a replacement receipt for the same
request. Recover the exact result or definitive outcome from retained provider
logs or provider support. The API exposes no client idempotency key or list of
interactions to close that response-loss window. A file URI permits another
request to reuse bytes; it does not recover a prior generation. These commands
cannot retroactively recover an interrupted synchronous `chat new` call.

Provider references: [background execution](https://ai.google.dev/gemini-api/docs/background-execution),
[audio input](https://ai.google.dev/gemini-api/docs/audio),
[retained request logs](https://ai.google.dev/gemini-api/docs/logs-datasets).

### Image Generation

Generates images with the Nano Banana models through `generateContent`.

```bash
# Default model: gemini-3-pro-image (Nano Banana Pro), 16:9, 2K
gemini-api image generate "A cyberpunk cityscape at sunset" -o city.png

# Cheaper workhorse model at 1K
gemini-api image generate "Blog header" -m gemini-nano-banana-2.1 -s 1K

# Edit or compose from reference images (repeatable)
gemini-api image generate "Put this logo on a mug" -i logo.png

# List supported models
gemini-api image models
```

Supported `-m` values: `gemini-3-pro-image` (default, Nano Banana Pro), `gemini-nano-banana-2.1` (Nano Banana 2.1), `gemini-3.1-flash-image` (Nano Banana 2), `gemini-3.1-flash-lite-image` (Nano Banana 2 Lite, 1K only), and `gemini-2.5-flash-image` (shuts down 2027-03-15). Imagen 4 and the `gemini-3-pro-image-preview` preview are shut down and no longer accepted ([deprecations](https://ai.google.dev/gemini-api/docs/deprecations)).

### File Operations

Manage files uploaded to Gemini Files API.

```bash
# Upload a file
gemini-api files upload document.pdf
gemini-api files upload video.mp4 --wait

# List uploaded files
gemini-api files list
gemini-api files list

# Get file metadata
gemini-api files get files/abc123

# Delete a file
gemini-api files delete files/abc123
gemini-api files delete files/abc123 --yes  # Skip confirmation
```

### Account

Open the AI Studio page where prepaid credits are added (for example after a `402 RESOURCE_EXHAUSTED ... prepayment credits are depleted` error). Makes no Gemini API call and needs no credentials.

```bash
# Open https://ai.studio/projects in the default browser and print the URL
gemini-api account topup

# Only print the URL
gemini-api account topup --no-open
```

### Models

```bash
# List available models
gemini-api models list
gemini-api models list
```

### Usage Statistics

Track API usage locally with token counts and estimated costs.

```bash
# Show usage summary (last 30 days)
gemini-api usage show
gemini-api usage show

# Show last 7 days
gemini-api usage show --days 7

# Show breakdown by model
gemini-api usage show --by-model

# Show daily breakdown
gemini-api usage show --daily

# Clear usage data
gemini-api usage clear
```

**Note**: Usage is tracked locally from API responses. Estimated costs are approximate based on published pricing.

## Configuration

Authentication profile files live under `~/.local/share/cli-tools/gemini/authentication_profiles/<profile>/`; non-auth defaults live in `~/.local/share/cli-tools/gemini/.env`:

```bash
# API Key (required)
GEMINI_API_KEY=your_api_key_here
```

Get your API key from: https://aistudio.google.com/apikey

## Common Use Cases

### Course Video Review

Analyze course videos for quality and content:

```bash
# Check audio quality
gemini-api video analyze m1-01.mp4 -p "Analyze the audio quality. Check for background noise, volume consistency, and clarity."

# Review presentation quality
gemini-api video analyze m1-02.mp4 -p "Evaluate the presentation quality. Check slide readability, visual assets, and pacing."

# Identify technical errors
gemini-api video analyze demo.mp4 -p "Identify any technical errors, mistakes, or issues in the demo."
```

### Batch Processing Videos

```bash
# Process all videos in a directory
for video in *.mp4; do
  gemini-api video analyze "$video" -p "Summarize this module" > "${video%.mp4}_summary.txt"
done
```

### Analyze with Context Files

Analyze videos alongside reference materials:

```bash
# Analyze a video with a reference document
gemini-api video analyze demo.mp4 -p "Compare this demo to the spec" --file spec.pdf
```

## Output Formats

- **Video/Chat commands**: Direct text output (analysis results)

## Exit Codes

| Code | Meaning |
|------|---------|
| 0 | Success |
| 1 | General error |
| 2 | Authentication/credential error |
| 130 | User interrupted (Ctrl+C) |

## Supported File Types

The Gemini API supports the following file types:

| Category | Extensions |
|----------|------------|
| **Images** | `.png`, `.jpg`, `.jpeg`, `.webp` |
| **Video** | `.mp4`, `.mov`, `.mpeg`, `.mpg`, `.webm`, `.wmv`, `.flv`, `.3gp` |
| **Audio** | `.mp3`, `.wav`, `.flac`, `.aac`, `.m4a`, `.opus`, `.webm` |
| **Documents** | `.pdf`, `.txt`, `.md`, `.csv`, `.json`, `.xml`, `.html` |

**Note**: Word documents (`.docx`) and Excel files (`.xlsx`) are not supported. Convert to PDF or plain text first.

## Requirements

- Python 3.9+
- Dependencies (installed automatically):
  - google-genai
  - typer
  - python-dotenv

## Features

- **Video Analysis**: Upload and analyze videos with AI (primary feature)
- **Chat with Files**: Generate content with file attachments (images, PDFs, etc.)
- **Content Generation**: Generate text from prompts
- **File Management**: Upload, list, and delete files via Files API
- **Model Listing**: View available Gemini models
- **Automatic File Processing**: Handles both inline (<20MB) and Files API (>=20MB) uploads
- **Table/JSON Output**: Flexible output formatting for scripting or human reading

## License

MIT

## Additional Commands

### Research

```bash
gemini-api research --help

# Default agent: deep-research-preview-04-2026
gemini-api research start "Compare vector databases" --no-stream
gemini-api research start -a deep-research-max-preview-04-2026 -f prompt.txt
```

### Cache

```bash
gemini-api cache --help
```
