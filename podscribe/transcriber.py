import os
import time
import requests
from typing import Callable

API_URL_SUBMIT = "https://dashscope.aliyuncs.com/api/v1/services/audio/asr/transcription"
API_URL_QUERY_BASE = "https://dashscope.aliyuncs.com/api/v1/tasks/"


ASR_MODEL = 'qwen-audio-3.1-asr-flash-filetrans'


class TaskFailed(RuntimeError):
    """The ASR provider returned a terminal failure."""


def _get_headers() -> dict:
    api_key = os.getenv("DASHSCOPE_API_KEY")
    if not api_key:
        raise RuntimeError("DASHSCOPE_API_KEY not set")
    return {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }


def submit_transcription(
    audio_url: str,
    language: str | None = None,
    diarize: bool = True,
) -> str:
    headers = _get_headers()
    headers['X-DashScope-Async'] = 'enable'
    payload = {
        "model": ASR_MODEL,
        "input": {"file_urls": [audio_url]},
        "parameters": {"diarization_enabled": diarize},
    }
    if language:
        payload['parameters']['language_hints'] = [language]

    resp = requests.post(API_URL_SUBMIT, headers=headers, json=payload, timeout=30)
    resp.raise_for_status()
    data = resp.json()

    return data["output"]["task_id"]


def resume_transcription(
    task_id: str,
    status_callback: Callable[[str], None] | None = None,
    timeout: int = 3600,
) -> dict:
    """Resume a previous transcription task by its task ID."""
    headers = _get_headers()
    until = time.monotonic() + timeout
    while time.monotonic() < until:
        time.sleep(5)
        query_resp = requests.get(
            API_URL_QUERY_BASE + task_id, headers=headers, timeout=30
        )
        query_resp.raise_for_status()
        result = query_resp.json()
        status = result["output"]["task_status"]

        if status_callback:
            status_callback(status)

        if status == 'SUCCEEDED':
            return _extract_result(result)
        if status in {'FAILED', 'CANCELED', 'CANCELLED', 'UNKNOWN'}:
            raise TaskFailed('Transcription status: ' + status)
    raise RuntimeError('Transcription still pending. Resume using the saved task ID.')


def _extract_result(result: dict) -> dict:
    """Extract text and sentence-level timestamps from transcription result."""
    output = result.get("output", {})

    results = output.get("results")
    if not results:
        single_result = output.get("result")
        if single_result:
            results = [single_result]

    if not results:
        raise RuntimeError(
            f'No transcription results returned. Output keys: {list(output.keys())}'
        )

    if results[0].get('subtask_status') == 'FAILED':
        raise TaskFailed('Audio recognition failed')
    transcription_url = results[0].get("transcription_url")
    if not transcription_url:
        raise RuntimeError('No transcription URL in result')

    resp = requests.get(transcription_url, timeout=30)
    resp.raise_for_status()
    transcript_data = resp.json()

    full_text = ''
    all_sentences = []

    for transcript in transcript_data.get('transcripts', []):
        full_text += transcript.get('text', '')
        for sentence in transcript.get('sentences', []):
            all_sentences.append({
                'begin_time': sentence.get('begin_time', 0),
                'end_time': sentence.get('end_time', 0),
                'text': sentence.get('text', ''),
                'speaker_id': sentence.get('speaker_id'),
            })

    full_text = full_text or ''.join(s['text'] for s in all_sentences)
    if not full_text:
        raise RuntimeError('Transcription result is empty')

    return {'text': full_text, 'sentences': all_sentences}
