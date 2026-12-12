"""Free rewards unlocked by the story and first confirmed stamina shortage."""

import re
import time

import cv2
from module.atom.click import RuleClick
from module.logger import logger
from tasks.AccountStarter import vision
from tasks.AccountStarter.input import inset
from tasks.DailyAltAcc.assets import DailyAltAccAssets as Mail
from tasks.Restart.assets import RestartAssets


class StarterRewards:
    def _claim_mail(self):
        """A timeout in the regular mail job can mean an empty inbox. Require a reward here."""
        if not self._two(lambda: self._courtyard() and self.appear(Mail.I_M_MAIN_TO_MAIL)):
            return False
        self.click(Mail.I_M_MAIN_TO_MAIL)
        if not self._wait(lambda: self.appear(Mail.I_M_PAGE_MAIL), 6):
            if self._two(self._courtyard):
                return False
            self._retry_navigation('mail_open', '打开邮件后页面未确认')
        self._clear_navigation_recovery('mail_open')
        entered = time.monotonic()
        deadline = entered + 18
        close_reward = RuleClick((940, 560, 120, 40), (940, 560, 120, 40), name='mail_batch_award_close')
        clicked = confirmed = rewarded = False
        while time.monotonic() < deadline:
            self.screenshot()
            if clicked and self.appear(Mail.I_M_BATCH_AWARD):
                rewarded = True
                self.appear_then_click(Mail.I_M_BATCH_AWARD, action=close_reward, interval=1)
            elif clicked and self.appear(Mail.I_M_AWARD):
                rewarded = True
                self.appear_then_click(Mail.I_M_AWARD, action=Mail.C_MS_REFRESH_ACTION, interval=1)
            elif clicked and self.appear(Mail.I_M_ENSURE_GET):
                if not confirmed and self._two(lambda: self.appear(Mail.I_M_ENSURE_GET)):
                    self.click(Mail.I_M_ENSURE_GET)
                    confirmed = True
            elif self.appear(Mail.I_M_PAGE_MAIL):
                if rewarded or (not clicked and time.monotonic() >= entered + 4):
                    self.appear_then_click(Mail.I_M_BACK_RED, interval=1.5)
                elif not clicked and self.appear_rgb(RestartAssets.I_HARVEST_MAIL_ALL):
                    clicked = self.appear_then_click(RestartAssets.I_HARVEST_MAIL_ALL)
            elif self._two(self._courtyard):
                self._clear_navigation_recovery('mail_return')
                return rewarded
            time.sleep(0.25)
        self._retry_navigation('mail_return', '邮件领取结果或返回庭院未确认')

    def _reward_overlay(self):
        return bool(self._word('获得奖励', (360, 130, 560, 190)))

    def _signin_page(self):
        """初入平安京-签到奖励页：标题"签到N/15天"+"得自选SSR/SP式神"。"""
        # 标题 ROI 底部收到 y<170，避免把副标题行裁进来干扰唯一性；
        # 正则容忍 OCR 在字符间插空格。
        title = self._word(r'签到\s*\d{1,2}\s*/\s*15\s*天[,，]?', (150, 85, 420, 85))
        # 副标题整行在 y≈176 起；旧 ROI (200,190,...) 会裁掉上半截导致 OCR 空结果，
        # 且 _word 是 fullmatch 语义，OCR 常把整行连读成"得自选SSR/SP式神"，
        # 单纯'自选'匹配不上，改用含"自选"的整行匹配。
        subtitle = self._word(r'.*自选.*', (150, 160, 540, 100))
        return title is not None and subtitle is not None

    def _signin_claimed(self):
        """第1天奖励是否已领取（图标上覆盖"已领取"斜章）。"""
        return self._word('已领取', (230, 430, 140, 260)) is not None

    def _dismiss_reward(self):
        if not self._two(self._reward_overlay):
            return False
        self._click_area((585, 578, 110, 32), 'starter_verified_reward_continue')
        time.sleep(0.5)
        self.screenshot()
        return True

    def _dismiss_shikigami_show(self):
        """领取含 SSR 券的奖励后会插播式神获得动画，右上角粉叉关闭。
        只在确实出现式神展示（右侧"分享"入口）时点，避免误伤签到页。"""
        if self._word('分享', (1080, 600, 180, 120)) is None:
            return False
        self._click_area((1138, 63, 44, 40), 'starter_signin_shikigami_close')
        time.sleep(0.6)
        self.screenshot()
        return True

    def _signin_reward(self, stage):
        """初入平安京-签到奖励：领取高亮的第1天（含勾玉/体力/SSR券），
        处理"获得奖励"弹窗与可能的 SSR 式神动画，落进度标记。

        由 _signin_before_handbook 在总页点开"签到奖励"后调用。
        幂等：进度已 done 或第1天已显示"已领取"都直接落标记，不重复点。
        任何识别不确定都只留证+warning 返回，绝不 fail 阻断手札主流程。"""
        bootstrap = getattr(self, '_starter_bootstrap_steps', {})
        if self.progress is None:
            if stage in bootstrap:
                return
        elif self.progress.done(stage):
            return
        if not self._two(self._signin_page):
            self._evidence('signin_page_unconfirmed')
            logger.warning('签到奖励页未确认，跳过签到领取，不影响缘初手札')
            return
        # 已领取则直接落标记，不重复点击奖励图标。
        if self._two(self._signin_claimed):
            self._mark_starter_step(stage, dict(screenshot=self._evidence(stage), already_claimed=True))
            logger.info('一键起号：签到第1天已领取，跳过重复点击')
            return
        # 点高亮第1天的奖励图标（实机确认框内 (305,465) 可领取）。
        if self.progress.data['steps'].get(stage, {}).get('status') == 'started':
            logger.warning('签到已尝试，结果未核实，不再点击')
            return
        self.progress.begin_step(stage, screenshot=self._evidence(stage + '_before_claim'))
        self._click_area((262, 415, 88, 110), 'starter_signin_day1_claim')
        time.sleep(0.6)
        self.screenshot()
        # 关闭"获得奖励"弹窗：实机点弹窗下方 (640,680) 关闭，
        # 与手札书页用的 _dismiss_reward (585,578) 不是同一坐标，不能复用。
        if self._two(self._reward_overlay):
            self._click_area((590, 655, 100, 40), 'starter_signin_reward_close')
            time.sleep(0.5)
            self.screenshot()
        # 领取含 SSR 券，可能插播式神获得动画；最多关两次（式神展示+分享页）。
        for _ in range(2):
            if not self._dismiss_shikigami_show():
                break
        # 回到签到页确认第1天已领；确认不到不落标记，下一轮再来，不重复点击。
        if not self._wait(self._signin_page, 8):
            self._evidence('signin_after_claim_no_page')
            logger.warning('签到领取后未回到签到页，不重复点击奖励，下一轮再核对')
            return
        if not self._two(self._signin_claimed):
            self._evidence(stage + '_claim_unconfirmed')
            logger.warning('签到第1天领取后未确认"已领取"标记，保留待核对，不重复点击')
            return
        self._mark_starter_step(stage, dict(screenshot=self._evidence(stage), already_claimed=False))
        logger.info('一键起号：签到第1天奖励已领取')

    def _signin_before_handbook(self):
        """进缘初手札前，先领签到第1天。点击左侧菜单"签到奖励"进签到页，
        再交给 _signin_reward。已落进度则整段跳过；识别失败软返回不卡主线。"""
        stage = 'signin_day1'
        bootstrap = getattr(self, '_starter_bootstrap_steps', {})
        if self.progress is None:
            if stage in bootstrap:
                return
        elif self.progress.done(stage):
            return
        # 当前在"初入平安京"总页（welcome_title），左侧菜单第一项"签到奖励"。
        entry_roi = (20, 80, 130, 75)
        if not self._word('签到奖励', entry_roi):
            self._evidence('signin_entry_unconfirmed')
            logger.warning('未识别左侧"签到奖励"入口，跳过签到，不影响缘初手札')
            return
        self._evidence('signin_entry_found')
        self._click_word('签到奖励', entry_roi)
        if not self._wait(self._signin_page, 6):
            self._evidence('signin_entry_no_page')
            logger.warning('点签到奖励后未进签到页，跳过签到，不影响缘初手札')
            return
        self._signin_reward(stage)

    def _mark_starter_step(self, stage, evidence):
        """统一落断点：绑定角色后写进度，未绑定时写 bootstrap。"""
        bootstrap = getattr(self, '_starter_bootstrap_steps', {})
        if self.progress is None:
            self._starter_bootstrap_steps = {**bootstrap, stage: evidence}
        else:
            self.progress.mark(stage, **evidence)

    def _open_handbook(self):
        if vision.page(self.device.image, 'book'):
            return
        if self._word('开启任务', (1060, 510, 210, 175)):
            if not self._word('初入平安京', (450, 0, 580, 145)):
                self._fail('手札开启页标题未确认')
            self._click_word('开启任务', (1060, 510, 210, 175))
        if not self._word('初入平安京', (75, 0, 250, 85)):
            # Both old and current newbie entrances are observed/OCR bounded;
            # none of the intro's summon/sign-in advertisements are clicked.
            if not self._click_word('点击查看缘初手札', (0, 130, 320, 190), False):
                if not self._click_word('初|新手', (1100, 100, 170, 240), False):
                    self._fail('未确认新手手札入口')
            if self._word('开启任务', (1060, 510, 210, 175)):
                if not self._word('初入平安京', (450, 0, 580, 145)):
                    self._fail('手札开启页标题未确认')
                self._click_word('开启任务', (1060, 510, 210, 175))
        if not self._wait(lambda: vision.match(self.device.image, 'welcome_title') is not None, 12):
            self._fail('初入平安京页面未确认')
        # 先领签到第1天，再进缘初手札（顺序要求）。签到整段幂等且不阻断主线。
        self._signin_before_handbook()
        if not self._two(lambda: vision.page(self.device.image, 'book')):
            # 签到软跳过时页面可能实际停在签到子页（识别不确定），只要不在
            # 手札页就先点左侧"缘初手札"切回，不能直接找 book_side。
            self._click_word('缘初手札', (20, 130, 130, 75), False)
        # Opening the shortcut may already select the book. Its selected
        # label has a different background; confirm the page, do not retap.
        if self._two(lambda: vision.page(self.device.image, 'book')):
            return
        if vision.match(self.device.image, 'book_side') is None:
            # book_side 模板失配时（不同号界面渲染有差异），用左侧菜单 OCR 兜底。
            self._click_word('缘初手札', (20, 130, 130, 75), False)
        if not self._two(lambda: vision.page(self.device.image, 'book')):
            self._template_click('book_side')
        if not self._wait(lambda: vision.page(self.device.image, 'book'), 10):
            self._fail('缘初手札页面未联合确认')

    def _starter_explanation_visible(self):
        return (
            all(vision.match(self.device.image, k) is not None for k in ('book_help_fox', 'book_help_scroll'))
            and self._word('点击任意位置继续', (485, 450, 330, 58)) is not None
        )

    def _advance_starter_explanation(self):
        bubble = lambda: all(
            vision.match(self.device.image, k) is not None
            for k in ('xp_create_tip_frame', 'xp_create_tip_fox', 'xp_create_tip_tail')
        )
        if self._two(bubble):
            text = ''.join(s for s, _ in self._words((325, 368, 475, 80)))
            if text and text != getattr(self, '_starter_explanation_last', None):
                self._starter_explanation_last = text
                self._evidence('first_xp_create_tip_before_continue')
                self._click_area((575, 445, 120, 24), 'starter_first_xp_create_tip_continue')
            time.sleep(0.3)
            return True
        if not self._two(self._starter_explanation_visible):
            return False
        text = ''.join(s for s, _ in self._words((440, 265, 435, 155)))
        if text and text != getattr(self, '_starter_explanation_last', None):
            self._starter_explanation_last = text
            self._evidence('starter_explanation_before_continue')
            self._click_area((580, 466, 140, 26), 'starter_explanation_continue')
        time.sleep(0.3)
        return True

    def _clear_handbook_guidance(self):
        visible = self._starter_explanation_visible
        if not visible():
            return
        deadline = time.monotonic() + 10
        seen = set()
        while time.monotonic() < deadline:
            if not self._two(visible):
                if self._wait(lambda: vision.page(self.device.image, 'book'), 3):
                    return
                self._fail('手札说明离开后未确认任务页')
            text = ''.join(s for s, _ in self._words((440, 280, 435, 130)))
            if text and text not in seen and len(seen) < 4:
                seen.add(text)
                self._evidence('handbook_help_before_continue')
                self._click_area((580, 466, 140, 26), 'starter_handbook_help_continue')
            time.sleep(0.6)
            self.screenshot()
        self._fail('手札说明10秒未消失，未重复领取奖励')

    def _handbook_rewards_selected(self):
        return vision.page(self.device.image, 'book') and any(
            vision.match(self.device.image, k) is not None for k in ('book_rewards', 'book_rewards_tab_clean')
        )

    def _handbook_reward_above_current_level(self):
        if not self._handbook_rewards_selected():
            return False
        level = ''.join(s for s, _ in self._words((225, 132, 100, 50)))
        first = ''.join(s for s, _ in self._words((220, 225, 130, 90)))
        current = re.fullmatch(r'(\d{1,2})/60', level)
        next_level = re.fullmatch(r'(\d{1,2})级', first)
        return bool(current and next_level and 0 <= int(current[1]) < int(next_level[1]) <= 60)

    def _handbook_claim(self, rewards=False):
        self._clear_handbook_guidance()
        if not vision.page(self.device.image, 'book'):
            self._fail('手札页丢失，停止领取')
        button = 'book_rewards_bulk' if rewards else 'book_bulk_claim'
        if vision.match(self.device.image, button):
            self._template_click(button)
            if not self._wait(self._reward_overlay, 8):
                self._fail('手札一键领取后没有确认奖励，不重复点击')
            self._dismiss_reward()
            self._clear_handbook_guidance()
        else:
            if rewards and self._two(self._handbook_reward_above_current_level):
                self._evidence('handbook_rewards_not_yet_unlocked')
                logger.info('手札奖励页：下一档高于当前手札等级，无可领奖励；未记为领取成功')
                return
            # No CTA is a valid no-reward result only on two known page frames.
            if not self._two(
                lambda: vision.page(self.device.image, 'book')
                and not vision.match(self.device.image, button)
                and (
                    vision.match(self.device.image, 'book_claimed_stamp') is not None
                    or any(s in ('已领取', '已完成') for s, _ in self._words((490, 210, 710, 420)))
                )
            ):
                self._fail('手札领取状态未稳定')

    def _handbook(self, stage, include_rewards):
        bootstrap = getattr(self, '_starter_bootstrap_steps', {})
        if self.progress is None:
            if stage != 'first_handbook' or include_rewards:
                self._fail('断点建立前不能领取手札奖励')
            if stage in bootstrap:
                return
        elif self.progress.done(stage):
            return
        self._clear_handbook_guidance()
        self._open_handbook()
        self._click_word('任务', (1190, 130, 85, 115))
        self._handbook_claim()
        if include_rewards:
            # Recorded tooltip overlaps the vertical label (OCR reads 奖劲).
            # Coordinate is an action on a twice-confirmed book, never a page
            # recognition fallback. Selected reward tab must then match .93.
            if not self._two(lambda: vision.page(self.device.image, 'book')):
                self._fail('奖励标签点击前手札页未确认')
            self._click_area((1216, 273, 28, 20), 'starter_verified_book_rewards_tab')
            if not self._wait(self._handbook_rewards_selected, 8):
                self._fail('手札奖励标签选中状态未确认')
            self._handbook_claim(rewards=True)
        evidence = dict(include_rewards=include_rewards, screenshot=self._evidence(stage))
        if self.progress is None:
            self._starter_bootstrap_steps = {**bootstrap, stage: evidence}
        else:
            self.progress.mark(stage, **evidence)
        self._back_from_known_page()

    def _open_achievements(self):
        if vision.page(self.device.image, 'achievement'):
            return
        if self._click_word('成就', (1000, 590, 270, 125), False):
            if self._wait(lambda: vision.page(self.device.image, 'achievement'), 10):
                return
        if not self._courtyard():
            self._fail('成就入口前未确认庭院')
        if not self._click_word('花合战', (700, 590, 350, 125), False):
            # One verified courtyard scroll toggle, never a global corner loop.
            if self._two(
                lambda: vision.match(self.device.image, 'courtyard_scroll_closed_current') is not None
            ):
                self._template_click('courtyard_scroll_closed_current')
            elif self._two(lambda: self.appear(self.I_P_LOGIN_SCROOLL_CLOSE, threshold=0.93)):
                self.click(self.I_P_LOGIN_SCROOLL_CLOSE)
                self.screenshot()
            else:
                self._retry_navigation('achievement_entry', '庭院卷轴入口未确认')
            # Current scroll has a direct achievement entry; do not force the
            # older Flower Battle route after positively opening this menu.
            if self._wait(lambda: self._word('成就', (0, 550, 1270, 170)) is not None, 8):
                self._click_word('成就', (0, 550, 1270, 170))
                if self._wait(lambda: vision.page(self.device.image, 'achievement'), 10):
                    return
                self._retry_navigation('achievement_entry', '成就入口单击后未确认成就页')
            self._click_word('花合战', (650, 590, 400, 125))
        if not self._wait_flower_navigation():
            self._retry_navigation('achievement_entry', '花合战导航页未确认')
        # 首次引导弹窗可能晚于花合战标题出现：标题两帧确认后弹窗才盖下来，
        # 此时点右下角“成就”会被“点击任意位置继续”的模态层吞掉。
        self._dismiss_flower_intro_overlay()
        self._click_word('成就', (1030, 595, 160, 120))
        if not self._wait(lambda: vision.page(self.device.image, 'achievement'), 12):
            # 弹窗也可能在标题确认之后才弹出，补清一次并再点一次成就。
            self._dismiss_flower_intro_overlay()
            self._click_word('成就', (1030, 595, 160, 120))
            if not self._wait(lambda: vision.page(self.device.image, 'achievement'), 10):
                self._fail('成就页标题与返回按钮未联合确认')

    def _dismiss_flower_intro_overlay(self, rounds=8):
        """清掉花合战首次引导遮罩，不使用文本去重以便重试时也能再次点击。"""
        bubble = lambda: all(
            vision.match(self.device.image, k) is not None
            for k in ('xp_create_tip_frame', 'xp_create_tip_fox', 'xp_create_tip_tail')
        )
        for _ in range(rounds):
            self.screenshot()
            if not self._two(self._starter_explanation_visible):
                if not self._two(bubble):
                    return True
                self._click_area((575, 445, 120, 24), 'starter_achievement_xp_tip_continue')
            else:
                self._evidence('achievement_entry_intro_overlay')
                self._click_area((580, 466, 140, 26), 'starter_achievement_intro_continue')
            time.sleep(0.4)
        self.screenshot()
        return not self._two(self._starter_explanation_visible)

    def _wait_flower_navigation(self):
        # Scoped to the just-clicked Flower Battle entrance, never a global
        # video skipper. First entry has its own introduction before the menu.
        deadline = time.monotonic() + 35
        skipped = False
        while time.monotonic() < deadline:
            self.screenshot()
            # Reuse the existing strict fox + scroll + continue-text handler.
            # First-entry explanations cover the background achievement CTA.
            if self._advance_starter_explanation():
                continue
            if self._two(lambda: self._word('花合战', (70, 0, 230, 90)) is not None):
                return True
            if not skipped and self._two(
                lambda: vision.match(self.device.image, 'flower_intro_skip') is not None
                and self._word('跳过', (1100, 15, 160, 85)) is not None
            ):
                self._evidence('flower_intro_before_skip')
                # Already confirmed on two new frames. A third/fourth OCR can
                # race the natural end of this video and must not cause takeover.
                hit = vision.match(self.device.image, 'flower_intro_skip')
                if hit is not None:
                    self._click_area(inset(hit['rect']), 'starter_flower_intro_skip')
                    skipped = True
            time.sleep(0.2)
        return False

    def _achievement_skill_notice_visible(self):
        if vision.match(self.device.image, 'achievement_skill_scroll') is None:
            return False
        if self._word('新技能获得', (480, 355, 300, 60)) is not None:
            return True
        if vision.match(self.device.image, 'achievement_skill_level_arrow') is None:
            return False
        # Small Latin level labels need dedicated line OCR, not Chinese text
        # detection (the actual frame's detector returns no boxes here).
        levels = [
            re.fullmatch(r'Lv[.．]?(\d{1,2})', self._line_text(roi), re.IGNORECASE)
            for roi in ((565, 370, 58, 35), (660, 370, 63, 35))
        ]
        return all(levels) and 0 < int(levels[0][1]) < int(levels[1][1])

    def _dismiss_achievement_skill_notice(self):
        if not self._two(self._achievement_skill_notice_visible):
            return False
        self._evidence('achievement_new_skill_before_continue')
        self._click_area((585, 480, 110, 30), 'starter_achievement_skill_continue')
        if not self._wait(lambda: vision.page(self.device.image, 'achievement'), 10):
            self._retry_navigation('achievement_return', '新技能提示关闭后未确认成就页，保留已领取结果')
        return True

    @staticmethod
    def _achievement_list_unchanged(before, after):
        # Compare only the list's text column: exclude ticker, pets, Daruma,
        # reward shimmer, counters and the moving courtyard background.
        a = cv2.cvtColor(before[210:600, 360:710], cv2.COLOR_RGB2GRAY)
        b = cv2.cvtColor(after[210:600, 360:710], cv2.COLOR_RGB2GRAY)
        delta = cv2.absdiff(a, b)
        return (
            float(delta.mean()) < 2
            and cv2.countNonZero(cv2.threshold(delta, 12, 255, cv2.THRESH_BINARY)[1]) / delta.size < 0.02
        )

    def _witness_rewards_clear(self):
        selected = vision.match(self.device.image, 'achievement_witness_selected')
        if selected is None or vision.match(self.device.image, 'achievement_witness_header') is None:
            return False
        # The selected tab can move as the left accordion scrolls. Compare its
        # own corner, never another category's absence of a red count badge.
        sx, sy, _, _ = selected['rect']
        needle = vision.template('achievement_witness_no_badge')
        h, w = needle.shape[:2]
        x = sx + 139
        y = sy - 23
        crop = self.device.image[y : y + h, x : x + w]
        if crop.shape != needle.shape:
            return False
        score = float(cv2.matchTemplate(crop, needle, cv2.TM_CCOEFF_NORMED)[0, 0])
        return score >= 0.93 and vision._colors_match(crop, needle)

    def _claim_achievement_view(self):
        from module.atom.swipe import RuleSwipe

        # 预算必须按“领取次数”而不是迭代次数计：每领 1 个成就要消耗 2-3 轮
        # 迭代（点达摩 + 关“获得奖励” + 关“新技能获得”提示）。录制中一次
        # 批量攒了 19 个可领，30 轮迭代只够领约 15-17 个就误报上限接管；
        # 100 轮足够 40+ 个领取，红点清空/列表到底时仍会正常提前退出。
        claims = 0
        for scroll in range(12):
            for _ in range(100):
                if self._dismiss_reward():
                    continue
                if self._dismiss_achievement_skill_notice():
                    continue
                if not vision.page(self.device.image, 'achievement'):
                    # Reward dismissal briefly fades the entire page. Wait for
                    # a known surface without clicking through the transition.
                    if not self._wait(
                        lambda: vision.page(self.device.image, 'achievement')
                        or self._reward_overlay()
                        or self._achievement_skill_notice_visible(),
                        6,
                    ):
                        self._fail('成就领取中页面归属丢失')
                    continue
                if self._two(self._witness_rewards_clear):
                    self._evidence('achievement_witness_no_pending_rewards')
                    return
                hit = vision.match(self.device.image, 'claim_daruma')
                if hit is None:
                    # Daruma pulses: sample fresh frames before deciding that
                    # no claim is visible; never lower the image threshold.
                    for _ in range(3):
                        time.sleep(0.2)
                        self.screenshot()
                        hit = vision.match(self.device.image, 'claim_daruma')
                        if hit is not None:
                            break
                    if hit is None:
                        break
                # hit was confirmed just above (with pulse retries); pass it in
                # so _template_click does not re-run a flicker-prone double check.
                if not (
                    vision.page(self.device.image, 'achievement')
                    and vision.match(self.device.image, 'achievement_witness_header')
                ):
                    self._fail('成就见闻页已变化，未点击过期按钮')
                self._template_click('claim_daruma', hit=hit)
                claims += 1
                if not self._wait(self._reward_overlay, 6):
                    self._fail('成就领取结果未确认，不重复点击')
                self._dismiss_reward()
            else:
                self._fail(f'单页成就领取超过有界上限：已领{claims}个仍未清空')
            if not vision.page(self.device.image, 'achievement'):
                self._fail('滚动前未确认成就页')
            old = self.device.image.copy()
            self.swipe(RuleSwipe((950, 530, 20, 20), (950, 250, 20, 20), mode='default'), duration=0.5)
            time.sleep(0.35)
            self.screenshot()
            if self._achievement_list_unchanged(old, self.device.image):
                settled = self.device.image.copy()
                time.sleep(0.25)
                self.screenshot()
                if self._achievement_list_unchanged(settled, self.device.image):
                    break
            if scroll == 11:
                self._fail('成就列表仍未确认到底，保留领取现场')

    def _achievements(self):
        if self.progress.done('achievements'):
            return
        self._open_achievements()
        # Entering the page is navigation, not a submitted reward batch.
        batch = self.progress.data['steps'].get('achievements', {})
        if batch.get('status') != 'started':
            self.progress.begin_achievement_batch(self.progress.done('insufficient_ap'))
        else:
            # Continue the same durable batch. Server-claimed rows disappear;
            # never clear the started marker or open a second claim batch.
            self.progress.data['events'].append(
                {
                    'kind': 'achievement_batch_resumed',
                    'screenshot': self._evidence('achievement_same_batch_resumed'),
                }
            )
            self.progress.save()
        # The demonstrated reward batch is 见闻 only. Do not traverse other
        # categories or their accordion children.
        selected = lambda: all(
            vision.match(self.device.image, k) is not None
            for k in ('achievement_witness_selected', 'achievement_witness_header')
        )
        if not self._two(selected):
            self._click_word('见闻', (55, 75, 245, 560))
            if not self._wait(selected, 6) or not self._two(selected):
                self._fail('成就见闻分类未确认选中，未领取其他分类')
        self._evidence('achievement_witness_selected')
        self._claim_achievement_view()
        self.progress.mark(
            'achievements', category='见闻', screenshot=self._evidence('achievement_batch_complete')
        )
        self._back_from_known_page()
