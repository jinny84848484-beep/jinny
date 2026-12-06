"""Synthetic ledger fixture factories for offline tests."""
import json
from pathlib import Path

B = '2026-11-07-extra-01'


def load_pre_prune_ledger():
    """Read a fresh value, so mutations cannot leak into a later test."""
    path = Path(__file__).parent / 'fixtures' / 'additional_ledger_before_prune.json'
    return json.loads(path.read_text(encoding='utf-8'))
