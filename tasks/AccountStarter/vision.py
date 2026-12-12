"""Starter-specific positive anchors; old story recognition stays in Plotline."""

import json
import re
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).parent


@lru_cache(maxsize=1)
def resources():
    return json.loads((ROOT / 'resources.json').read_text(encoding='utf8'))


@lru_cache(maxsize=None)
def template(name):
    spec = resources()[name]
    path = ROOT / 'res' / spec['file']
    raw = cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), 1)
    if raw is None or raw.shape[:2] != tuple(reversed(spec['roi'][2:])):
        raise ValueError(f'起号图片缺失或尺寸错误 {name}')
    return cv2.cvtColor(raw, cv2.COLOR_BGR2RGB)


def _colors_match(crop, needle, tolerance=20):
    # cv2.mean handles strided ROIs without two float32 buffers per match.
    return max(abs(a - b) for a, b in zip(cv2.mean(crop), cv2.mean(needle))) <= tolerance


def _match_one(image, name):
    if image is None or image.shape != (720, 1280, 3):
        return None
    spec = resources()[name]
    x, y, w, h = spec['search']
    needle = template(name)
    score_map = cv2.matchTemplate(image[y : y + h, x : x + w], needle, cv2.TM_CCOEFF_NORMED)
    _, score, _, (dx, dy) = cv2.minMaxLoc(score_map)
    if not np.isfinite(score) or score < spec['threshold']:
        return None
    th, tw = needle.shape[:2]
    crop = image[y + dy : y + dy + th, x + dx : x + dx + tw]
    # NCC alone accepts a uniformly dimmed background behind a modal. Require
    # the independently observed foreground brightness/color to remain valid.
    # The limit is per-template (resources.json "mean_error"), default 20.
    # "初入平安京" 标题在新号上会因整体亮度略暗而 NCC 仍≈1.0 却被拒，
    # 该锚点放宽到 35；其它模板保持默认，避免削弱防弹窗误判。
    if not _colors_match(crop, needle, spec.get('mean_error', 20)):
        return None
    return {
        'score': float(score),
        'xy': (x + dx + tw // 2, y + dy + th // 2),
        'rect': (x + dx, y + dy, tw, th),
    }


@lru_cache(maxsize=1)
def claim_motion_templates():
    variants = []
    for name in ('claim_daruma', 'claim_daruma_blink'):
        needle = template(name)
        h, w = needle.shape[:2]
        for angle in sorted(range(-21, 22, 3), key=abs):
            for scale in (1.0, 0.95, 1.05):
                if angle == 0 and scale == 1.0:
                    continue  # Already checked both static templates.
                matrix = cv2.getRotationMatrix2D((w / 2, h / 2), angle, scale)
                variants.append(cv2.warpAffine(needle, matrix, (w, h), borderMode=cv2.BORDER_REPLICATE))
    return variants


def _claim_motion_match(image):
    if image is None or image.shape[:2] != (720, 1280):
        return None
    # Wobbling reward buttons are valid only on the unobscured achievement page.
    if not all(_match_one(image, k) is not None for k in ('achievement_title', 'achievement_back')):
        return None
    spec = resources()['claim_daruma']
    x, y, w, h = spec['search']
    search = image[y : y + h, x : x + w]
    best = None
    for needle in claim_motion_templates():
        _, score, _, (dx, dy) = cv2.minMaxLoc(cv2.matchTemplate(search, needle, cv2.TM_CCOEFF_NORMED))
        if not np.isfinite(score) or score < spec['threshold']:
            continue
        th, tw = needle.shape[:2]
        crop = search[dy : dy + th, dx : dx + tw]
        if not _colors_match(crop, needle):
            continue
        if best is None or score > best['score']:
            best = {
                'score': float(score),
                'xy': (x + dx + tw // 2, y + dy + th // 2),
                'rect': (x + dx, y + dy, tw, th),
            }
            if score >= 0.995:
                return best  # Near-exact animated variant.
    return best


def match(image, name):
    hit = _match_one(image, name)
    if hit is None and name == 'claim_daruma':
        hit = _match_one(image, 'claim_daruma_blink')
        if hit is None:
            hit = _claim_motion_match(image)
    return hit


def page(image, name):
    if name == 'book':
        return match(image, 'book_title') is not None and any(
            match(image, k) is not None for k in ('book_side', 'book_side_selected')
        )
    if name == 'wish_picker':
        return match(image, 'wish_picker_side') is not None and any(
            match(image, k) is not None for k in ('wish_picker_all', 'wish_picker_all_selected')
        )
    anchors = {
        'book': ('book_title', 'book_side'),
        'achievement': ('achievement_title', 'achievement_back'),
        'level_gate': ('level_title', 'level_body'),
        'pack': ('pack_title', 'pack_price', 'pack_icon', 'shop_sundry', 'shop_novice'),
        'guild_info': ('guild_info_columns', 'guild_info_declaration'),
        'wish_list': ('wish_list_tab', 'wish_publish_button'),
        'wish_picker': ('wish_picker_all', 'wish_picker_side'),
        'wish_quantity': ('wish_quantity_title', 'wish_quantity_minus'),
    }
    return all(match(image, key) is not None for key in anchors[name])


def clean(text):
    return re.sub(r'\s+', '', str(text))


def unique_integer(text):
    value = clean(text)
    return int(value) if re.fullmatch(r'\d{1,8}', value) else None
