"""Durable single-submission background chat receipts."""
import fcntl
import hashlib
import json
import os
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from .client import ClientError
from .file_types import resolve_upload_mime_type, is_supported_file, UnsupportedFileTypeError

_FILE_PROCESSING_TIMEOUT = 60


@contextmanager
def _lock(path: Path):
    """Fence a replacement worker against the original submitter."""
    with path.with_name(path.name + '.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ClientError(f'Background receipt is in use: {path}') from exc
        yield


def _save(path: Path, receipt: dict) -> None:
    """Replace a receipt atomically after flushing its complete contents."""
    fd, temporary = tempfile.mkstemp(prefix=path.name + '.', dir=path.parent)
    try:
        with os.fdopen(fd, 'w') as stream:
            json.dump(receipt, stream, indent=2)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        directory = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _read(path: Path) -> dict:
    receipt = json.loads(path.read_text())
    if receipt.get('schema_version') != 1:
        raise ClientError('Unsupported background chat receipt schema')
    return receipt


def _capture_interaction(receipt: dict, interaction) -> None:
    if not interaction.id:
        raise ClientError('Provider returned no interaction ID; submission outcome is unknown')
    receipt['interaction_id'] = interaction.id
    receipt['status'] = interaction.status
    receipt['response'] = interaction.output_text or ''
    receipt['provider_response'] = interaction.model_dump(mode='json', exclude_none=True)
    receipt.pop('error', None)


def _wait_for_file(api, receipt: dict, path: Path) -> None:
    deadline = time.monotonic() + _FILE_PROCESSING_TIMEOUT
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ClientError('File processing wait expired before submission; use chat resume with the same receipt')
        file = api.files.get(name=receipt['file']['name'], config={
            'http_options': {'timeout': max(1, int(min(30, remaining) * 1000))},
        })
        receipt['file'] = file.model_dump(mode='json', exclude_none=True)
        if file.state and file.state.name == 'ACTIVE':
            receipt['status'] = 'file_ready'
            _save(path, receipt)
            return
        _save(path, receipt)
        if file.state and file.state.name == 'FAILED':
            raise ClientError('Provider file processing failed before generation')
        time.sleep(min(2, max(0, deadline - time.monotonic())))


def _submit(api, prompt: str, receipt: dict, path: Path) -> dict:
    """Only called while exclusively holding a known pre-submission receipt."""
    try:
        contents = []
        if receipt['file']:
            _wait_for_file(api, receipt, path)
            file = receipt['file']
            modality = file['mime_type'].split('/', 1)[0]
            if modality not in {'audio', 'video', 'image'}:
                modality = 'document'
            contents.append({'type': modality, 'uri': file['uri'], 'mime_type': file['mime_type']})
        contents.append({'type': 'text', 'text': prompt})
        receipt['status'] = 'submission_outcome_unknown'
        _save(path, receipt)
        kwargs = dict(model=receipt['model'], input=contents, background=True, store=True, timeout=30.0)
        if receipt['generation_config']:
            kwargs['generation_config'] = receipt['generation_config']
        interaction = api.interactions.create(**kwargs)
        _capture_interaction(receipt, interaction)
        _save(path, receipt)
        return receipt
    except Exception as exc:
        receipt['error'] = str(exc)
        _save(path, receipt)
        raise ClientError(f'{exc}. Receipt retained at {path}; never repeat start for this request') from exc


def start_chat(api, prompt: str, receipt_path: Path, model: str, file: Path | None = None,
               file_name: str | None = None, temperature: float | None = None,
               thinking_level: str | None = None) -> dict:
    """Upload once and submit once, saving both handles before polling."""
    if file and file_name:
        raise ClientError('Use only one of --file and --file-name')
    if file:
        if not file.is_file():
            raise ClientError(f'File not found: {file}')
        if not is_supported_file(file):
            raise UnsupportedFileTypeError(file)
    path = receipt_path.resolve()
    receipt = {
        'schema_version': 1, 'receipt': str(path), 'model': model,
        'prompt_sha256': hashlib.sha256(prompt.encode()).hexdigest(),
        'status': 'prepared', 'file': None, 'interaction_id': None, 'response': '',
        'generation_config': {},
    }
    if temperature is not None:
        receipt['generation_config']['temperature'] = temperature
    if thinking_level is not None:
        receipt['generation_config']['thinking_level'] = thinking_level
    if file:
        receipt['local_file'] = {
            'path': str(file.resolve()), 'size_bytes': file.stat().st_size,
            'sha256': hashlib.sha256(file.read_bytes()).hexdigest(),
        }
    with _lock(path):
        with path.open('x') as stream:
            json.dump(receipt, stream, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            uploaded = None
            if file:
                receipt['status'] = 'upload_outcome_unknown'
                _save(path, receipt)
                uploaded = api.files.upload(file=str(file), config={'mime_type': resolve_upload_mime_type(file)})
            elif file_name:
                uploaded = api.files.get(name=file_name)
            if uploaded:
                receipt['file'] = uploaded.model_dump(mode='json', exclude_none=True)
                receipt['status'] = 'file_processing'
                _save(path, receipt)
        except Exception as exc:
            receipt['error'] = str(exc)
            _save(path, receipt)
            raise ClientError(f'{exc}. Receipt retained at {path}; never repeat start for this request') from exc
        return _submit(api, prompt, receipt, path)


def resume_chat(api, prompt: str, receipt_path: Path) -> dict:
    """Continue retained file processing only when no generation was submitted."""
    path = receipt_path.resolve()
    with _lock(path):
        receipt = _read(path)
        if receipt.get('interaction_id') or receipt.get('status') not in {'file_processing', 'file_ready'}:
            raise ClientError('Only known pre-submission file_processing/file_ready receipts can resume; use status for an interaction ID')
        if hashlib.sha256(prompt.encode()).hexdigest() != receipt['prompt_sha256']:
            raise ClientError('Resume prompt does not match the original prompt SHA-256')
        return _submit(api, prompt, receipt, path)


def chat_status(api, receipt_path: Path) -> dict:
    """Retrieve the same interaction; never upload or submit an interaction."""
    path = receipt_path.resolve()
    with _lock(path):
        receipt = _read(path)
        interaction_id = receipt.get('interaction_id')
        if not interaction_id:
            raise ClientError(
                f'No interaction ID: {receipt.get("status")}. For known pre-submission '
                'file_processing/file_ready use chat resume; unknown outcomes need retained provider logs '
                'or provider support. Do not repeat start'
            )
        interaction = api.interactions.get(interaction_id, timeout=30.0)
        if interaction.id != interaction_id:
            raise ClientError('Provider returned a different interaction ID')
        _capture_interaction(receipt, interaction)
        _save(path, receipt)
        return receipt
