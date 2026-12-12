"""Loaned party, on-field confirmation and preparation-only recovery."""

import time

from module.exception import GameStuckError
from module.logger import logger
from tasks.AccountStarter import team, vision
from tasks.GameUi.page import page_main


class StarterReborrowRequired(RuntimeError):
    """Raised only in preparation, before the start of combat."""


class StarterParty:
    def _enable_first_battle_shikigami_switch(self):
        if not self._two(lambda: team.borrowed(self.device.image)):
            return False
        super()._enable_first_battle_shikigami_switch()
        self._starter_borrow_verified = True
        evidence = {'screenshot': self._evidence('borrow_confirmed_current')}
        if self.progress is not None:
            self.progress.mark('borrowed_shikigami', **evidence)
            self.progress.data['events'].append({'kind': 'current_borrow_verified', **evidence})
            self.progress.save()
        else:
            self._starter_bootstrap_steps = {
                **getattr(self, '_starter_bootstrap_steps', {}),
                'borrowed_shikigami': evidence,
            }
        return True

    def _welcome_page(self):
        """初入平安京总页：标题模板或左侧菜单 OCR 任一确认即可。

        新号画面整体亮度略暗时 welcome_title 的结构匹配仍≈1.0，却可能被
        亮度校验拒掉；只用这一个锚点会让整个借用循环失去行动能力。此时用
        左侧菜单的特征词兜底，至少两个命中即认定还在总页。
        """
        if vision.match(self.device.image, 'welcome_title') is not None:
            return True
        words = {s for s, _ in self._words((20, 95, 170, 430))}
        return (
            sum(
                1
                for k in (
                    '签到奖励',
                    '缘初手札',
                    '召唤礼遇',
                    '百崽同行',
                    '百惠同行',
                    '成长锦囊',
                    '新手特权',
                    '攻略指南',
                    '福利合集',
                    '新手商店',
                )
                if k in words
            )
            >= 2
        )

    def handle_privileges_scene(self):
        # 未满7级（或进度尚未绑定）时完全沿用主线剧情的 handle_privileges_scene()。
        # 主线剧情这段本来就有低等级处理：level_low 为真时点黄色返回关闭页面。
        # 一键起号只在7级借用阶段才叠加下面的子逻辑。
        level = getattr(self, '_verified_level', 0) or getattr(self, '_level_cache', 0)
        progress = getattr(self, 'progress', None)
        if progress is None or (level and level < 7):
            old_level_low = getattr(self, 'level_low', False)
            self.level_low = True
            try:
                return super().handle_privileges_scene()
            finally:
                self.level_low = old_level_low
        # Navigation reuses the existing Plotline controls. The target card may
        # need more than one tap: new accounts carry a beginner guide overlay
        # that swallows the first click.
        # Tap a bounded number of times with fresh frames between, then only
        # observe slot + in-use state. Never loop forever.
        deadline = time.monotonic() + 24
        submitted = False
        last_tap = 0.0
        tap_count = 0
        while time.monotonic() < deadline:
            self.screenshot()
            if all(
                vision.match(self.device.image, k) is not None
                for k in ('borrow_intro_loan', 'borrow_intro_level', 'borrow_intro_close')
            ):
                if self._two(
                    lambda: all(
                        vision.match(self.device.image, k) is not None
                        for k in ('borrow_intro_loan', 'borrow_intro_level', 'borrow_intro_close')
                    )
                ):
                    self._evidence('borrow_intro_before_close')
                    self._template_click('borrow_intro_close')
                continue
            if getattr(self, '_starter_borrow_verified', False) and self._courtyard():
                return
            if vision.match(self.device.image, 'borrow_page') is not None:
                if self._enable_first_battle_shikigami_switch():
                    self._click_area((25, 25, 30, 30), 'starter_verified_borrow_page_back')
                    return
                # 已借到（槽位+使用中均出现）才算完成，交给外层 team 检查。
                if (
                    vision.match(self.device.image, 'borrow_slot_sp') is not None
                    and vision.match(self.device.image, 'borrow_using') is not None
                ):
                    return
                if self._two(
                    lambda: vision.match(self.device.image, 'borrow_offer_sp') is not None
                    and vision.match(self.device.image, 'borrow_slot_sp') is None
                    and vision.match(self.device.image, 'borrow_using') is None
                ):
                    # 首次点击常被新手引导层吞掉：按间隔重试最多3次，每次
                    # 重新截图确认"卡可选且槽位仍空"再点，不盲目连点。
                    if tap_count < 3 and time.monotonic() - last_tap >= 1.2:
                        tap_count += 1
                        last_tap = time.monotonic()
                        self._evidence('borrow_before_tap_%d' % tap_count)
                        self._click_area((306, 410, 35, 35), 'starter_borrow_sp_once')
                        submitted = True
                        time.sleep(0.8)  # 给游戏动画/确认留出生效窗口
                        continue
                    if tap_count >= 3:
                        # 三次都点过仍未生效：软失败不接管，存证后返回，
                        # 由外层 _ensure_required_shikigami 的重借兜底处理。
                        self._evidence('borrow_taps_exhausted')
                        logger.warning('式神借用点击3次仍未生效，交回外层重借兜底，不接管')
                        return
                continue
            if submitted:
                time.sleep(0.2)
                continue
            # 借到后可能已离开借用页（回庭院/进准备页），此刻算成功。
            if getattr(self, '_starter_borrow_verified', False):
                return
            if self._welcome_page():
                # 总页里真正的式神借用入口是中间"强力式神借用"卡片；
                # 左侧"新手特权"是菜单项。新号常带新手引导动画，第一次
                # 点击可能被引导层吞掉，页面不切换——按间隔重试，别只点
                # 一次就干等到 20 秒超时（旧行为会让循环完全空转）。
                if self._click_word('强力式神借用', (700, 180, 500, 220), False):
                    continue
                if self._click_word('式神借用', (20, 95, 170, 430), False):
                    continue
                now = time.monotonic()
                if now - getattr(self, '_starter_welcome_click_at', 0) >= 1.5:
                    self._starter_welcome_click_at = now
                    if self._click_word('新手特权', (20, 95, 170, 430), False):
                        continue
            if self.appear_then_click(self.I_PAGE_CLICK_ANY2, threshold=0.93, interval=1.5):
                continue
            time.sleep(0.2)
        # 超时也不接管：存证并交回外层重借兜底（避免新号首次点击被吞就停摆）。
        self._evidence('borrow_deadline_soft_exit')
        logger.warning('式神借用24秒未完成（槽位/使用中未确认），软退出交回外层重借兜底，不接管')

    def battle_before(self, *args, **kwargs):
        # The user requires one confirmation per role, across battle kinds.
        # Switching story/exploration is not a reason to open the roster again.
        self._starter_team_scans = 0
        self._starter_roster_open_clicked = False
        self._starter_roster_open_attempts = 0
        return super().battle_before(*args, **kwargs)

    def _starter_team_confirmed_once(self):
        progress = getattr(self, 'progress', None)
        return (
            progress.done('required_team_confirmed')
            if progress is not None
            else getattr(self, '_starter_team_verified', set()) >= {'sp', 'sr'}
        )

    def _requires_preparation_team_check(self):
        if self._starter_team_confirmed_once():
            return False
        # Resuming in exploration must not bypass the party check merely
        # because the current process has not revisited the borrowing page.
        level = max(getattr(self, '_verified_level', 0), getattr(self, '_level_cache', 0))
        return self.plotline_conf.plotline_config.switch_system_shikigami and (level == 0 or level >= 7)

    def _recover_missing_borrowed_unit(self, reason):
        if not self.is_in_prepare(False):
            raise GameStuckError('待宵姑获鸟缺失时已离开准备页，不退出正在进行的战斗')
        if self.progress is None:
            self._fail('重借前未建立当前角色断点')
        kind = self._current_battle_type
        attempts = self.progress.data.setdefault('team_reborrow_attempts', {})
        if sum(attempts.values()) >= 2:
            self._fail('已退出重借两次，战前仍未找到待宵姑获鸟，未点击准备')
        attempts[kind] = attempts.get(kind, 0) + 1
        self.progress.data['events'].append(
            {
                'kind': 'prepare_reborrow',
                'battle_type': kind,
                'reason': str(reason),
                'screenshot': self._evidence('missing_sp_before_reborrow'),
            }
        )
        self.progress.save()
        if not self.is_in_prepare(False) or self._is_story_battle():
            raise GameStuckError('准备状态已变化，不退出战斗')
        if not self.exit_battle(skip_first=True):
            raise GameStuckError('准备页退出未确认，保留重借断点')
        if not self.ui_goto(page_main):
            raise GameStuckError('重借前返回庭院失败')
        self._starter_borrow_verified = False
        # A prep-side reborrow is a fresh chance at the courtyard entrance.
        self._starter_borrow_entry_given_up = False
        self._starter_borrow_entry_deferred_until = 0
        self._starter_borrow_entry_deferrals = 0
        self.privileges_flag = False
        self.plotline_shikigami_switch = True
        self.exploration_shikigami_switch = True
        self._starter_team_verified = set()
        self._starter_team_scans = 0
        logger.info('战前缺少待宵姑获鸟：已退出准备，回庭院重借（最多两次）；仍需两只式神上场确认')

    def _starter_team_panel_visible(self):
        return vision.match(self.device.image, 'team_panel') is not None or all(
            vision.match(self.device.image, key) is not None
            for key in ('team_tutorial_exchange', 'team_tutorial_all')
        )

    def _starter_sp_tutorial_destination(self):
        return all(
            vision.match(self.device.image, key) is not None
            for key in ('team_tutorial_ghost', 'team_tutorial_ghost_border')
        )

    def _ensure_required_shikigami(self):
        from module.atom.swipe import RuleSwipe

        if self._starter_team_confirmed_once():
            return True
        detail = lambda: all(
            vision.match(self.device.image, k) is not None
            for k in ('team_detail_attack', 'team_detail_life', 'team_detail_close')
        )
        if self._two(detail):
            self._evidence('team_detail_before_close')
            self._template_click('team_detail_close')
            if not self._wait(lambda: not detail(), 5):
                self._fail('战前式神详情未关闭，未点击准备')
            self._starter_team_verified = set()
            return False
        if not self._starter_team_panel_visible():
            guide_roi = (230, 330, 400, 160)
            if self._two(
                lambda: self._word('点击此处进行', guide_roi) is not None
                and self._word('出战式神配置', guide_roi) is not None
            ):
                self._click_word('出战式神配置', guide_roi)
                self._starter_roster_open_clicked = True
                return False
            if self._two(lambda: self._word('出战式神配置', (550, 430, 350, 95)) is not None):
                self._click_area((650, 495, 100, 45), 'starter_first_xp_edit_team')
                self._starter_roster_open_clicked = True
                return False
            if not getattr(self, '_starter_roster_open_clicked', False):
                self.click(self.C_CLICK_CHANGE)
                self._starter_roster_open_clicked = True
                self._starter_roster_open_attempts = 1
                self._starter_roster_open_at = time.monotonic()
            elif (
                getattr(self, '_starter_roster_open_attempts', 1) < 2
                and time.monotonic() - getattr(self, '_starter_roster_open_at', 0) > 1.5
                and self._two(lambda: self.is_in_prepare(False))
            ):
                # Five-unit exploration puts the ally outside the legacy
                # three-unit click rectangle. One observed ally-only fallback.
                self._click_area((430, 410, 70, 70), 'starter_open_roster_exploration_ally')
                self._starter_roster_open_attempts = 2
            time.sleep(0.5)
            return False
        verified = getattr(self, '_starter_team_verified', set())
        for kind, label in (('sp', '待宵姑获鸟'), ('sr', '姑获鸟')):
            if kind in verified:
                continue
            found = team.card(self.device.image, kind)
            if found is None:
                scans = getattr(self, '_starter_team_scans', 0)
                if kind == 'sp' and scans >= 2:
                    if self._two(
                        lambda: self._starter_team_panel_visible()
                        and team.card(self.device.image, 'sp') is None
                    ):
                        raise StarterReborrowRequired('换人列表回到开头仍未找到待宵姑获鸟')
                    return False
                if scans >= 6:
                    self._fail('换人列表有限翻页后未找到' + label + '，未点击准备')
                # A resumed carousel may start with SR clipped at its left
                # edge. First return toward the beginning, then scan forward.
                right = kind == 'sp' or scans == 0
                rule = RuleSwipe(
                    roi_front=(430 if right else 760, 580, 30, 25),
                    roi_back=(760 if right else 430, 580, 30, 25),
                    mode='default',
                    name='starter_find_' + kind,
                )
                self.swipe(rule, duration=0.6)
                self._starter_team_scans = scans + 1
                time.sleep(0.4)
                return False
            if not self._two(lambda: (team.card(self.device.image, kind) or {}).get('selected') is True):
                # Fresh confirmation of this exact unselected portrait, not a
                # stale row coordinate from before a scroll.
                found = team.card(self.device.image, kind)
                if found is None:
                    return False
                if found['selected']:
                    return False
                self.screenshot()
                second = team.card(self.device.image, kind)
                if second is None or second['selected']:
                    return False
                if max(abs(found['rect'][i] - second['rect'][i]) for i in (0, 1)) > 5:
                    return False
                x, y, w, h = second['rect']
                destination = (955, 300, 40, 40) if kind == 'sp' else (635, 300, 40, 40)
                if kind == 'sp' and self._two(self._starter_sp_tutorial_destination):
                    # The forced loan tutorial highlights its centre slot;
                    # ordinary preparations retain their existing targets.
                    destination = (620, 320, 40, 40)
                drag = RuleSwipe(
                    roi_front=(x + 8, y + 8, max(4, w - 16), max(4, h - 16)),
                    roi_back=destination,
                    mode='default',
                    name='starter_field_' + kind,
                )
                self._evidence('team_before_' + kind)
                self.swipe(drag, duration=0.9)
                self._starter_team_verified = set()
                self._starter_team_scans = 0
                time.sleep(0.6)
                return False
            verified.add(kind)
            self._starter_team_verified = verified
            self._starter_team_scans = 0
            self._evidence('team_on_field_' + kind)
            logger.info('战前两帧确认%s已上场', label)
        evidence = {'screenshot': self._evidence('required_team_confirmed')}
        if self.progress is not None:
            self.progress.mark('required_team_confirmed', **evidence)
        else:
            self._starter_bootstrap_steps = {
                **getattr(self, '_starter_bootstrap_steps', {}),
                'required_team_confirmed': evidence,
            }
        logger.info('两只鸟已确认并保存角色断点，后续战斗不再打开换人页')
        return True
