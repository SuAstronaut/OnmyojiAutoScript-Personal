"""Exact demonstrated SP/SR portraits and their independent on-field badges."""

import cv2
from tasks.AccountStarter import vision


def card(image, kind):
    keys = ['team_' + kind + '_core']
    if kind == 'sp':
        keys.append('team_sp_available')
    if kind == 'sr':
        keys.append('team_sr_selected')
    hits = [hit for key in keys if (hit := vision.match(image, key)) is not None]
    hit = max(hits, key=lambda item: item['score']) if hits else None
    if hit is None:
        return None
    x, y, w, h = hit['rect']
    # The crossed swords are above this portrait, never an adjacent card.
    left = max(0, x + 8)
    top = max(0, y - 46)
    crop = image[top : y - 8, left : min(1280, x + 53)]
    badge = vision.template('team_on_field')
    selected = False
    if crop.shape[0] >= badge.shape[0] and crop.shape[1] >= badge.shape[1]:
        _, score, _, _ = cv2.minMaxLoc(cv2.matchTemplate(crop, badge, cv2.TM_CCOEFF_NORMED))
        selected = score >= 0.93
    return {**hit, 'selected': selected}


def borrowed(image):
    return all(vision.match(image, k) is not None for k in ('borrow_page', 'borrow_slot_sp', 'borrow_using'))
