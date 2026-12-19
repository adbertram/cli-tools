"""Google Drive commands."""
COMMAND_CREDENTIALS = {
    "list": ["custom"],
    "get": ["custom"],
    "search": ["custom"],
    "download": ["custom"],
    "copy": ["custom"],
    "create-folder": ["custom"],
    "move": ["custom"],
    "upload": ["custom"],
    "comments": ["custom"],
}

import os
import re
from datetime import datetime
import typer
from typing import Optional, List
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaFileUpload
from ..client import get_client, DRIVE_ALL_DRIVES, DRIVE_LIST_ALL_DRIVES
from ..properties import parse_properties
from cli_tools_shared.output import command, print_json, print_table, handle_error, print_success, print_error
from cli_tools_shared.filters import apply_filters, apply_properties_filter, FilterValidationError
from ..filter_translator import translate_drive_filters

app = typer.Typer(help="Manage Google Drive files")

FILE_FIELDS = "id, name, mimeType, createdTime, modifiedTime, size, parents, webViewLink, shortcutDetails"
GOOGLE_DOC_MIME = "application/vnd.google-apps.document"

# Google Drive IDs are URL-safe base64-ish tokens; anything else would build a
# malformed ``q`` clause, so reject it before the API request is made.
_FOLDER_ID_PATTERN = re.compile(r'^[A-Za-z0-9_-]{10,}$')

_DRIVE_URL_ID_PATTERN = re.compile(r'(?:/(?:d|folders)/|[?&]id=)([A-Za-z0-9_-]+)')


def parse_drive_id(file_id_or_url: str) -> str:
    """Return the Drive file ID from a Drive/Docs URL, or the value itself when it is an ID."""
    if file_id_or_url.startswith(("http://", "https://")):
        match = _DRIVE_URL_ID_PATTERN.search(file_id_or_url)
        if not match:
            raise typer.BadParameter(f"Could not extract file ID from URL: {file_id_or_url}")
        return match.group(1)
    return file_id_or_url


@app.command("list")
@command
def drive_list(
    limit: int = typer.Option(100, "--limit", "-l", help="Maximum number of files to list"),
    table: bool = typer.Option(False, "--table", "-t", help="Display as table"),
    filter: Optional[List[str]] = typer.Option(None, "--filter", "-f", help="Filter: field:op:value (e.g., name:eq:MyItem, status:contains:active)"),
    folder: Optional[str] = typer.Option(None, "--folder", "-F", help="Only list direct children of this Google Drive folder ID"),
    properties: Optional[List[str]] = typer.Option(None, "--properties", "-p", help="Properties to include in output"),
    profile: Optional[str] = typer.Option(None, "--profile", help="Profile name"),
):
    """List files in Google Drive."""
    try:
        properties = parse_properties(properties)
        if folder is not None and not _FOLDER_ID_PATTERN.match(folder):
            raise typer.BadParameter(
                f"Invalid value for '--folder' / '-F': {folder!r} is not a valid "
                f"Google Drive folder ID (expected at least 10 characters from [A-Za-z0-9_-])",
                param_hint="'--folder' / '-F'",
            )

        client = get_client(profile=profile)
        service = client.get_drive_service()

        # Build query from filters (supports both standard and native formats)
        filter_query = translate_drive_filters(filter) if filter else ""

        # Restrict to one folder's direct children via the Drive API parents clause.
        if folder is not None:
            parents_query = f"'{folder}' in parents"
            if filter_query:
                query = f"({parents_query}) and ({filter_query})"
            else:
                query = parents_query
        else:
            query = filter_query

        # Build fields based on requested properties
        all_fields = ['id', 'name', 'mimeType', 'createdTime', 'modifiedTime', 'size', 'parents', 'webViewLink', 'shortcutDetails']
        fields_str = f"nextPageToken, files({', '.join(all_fields)})"

        files = []
        page_token = None
        while len(files) < limit:
            results = service.files().list(
                pageSize=min(1000, limit - len(files)),
                pageToken=page_token,
                q=query,
                fields=fields_str,
                **DRIVE_LIST_ALL_DRIVES,
            ).execute()
            files.extend(results.get('files', []))
            page_token = results.get('nextPageToken')
            if not page_token:
                break

        # Filter to requested properties
        if properties:
            files = [{k: v for k, v in f.items() if k in properties} for f in files]

        if table:
            table_cols = properties[:3] if properties else ['name', 'id', 'mimeType']
            table_headers = [c.title() if c != 'mimeType' else 'Type' for c in table_cols]
            print_table(files, table_cols, table_headers)
        else:
            print_json(files)

    except HttpError as e:
        print_error(f"HTTP error: {e}")
        raise typer.Exit(1)
    except Exception as e:
        raise typer.Exit(handle_error(e))

@app.command("get")
@command
def drive_get(
    file_id: str = typer.Argument(..., help="File ID"),
    table: bool = typer.Option(False, "--table", "-t", help="Display as table"),
    profile: Optional[str] = typer.Option(None, "--profile", help="Profile name"),
):
    """Get file metadata."""
    try:
        client = get_client(profile=profile)
        service = client.get_drive_service()

        file = service.files().get(
            fileId=file_id,
            fields=FILE_FIELDS,
            **DRIVE_ALL_DRIVES,
        ).execute()

        if table:
            data = [file]
            print_table(data, ['name', 'id', 'mimeType'], ['Name', 'ID', 'Type'])
        else:
            print_json(file)

    except HttpError as e:
        print_error(f"HTTP error: {e}")
        raise typer.Exit(1)
    except Exception as e:
        raise typer.Exit(handle_error(e))

@app.command("search")
@command
def drive_search(
    query: str = typer.Argument(..., help="Search query"),
    limit: int = typer.Option(100, "--limit", "-l", help="Maximum number of results"),
    table: bool = typer.Option(False, "--table", "-t", help="Display as table"),
    properties: Optional[List[str]] = typer.Option(None, "--properties", "-p", help="Properties to include in output"),
    profile: Optional[str] = typer.Option(None, "--profile", help="Profile name"),
):
    """Search for files in Google Drive."""
    try:
        properties = parse_properties(properties)
        client = get_client(profile=profile)
        service = client.get_drive_service()

        # Build fields based on requested properties
        all_fields = ['id', 'name', 'mimeType', 'createdTime', 'modifiedTime', 'size', 'parents', 'webViewLink', 'shortcutDetails']
        fields_str = f"files({', '.join(all_fields)})"

        results = service.files().list(
            pageSize=limit,
            q=f"name contains '{query}'",
            fields=fields_str,
            **DRIVE_LIST_ALL_DRIVES,
        ).execute()

        files = results.get('files', [])

        # Filter to requested properties
        if properties:
            files = [{k: v for k, v in f.items() if k in properties} for f in files]

        if table:
            table_cols = properties[:3] if properties else ['name', 'id', 'mimeType']
            table_headers = [c.title() if c != 'mimeType' else 'Type' for c in table_cols]
            print_table(files, table_cols, table_headers)
        else:
            print_json(files)

    except HttpError as e:
        print_error(f"HTTP error: {e}")
        raise typer.Exit(1)
    except Exception as e:
        raise typer.Exit(handle_error(e))

@app.command("download")
@command
def drive_download(
    file_id: str = typer.Argument(..., help="File ID"),
    output: str = typer.Option(".", "--output", "-o", help="Output directory"),
    profile: Optional[str] = typer.Option(None, "--profile", help="Profile name"),
):
    """Download a file from Google Drive."""
    try:
        import io
        import os
        from googleapiclient.http import MediaIoBaseDownload

        client = get_client(profile=profile)
        service = client.get_drive_service()

        # Get file metadata
        file = service.files().get(fileId=file_id, **DRIVE_ALL_DRIVES).execute()
        file_name = file.get('name')

        # Download file
        request = service.files().get_media(fileId=file_id, **DRIVE_ALL_DRIVES)
        fh = io.BytesIO()
        downloader = MediaIoBaseDownload(fh, request)

        done = False
        while done is False:
            status, done = downloader.next_chunk()

        # Write to disk
        output_path = os.path.join(output, file_name)
        with open(output_path, 'wb') as f:
            f.write(fh.getvalue())

        print_success(f"Downloaded to {output_path}")
        print_json({'file': file_name, 'path': output_path})

    except HttpError as e:
        print_error(f"HTTP error: {e}")
        raise typer.Exit(1)
    except Exception as e:
        raise typer.Exit(handle_error(e))


@app.command("copy")
@command
def drive_copy(
    file_id_or_url: str = typer.Argument(..., help="File ID or URL"),
    name: str = typer.Option(..., "--name", help="Name of the copy"),
    parent: Optional[str] = typer.Option(None, "--parent", help="Folder ID to place the copy in"),
    profile: Optional[str] = typer.Option(None, "--profile", help="Profile name"),
):
    """Copy a file."""
    try:
        client = get_client(profile=profile)
        service = client.get_drive_service()

        body = {"name": name}
        if parent:
            body["parents"] = [parent]
        copied = service.files().copy(
            fileId=parse_drive_id(file_id_or_url),
            body=body,
            fields="id, name, webViewLink, parents",
            **DRIVE_ALL_DRIVES,
        ).execute()

        print_json({
            "id": copied.get("id"),
            "name": copied.get("name"),
            "url": copied.get("webViewLink"),
            "parents": copied.get("parents"),
        })

    except HttpError as e:
        print_error(f"HTTP error: {e}")
        raise typer.Exit(1)
    except Exception as e:
        raise typer.Exit(handle_error(e))


@app.command("create-folder")
@command
def drive_create_folder(
    name: str = typer.Option(..., "--name", help="Folder name"),
    parent: Optional[str] = typer.Option(None, "--parent", help="Folder ID to create the folder in"),
    profile: Optional[str] = typer.Option(None, "--profile", help="Profile name"),
):
    """Create a folder."""
    try:
        client = get_client(profile=profile)
        service = client.get_drive_service()

        body = {"name": name, "mimeType": "application/vnd.google-apps.folder"}
        if parent:
            body["parents"] = [parent]
        folder = service.files().create(
            body=body,
            fields="id, name, webViewLink",
            **DRIVE_ALL_DRIVES,
        ).execute()

        print_json({
            "id": folder.get("id"),
            "name": folder.get("name"),
            "url": folder.get("webViewLink"),
        })

    except HttpError as e:
        print_error(f"HTTP error: {e}")
        raise typer.Exit(1)
    except Exception as e:
        raise typer.Exit(handle_error(e))


@app.command("move")
@command
def drive_move(
    file_id_or_url: str = typer.Argument(..., help="File ID or URL"),
    to: str = typer.Option(..., "--to", help="Destination folder ID"),
    profile: Optional[str] = typer.Option(None, "--profile", help="Profile name"),
):
    """Move a file to a folder, removing it from all its current parents."""
    try:
        client = get_client(profile=profile)
        service = client.get_drive_service()
        file_id = parse_drive_id(file_id_or_url)

        current = service.files().get(fileId=file_id, fields="id, parents", **DRIVE_ALL_DRIVES).execute()
        moved = service.files().update(
            fileId=file_id,
            addParents=to,
            removeParents=",".join(p for p in current.get("parents", []) if p != to),
            fields="id, name, parents",
            **DRIVE_ALL_DRIVES,
        ).execute()

        print_json({
            "id": moved.get("id"),
            "name": moved.get("name"),
            "parents": moved.get("parents"),
        })

    except HttpError as e:
        print_error(f"HTTP error: {e}")
        raise typer.Exit(1)
    except Exception as e:
        raise typer.Exit(handle_error(e))


@app.command("upload")
@command
def drive_upload(
    file: str = typer.Argument(..., help="Local file to upload"),
    name: Optional[str] = typer.Option(None, "--name", help="Drive file name (default: local filename; with --replace, renames the file)"),
    parent: Optional[str] = typer.Option(None, "--parent", help="Folder ID (My Drive or Shared Drive) to create the file in"),
    replace: Optional[str] = typer.Option(None, "--replace", help="Existing file ID or URL whose content is replaced in place (id, link, folder and sharing kept)"),
    as_google_doc: bool = typer.Option(False, "--as-google-doc", help="Convert to a native Google Doc on import (.docx, .html)"),
    profile: Optional[str] = typer.Option(None, "--profile", help="Profile name"),
):
    """Upload a local file to Drive as a new file, or replace an existing file's content in place."""
    if not os.path.isfile(file):
        print_error(f"Not a regular file: {file}")
        raise typer.Exit(1)
    if replace and parent:
        print_error("--parent cannot be combined with --replace; use `google drive move` to relocate an existing file")
        raise typer.Exit(1)
    if replace and as_google_doc:
        print_error("--as-google-doc applies to new files only; --replace keeps the existing file's type (a native Google Doc stays one)")
        raise typer.Exit(1)

    try:
        client = get_client(profile=profile)
        files = client.get_drive_service().files()
        media = MediaFileUpload(file, resumable=True)
        body = {}
        if name:
            body["name"] = name

        if replace:
            file_id = parse_drive_id(replace)
            request = files.update(
                fileId=file_id, body=body, media_body=media, fields=FILE_FIELDS, **DRIVE_ALL_DRIVES,
            )
        else:
            body.setdefault("name", os.path.basename(file))
            if parent:
                body["parents"] = [parent]
            if as_google_doc:
                body["mimeType"] = GOOGLE_DOC_MIME
            request = files.create(
                body=body, media_body=media, fields=FILE_FIELDS, **DRIVE_ALL_DRIVES,
            )

        uploaded = None
        while uploaded is None:
            _, uploaded = request.next_chunk()
        print_json(uploaded)

    except HttpError as e:
        print_error(f"HTTP error: {e}")
        raise typer.Exit(1)
    except Exception as e:
        raise typer.Exit(handle_error(e))


COMMENT_FIELDS = (
    "nextPageToken, comments(id, author(displayName, me), createdTime, modifiedTime, "
    "resolved, deleted, content, quotedFileContent(value), "
    "replies(id, author(displayName, me), createdTime, modifiedTime, content, action, deleted))"
)
COMMENT_FILTERABLE_FIELDS = (
    "id", "author", "authorIsMe", "createdTime", "modifiedTime", "resolved", "quotedText", "content",
)
COMMENT_TABLE_COLUMNS = ["id", "author", "resolved", "modifiedTime", "content"]


def _parse_since(value: str) -> datetime:
    """Parse an ISO 8601 time that carries an explicit UTC offset (or Z)."""
    try:
        since = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise typer.BadParameter(f"{value!r} is not an ISO 8601 time", param_hint="'--since'")
    if since.tzinfo is None:
        raise typer.BadParameter(
            f"{value!r} has no UTC offset; use e.g. 2026-12-01T00:00:00Z", param_hint="'--since'"
        )
    return since


def _after(since: datetime, *times: Optional[str]) -> bool:
    return any(t and datetime.fromisoformat(t.replace("Z", "+00:00")) > since for t in times)


def _normalize_comment(comment: dict) -> dict:
    author = comment.get("author", {})
    return {
        "id": comment["id"],
        "author": author.get("displayName"),
        "authorIsMe": bool(author.get("me")),
        "createdTime": comment.get("createdTime"),
        "modifiedTime": comment.get("modifiedTime"),
        "resolved": bool(comment.get("resolved")),
        "quotedText": comment.get("quotedFileContent", {}).get("value"),
        "content": comment.get("content"),
        "replies": [
            {
                "id": reply["id"],
                "author": reply.get("author", {}).get("displayName"),
                "authorIsMe": bool(reply.get("author", {}).get("me")),
                "createdTime": reply.get("createdTime"),
                "modifiedTime": reply.get("modifiedTime"),
                "content": reply.get("content"),
                "action": reply.get("action"),
            }
            for reply in comment.get("replies", [])
            if not reply.get("deleted")
        ],
    }


@app.command("comments")
@command
def drive_comments(
    file_id_or_url: str = typer.Argument(..., help="File ID or URL (e.g. a Google Doc)"),
    since: Optional[str] = typer.Option(None, "--since", help="Only comments created or changed (comment or any reply) after this ISO 8601 time with offset, e.g. 2026-12-01T00:00:00Z"),
    limit: int = typer.Option(100, "--limit", "-l", help="Maximum number of comments to list"),
    table: bool = typer.Option(False, "--table", "-t", help="Display as table"),
    filter: Optional[List[str]] = typer.Option(None, "--filter", "-f", help="Filter: field:op:value (e.g., resolved:eq:false, author:eq:Jane)"),
    properties: Optional[List[str]] = typer.Option(None, "--properties", "-p", help="Properties to include in output"),
    profile: Optional[str] = typer.Option(None, "--profile", help="Profile name"),
):
    """List the comments and replies on a Drive file (read-only)."""
    try:
        properties = parse_properties(properties)
        since_time = _parse_since(since) if since else None
        service = get_client(profile=profile).get_drive_service()
        file_id = parse_drive_id(file_id_or_url)

        raw = []
        page_token = None
        while True:
            page = service.comments().list(
                fileId=file_id, pageSize=100, pageToken=page_token, fields=COMMENT_FIELDS,
            ).execute()
            raw.extend(c for c in page.get("comments", []) if not c.get("deleted"))
            page_token = page.get("nextPageToken")
            if not page_token:
                break

        comments = [_normalize_comment(c) for c in raw]
        if since_time:
            comments = [
                c for c in comments
                if _after(since_time, c["createdTime"], c["modifiedTime"],
                          *(t for r in c["replies"] for t in (r["createdTime"], r["modifiedTime"])))
            ]
        comments = apply_filters(comments, filter, allowed_fields=COMMENT_FILTERABLE_FIELDS)[:limit]

        if properties:
            comments = apply_properties_filter(comments, ",".join(properties))

        if table:
            columns = properties[:5] if properties else COMMENT_TABLE_COLUMNS
            print_table(comments, columns, [c.title() for c in columns])
        else:
            print_json(comments)

    except FilterValidationError as e:
        print_error(str(e))
        raise typer.Exit(1)
    except HttpError as e:
        print_error(f"HTTP error: {e}")
        raise typer.Exit(1)
    except Exception as e:
        raise typer.Exit(handle_error(e))
