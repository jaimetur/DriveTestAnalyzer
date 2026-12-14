"""The section cache of the reports (generated sections, composed documents, previews and chart pictures) in front of
its folder: Redis first, then the folder, else made, each answer counted (ticket #244, phase 6)."""
import json
import os
import shutil
import time

import pytest

from src.modules.core import cache_stats, code_signature, shared_cache
from src.modules.reporting import bundle_report_templates, chart_pictures


@pytest.fixture
def fake_redis(monkeypatch):
    """A Redis kept in a dict: the functions of shared_cache the cache uses, answering from it."""
    store: dict[str, bytes] = {}

    def set_bytes(key, value, ttl_seconds):
        if len(value) > shared_cache.MAX_BYTES:
            return False
        store[key] = bytes(value)
        return True

    def set_json(key, value, ttl_seconds):
        store[key] = json.dumps(value, default=str).encode('utf-8')
        return True

    def delete(*keys):
        for key in keys:
            store.pop(key, None)
        return True

    monkeypatch.setattr(shared_cache, 'configured', lambda: True)
    monkeypatch.setattr(shared_cache, 'available', lambda: True)
    monkeypatch.setattr(shared_cache, 'get_bytes', lambda key: store.get(key))
    monkeypatch.setattr(shared_cache, 'set_bytes', set_bytes)
    monkeypatch.setattr(shared_cache, 'get_json', lambda key: json.loads(store[key]) if key in store else None)
    monkeypatch.setattr(shared_cache, 'set_json', set_json)
    monkeypatch.setattr(shared_cache, 'delete', delete)
    # (The counts of the caches go to Redis in the background: none here, and its pause after a failure left as it was.)
    monkeypatch.setattr(shared_cache, '_unavailable_until', shared_cache._unavailable_until)  # noqa: SLF001
    cache_stats.reset()
    yield store
    cache_stats.reset()


def _counts(monkeypatch, kind):
    """The answers of the cache ``kind`` counted by this process: from Redis, from the folder, worked out, time saved."""
    monkeypatch.setattr(shared_cache, 'available', lambda: False)
    counts = cache_stats._read(5)[0].get(kind)  # noqa: SLF001
    if counts is None:
        return None
    return (int(counts[cache_stats.REDIS]), int(counts[cache_stats.DISK]), int(counts[cache_stats.WORKED_OUT]),
            round(counts[cache_stats.SAVED_MS]))


def _signature():
    with code_signature.recording() as recorded:
        bundle_report_templates.report_title({'title': 'Weekly'}, 'Weekly')
    return recorded.signature()


def test_a_generated_section_comes_from_redis_when_its_folder_lost_it(tmp_path, fake_redis, monkeypatch):
    deck = bundle_report_templates.SectionDeck('scoring', '', ['line'], decks=[('charts', b'deck')], order=['charts'])
    bundle_report_templates._store_section(tmp_path, 'key', deck, _signature(), 1500)
    name = bundle_report_templates._redis_name(tmp_path, 'section', 'key')
    # In Redis, the same bytes the folder holds (never pickled) and the time it took to generate.
    assert fake_redis[f'{name}:deck-0.pptx'] == (tmp_path / 'key' / 'deck-0.pptx').read_bytes() == b'deck'
    assert json.loads(fake_redis[name])['ms'] == 1500
    shutil.rmtree(tmp_path / 'key')
    cached = bundle_report_templates._cached_section(tmp_path, 'key')
    assert cached.decks == [('charts', b'deck')] and cached.lines == ['line'] and cached.generated_at == deck.generated_at
    # The folder gets it back, as it was written.
    assert json.loads((tmp_path / 'key' / 'section.json').read_text(encoding='utf-8'))['generated_at'] == deck.generated_at
    assert (tmp_path / 'key' / 'deck-0.pptx').read_bytes() == b'deck'
    # Redis lost it: from the folder, put in Redis again.
    fake_redis.clear()
    assert bundle_report_templates._cached_section(tmp_path, 'key').decks == [('charts', b'deck')]
    assert fake_redis[f'{name}:deck-0.pptx'] == b'deck'
    assert _counts(monkeypatch, bundle_report_templates.SECTION_CACHE_KIND) == (1, 1, 0, 1500)


def test_a_file_larger_than_redis_takes_stays_in_the_folder_only(tmp_path, fake_redis, monkeypatch):
    monkeypatch.setattr(shared_cache, 'MAX_BYTES', 4)
    deck = bundle_report_templates.SectionDeck('scoring', '', [], decks=[('charts', b'large deck')], order=['charts'])
    bundle_report_templates._store_section(tmp_path, 'key', deck, _signature(), 2500)
    name = bundle_report_templates._redis_name(tmp_path, 'section', 'key')
    assert [key for key in fake_redis if key.startswith(name)] == [name] and json.loads(fake_redis[name])['whole'] is False
    # From the folder, with the time it saves.
    assert bundle_report_templates._cached_section(tmp_path, 'key').decks == [('charts', b'large deck')]
    assert _counts(monkeypatch, bundle_report_templates.SECTION_CACHE_KIND) == (0, 1, 0, 2500)


def test_documents_previews_and_chart_pictures_come_from_redis_and_are_forgotten_with_their_folder(tmp_path, fake_redis,
                                                                                                    monkeypatch):
    signature = _signature()
    outline = [{'title': 'Scoring'}]
    bundle_report_templates._store_document(tmp_path, 'doc', b'pptx', outline, outline, [], code=signature, milliseconds=2000)
    bundle_report_templates._store_document(tmp_path, 'doc', b'pptx', outline, outline, [], b'docx', [{'page': 1}],
                                            word_code=signature, milliseconds=2000, word_milliseconds=9000)
    bundle_report_templates.store_preview(tmp_path, 'doc', 'pptx', b'pdf', [b'page-0', b'page-1'], 3000)
    drawn = []

    def add(content, progress):
        drawn.append(content)
        return content + b'-pictures', 2, 2

    monkeypatch.setattr(chart_pictures, 'add_chart_pictures', add)
    progress, warnings = (lambda percent, message: None), []
    assert bundle_report_templates._with_chart_pictures(b'pptx', tmp_path, 'doc', False, progress, warnings) == b'pptx-pictures'
    folder = bundle_report_templates.document_folder(tmp_path, 'doc')
    shutil.rmtree(folder)
    document = bundle_report_templates._cached_document(tmp_path, 'doc')
    assert (document['powerpoint'], document['word'], document['word_navigation'], document['outline']) == \
        (b'pptx', b'docx', [{'page': 1}], outline)
    assert (document['source'], document['milliseconds'], document['word_milliseconds']) == ('redis', 2000, 9000)
    assert bundle_report_templates.cached_preview(tmp_path, 'doc', 'pptx') == (b'pdf', [b'page-0', b'page-1'])
    assert bundle_report_templates._with_chart_pictures(b'pptx', tmp_path, 'doc', True, progress, warnings) == b'pptx-pictures'
    assert drawn == [b'pptx'] and not warnings
    # The folder of the document gets everything back.
    assert sorted(path.name for path in folder.iterdir()) == [
        'document-chart-pictures.pptx', 'document.docx', 'document.json', 'document.pptx',
        'preview-pptx-0.png', 'preview-pptx-1.png', 'preview-pptx.pdf']
    assert bundle_report_templates._cached_document(tmp_path, 'doc')['word'] == b'docx'
    assert _counts(monkeypatch, bundle_report_templates.DOCUMENT_CACHE_KIND) == (2, 0, 0, 4000)
    assert _counts(monkeypatch, bundle_report_templates.PREVIEW_CACHE_KIND) == (1, 0, 0, 3000)
    redis_pictures = _counts(monkeypatch, bundle_report_templates.CHART_PICTURES_CACHE_KIND)
    assert redis_pictures[:3] == (1, 0, 1) and redis_pictures[3] >= 0
    # A document unused for DOCUMENT_CACHE_DAYS is deleted with what Redis keeps of it.
    monkeypatch.setattr(shared_cache, 'available', lambda: True)
    old = time.time() - (bundle_report_templates.DOCUMENT_CACHE_DAYS + 1) * 24 * 3600
    os.utime(folder / 'document.json', (old, old))
    bundle_report_templates.forget_old_sections(tmp_path)
    assert not folder.exists() and not fake_redis


def test_without_redis_the_section_cache_writes_and_reads_its_folder_as_before(tmp_path, monkeypatch):
    monkeypatch.delenv(shared_cache.REDIS_URL_ENV, raising=False)
    asked = []
    monkeypatch.setattr(shared_cache, 'client', lambda: asked.append('client'))
    cache_stats.reset()
    signature = _signature()
    deck = bundle_report_templates.SectionDeck('scoring', '', ['line'], decks=[('charts', b'deck'), ('maps', b'map')],
                                               order=['charts', 'maps'])
    bundle_report_templates._store_section(tmp_path, 'key', deck, signature, 1500)
    assert sorted(path.name for path in (tmp_path / 'key').iterdir()) == ['deck-0.pptx', 'deck-1.pptx', 'section.json']
    # The description as it has always been written.
    assert (tmp_path / 'key' / 'section.json').read_text(encoding='utf-8') == json.dumps({
        'key': 'scoring', 'lines': ['line'], 'order': ['charts', 'maps'], 'item_titles': {},
        'decks': [{'item': 'charts', 'file': 'deck-0.pptx'}, {'item': 'maps', 'file': 'deck-1.pptx'}],
        'generated_at': deck.generated_at, 'code': signature})
    assert bundle_report_templates._cached_section(tmp_path, 'key').decks == [('charts', b'deck'), ('maps', b'map')]
    outline = [{'title': 'Scoring'}]
    bundle_report_templates._store_document(tmp_path, 'doc', b'pptx', outline, outline, [], code=signature, milliseconds=2000)
    bundle_report_templates._store_document(tmp_path, 'doc', b'pptx', outline, outline, [], b'docx', [{'page': 1}],
                                            word_code=signature)
    bundle_report_templates.store_preview(tmp_path, 'doc', 'docx', b'pdf', [b'page-0'], 3000)
    folder = bundle_report_templates.document_folder(tmp_path, 'doc')
    assert sorted(path.name for path in folder.iterdir()) == [
        'document.docx', 'document.json', 'document.pptx', 'preview-docx-0.png', 'preview-docx.pdf']
    assert set(json.loads((folder / 'document.json').read_text(encoding='utf-8'))) == {
        'outline', 'navigation', 'covers', 'generated_at', 'code', 'word_navigation', 'word_code'}
    document = bundle_report_templates._cached_document(tmp_path, 'doc')
    assert (document['powerpoint'], document['word'], document['source'], document['milliseconds']) == (b'pptx', b'docx', 'disk', 0)
    assert bundle_report_templates.cached_preview(tmp_path, 'doc', 'docx') == (b'pdf', [b'page-0'])
    # Nothing to give it back: generated again.
    shutil.rmtree(tmp_path / 'key')
    assert bundle_report_templates._cached_section(tmp_path, 'key') is None
    assert not asked
    # Each answer of the folder counted (the time it saves is not known without Redis).
    for kind in (bundle_report_templates.SECTION_CACHE_KIND, bundle_report_templates.DOCUMENT_CACHE_KIND,
                 bundle_report_templates.PREVIEW_CACHE_KIND):
        assert _counts(monkeypatch, kind) == (0, 1, 0, 0)
    cache_stats.reset()
