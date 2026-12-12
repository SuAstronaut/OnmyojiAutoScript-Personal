"""Frame checks, verified clicks and bounded navigation recovery."""

import hashlib
import re
import time
from pathlib import Path

import numpy as np
from module.atom.click import RuleClick
from module.base.utils import save_image
from module.exception import GameStuckError, RequestHumanTakeover
from module.logger import logger
from module.ocr.models import get_ocr_model
from tasks.AccountStarter import vision
from tasks.AccountStarter.input import inset
from tasks.Component.SwitchAccount.assets import SwitchAccountAssets
from tasks.GameUi.assets import GameUiAssets


class StarterScreen:
    def _evidence(self, label):
        stamp = time.time_ns()
        key = hashlib.sha256(self.config.config_name.encode('utf8')).hexdigest()[:16]
        path = Path('log/account_starter') / key / f'{stamp}_{label}.png'
        path.parent.mkdir(parents=True, exist_ok=True)
        save_image(self.device.image, str(path))
        return str(path)

    def _fail(self, text):
        try:
            evidence = self._evidence('needs_review')
        except OSError as error:
            logger.exception('一键起号现场保存失败，保留原始停止原因')
            raise RequestHumanTakeover(f'一键起号：{text}；现场保存失败：{error}') from error
        raise RequestHumanTakeover(f'一键起号：{text}；现场：{evidence}')

    def _retry_navigation(self, stage, reason):
        # Persist before yielding to Script's native Restart. Neither a new
        # worker nor a successful login resets this stage's recovery budget.
        progress = getattr(self, 'progress', None)
        if progress is None:
            self._fail(reason + '；当前角色尚未绑定，不自动重放')
        evidence = self._evidence(stage + '_before_native_restart')
        recovery = progress.data.setdefault('navigation_recovery', {})
        old = recovery.get(stage, {}).get('restarts', 0)
        progress.data['events'].append(
            {
                'kind': 'navigation_failure',
                'stage': stage,
                'reason': reason,
                'screenshot': evidence,
                'restarts_used': old,
            }
        )
        if old >= 2:
            progress.save()
            self._fail(reason + '；同一步原生重启两次仍未恢复')
        recovery[stage] = {'restarts': old + 1, 'reason': reason, 'screenshot': evidence}
        progress.save()
        raise GameStuckError(reason + f'；保留进度，交原生重启({old + 1}/2)')

    def _clear_navigation_recovery(self, stage):
        progress = getattr(self, 'progress', None)
        if progress is not None and stage in progress.data.get('navigation_recovery', {}):
            del progress.data['navigation_recovery'][stage]
            progress.save()

    def _two(self, predicate, pause=0.25):
        if not predicate():
            return False
        time.sleep(pause)
        self.screenshot()
        return bool(predicate())

    def _wait(self, predicate, seconds=12):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            self.screenshot()
            if self._two(predicate):
                return True
            time.sleep(0.2)
        return False

    def _words(self, roi=(0, 0, 1280, 720)):
        x, y, w, h = roi
        image = self.device.image
        crop = image[y : y + h, x : x + w]
        # Several predicates read the same menu or guide text on one frame.
        # Keep no results beyond that frame, even with recycled capture buffers.
        if getattr(self, '_ocr_frame', None) is not image:
            self._ocr_frame = image
            self._ocr_regions = {}
        cached = self._ocr_regions.get(roi)
        if cached is not None and np.array_equal(crop, cached[0]):
            _, rows, self._ocr_click_rects = cached
            return rows
        result = get_ocr_model('ch').detect_and_ocr(crop)
        rows = []
        self._ocr_click_rects = {}
        for item in result:
            if item.score < 0.75:
                continue
            box = item.box
            cx = round(sum(float(p[0]) for p in box) / 4) + x
            cy = round(sum(float(p[1]) for p in box) / 4) + y
            word = vision.clean(item.ocr_text)
            left = int(min(float(p[0]) for p in box)) + x
            top = int(min(float(p[1]) for p in box)) + y
            width = max(2, int(max(float(p[0]) for p in box)) + x - left)
            height = max(2, int(max(float(p[1]) for p in box)) + y - top)
            self._ocr_click_rects[(word, (cx, cy))] = inset((left, top, width, height))
            rows.append((word, (cx, cy)))
        self._ocr_regions[roi] = (crop.copy(), rows, self._ocr_click_rects)
        return rows

    def _word(self, pattern, roi=(0, 0, 1280, 720)):
        found = [(s, p) for s, p in self._words(roi) if re.fullmatch(pattern, s)]
        return found[0] if len(found) == 1 else None

    def _click_word(self, pattern, roi=(0, 0, 1280, 720), required=True):
        first = self._word(pattern, roi)
        if first is None:
            if required:
                self._fail(f'未唯一识别按钮：{pattern}')
            return False
        self.screenshot()
        second = self._word(pattern, roi)
        if (
            second is None
            or second[0] != first[0]
            or abs(first[1][0] - second[1][0]) + abs(first[1][1] - second[1][1]) > 12
        ):
            if required:
                self._fail(f'按钮新帧未稳定：{pattern}')
            return False
        self._click_area(self._ocr_click_rects[second], 'starter_ocr_' + second[0])
        time.sleep(0.4)
        self.screenshot()
        return True

    def _template_click(self, name, hit=None):
        # A caller may pass an already-confirmed hit (e.g. the pulsing daruma,
        # sampled with retries by _claim_achievement_view). Reuse it instead of
        # re-confirming with a stricter double-frame check that flickers on
        # animated buttons; static callers keep the original behaviour.
        if hit is None:
            stable = lambda: self._two(lambda: vision.match(self.device.image, name) is not None)
            confirmed = self._wait(stable, 4) if name == 'claim_daruma' else stable()
            if not confirmed:
                self._fail('未确认图片按钮：' + name)
            hit = vision.match(self.device.image, name)
        rect = inset(hit['rect'])
        if name == 'claim_daruma':
            # Its rectangular animation crop includes non-clickable corners.
            x, y, w, h = hit['rect']
            rect = (x + w // 3, y + h // 3, max(2, w // 3), max(2, h // 3))
        self._click_area(rect, 'starter_' + name)
        time.sleep(0.4)
        self.screenshot()

    def _click_area(self, rect, name):
        x, y, w, h = rect
        if w <= 0 or h <= 0 or x < 0 or y < 0 or x + w > 1280 or y + h > 720:
            self._fail('点击范围无效 ' + name)
        self.click(RuleClick(rect, rect, name=name))

    def _starter_exploration_map(self):
        return self.appear(GameUiAssets.I_CHECK_EXPLORATION, threshold=0.93) and self.appear(
            GameUiAssets.I_EXPLORATION_GOTO_SOUL_ZONE, threshold=0.93
        )

    def _courtyard(self):
        return (
            not self._starter_exploration_map()
            and self.appear(self.I_PAGE_MAIN)
            and not self._is_story_battle()
            and not self._xiaobai_intro_visible()
            and not self.is_in_settlement()
            and not self.appear(self.I_PAGE_CLICK_ANY2, threshold=0.93)
            and not self.appear(self.I_PAGE_CLICK_ANY3, threshold=0.93)
            and not self.appear(SwitchAccountAssets.I_SA_USER_CENTER_PROFILE, threshold=0.93)
            and not self.appear(GameUiAssets.I_CHECK_GUILD, threshold=0.93)
            and not (
                vision.match(self.device.image, 'guild_root_pray') is not None
                and vision.match(self.device.image, 'guild_root_info') is not None
            )
            and not any(
                vision.page(self.device.image, p)
                for p in (
                    'book',
                    'level_gate',
                    'achievement',
                    'guild_info',
                    'wish_list',
                    'wish_picker',
                    'wish_quantity',
                )
            )
            and not any(
                vision.match(self.device.image, p) is not None
                for p in (
                    'summon_hall',
                    'summon_pool',
                    'summon_activity',
                    'avatar_header',
                    'avatar_frame_header',
                )
            )
        )

    def _xiaobai_intro_visible(self):
        return all(
            vision.match(self.device.image, name) is not None
            for name in ('xiaobai_intro_title', 'xiaobai_intro_face')
        )

    def _dismiss_xiaobai_intro(self):
        if not self._xiaobai_intro_visible():
            return False
        self.screenshot()
        if not self._xiaobai_intro_visible():
            return True
        self._evidence('xiaobai_intro_before')
        # Full-screen character introduction, no underlying courtyard controls.
        # Only this exact two-anchor overlay authorizes a single continue tap.
        self._click_area((955, 590, 90, 45), 'starter_xiaobai_intro_continue')
        if not self._wait(lambda: not self._xiaobai_intro_visible(), 10):
            self._fail('小白人物介绍单击后未退出，未点击头像')
        self._evidence('xiaobai_intro_after')
        logger.info('小白人物介绍两新帧确认后单击退出，重新判定场景')
        return True

    def _back_from_known_page(self):
        # Used only after positive page/overlay ownership confirmation.
        self._click_area((25, 25, 30, 30), 'starter_verified_page_back')
        flower = lambda: self._word('花合战', (70, 0, 230, 90)) is not None
        # The first back from achievements leads to Flower Battle. Its title
        # appears after the page transition, not necessarily on the next frame.
        if not self._wait(lambda: self._courtyard() or flower(), 15):
            self._retry_navigation('known_page_return', '离开已确认页面后未确认庭院或花合战')
        if self._two(flower):
            self._click_area((25, 25, 30, 30), 'starter_flower_navigation_back')
        if not self._wait(self._courtyard, 15):
            self._retry_navigation('known_page_return', '离开已确认页面后未回庭院')
        self._clear_navigation_recovery('known_page_return')

    def _courtyard_name(self):
        pattern = r'[^\W_][\w·•.\-]{0,19}'
        # The gold arrows below/alongside the name can merge into a low-score
        # OCR line. Keep the full name width but trim that decoration vertically.
        return self._word(pattern, (105, 20, 220, 40)) or self._word(pattern, (120, 25, 210, 30))

    def _courtyard_name_candidates(self):
        # 昵称区域同一行还会有滚动公告、升级"新"标记、"加成"按钮等文字。
        # _word() 要求 ROI 内唯一命中，这里会被干扰项破坏，所以收集全部候选，
        # 由调用方用两帧交集挑出稳定昵称，不再依赖"唯一命中"或像素完全一致。
        pattern = r'[^\W_][\w·•.\-]{0,19}'
        noise = {'新', '加成', '公告', '系统', '世界', '队伍', '聊天', '好友', '阴阳寮', '庭院', '花合战'}
        rows = self._words((105, 20, 220, 40)) or self._words((120, 25, 210, 30))
        return {
            s
            for s, _ in rows
            if re.fullmatch(pattern, s) and s not in noise and len(s) <= 12 and not s.isdecimal()
        }
