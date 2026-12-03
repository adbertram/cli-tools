"""Interrupted listener recovery must never submit twice."""
import json
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest
from google import genai
from google.genai import types

from gemini_cli.background import start_chat, chat_status, resume_chat, _lock
from gemini_cli.client import ClientError, GeminiClient


def interaction(status='in_progress', text=''):
    result = Mock(id='interaction-1', status=status, output_text=text)
    result.model_dump.return_value = {'id': result.id, 'status': status}
    return result


@pytest.fixture
def api():
    api = Mock()
    file = types.File(name='files/audio1', mime_type='audio/flac', uri='https://example/audio1', state='ACTIVE')
    api.files.upload.return_value = file
    api.files.get.return_value = file
    api.interactions.create.return_value = interaction()
    return api


def test_start_persists_file_before_create_and_recovers_same_result(tmp_path, api):
    audio = tmp_path / 'tiny.flac'
    audio.write_bytes(b'fixture')
    receipt = tmp_path / 'receipt.json'
    def create(**kwargs):
        saved = json.loads(receipt.read_text())
        assert saved['status'] == 'submission_outcome_unknown'
        assert saved['file']['name'] == 'files/audio1'
        assert kwargs['background'] and kwargs['store']
        assert kwargs['input'][0] == {'type': 'audio', 'uri': 'https://example/audio1', 'mime_type': 'audio/flac'}
        return interaction()
    api.interactions.create.side_effect = create
    started = start_chat(api, 'listen', receipt, 'gemini-4-neon', file=audio)
    assert started['interaction_id'] == 'interaction-1'
    api.interactions.get.return_value = interaction('completed', 'Accepted actual audio.')
    recovered = chat_status(api, receipt)
    assert recovered['response'] == 'Accepted actual audio.'
    assert json.loads(receipt.read_text()) == recovered
    api.interactions.get.assert_called_once_with('interaction-1', timeout=30.0)
    api.files.upload.assert_called_once()
    api.interactions.create.assert_called_once()
    with pytest.raises(FileExistsError):
        start_chat(api, 'listen', receipt, 'gemini-4-neon', file=audio)
    api.files.upload.assert_called_once()
    api.interactions.create.assert_called_once()


def test_ambiguous_create_is_retained_and_status_refuses_to_resubmit(tmp_path, api):
    receipt = tmp_path / 'receipt.json'
    api.interactions.create.side_effect = TimeoutError('response lost')
    with pytest.raises(ClientError, match='never repeat start'):
        start_chat(api, 'listen', receipt, 'gemini-4-neon', file_name='files/audio1')
    saved = json.loads(receipt.read_text())
    assert saved['status'] == 'submission_outcome_unknown'
    assert saved['file']['name'] == 'files/audio1'
    with pytest.raises(ClientError, match='No interaction ID'):
        chat_status(api, receipt)
    api.interactions.get.assert_not_called()
    api.files.upload.assert_not_called()
    api.interactions.create.assert_called_once()


def test_ambiguous_upload_is_retained_without_generation(tmp_path, api):
    audio = tmp_path / 'tiny.flac'
    audio.write_bytes(b'fixture')
    receipt = tmp_path / 'receipt.json'
    api.files.upload.side_effect = TimeoutError('upload response lost')
    with pytest.raises(ClientError):
        start_chat(api, 'listen', receipt, 'gemini-4-neon', file=audio)
    assert json.loads(receipt.read_text())['status'] == 'upload_outcome_unknown'
    api.interactions.create.assert_not_called()


def test_status_error_preserves_handle_and_completed_candidate(tmp_path, api):
    receipt = tmp_path / 'receipt.json'
    start_chat(api, 'listen', receipt, 'gemini-4-neon')
    before = receipt.read_bytes()
    api.interactions.get.side_effect = TimeoutError('temporary GET failure')
    with pytest.raises(TimeoutError):
        chat_status(api, receipt)
    assert receipt.read_bytes() == before
    api.interactions.create.assert_called_once()


def test_invalid_local_input_has_no_receipt_or_provider_side_effect(tmp_path, api):
    receipt = tmp_path / 'receipt.json'
    with pytest.raises(ClientError, match='File not found'):
        start_chat(api, 'listen', receipt, 'gemini-4-neon', file=tmp_path / 'missing.flac')
    assert not receipt.exists()
    api.files.upload.assert_not_called()
    api.interactions.create.assert_not_called()


@pytest.mark.parametrize("kind", ["create", "upload"])
def test_background_sdk_disables_retries_at_http_boundary(monkeypatch, tmp_path, kind):
    requests = []
    def fail(request):
        requests.append(request)
        return httpx.Response(503, json={'error': {'message': 'temporary failure', 'code': 503}})
    real_client = genai.Client
    def factory(**kwargs):
        assert kwargs['http_options'].timeout == 30_000
        assert kwargs['http_options'].retry_options.attempts == 0
        kwargs['http_options'].httpx_client = httpx.Client(transport=httpx.MockTransport(fail))
        return real_client(**kwargs)
    monkeypatch.setattr('gemini_cli.client.genai.Client', factory)
    client = GeminiClient.__new__(GeminiClient)
    client.config = SimpleNamespace(api_key='fixture')
    with client.background_api() as sdk:
        with pytest.raises(Exception):
            if kind == 'create':
                sdk.interactions.create(model='gemini-4-neon', input='fixture', background=True, store=True)
            else:
                audio = tmp_path / 'tiny.wav'
                audio.write_bytes(b'fixture')
                sdk.files.upload(file=str(audio), config={'mime_type': 'audio/wav'})
    assert len(requests) == 1


def test_older_sdk_refused_before_any_http_call(monkeypatch):
    monkeypatch.setattr('gemini_cli.client.version', lambda _: '2.27.0')
    factory = Mock()
    monkeypatch.setattr('gemini_cli.client.genai.Client', factory)
    client = GeminiClient.__new__(GeminiClient)
    client.config = SimpleNamespace(api_key='fixture')
    with pytest.raises(ClientError, match='requires google-genai >= 3.7.0'):
        client.background_api()
    factory.assert_not_called()


def test_processing_wait_then_submit_without_reupload(tmp_path, api, monkeypatch):
    processing = api.files.upload.return_value.model_copy(update={'state': types.FileState.PROCESSING})
    api.files.upload.return_value = processing
    active = api.files.get.return_value
    api.files.get.side_effect = [processing, active]
    monkeypatch.setattr('gemini_cli.background.time.sleep', lambda _: None)
    audio = tmp_path / 'tiny.flac'
    audio.write_bytes(b'fixture')
    receipt = tmp_path / 'receipt.json'
    result = start_chat(api, 'listen', receipt, 'gemini-4-neon', file=audio)
    assert result['interaction_id'] == 'interaction-1'
    assert api.files.get.call_count == 2
    api.files.upload.assert_called_once()
    api.interactions.create.assert_called_once()


def test_restart_pre_submit_resumes_same_upload_and_settings(tmp_path, api, monkeypatch):
    from gemini_cli import background
    save = background._save
    def stop_before_submission(path, receipt):
        save(path, receipt)
        if receipt['status'] == 'file_ready':
            raise KeyboardInterrupt('simulated worker stop before submit')
    receipt = tmp_path / 'receipt.json'
    with monkeypatch.context() as patch:
        patch.setattr(background, '_save', stop_before_submission)
        with pytest.raises(KeyboardInterrupt):
            start_chat(api, 'listen', receipt, 'gemini-4-neon', file_name='files/audio1', temperature=0.3)
    api.interactions.create.assert_not_called()
    with pytest.raises(ClientError, match='does not match'):
        resume_chat(api, 'different prompt', receipt)
    result = resume_chat(api, 'listen', receipt)
    assert result['interaction_id'] == 'interaction-1'
    assert api.interactions.create.call_args.kwargs['generation_config'] == {'temperature': 0.3}
    api.files.upload.assert_not_called()
    api.interactions.create.assert_called_once()
    with pytest.raises(ClientError, match='Only known pre-submission'):
        resume_chat(api, 'listen', receipt)
    api.interactions.create.assert_called_once()


def test_processing_timeout_retains_recoverable_file(tmp_path, api, monkeypatch):
    processing = api.files.get.return_value.model_copy(update={'state': types.FileState.PROCESSING})
    api.files.get.return_value = processing
    receipt = tmp_path / 'receipt.json'
    with monkeypatch.context() as patch:
        ticks = iter([0, 0, 61, 61])
        patch.setattr('gemini_cli.background.time.monotonic', lambda: next(ticks))
        patch.setattr('gemini_cli.background.time.sleep', lambda _: None)
        with pytest.raises(ClientError, match='processing wait expired'):
            start_chat(api, 'listen', receipt, 'gemini-4-neon', file_name='files/audio1')
    api.interactions.create.assert_not_called()
    assert json.loads(receipt.read_text())['status'] == 'file_processing'
    api.files.get.return_value = processing.model_copy(update={'state': types.FileState.ACTIVE})
    assert resume_chat(api, 'listen', receipt)['interaction_id'] == 'interaction-1'
    api.files.upload.assert_not_called()
    api.interactions.create.assert_called_once()


def test_overlapping_replacement_is_refused_before_provider_call(tmp_path, api):
    receipt = tmp_path / 'receipt.json'
    with _lock(receipt):
        with pytest.raises(ClientError, match='in use'):
            start_chat(api, 'listen', receipt, 'gemini-4-neon')
    api.interactions.create.assert_not_called()
    assert not receipt.exists()
