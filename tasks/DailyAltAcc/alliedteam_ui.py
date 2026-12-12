"""Portable, ordered screen rules for the 1280x720 allied-team UI.

The JSON and PNGs can be imported without Python or desktop configuration.
Recognition never clicks; callers recheck a new frame after each action.
"""

import json
from pathlib import Path


FLOW = json.loads((Path(__file__).with_name('alliedteam_ui') / 'flow.json').read_text(encoding='utf-8'))


def detect_alliedteam_screen(present):
    """Return the first matching state; memoize rule checks within this frame only."""
    hits = {}

    def hit(name):
        if name not in hits:
            hits[name] = bool(present(name))
        return hits[name]

    for state in FLOW['states']:
        if (all(hit(name) for name in state.get('all', []))
                and (not state.get('any') or any(hit(name) for name in state['any']))
                and not any(hit(name) for name in state.get('none', []))):
            return state['id']
    return None
