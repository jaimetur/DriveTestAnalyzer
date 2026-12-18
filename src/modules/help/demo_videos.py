"""The demo videos of the main modules, shown on the landing page (Watch Video).

Each video is recorded live, as a person would use the tool: tools/demo_videos/recorder.js drives a headless Chromium
through a tour of the module (tools/demo_videos/tours/<id>.js) on a private demo instance of the same code with fictitious
data only (tools/demo_videos/demo_instance.py), with a pointer that glides to what it clicks, keys typed one by one and
the wheel scrolling. A cover opens the video and a title card opens each section, with the music alone; the narrator
speaks each line in English while the tour does what it says, sentence by sentence with natural pauses, over a soft
music bed that steps back while the narrator speaks. Each video has its subtitles in several languages (WebVTT).

The server makes them again on its own when the tool changes (a new version or revision of the code, or a tour): at
startup when one is missing, and otherwise at night; or at once with Super Admin → Presentations → Regenerate Demo
Videos. Nothing of the server's workspaces, users or settings is shown: the demo instance has data of its own.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import wave
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from src.modules.core import job_times

PROJECT_ROOT = Path(__file__).resolve().parents[3]
GENERATOR = PROJECT_ROOT / 'tools' / 'demo_videos'
MANIFEST = 'videos.json'
SAMPLE_RATE = 44100
FPS = 30
# The languages of the subtitles, in the order the player lists them.
# The voices of the narration, in the order the player lists them: Spanish twice, of Latin America and of Spain.
AUDIO_LABELS = {'en': 'English', 'es-ES': 'Español (España)', 'es': 'Español (Latinoamérica)', 'fr': 'Français',
                'it': 'Italiano', 'pt': 'Português'}
PIPER_ES_MODEL = GENERATOR / 'models' / 'piper' / 'es_ES-sharvard-medium.onnx'
CAPTION_LANGUAGES = {'en': 'English', 'es': 'Español', 'fr': 'Français', 'de': 'Deutsch', 'it': 'Italiano', 'pt': 'Português'}
# The night hours (server time) when videos out of date are made again.
NIGHT_HOURS = range(1, 6)
SPEECH_PROCESSES = 3
TOUR_TIMEOUT_SECONDS = 2700  # (a tour of 9 minutes on a busy server, with its waits)
GENERATE_AT_STARTUP = True

# Music: how loud the bed is over the cards (cover and sections), between lines, and under the narrator.
MUSIC_CARD_GAIN = 0.55
MUSIC_IDLE_GAIN = 0.16
MUSIC_UNDER_VOICE_GAIN = 0.055
# The pauses the narrator takes: after a sentence, after a comma-like break ("…" or "..."), and before a line.
SENTENCE_PAUSE = (0.32, 0.55)
ELLIPSIS_PAUSE = (0.55, 0.8)


# -- the tools it needs ----------------------------------------------------------------------------------------------

def node_executable() -> str | None:
    from src.modules.help.presentations import node_executable as node
    return node()


def browser_executable() -> str | None:
    """A Chromium for the recordings (Chrome or Edge before Brave, which hangs headless with a profile of its own)."""
    configured = str(os.environ.get('DRIVETEST_ANALYZER_CHROMIUM') or '').strip()
    candidates = (configured, '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
                  '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge', '/Applications/Chromium.app/Contents/MacOS/Chromium',
                  shutil.which('chromium') or '', shutil.which('chromium-browser') or '', shutil.which('google-chrome') or '')
    return next((path for path in candidates if path and Path(path).is_file()), None)


def ffmpeg_executable() -> str | None:
    return shutil.which('ffmpeg') or next((path for path in ('/opt/homebrew/bin/ffmpeg', '/usr/local/bin/ffmpeg', '/usr/bin/ffmpeg')
                                           if Path(path).is_file()), None)


def speech_engine() -> str:
    """The voice of the narrator: Kokoro (a neural voice that runs offline, tools/demo_videos/speak.js) when its model is
    installed, else the voice of macOS (development only); '' when there is none."""
    if (GENERATOR / 'node_modules' / 'kokoro-js').is_dir() and node_executable():
        return 'kokoro'
    if shutil.which('say'):
        return 'say'
    return ''


def unavailable() -> str:
    """Why the demo videos cannot be made here, or an empty text."""
    if node_executable() is None:
        return 'Node.js is not installed on this server.'
    if browser_executable() is None:
        return 'No Chromium browser is installed on this server to record the demo videos.'
    if ffmpeg_executable() is None:
        return 'FFmpeg is not installed on this server to make the demo videos.'
    if not speech_engine():
        return 'No voice is installed on this server to narrate the demo videos (Kokoro, in tools/demo_videos).'
    return ''


# -- tours -----------------------------------------------------------------------------------------------------------

def _node(*args: str, env: dict[str, str] | None = None, timeout: float = 60) -> str:
    result = subprocess.run([node_executable(), str(GENERATOR / 'recorder.js'), *args], cwd=GENERATOR, check=True,
                            capture_output=True, text=True, timeout=timeout, env={**os.environ, **(env or {})})
    return result.stdout.strip().splitlines()[-1] if result.stdout.strip() else ''


def tours() -> list[dict[str, Any]]:
    """Every tour: its id (the id of the presentation of its module), title, accent and order."""
    return json.loads(_node('tours'))


def narration(tour_id: str) -> list[dict[str, Any]]:
    """The lines of a tour: their id, English text and subtitles by language."""
    return json.loads(_node('narration', tour_id))


def signature() -> str:
    """What the videos show: the version of the tool, its pages (templates, scripts, styles and pictures), the tours, the
    demo instance with its seeds, the recorder and the voices. Only a change of these makes them again: a deployment
    that changes only the server (most of them) leaves the videos as they are."""
    from src.version import __version__ as version

    digest = hashlib.sha256(str(version).encode())
    web = PROJECT_ROOT / 'src' / 'web_interface'
    shown = [*web.glob('templates/**/*'), *web.glob('static/js/**/*'), *web.glob('static/css/**/*'), *web.glob('static/img/**/*')]
    made = [*GENERATOR.glob('*.js'), *GENERATOR.glob('*.py'), *GENERATOR.glob('spanish_of_spain.json'), *GENERATOR.glob('tours/*.js'), *GENERATOR.glob('seeds/*.py')]
    for path in sorted(shown):
        if path.is_file():
            digest.update(str(path.relative_to(web)).encode() + path.read_bytes())
    for path in sorted(made):
        digest.update(str(path.relative_to(GENERATOR)).encode() + path.read_bytes())
    digest.update((speech_engine() + json.dumps(VOICES, sort_keys=True)).encode())
    return digest.hexdigest()[:24]


# -- the narrator ----------------------------------------------------------------------------------------------------

# Words the voice says better spelled out or written as they sound.
PRONUNCIATIONS = {
    r'\bCDRs\b': 'C.D.R.s', r'\bCDR\b': 'C.D.R.', r'\bKPIs\b': 'K.P.I.s', r'\bKPI\b': 'K.P.I.', r'\bNQ\b': 'N.Q.',
    r'\bPPT\b': 'P.P.T.', r'\bRCA\b': 'R.C.A.', r'\bNSA\b': 'N.S.A.', r'\bGAP\b': 'gap', r'\bSQL\b': 'sequel',
    r'\bE2E\b': 'end to end', r'\bAI\b': 'A.I.', r'\bDT\b': 'D.T.', r'&': 'and', r'\be\.g\.': 'for example',
}


def spoken(text: str) -> str:
    for pattern, replacement in PRONUNCIATIONS.items():
        text = re.sub(pattern, replacement, text)
    return text


# Whether each clause (between commas, colons or semicolons) is said on its own with a short pause after it: the voice
# then always stops at a comma and never where there is none.
CLAUSE_PAUSES = True
CLAUSE_PAUSE = (0.16, 0.26)


def phrases(text: str, clauses: bool | None = None) -> list[tuple[str, float]]:
    """A line as the narrator says it: each sentence (or part before a "…"), and with ``clauses`` each part of it
    between commas, colons or semicolons, with the pause after it, varied a little as a person would."""
    clauses = CLAUSE_PAUSES if clauses is None else clauses
    rng = __import__('random').Random(text)
    parts = re.split(r'(?<=[.!?])\s+|(?<=\.\.\.)\s+|(?<=…)\s+', text.strip())
    result = []
    for part in filter(None, (part.strip() for part in parts)):
        low, high = ELLIPSIS_PAUSE if part.endswith(('...', '…')) else SENTENCE_PAUSE
        sentence = (part.rstrip('…').rstrip('.') + '.') if part.endswith(('...', '…')) else part if part[-1] in '.!?' else part + '.'
        pieces = [piece for piece in re.split(r'(?<=[,;:])\s+', sentence) if piece] if clauses else [sentence]
        # (A piece of one or two words stays with the next one: "Así que, si cambio…" is said in one go.)
        merged: list[str] = []
        for piece in pieces:
            if merged and len(merged[-1].split()) <= 2 and merged[-1].endswith(','):
                merged[-1] = f'{merged[-1]} {piece}'
            else:
                merged.append(piece)
        for position, piece in enumerate(merged):
            last = position == len(merged) - 1
            pause = rng.uniform(low, high) if last else rng.uniform(*CLAUSE_PAUSE) + (0.08 if piece.endswith((':', ';')) else 0)
            result.append((piece, round(pause, 3)))
    return result


def _read_wav(path: Path) -> Any:
    import numpy as np

    with wave.open(str(path), 'rb') as source:
        frames = source.readframes(source.getnframes())
    return np.frombuffer(frames, dtype='<i2').astype('float32') / 32768


def _to_wav(source: Path, target: Path) -> None:
    subprocess.run([ffmpeg_executable(), '-loglevel', 'error', '-y', '-i', str(source), '-ac', '1', '-ar', str(SAMPLE_RATE),
                    '-sample_fmt', 's16', '-f', 'wav', str(target)], check=True, timeout=120)


# The voice of each language (as tools/demo_videos/speak.js chooses it): a phrase said before by another voice is said again.
# (Version 4 of the other languages: their punctuation, & as their word, GAP said as a word and the English names of the interface.)
VOICES = {'en': 'kokoro:bm_george', 'es': 'kokoro:ef_dora#4', 'es-ES': 'piper:es_ES-sharvard#0#4', 'fr': 'kokoro:ff_siwis#4', 'it': 'kokoro:if_sara#4', 'pt': 'kokoro:pf_dora#4'}


def narration_languages(engine: str | None = None) -> list[str]:
    """The languages the narrator speaks here: Kokoro speaks English, and Spanish, French, Italian and Portuguese with
    the phonemes of espeak-ng; the voice of macOS (development only) English alone."""
    engine = speech_engine() if engine is None else engine
    if engine == 'kokoro' and shutil.which('espeak-ng'):
        return ['en', *(['es-ES'] if PIPER_ES_MODEL.is_file() else []), 'es', 'fr', 'it', 'pt']
    return ['en'] if engine else []


# The lowercase English words a name of the interface may go on with (Attend this ticket, Time spent, Scoring by city):
# never a word the other languages share with English (decide, normal, total…), which would be said in English.
ENGLISH_NAME_WORDS = frozenset({
    'this', 'the', 'of', 'by', 'to', 'for', 'with', 'and', 'or', 'your', 'my', 'all', 'every', 'new', 'ticket', 'tickets',
    'call', 'calls', 'time', 'spent', 'mode', 'campaign', 'campaigns', 'scoring', 'scorings', 'builder', 'analysis', 'field',
    'fields', 'view', 'views', 'map', 'maps', 'report', 'reports', 'filter', 'filters', 'settings', 'page', 'list', 'up',
    'in', 'on', 'out', 'off', 'per', 'from', 'at', 'city', 'cities', 'roads', 'areas', 'trends', 'lost', 'points', 'button',
    'favourite', 'favourites', 'saved', 'latest', 'previous', 'insights', 'logs', 'events', 'config', 'workspace',
})


# English words the other languages keep as they are, also in lower case (el workspace activo, los tickets): said in
# English too. (Not those a language shares with English, such as radio, panel, total or editor.)
ENGLISH_LOANWORDS = frozenset({
    'workspace', 'workspaces', 'dataset', 'datasets', 'scoring', 'scorings', 'ticket', 'tickets', 'test', 'tests', 'logs',
    'vendor', 'vendors', 'pipeline', 'admin', 'admins', 'backlog', 'mappings', 'mapping', 'scripts', 'glossary', 'hotspot',
    'hotspots', 'login', 'query', 'queries', 'dashboard', 'dashboards', 'drive', 'cluster', 'clusters', 'user', 'users',
    'default', 'export', 'exports', 'upload', 'download', 'backup', 'backups', 'template', 'templates', 'super',
})


def english_terms(text: str, reference: str) -> list[str]:
    """The English names of the interface in a line of another language: the longest runs of its words, starting with a
    capital, that the English line says too (Ticket Center, All Tickets, Attend this ticket…)."""
    if not reference:
        return []
    # ("&" in one language and "and" in the other are the same name: Scoring & GAP Analysis.)
    reference = re.sub(r'\s+and\s+', ' & ', reference)
    words = re.findall(r"[\w&'+-]+", text)
    found, index = [], 0
    while index < len(words):
        if not words[index][:1].isupper() or not re.search(rf'(?<!\w){re.escape(words[index])}(?!\w)', reference):
            index += 1
            continue
        end = index + 1
        while (end < len(words) and (words[end][:1].isupper() or words[end] == '&' or words[end].casefold() in ENGLISH_NAME_WORDS)
               and re.search(rf"(?<!\w){re.escape(' '.join(words[index:end + 1]))}(?!\w)", reference)):
            end += 1
        # (A run never ends on a joining word: "Scoring and" is "Scoring".)
        while end - index > 1 and words[end - 1].casefold() in {'and', 'or', 'of', 'by', 'to', 'for', 'with', 'the', 'in', 'on', 'at', '&'}:
            end -= 1
        term = ' '.join(words[index:end])
        # (A lone short word a sentence of both languages could start with is not taken for a name.)
        if (end - index > 1 or len(term) > 3) and re.search(rf'(?<!\w){re.escape(term)}(?!\w)', text):
            found.append(term)
        index = end
    # (And the English words kept as they are, in any case, when the English line says them too.)
    for word in words:
        if word.casefold() in ENGLISH_LOANWORDS and re.search(rf'(?<!\w){re.escape(word.casefold())}(?!\w)', reference.casefold()):
            if not any(re.search(rf'(?<!\w){re.escape(word)}(?!\w)', term) for term in found):
                found.append(word)
    return list(dict.fromkeys(found))


def _synthesize(items: list[tuple[str, str, Path]], engine: str, terms: dict[str, list[str]] | None = None) -> None:
    """Phrases (language, text, target WAV) in the voice of the narrator, as mono WAVs at SAMPLE_RATE: Kokoro says them
    all at once (its model is loaded once)."""
    if not items:
        return
    with tempfile.TemporaryDirectory(prefix='dta-voice-') as folder:
        raws = [Path(folder) / f'{index}.{"wav" if engine == "kokoro" else "aiff"}' for index in range(len(items))]
        if engine == 'kokoro':
            batch = [{'lang': language, 'text': spoken(text) if language == 'en' else text, 'file': str(raw), 'speed': 0.94,
                      'terms': (terms or {}).get(text, [])} for (language, text, _target), raw in zip(items, raws)]
            # (onnxruntime may fail on its way out after writing every file: the files say whether it worked.)
            result = subprocess.run([node_executable(), str(GENERATOR / 'speak.js')], input=json.dumps(batch), cwd=GENERATOR,
                                    capture_output=True, text=True, timeout=1800)
            if not Path(f'{raws[-1]}.done').is_file():
                raise RuntimeError(f'The narrator could not speak: {result.stderr[-600:]}')
        else:
            for (_language, text, _target), raw in zip(items, raws):
                subprocess.run(['say', '-v', os.environ.get('DTA_DEMO_VOICE', 'Daniel'), '-r', '168', '-o', str(raw), spoken(text)],
                               check=True, timeout=120)
        for (_language, _text, target), raw in zip(items, raws):
            partial = target.with_name(f'.{target.name}.{os.getpid()}')
            _to_wav(raw, partial)
            os.replace(partial, target)


def spain_spoken(text: str) -> str:
    """A Spanish line as the voice of Spain says it: the English names of the interface in Spanish (spanish_of_spain.json),
    which its model mispronounces. (The subtitles keep the names as the screen shows them.)"""
    glossary = getattr(spain_spoken, 'glossary', None)
    if glossary is None:
        loaded = json.loads((GENERATOR / 'spanish_of_spain.json').read_text(encoding='utf-8'))
        glossary = spain_spoken.glossary = sorted(((key, value) for key, value in loaded.items() if not key.startswith('_')),
                                                  key=lambda item: -len(item[0]))
    for english, spanish in glossary:
        text = re.sub(rf'(?<![\w-]){re.escape(english)}(?![\w-])', spanish, text)
    # (An acronym keeps its letters in the plural, as Spanish writes it: los CDR, not "ce de erre ese".)
    return re.sub(r'\b([A-Z0-9]*[A-Z][A-Z0-9]+)s\b', r'\1', text)


def synthesize_lines(texts: list[str], language: str, cache: Path, engine: str,
                     references: list[str] | None = None) -> list[tuple[Path, list[dict[str, Any]]]]:
    """Narration lines in a language, each as one WAV (its phrases with their pauses) with when each phrase starts and
    ends in it; phrases already said keep their recording (``cache``)."""
    import numpy as np

    cache.mkdir(parents=True, exist_ok=True)
    voice = VOICES.get(language, '') if engine == 'kokoro' else engine
    # (A phrase said again when the narrator changes how it says it, not only when its words change.)
    voice += '|' + hashlib.sha256((GENERATOR / 'speak.js').read_bytes()).hexdigest()[:8]
    # (The voice of Spain says the names in Spanish, and each sentence whole: said clause by clause it spoke in bursts.)
    spain = language == 'es-ES'
    if spain:
        texts = [spain_spoken(text) for text in texts]
    phrases_of = lambda text: phrases(text, clauses=False if spain else None)  # noqa: E731
    phrase_path = lambda phrase: cache / f"{hashlib.sha256(f'{voice}|{language}|{phrase}'.encode()).hexdigest()[:20]}.wav"  # noqa: E731
    wanted = {phrase: phrase_path(phrase) for text in texts for phrase, _pause in phrases_of(text)}
    terms = {}
    if language != 'en' and references:
        for text, reference in zip(texts, references):
            for phrase, _pause in phrases_of(text):
                terms[phrase] = english_terms(phrase, reference)
    _synthesize([(language, phrase, path) for phrase, path in wanted.items() if not path.is_file()], engine, terms)
    result = []
    for text in texts:
        pieces, timing, position = [], [], 0.0
        for phrase, pause in phrases_of(text):
            audio = _trim(_read_wav(wanted[phrase]))
            timing.append({'start': position, 'end': position + len(audio) / SAMPLE_RATE, 'text': phrase})
            pieces += [audio, np.zeros(int(pause * SAMPLE_RATE), dtype='float32')]
            position += len(audio) / SAMPLE_RATE + pause
        line = np.concatenate(pieces[:-1]) if pieces else np.zeros(1, dtype='float32')
        target = cache / f"line-{hashlib.sha256(f'{voice}|{language}|{text}'.encode()).hexdigest()[:20]}.wav"
        _write_wav(target, line)
        result.append((target, timing))
    return result


def _trim(audio: Any, threshold: float = 0.006) -> Any:
    """The phrase without the silence the voice leaves before and after it (a little kept)."""
    import numpy as np

    loud = np.flatnonzero(np.abs(audio) > threshold)
    if not len(loud):
        return audio
    margin = int(0.04 * SAMPLE_RATE)
    return audio[max(0, loud[0] - margin): loud[-1] + margin]


def _write_wav(path: Path, audio: Any, channels: int = 1) -> None:
    import numpy as np

    data = (np.clip(audio, -1, 1) * 32767).astype('<i2')
    with wave.open(str(path), 'wb') as target:
        target.setnchannels(channels)
        target.setsampwidth(2)
        target.setframerate(SAMPLE_RATE)
        target.writeframes(data.tobytes())


# -- the music -------------------------------------------------------------------------------------------------------

# A calm progression in C (Cmaj9, Am9, Fmaj9, G6/9) as MIDI notes, six seconds a chord.
PROGRESSION = ((48, 55, 64, 67, 71, 74), (45, 52, 60, 64, 67, 71), (41, 48, 57, 60, 64, 67), (43, 50, 59, 62, 64, 69))
CHORD_SECONDS = 6.0


def _hz(note: float) -> float:
    return 440.0 * 2 ** ((note - 69) / 12)


def music(seconds: float, seed: int = 7) -> Any:
    """An ambient bed of its own making (no recording of anyone's): soft pads, a slow bass and a gentle arpeggio with
    an echo, stereo, as long as the video."""
    import numpy as np

    rng = np.random.default_rng(seed)
    total = int((seconds + 2) * SAMPLE_RATE)
    left, right = np.zeros(total, dtype='float32'), np.zeros(total, dtype='float32')
    fade = 1.6
    chords = int(math.ceil(seconds / CHORD_SECONDS)) + 1
    for index in range(chords):
        chord = PROGRESSION[index % len(PROGRESSION)]
        begin = max(0.0, index * CHORD_SECONDS - fade)
        end = min(total / SAMPLE_RATE, (index + 1) * CHORD_SECONDS + fade)
        start, stop = int(begin * SAMPLE_RATE), int(end * SAMPLE_RATE)
        t = np.arange(stop - start, dtype='float32') / SAMPLE_RATE
        length = end - begin
        envelope = np.minimum(1, np.minimum(t / fade, (length - t) / fade)).clip(0, 1) ** 1.5
        pad_l, pad_r = np.zeros_like(t), np.zeros_like(t)
        for note in chord[1:]:
            for cents, side in ((-7, 0.75), (0, 0.5), (7, 0.25)):
                frequency = _hz(note + cents / 100)
                wave_ = np.sin(2 * np.pi * frequency * t + rng.uniform(0, 2 * np.pi)) + 0.18 * np.sin(4 * np.pi * frequency * t)
                pad_l += wave_ * side
                pad_r += wave_ * (1 - side)
        tremolo = 0.85 + 0.15 * np.sin(2 * np.pi * 0.13 * (t + begin))
        bass = 0.9 * np.sin(2 * np.pi * _hz(chord[0] - 12) * t) * envelope
        left[start:stop] += (pad_l * 0.05 * tremolo + bass * 0.22) * envelope
        right[start:stop] += (pad_r * 0.05 * tremolo + bass * 0.22) * envelope
        # The arpeggio: a note every three quarters of a second, an octave up, each fading out.
        step = 0.75
        pattern = (1, 2, 3, 4, 3, 2, 5, 4)
        for beat in range(int(CHORD_SECONDS / step)):
            when = index * CHORD_SECONDS + beat * step
            if when >= seconds + 1:
                break
            note = chord[pattern[beat % len(pattern)] % len(chord)] + 12
            begin_pluck = int(when * SAMPLE_RATE)
            span = min(int(1.8 * SAMPLE_RATE), total - begin_pluck)
            if span <= 0:
                continue
            tt = np.arange(span, dtype='float32') / SAMPLE_RATE
            frequency = _hz(note)
            pluck = (np.sin(2 * np.pi * frequency * tt) + 0.3 * np.sin(4 * np.pi * frequency * tt)) * np.exp(-tt * 3.2)
            pluck *= np.minimum(1, tt / 0.008) * rng.uniform(0.07, 0.11)
            pan = 0.5 + 0.35 * math.sin(beat * 1.3 + index)
            left[begin_pluck:begin_pluck + span] += pluck * pan
            right[begin_pluck:begin_pluck + span] += pluck * (1 - pan)
    # An echo on each side (different times), for space.
    for channel, delay in ((left, 0.375), (right, 0.5)):
        lag = int(delay * SAMPLE_RATE)
        for position in range(lag, total, lag):
            channel[position:position + lag] += 0.32 * channel[position - lag:position - lag + min(lag, total - position)]
    stereo = np.stack([left, right])[:, :int(seconds * SAMPLE_RATE)]
    return stereo / max(1e-6, float(np.abs(stereo).max())) * 0.8


def _smooth(curve: Any, seconds: float) -> Any:
    """A gain curve that moves gently (both ways), so the music never jumps."""
    import numpy as np

    width = max(1, int(seconds * SAMPLE_RATE / 64))
    coarse = curve[::64]
    kernel = np.ones(width, dtype='float32') / width
    padded = np.pad(coarse, (width, width), mode='edge')
    soft = np.convolve(padded, kernel, mode='same')[width:-width]
    return np.repeat(soft, 64)[:len(curve)]


def soundtrack(timeline: dict[str, Any], lines: dict[str, Path], target: Path) -> None:
    """The narration at its times over the music, which comes up over the cards and between the lines and steps back
    while the narrator speaks; it fades in at the start and out at the end."""
    import numpy as np

    seconds = float(timeline['end']) + 0.5
    total = int(seconds * SAMPLE_RATE)
    voice = np.zeros(total, dtype='float32')
    speaking = np.zeros(total, dtype='float32')
    for item in timeline['narration']:
        path = lines.get(item['id'])
        if path is None:
            continue
        audio = _read_wav(path)
        start = int(float(item['t']) * SAMPLE_RATE)
        end = min(total, start + len(audio))
        voice[start:end] += audio[:end - start]
        speaking[start:end] = 1
    cards = np.zeros(total, dtype='float32')
    for pause in timeline.get('pauses') or []:
        start = int(float(pause['t']) * SAMPLE_RATE)
        cards[start:min(total, start + int(float(pause['seconds']) * SAMPLE_RATE))] = 1
    gain = np.full(total, MUSIC_IDLE_GAIN, dtype='float32')
    gain[cards > 0] = MUSIC_CARD_GAIN
    gain[speaking > 0] = MUSIC_UNDER_VOICE_GAIN
    gain = _smooth(gain, 0.9)
    edges = np.ones(total, dtype='float32')
    fade_in, fade_out = int(1.2 * SAMPLE_RATE), int(2.5 * SAMPLE_RATE)
    edges[:fade_in] = np.linspace(0, 1, fade_in)
    edges[-fade_out:] = np.linspace(1, 0, fade_out)
    bed = music(seconds, seed=int(hashlib.sha256(str(timeline.get('tour', '')).encode()).hexdigest(), 16) % 1000)[:, :total]
    mix = bed * gain * edges + voice * 0.95
    mix = np.tanh(mix * 1.1) / math.tanh(1.1)
    _write_wav(target, mix.T.reshape(-1), channels=2)


# -- subtitles -------------------------------------------------------------------------------------------------------

def _timestamp(seconds: float) -> str:
    hours, rest = divmod(max(0.0, seconds), 3600)
    minutes, rest = divmod(rest, 60)
    return f'{int(hours):02d}:{int(minutes):02d}:{rest:06.3f}'


def captions(timeline: dict[str, Any], lines: list[dict[str, Any]],
             timings: dict[str, dict[str, list[dict[str, Any]]]]) -> dict[str, str]:
    """The subtitles of a video in every language (WebVTT). A language the narrator speaks has a cue per sentence as
    said in it; the others share the time of each English line among its sentences by their length."""
    starts = {item['id']: float(item['t']) for item in timeline['narration']}
    result = {}
    for language in CAPTION_LANGUAGES:
        cues = []
        own = timings.get(language)
        for line in lines:
            start = starts.get(line['id'])
            if start is None:
                continue
            if own and own.get(line['id']):
                # (The clauses of a sentence, said apart, are one cue: a cue ends where a sentence does.)
                merged: list[list[Any]] = []
                for part in own[line['id']]:
                    if merged and merged[-1][2].endswith((',', ';', ':')):
                        merged[-1][1], merged[-1][2] = part['end'], f"{merged[-1][2]} {part['text']}"
                    else:
                        merged.append([part['start'], part['end'], part['text']])
                cues += [(start + a, start + b + 0.25, text) for a, b, text in merged]
                continue
            text = str((line.get('captions') or {}).get(language) or '').strip()
            reference = (timings.get('en') or {}).get(line['id']) or []
            if not text or not reference:
                continue
            sentences = [part for part in re.split(r'(?<=[.!?…])\s+', text) if part]
            begin, end = start + reference[0]['start'], start + reference[-1]['end'] + 0.25
            weights = [max(1, len(sentence)) for sentence in sentences]
            position = begin
            for sentence, weight in zip(sentences, weights):
                length = (end - begin) * weight / sum(weights)
                cues.append((position, position + length, sentence))
                position += length
        if cues:
            result[language] = 'WEBVTT\n\n' + '\n\n'.join(
                f'{index}\n{_timestamp(a)} --> {_timestamp(b)}\n{text}' for index, (a, b, text) in enumerate(cues, 1)) + '\n'
    return result


# -- the video -------------------------------------------------------------------------------------------------------

def encode_video(recording: Path, target: Path) -> float:
    """The frames of a recording at a steady FPS, without sound (every language shares it); returns its length."""
    timeline = json.loads((recording / 'timeline.json').read_text(encoding='utf-8'))
    frames = timeline['frames']
    listing = recording / 'frames.txt'
    with listing.open('w', encoding='utf-8') as handle:
        for index, frame in enumerate(frames):
            following = frames[index + 1]['t'] if index + 1 < len(frames) else float(timeline['end'])
            handle.write(f"file 'frames/{frame['file']}'\nduration {max(0.001, following - frame['t']):.4f}\n")
        handle.write(f"file 'frames/{frames[-1]['file']}'\n")
    first = float(frames[0]['t'])
    subprocess.run([
        ffmpeg_executable(), '-loglevel', 'error', '-y', '-f', 'concat', '-safe', '0', '-i', str(listing),
        # (The frames are JPEGs, of full range: the video is turned to the limited range of video, which the iPhone and
        # Safari need; a full-range video, yuvj420p, does not play there.)
        '-vf', f'tpad=start_duration={first:.3f}:start_mode=clone,fps={FPS},scale=in_range=pc:out_range=tv,format=yuv420p', '-an',
        '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '23', '-tune', 'animation', '-profile:v', 'high', '-color_range', 'tv',
        '-movflags', '+faststart', str(target),
    ], check=True, timeout=3600)
    return float(timeline['end'])


def mux(video: Path, soundtrack_wav: Path, target: Path) -> None:
    """The video of a recording with the soundtrack of a language (the picture copied, not encoded again)."""
    subprocess.run([ffmpeg_executable(), '-loglevel', 'error', '-y', '-i', str(video), '-i', str(soundtrack_wav),
                    '-map', '0:v', '-map', '1:a', '-c:v', 'copy', '-c:a', 'aac', '-b:a', '160k', '-shortest',
                    '-movflags', '+faststart', '-f', 'mp4', str(target)], check=True, timeout=900)


def poster(recording: Path, target: Path) -> None:
    """A still of the video for its player before it plays: the frame after the cover, when the tool shows."""
    timeline = json.loads((recording / 'timeline.json').read_text(encoding='utf-8'))
    after = next((float(p['t']) + float(p['seconds']) + 2 for p in timeline.get('pauses') or [] if p.get('kind') == 'cover'), 6.0)
    frame = next((f for f in timeline['frames'] if float(f['t']) >= after), timeline['frames'][-1])
    subprocess.run([ffmpeg_executable(), '-loglevel', 'error', '-y', '-i', str(recording / 'frames' / frame['file']),
                    '-vf', 'scale=1280:-2', '-q:v', '4', '-f', 'image2', str(target)], check=True, timeout=60)


def produce(tour: dict[str, Any], base_url: str, username: str, password: str, work: Path, output: Path,
            speech_cache: Path) -> dict[str, Any]:
    """Record the tour of a module once on the demo instance and write its video in every language the narrator
    speaks (each line given the time of its longest language), with its poster and its subtitles, into ``output``."""
    engine = speech_engine()
    languages = narration_languages(engine)
    lines = narration(tour['id'])
    spoken_lines: dict[str, dict[str, tuple[Path, list[dict[str, Any]]]]] = {}
    # The languages are said three at a time (each voice runs on the CPU, one model per process): the narration of a tour
    # of 9 minutes in six voices took longer than its recording.
    from concurrent.futures import ThreadPoolExecutor

    references = [line['text'] for line in lines]
    jobs = {}
    with ThreadPoolExecutor(max_workers=SPEECH_PROCESSES) as pool:
        for language in languages:
            # (Both Spanish voices say the Spanish text.)
            texts = [str((line.get('captions') or {}).get(language.split('-')[0]) or (line['text'] if language == 'en' else '')).strip()
                     for line in lines]
            if language != 'en' and not all(texts):
                continue  # a tour without this language in every line is narrated in the others
            jobs[language] = pool.submit(synthesize_lines, texts, language, speech_cache, engine, references)
    for language, job in jobs.items():
        for line, said in zip(lines, job.result()):
            spoken_lines.setdefault(language, {})[line['id']] = said
    durations = {line['id']: round(max(said[line['id']][1][-1]['end'] for said in spoken_lines.values()), 3) for line in lines}
    recording = work / tour['id']
    shutil.rmtree(recording, ignore_errors=True)
    _node('record', tour['id'], base_url, str(recording), timeout=TOUR_TIMEOUT_SECONDS, env={
        'DEMO_USERNAME': username, 'DEMO_PASSWORD': password, 'DEMO_NARRATION': json.dumps(durations),
        'DRIVETEST_ANALYZER_CHROMIUM': browser_executable() or ''})
    timeline = json.loads((recording / 'timeline.json').read_text(encoding='utf-8'))
    timeline['tour'] = tour['id']
    output.mkdir(parents=True, exist_ok=True)
    video = recording / 'video.mp4'
    seconds = encode_video(recording, video)
    written = []
    for language, said in spoken_lines.items():
        audio = recording / f'soundtrack-{language}.wav'
        soundtrack(timeline, {line_id: path for line_id, (path, _timing) in said.items()}, audio)
        mux(video, audio, output / f".{tour['id']}.{language}.mp4")
        written.append(f"{tour['id']}.{language}.mp4")
    poster(recording, output / f".{tour['id']}.jpg")
    written.append(f"{tour['id']}.jpg")
    tracks = captions(timeline, lines, {language: {line_id: timing for line_id, (_path, timing) in said.items()}
                                        for language, said in spoken_lines.items()})
    for language, text in tracks.items():
        (output / f".{tour['id']}.{language}.vtt").write_text(text, encoding='utf-8')
        written.append(f"{tour['id']}.{language}.vtt")
    # The new files replace the shown ones at once.
    for name in written:
        os.replace(output / f'.{name}', output / name)
    shutil.rmtree(recording, ignore_errors=True)
    return {'id': tour['id'], 'title': tour['title'], 'seconds': round(seconds, 1), 'audio': list(spoken_lines),
            'captions': list(tracks), 'engine': engine, 'generated_at': datetime.now().astimezone().isoformat(timespec='seconds')}


def _brief(text: str, limit: int = 1500) -> str:
    """An error as App Events keeps it: its last lines, where the exception says what failed, whole."""
    lines = [line for line in str(text or '').strip().splitlines() if line.strip()]
    kept: list[str] = []
    for line in reversed(lines):
        if sum(len(item) + 1 for item in kept) + len(line) > limit:
            break
        kept.insert(0, line)
    return '\n'.join(kept)


# -- the demo instance -----------------------------------------------------------------------------------------------

def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        return int(probe.getsockname()[1])


class DemoInstance:
    """The private demo instance of the recordings: seeded with fictitious data in a folder of its own, served on a
    free local port, and removed afterwards."""

    def __init__(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix='dta-demo-instance-'))
        self.password = secrets.token_urlsafe(18)
        self.port = _free_port()
        self.process: subprocess.Popen | None = None

    @property
    def url(self) -> str:
        return f'http://127.0.0.1:{self.port}'

    def __enter__(self) -> 'DemoInstance':
        # (A start that fails leaves nothing behind: its folder, of a few hundred MB, and its server go.)
        try:
            return self._start()
        except BaseException:
            self.__exit__(None, None, None)
            raise

    def _start(self) -> 'DemoInstance':
        command = [sys.executable, '-m', 'tools.demo_videos.demo_instance']
        environment = {**os.environ, 'PYTHONPATH': str(PROJECT_ROOT)}
        # (Seeded again from scratch once when it fails: a seed is a few minutes, a night without videos is not.)
        for attempt in (1, 2):
            try:
                subprocess.run([*command, 'seed', str(self.root), self.password], cwd=PROJECT_ROOT, check=True,
                               capture_output=True, timeout=1800, env=environment)
                break
            except subprocess.CalledProcessError:
                if attempt == 2:
                    raise
                shutil.rmtree(self.root, ignore_errors=True)
                self.root.mkdir(parents=True, exist_ok=True)
        self.process = subprocess.Popen([*command, 'serve', str(self.root), str(self.port)], cwd=PROJECT_ROOT, env=environment,
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + 300
        while time.monotonic() < deadline:
            try:
                with urllib.request.urlopen(f'{self.url}/healthz', timeout=5):
                    break
            except OSError:
                if self.process.poll() is not None:
                    raise RuntimeError('The demo instance stopped at its start.')
                time.sleep(1)
        else:
            raise RuntimeError('The demo instance did not start in 5 minutes.')
        return self

    def __exit__(self, *_exc: Any) -> None:
        if self.process is not None:
            self.process.terminate()
            try:
                self.process.wait(timeout=20)
            except subprocess.TimeoutExpired:
                self.process.kill()
        shutil.rmtree(self.root, ignore_errors=True)


# -- the generator ---------------------------------------------------------------------------------------------------

class DemoVideoGenerator:
    """Makes the demo videos into ``<data dir>/demo-videos/current``, one generation at a time."""

    def __init__(self, data_dir: Callable[[], Any], log: Callable[..., Any]) -> None:
        self.data_dir = data_dir
        self.log = log
        self.lock = threading.Lock()
        self.running = False
        self.progress = ''
        self.error = ''

    @property
    def root(self) -> Path:
        return Path(self.data_dir()) / 'demo-videos'

    @property
    def current(self) -> Path:
        return self.root / 'current'

    def manifest(self) -> dict[str, Any]:
        try:
            return json.loads((self.current / MANIFEST).read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return {'videos': {}}

    def file(self, name: str) -> Path | None:
        if not re.fullmatch(r'[a-z0-9-]+(\.[a-z]{2}(-[A-Z]{2})?)?\.(mp4|jpg|vtt)', name):
            return None
        path = self.current / name
        return path if path.is_file() else None

    def stale(self) -> list[str]:
        """The tours whose video is missing or shows another version of the tool."""
        shown = self.manifest().get('videos') or {}
        key = signature()
        return [tour['id'] for tour in tours()
                if (shown.get(tour['id']) or {}).get('key') != key or not (self.current / f"{tour['id']}.en.mp4").is_file()]

    def missing(self) -> list[str]:
        shown = self.manifest().get('videos') or {}
        return [tour['id'] for tour in tours() if tour['id'] not in shown or not (self.current / f"{tour['id']}.en.mp4").is_file()]

    def ensure(self, requested_by: str = 'system', *, ids: list[str] | None = None, reason: str = '', wait: bool = False) -> bool:
        """Make the videos of ``ids`` (those out of date when not given) in the background; True when a generation runs."""
        with self.lock:
            if self.running or unavailable():
                return self.running
            wanted = ids if ids is not None else self.stale()
            if not wanted:
                return False
            self.running = True
        if wait:
            self._generate(wanted, requested_by, reason)
        else:
            threading.Thread(target=job_times.bind(self._generate, requested_by), args=(wanted, requested_by, reason), name='demo-videos', daemon=True).start()
        return True

    def _generate(self, ids: list[str], requested_by: str, reason: str) -> None:
        # One generation at a time on the whole server: every process of the application may ask for one, and each
        # starts a demo instance and a browser; those that find the lock taken leave it to the one recording.
        import fcntl

        self.root.mkdir(parents=True, exist_ok=True)
        lock = open(self.root / '.generation.lock', 'w')
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            lock.close()
            with self.lock:
                self.running = False
            return
        try:
            self._generate_locked(ids, requested_by, reason)
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)
            lock.close()

    def _generate_locked(self, ids: list[str], requested_by: str, reason: str) -> None:
        started = time.monotonic()
        made, failed = [], {}
        key = signature()
        try:
            self.current.mkdir(parents=True, exist_ok=True)
            work = Path(tempfile.mkdtemp(prefix='.recording-', dir=self.root))
            by_id = {tour['id']: tour for tour in tours()}
            with DemoInstance() as instance:
                for tour_id in ids:
                    tour = by_id.get(tour_id)
                    if tour is None:
                        continue
                    self.progress = f"Recording {tour['title']} ({len(made) + len(failed) + 1} of {len(ids)})…"
                    try:
                        entry = produce(tour, instance.url, 'DEMO', instance.password, work, self.current, self.root / 'speech')
                        manifest = self.manifest()
                        manifest.setdefault('videos', {})[tour_id] = {**entry, 'key': key, 'accent': tour.get('accent', ''),
                                                                      'order': tour.get('order', 99)}
                        (self.current / MANIFEST).write_text(json.dumps(manifest, indent=2), encoding='utf-8')
                        made.append(tour_id)
                    except Exception as exc:  # noqa: BLE001 - the last video of the module stays; App Events tells why.
                        detail = getattr(exc, 'stderr', '') or ''
                        failed[tour_id] = _brief(detail.decode('utf-8', 'replace') if isinstance(detail, bytes) else str(detail)) or str(exc)
            shutil.rmtree(work, ignore_errors=True)
            self.error = '; '.join(f'{tour_id}: {error}' for tour_id, error in failed.items())
            self.log('system', 'generate_demo_videos' if not failed else 'generate_demo_videos_failed', json.dumps({
                'videos': made, 'failed': failed, 'seconds': round(time.monotonic() - started, 1), 'requested_by': requested_by,
                'reason': reason, 'voice': speech_engine()}, ensure_ascii=False))
        except Exception as exc:  # noqa: BLE001 - the landing page keeps the last videos.
            detail = getattr(exc, 'stderr', b'') or b''
            self.error = _brief(detail.decode('utf-8', 'replace') if isinstance(detail, bytes) else str(detail)) or str(exc)
            self.log('system', 'generate_demo_videos_failed', json.dumps({
                'videos': made, 'error': self.error, 'requested_by': requested_by, 'reason': reason}, ensure_ascii=False))
        finally:
            self.progress = ''
            with self.lock:
                self.running = False

    def status(self) -> dict[str, Any]:
        videos = self.manifest().get('videos') or {}
        return {'running': self.running, 'progress': self.progress, 'error': self.error, 'unavailable': unavailable(),
                'videos': len(videos), 'generated_at': max((v.get('generated_at', '') for v in videos.values()), default='')}


# -- the application -------------------------------------------------------------------------------------------------

_GENERATOR: DemoVideoGenerator | None = None


def demo_instance() -> bool:
    """True in the demo instance itself, which never makes videos (nor runs the schedules of the server)."""
    return os.environ.get('DTA_DEMO_INSTANCE') == '1'


def automatic() -> bool:
    """Whether the server makes the videos on its own (at start when one is missing, and at night): only the Docker
    image of a deployment says so (DTA_DEMO_VIDEOS_AUTO=1), never a development copy, a mirror, a load-test stack or the
    demo instance itself, where Regenerate Demo Videos makes them on demand."""
    if demo_instance() or os.environ.get('DTA_NO_IDLE_WORK') == '1' or os.environ.get('DRIVETEST_ANALYZER_MIRROR_OF'):
        return False
    return os.environ.get('DTA_DEMO_VIDEOS_AUTO') == '1'


def keep_up_to_date(core: Any) -> threading.Thread | None:
    """Once the application is open: the videos missing now, and every night those the tool changed since (each
    process of the server checks; the lock of the generation lets one of them record)."""
    if not GENERATE_AT_STARTUP or _GENERATOR is None or not automatic():
        return None

    def loop() -> None:
        try:
            if (missing := _GENERATOR.missing()) and not unavailable():
                _GENERATOR.ensure('system', ids=missing, reason=f"missing at startup: {', '.join(missing)}")
        except Exception as exc:  # noqa: BLE001 - App Events tells why; the landing page keeps the last videos.
            core.repository.try_add_log('system', 'generate_demo_videos_failed', json.dumps({'error': str(exc), 'reason': 'startup'}))
        while True:
            time.sleep(1800)
            try:
                if datetime.now().hour in NIGHT_HOURS and not _GENERATOR.running and not unavailable() and (stale := _GENERATOR.stale()):
                    _GENERATOR.ensure('system', ids=stale, reason='the tool changed (night update)')
            except Exception as exc:  # noqa: BLE001
                core.repository.try_add_log('system', 'generate_demo_videos_failed', json.dumps({'error': str(exc), 'reason': 'night update'}))

    thread = threading.Thread(target=loop, name='demo-videos-schedule', daemon=True)
    thread.start()
    return thread


def video_list() -> dict[str, Any]:
    """The videos the landing page offers: by module, the languages of their narration and subtitles."""
    if _GENERATOR is None:
        return {'videos': {}}
    from src.modules.core import landing

    # (The full demo plays the modules in the order of the landing page: one order for both.)
    module_order = {module['presentation']: position for position, module in enumerate(landing.MODULES)}
    videos = {}
    for tour_id, entry in (_GENERATOR.manifest().get('videos') or {}).items():
        ranks = list(AUDIO_LABELS)
        audio = sorted((language for language in entry.get('audio') or [] if _GENERATOR.file(f'{tour_id}.{language}.mp4')),
                       key=lambda language: ranks.index(language) if language in ranks else len(ranks))
        if not audio:
            continue
        version = str(entry.get('key', ''))[:10]

        # (Each file's address changes with the file itself, not only with the recording: a video encoded again, as
        # those turned into the range the iPhone plays, is not taken from what a browser kept of the one before.)
        def src(name: str) -> str:
            path = _GENERATOR.file(name)
            stamp = f'{int(path.stat().st_mtime):x}' if path else ''
            return f'/demo-videos/files/{name}?v={version}{stamp}'

        videos[tour_id] = {
            'title': entry.get('title', ''), 'seconds': entry.get('seconds', 0), 'generated_at': entry.get('generated_at', ''),
            'order': module_order.get(tour_id, 100 + float(entry.get('order', 99))), 'accent': entry.get('accent', ''),
            'poster': src(f'{tour_id}.jpg'),
            'audio': [{'lang': language, 'label': AUDIO_LABELS.get(language, language),
                       'src': src(f'{tour_id}.{language}.mp4')} for language in audio],
            'captions': [{'lang': language, 'label': CAPTION_LANGUAGES.get(language, language),
                          'src': src(f'{tour_id}.{language}.vtt')}
                         for language in entry.get('captions') or [] if _GENERATOR.file(f'{tour_id}.{language}.vtt')],
        }
    return {'videos': videos, 'updating': _GENERATOR.running}


def install_demo_video_routes(core: Any) -> None:
    from fastapi import Depends, HTTPException
    from fastapi.responses import FileResponse, RedirectResponse

    global _GENERATOR
    _GENERATOR = generator = DemoVideoGenerator(lambda: core.settings.data_dir, lambda *event: core.repository.try_add_log(*event))
    app = core.app

    @app.get('/api/demo-videos')
    def demo_videos_list():
        from fastapi.responses import JSONResponse

        # (Never kept by the browser: a video recorded since shows at the next visit.)
        return JSONResponse(video_list(), headers={'Cache-Control': 'no-store'})

    @app.get('/demo-videos/files/{name}')
    def demo_video_file(name: str):
        path = generator.file(name)
        if path is None:
            raise HTTPException(status_code=404, detail='Demo video not found.')
        media = {'.mp4': 'video/mp4', '.jpg': 'image/jpeg', '.vtt': 'text/vtt; charset=utf-8'}[path.suffix]
        # (FileResponse answers the ranges the players ask for, so a video can be sought.)
        return FileResponse(path, media_type=media, headers={'Cache-Control': 'public, max-age=3600'})

    @app.get('/api/demo-videos/status')
    def demo_videos_status(user=Depends(core.super_admin_user)) -> dict[str, Any]:
        return generator.status()

    @app.post('/super-admin/demo-videos/regenerate')
    def regenerate_demo_videos(user=Depends(core.super_admin_user)):
        # Every video recorded again now, whatever changed (one generation at a time).
        already_running = generator.running
        ids = [tour['id'] for tour in tours()] if not unavailable() else []
        started = generator.ensure(user.username, ids=ids, reason='regenerated on demand') if ids else False
        core.repository.try_add_log(user.username, 'regenerate_demo_videos', json.dumps({
            'started': started and not already_running, 'already_running': already_running, 'videos': ids,
            'unavailable': unavailable()}, ensure_ascii=False))
        return RedirectResponse('/super-admin#presentations', status_code=303)


def demo_video_settings() -> dict[str, Any]:
    """What the Presentations panel of Super Admin shows of the demo videos."""
    return _GENERATOR.status() if _GENERATOR else {}
