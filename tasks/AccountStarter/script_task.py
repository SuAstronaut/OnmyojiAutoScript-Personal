"""One logged-in role. Daily jobs, exploration and plotline retain their own settings."""

import re
import time
from datetime import date
from pathlib import Path

from module.exception import GameStuckError, TaskEnd
from module.logger import logger
from tasks.AccountStarter import vision
from tasks.AccountStarter.experience import (
    StarterExperienceRoomFailed,
    StarterExperienceUnavailable,
    StarterNormalExperience,
)
from tasks.AccountStarter.input import RangedDevice
from tasks.AccountStarter.party import StarterParty, StarterReborrowRequired
from tasks.AccountStarter.progress import StarterProgress, StarterStateError
from tasks.AccountStarter.rewards import StarterRewards
from tasks.AccountStarter.screen import StarterScreen
from tasks.AccountStarter.shop import StarterShop
from tasks.AccountStarter.story import (
    PlotlineInsufficientAP,
    PlotlineScene,
    StarterStory,
)
from tasks.EvoZone.assets import EvoZoneAssets
from tasks.ExperienceYoukai.assets import ExperienceYoukaiAssets
from tasks.Exploration.assets import ExplorationAssets
from tasks.GameUi.assets import GameUiAssets
from tasks.GameUi.page import page_main, page_team


class ScriptTask(StarterScreen, StarterRewards, StarterParty, StarterShop, StarterStory):
    progress = None
    progress_dir = Path('config/tasks_config/account_starter_progress')

    def _bind_progress(self):
        # A second courtyard frame must independently show the same unique role.
        if not self._courtyard():
            return False
        names = self._courtyard_name_candidates()
        time.sleep(0.25)
        self.screenshot()
        if not self._courtyard():
            return False
        common = names & self._courtyard_name_candidates()
        if len(common) != 1:
            self._name_failures = getattr(self, '_name_failures', 0) + 1
            if self._name_failures >= 5:
                self._fail('庭院昵称未能唯一确认，未创建或合并角色进度')
            return False
        identity = 'courtyard_role:' + self.config.config_name + ':' + common.pop()
        self.progress = StarterProgress(self.progress_dir, identity)
        self.progress.require_resolved_purchase()
        if self.progress.done('complete'):
            self._finish()
        # A restart can land on the guided XP result before the courtyard.
        bootstrap_win = getattr(self, '_starter_unbound_tutorial_win', None)
        if bootstrap_win and self.progress.data['tutorial_experience'] == 0:
            self.progress.record_victory('tutorial_experience', bootstrap_win)
            self.progress.mark('tutorial_experience_returned', screenshot=self._evidence('first_xp_returned'))
        self._starter_unbound_tutorial_win = None
        for stage, evidence in self._starter_bootstrap_steps.items():
            self.progress.mark(stage, **evidence)
        if self.progress.done('borrowed_shikigami'):
            self._starter_borrow_verified = True
            self.privileges_flag = True
        self.mail_flag = not self.progress.done('mail_harvested')
        logger.info('一键起号已绑定当前角色断点')
        return True

    def _check_starter_ap(self, next_frame):
        """Only the existing AP modal close + positive text can trigger wrapup."""
        if getattr(self, '_checking_starter_ap', False) or getattr(self, '_in_pack_purchase', False):
            return
        close = EvoZoneAssets.I_EVOZONE_BUY_AP_CLOSE

        def confirmed():
            if not self.appear(close, threshold=0.93):
                return False
            text = ''.join(s for s, _ in self._words((320, 160, 700, 400)))
            return '体力' in text and any(s in text for s in ('不足', '购买', '补充', '勾玉'))

        if not confirmed():
            return
        self._checking_starter_ap = True
        try:
            next_frame()
            if not confirmed():
                return
            self.click(close)
            for _ in range(8):
                next_frame()
                if not self.appear(close, threshold=0.93):
                    next_frame()
                    if not self.appear(close, threshold=0.93):
                        raise PlotlineInsufficientAP('一键起号两帧确认体力不足，已关闭购买弹窗')
                time.sleep(0.2)
            self._fail('体力弹窗关闭后未确认离开，停止后续操作')
        finally:
            self._checking_starter_ap = False

    def _check_normal_xp_quota(self):
        # A countdown alone is not proof. Accept only an explicit quota popup
        # or the observed XP-page toast saying when entry becomes available.
        roi = (320, 180, 640, 350)
        pattern = r'(?:今日|本日)?(?:挑战)?次数(?:已用完|已耗尽|不足|已达上限)|今日剩余次数[:：]?0次?'
        frames = []
        messages = []

        def selected():
            return self._word('经验妖怪', (415, 127, 160, 53)) is not None

        def cooldown():
            if not selected():
                return False
            # The numeric duration can blur while the toast fades. It is not
            # used to infer a reset time; require its full, explicit entry
            # restriction suffix and time units on both frames.
            hit = self._word(r'你.{1,4}[0-9]+(?:小时|时)[0-9]+分钟才可以再次进入', (360, 216, 580, 50))
            if hit is None:
                return False
            messages.append(hit[0])
            frames.append(self._evidence('normal_xp_cooldown_frame'))
            return True

        def unavailable():
            return (
                selected()
                and self._word(pattern, roi) is not None
                and self._word('确定|确认|知道了', (450, 350, 380, 230)) is not None
            )

        toast = self._two(cooldown)
        if not toast and not self._two(unavailable):
            return False
        evidence = self._evidence('normal_xp_quota_exhausted')
        old = self.progress.data['steps'].get('normal_experience_unavailable')
        if old and old.get('evidence', {}).get('date') != date.today().isoformat():
            self.progress.data['events'].append({'kind': 'previous_xp_quota_record', 'record': old})
            del self.progress.data['steps']['normal_experience_unavailable']
        self.progress.mark(
            'normal_experience_unavailable',
            date=date.today().isoformat(),
            reason='游戏明确提示入场冷却' if toast else '游戏明确提示今日挑战次数不足',
            screenshot=evidence,
            frames=frames,
            messages=messages,
            confirmed_victories=self.progress.data['normal_experience'],
        )
        self._clear_navigation_recovery('normal_xp_entry')
        if not toast:
            self._click_word('确定|确认|知道了', (450, 350, 380, 230), required=False)
        raise StarterExperienceUnavailable('今日经验妖怪不可进入，记录未完成并继续主线')

    def _skip_normal_experience(self, reason):
        """建房未成功：落盘跳过标记、回庭院，交回主线剧情，不重启不接管。"""
        evidence = self._evidence('normal_xp_room_failed')
        self.progress.data['steps'].pop('normal_experience_room_failed', None)
        self.progress.mark(
            'normal_experience_room_failed',
            date=date.today().isoformat(),
            reason=reason,
            screenshot=evidence,
            confirmed_victories=self.progress.data['normal_experience'],
        )
        self._clear_navigation_recovery('normal_xp_entry')
        logger.warning(f'建房未成功，跳过经验妖怪任务：{reason}；现场：{evidence}')
        if not self.ui_goto(page_main):
            self._retry_navigation('normal_xp_return', '建房失败后未确认庭院')

    def screenshot(self):
        if hasattr(self, '_starter_deadline') and time.monotonic() > self._starter_deadline:
            self._fail('达到本任务运行时限，保留起号断点')
        self._ocr_frame = None
        super().screenshot()
        if self.device.image.shape != (720, 1280, 3):
            self._fail('需要 1280×720 的 RGB 截图')
        self._check_starter_ap(self.screenshot)
        progress = getattr(self, 'progress', None)
        if progress is not None and progress.data['tutorial_experience'] == 0:
            if progress.done('tutorial_experience_entered') and vision.match(
                self.device.image, 'xp_kill_icon'
            ):
                self._tutorial_xp_seen = True
            if getattr(self, '_tutorial_xp_seen', False) and (
                self.appear(self.I_WIN, threshold=0.93)
                or self.appear(ExperienceYoukaiAssets.I_EXP_WIN, threshold=0.93)
                or self.appear(self.I_WIN_2, threshold=0.93)
                or self.appear(self.I_DE_WIN, threshold=0.93)
            ):
                first = self._evidence('tutorial_experience_victory_first')
                super().screenshot()
                if (
                    self.appear(self.I_WIN, threshold=0.93)
                    or self.appear(ExperienceYoukaiAssets.I_EXP_WIN, threshold=0.93)
                    or self.appear(self.I_WIN_2, threshold=0.93)
                    or self.appear(self.I_DE_WIN, threshold=0.93)
                ):
                    progress.record_victory(
                        'tutorial_experience',
                        {'frames': [first, self._evidence('tutorial_experience_victory_second')]},
                    )
                    self._level_dirty = True
                    self._tutorial_xp_seen = False
                    self._starter_xp_return_deadline = time.monotonic() + 30
                    self._starter_xp_courtyard_frames = 0
        self._check_first_xp_courtyard_return()
        return self.device.image

    def _check_first_xp_courtyard_return(self):
        deadline = getattr(self, '_starter_xp_return_deadline', None)
        if deadline is None:
            return
        progress = getattr(self, 'progress', None)
        if progress is None or progress.data['tutorial_experience'] != 1:
            return
        if self._courtyard():
            self._starter_xp_courtyard_frames = getattr(self, '_starter_xp_courtyard_frames', 0) + 1
            if self._starter_xp_courtyard_frames >= 2:
                progress.mark(
                    'tutorial_experience_returned', screenshot=self._evidence('first_xp_courtyard_returned')
                )
                self._starter_xp_return_deadline = None
                return
        else:
            self._starter_xp_courtyard_frames = 0
        if time.monotonic() >= deadline:
            evidence = self._evidence('first_xp_courtyard_timeout')
            progress.data['events'].append(
                {'kind': 'first_xp_return_native_restart', 'screenshot': evidence, 'victory_preserved': True}
            )
            progress.save()
            self._starter_xp_return_deadline = None
            # Let Script's normal GameStuckError handler schedule Restart.
            # This is navigation recovery after a saved win, not a takeover
            # or permission to replay the one-off guided XP battle.
            raise GameStuckError('首次经验妖怪已确认胜利，30秒未确认庭院，保留场次并交原生重启接续')

    def get_current_scene(self):
        # This page can retain the catalogue marker used by the legacy
        # courtyard classifier. Resolve its specific title before that marker.
        if vision.match(self.device.image, 'borrow_page') is not None:
            return PlotlineScene.PLOTLINE_SCENE_PRIVILEGES
        explore_map = lambda: (
            self.appear(ExplorationAssets.I_E_MAIN_FLAG, threshold=0.93)
            and self.appear(ExplorationAssets.I_E_SETTINGS_BUTTON, threshold=0.93)
        )
        if self._two(explore_map) and not self._is_story_battle():
            return PlotlineScene.PLOTLINE_SCENE_EXPLORATION
        # A courtyard portrait remains visible behind NPC dialogue. Let the
        # original dialogue/settlement/battle priority run after borrowing.
        return super().get_current_scene()

    def _starter_courtyard_header(self):
        return self.appear(self.I_PAGE_MAIN, threshold=0.93) and self._courtyard_name() is not None

    def win_appear(self, *args, **kwargs):
        # The nickname OCR is a veto on an otherwise positive victory.
        return super().win_appear(*args, **kwargs) and not self._starter_courtyard_header()

    def settlement_click(self, *args, **kwargs):
        if self._starter_courtyard_header():
            return False
        if self._tutorial_result_visible():
            if not self._two(self._tutorial_result_visible):
                return True
            if not getattr(self, '_starter_tutorial_result_clicked', False):
                first = self._evidence('first_xp_result_before_continue')
                self.screenshot()
                if not self._tutorial_result_visible():
                    return True
                proof = {'frames': [first, self._evidence('first_xp_result_confirmed')]}
                progress = getattr(self, 'progress', None)
                tutorial = (
                    getattr(self, '_tutorial_xp_seen', False)
                    or vision.match(self.device.image, 'xp_tutorial_result_xiaobai') is not None
                )
                if tutorial and progress is None:
                    self._starter_unbound_tutorial_win = proof
                elif tutorial and progress.data['tutorial_experience'] == 0:
                    progress.record_victory('tutorial_experience', proof)
                self._level_dirty = True
                self._starter_tutorial_result_clicked = True
                self._starter_tutorial_result_deadline = time.monotonic() + 10
                self._click_area((565, 682, 145, 25), 'starter_first_xp_result_blank_continue')
            elif time.monotonic() > self._starter_tutorial_result_deadline:
                raise GameStuckError('首次经验结算空白继续已单击，10秒未离开，交原生恢复')
            return True
        self._starter_tutorial_result_clicked = False
        return super().settlement_click(*args, **kwargs)

    def _tutorial_result_visible(self):
        return all(
            vision.match(self.device.image, k) is not None
            for k in ('xp_tutorial_result_exp', 'xp_result_victory_header', 'xp_tutorial_result_continue')
        )

    def _first_xp_room(self):
        target = ''.join(word for word, _ in self._words((920, 625, 235, 60)))
        private = ''.join(word for word, _ in self._words((490, 625, 225, 60)))
        return (
            self._word('协战队伍', (40, 5, 245, 65)) is not None
            and target == '目标经验妖怪'
            and re.sub('[（()）]', '', private) == '不公开仅邀请'
            and self._word('挑战', (1150, 580, 125, 100)) is not None
        )

    def handle_team_scene(self):
        if (
            self.progress is not None
            and self.progress.data['tutorial_experience'] == 0
            and self.progress.done('tutorial_experience_entered')
            and self.is_in_prepare(False)
        ):
            self._current_battle_type = 'exploration'
            return self.run_general_battle()
        return super().handle_team_scene()

    def handle_exploration_scene(self):
        if self.progress is None:
            # A stopped task can resume on the exploration map. Bind the
            # current role from courtyard before starting another batch.
            self._return_from_exploration()
        else:
            if not super().handle_exploration_scene():
                return
        # The original story adapter may stop at the chapter/world screen.
        # Starter must re-read the courtyard level after its five-fight batch,
        # otherwise it immediately enters another batch without checking XP.
        if not self.ui_goto(page_main):
            self._retry_navigation('exploration_return', '探索升级批次结束后未确认返回庭院')
        self._clear_navigation_recovery('exploration_return')
        self._level_dirty = True

    def _run_experience_youkai_if_ready(self):
        if self.progress is None:
            return False
        if (
            not self.plotline_main_flag
            or not self.progress.done('level7_handbook')
            or (
                self.plotline_conf.plotline_config.switch_system_shikigami
                and not getattr(self, '_starter_borrow_verified', False)
            )
        ):
            return False
        if self.progress.data['tutorial_experience'] == 0:
            # First = the game's one-off guided run, not normal room creation.
            if self._get_level_cached() < 10:
                return False
            if not self.progress.done('tutorial_experience_entered'):
                if self.progress.done('tutorial_experience_create_submitted'):
                    self._retry_navigation(
                        'first_xp_submitted_unconfirmed',
                        '首次经验已提交创建但胜利未确认，保留现场，不重新开场',
                    )
                if not self.ui_goto(page_team):
                    self._retry_navigation('first_xp_entry', '首次经验妖怪组队入口失败')
                # Recording: select XP -> create private -> confirm -> directly
                # into level-10 preparation. No public room/member wait here.
                child = StarterNormalExperience(self.config, self.device)
                child.owner = self
                child.progress = self.progress
                child._guided_first = True
                if not child.check_zones('经验妖怪') or not child.create_room():
                    self._retry_navigation('first_xp_entry', '首次经验妖怪创建入口未确认')
                if not child.ensure_private():
                    self._retry_navigation('first_xp_entry', '首次经验妖怪未确认不公开，未创建队伍')
                if not child.create_ensure():
                    self._retry_navigation('first_xp_entry', '首次经验妖怪创建确认失败')
                # The known XP creation flow has positively reached prepare /
                # combat. The forced tutorial uses a different kill HUD from
                # normal XP; it must not be the sole gate for victory recording.
                self._tutorial_xp_seen = True
                self.progress.mark('tutorial_experience_entered', screenshot=self._evidence('xp_guide'))
                self._clear_navigation_recovery('first_xp_entry')
                return True
            self._retry_navigation(
                'first_xp_return_unconfirmed', '首次经验妖怪已提交进入但胜利未确认，保留场次，不重新开场'
            )
        if self.progress.data['normal_experience'] >= 2:
            return False
        unavailable = self.progress.data['steps'].get('normal_experience_unavailable', {})
        if unavailable.get('evidence', {}).get('date') == date.today().isoformat():
            return False
        # 建房失败已跳过的日子不再重试，直接交回主线剧情。
        room_failed = self.progress.data['steps'].get('normal_experience_room_failed', {})
        if room_failed.get('evidence', {}).get('date') == date.today().isoformat():
            return False
        # Immediately after the guided run: normal two runs consecutively, no
        # call to Plotline between them. Existing ExperienceYoukai stays at two.
        child = StarterNormalExperience(self.config, self.device)
        child.progress = self.progress
        child.owner = self
        child._experience_completed_count = self.progress.data['normal_experience']
        try:
            child.run()
            self._level_dirty = True
        except PlotlineInsufficientAP:
            raise
        except StarterExperienceRoomFailed as error:
            self._skip_normal_experience(str(error))
            return True
        except StarterExperienceUnavailable:
            if not self.ui_goto(page_main):
                self._retry_navigation('normal_xp_return', '次数不足确认后返回庭院失败')
            return True
        except TaskEnd:
            if self.progress.data['normal_experience'] != 2:
                self._retry_navigation(
                    'normal_xp_entry', '普通经验妖怪子任务退出，但未确认两次胜利或次数不足'
                )
        if self.progress.data['normal_experience'] != 2:
            self._retry_navigation('normal_xp_entry', '普通经验妖怪流程返回但实际胜利数不足两次')
        return True

    def _harvest_mail_after_experience_if_ready(self) -> bool:
        """经验妖怪这一环结束（打完或当天跳过）且等级>15 后，收一次邮件。

        复用主线剧情用的 DailyAltAcc.harvest_mail()。条件不用被起号强制置 False 的
        self.experience_youkai_battle，而用进度里经验妖怪的真实结束标记：
        打满（首次1次+普通2次）或当天次数不足/建房失败跳过都算。
        用 mail_harvested 进度步骤 + mail_flag 保证每个角色只收一次，跨重启有效。
        返回 True 表示本轮已处理邮件，交回主循环重新识别场景。"""
        if self.progress is None or self.progress.done('mail_harvested'):
            return False
        if not self.mail_flag:
            return False
        # 经验妖怪这一环结束即可：真正打完（首次1次+普通2次）或当天明确跳过
        # （次数不足 / 建房失败），两种都算，不再要求必须打满。
        finished = (
            self.progress.data.get('tutorial_experience', 0) >= 1
            and self.progress.data.get('normal_experience', 0) >= 2
        )
        today = date.today().isoformat()
        skipped = any(
            self.progress.data['steps'].get(key, {}).get('evidence', {}).get('date') == today
            for key in ('normal_experience_unavailable', 'normal_experience_room_failed')
        )
        if not (finished or skipped):
            return False
        if self._get_level_cached() <= 15:
            return False
        # 没有可领邮件时不要每轮都跳转，30 秒节流后再试一次。
        last = getattr(self, '_starter_mail_last_try', -30)
        if time.monotonic() - last < 30:
            return False
        self._starter_mail_last_try = time.monotonic()
        # 收邮件要在庭院主界面识别邮件图标。
        if not self.ui_goto(page_main):
            self._retry_navigation('mail_entry', '收邮件前未确认返回庭院')
            return False
        self._clear_navigation_recovery('mail_entry')
        if not self._claim_mail():
            logger.info('一键起号：暂未检测到可领取邮件，稍后重试')
            return False
        self.progress.mark('mail_harvested', screenshot=self._evidence('mail_harvested'))
        self.mail_flag = False
        logger.info('一键起号：经验妖怪完成后已收取邮件')
        time.sleep(1)
        return True

    def handle_main_scene(self):
        if vision.match(self.device.image, 'borrow_page') is not None:
            return self.handle_privileges_scene()
        if self._dismiss_xiaobai_intro():
            return
        # 等级只在战斗/探索结束真正可能升级时由父类置脏并重查。
        # 不能再每轮入口都强制置脏，否则每次进庭院都要连读三帧 OCR。
        level = self._get_level_cached()
        if not level:
            self._fail('头像等级未确认')
        self._verified_level = level
        # The level-1 opening courtyard still belongs to the forced tutorial:
        # the profile tap is ignored or the Xiaobai introduction appears during
        # the transition. Below level 7 preserve the original story flow.
        # Continue the original story below level 7; claim the handbook only
        # at the level-7 borrowing stage. No UID/profile interaction is needed.
        if self.progress is None:
            if level < 7:
                return super().handle_main_scene()
            if self._dismiss_xiaobai_intro():
                return
            if not self._bind_progress():
                return
        if level >= 7 and not self.plotline_main_flag:
            if not self.progress.done('classic_courtyard'):
                started = getattr(self, '_starter_courtyard_change_started', None)
                if started is None:
                    self._starter_courtyard_change_started = time.monotonic()
                elif time.monotonic() - started > 20:
                    self._retry_navigation('courtyard_style', '庭院样式未确认，停止反复识别等级')
                if not self.change_main_scene():
                    return
                self.progress.mark('classic_courtyard', screenshot=self._evidence('classic_courtyard'))
            self.plotline_main_flag = True
        if self.progress.done('complete'):
            self._finish()
        if self.progress.done('insufficient_ap') and not self.progress.done('resource_wrapup_finished'):
            self._wrap_up()
            return
        if (
            level >= 7
            and self.plotline_conf.plotline_config.switch_system_shikigami
            and not getattr(self, '_starter_borrow_verified', False)
            and not getattr(self, '_starter_borrow_entry_given_up', False)
            and time.monotonic() >= getattr(self, '_starter_borrow_entry_deferred_until', 0)
        ):
            self.privileges_flag = False
            if not self._scan_click(self.I_CLICK_TO_PRIVILEGES, window=3, interval=0.7):
                # A single entrance click can finish transitioning while the
                # main-scene handler still owns control. Never seek that
                # courtyard entrance again on the positively known loan page.
                if vision.match(self.device.image, 'borrow_page') is not None:
                    return self.handle_privileges_scene()
                # The entrance can be swallowed by a tutorial overlay or the
                # courtyard can still be transitioning. Save evidence and let
                # the story continue instead of asking for human takeover.
                # Battle preparation rechecks the loaned unit and can send us
                # back here through the existing reborrow recovery path.
                evidence = self._evidence('borrow_entry_not_found')
                deferrals = getattr(self, '_starter_borrow_entry_deferrals', 0) + 1
                self._starter_borrow_entry_deferrals = deferrals
                if deferrals >= 3:
                    self._starter_borrow_entry_given_up = True
                    logger.warning(
                        f'7级借用入口连续{deferrals}轮未确认，本轮停止再找入口，交战前重借兜底；现场：{evidence}'
                    )
                else:
                    self._starter_borrow_entry_deferred_until = time.monotonic() + 20
                    logger.warning(f'7级借用入口未确认，延后20秒再试（{deferrals}/3）；现场：{evidence}')
                return super().handle_main_scene()
            self.handle_privileges_scene()
            return
        if not self.progress.done('level7_handbook') and level >= 7 and self.privileges_flag:
            self._handbook('level7_handbook', True)
            return
        if self._run_experience_youkai_if_ready():
            return
        # 经验妖怪流程返回 False（已打完或当天跳过）后，若等级>15 则补收一次邮件。
        if self._harvest_mail_after_experience_if_ready():
            return
        # Preserve old tutorial/story/NPC movement/borrowing/exploration logic.
        return super().handle_main_scene()

    def _ensure_wrapup_courtyard(self):
        if self._two(self._courtyard):
            return
        if self._two(self._starter_exploration_map):
            self._evidence('wrapup_exploration_map_before_back')
            # The public navigator may mistake the map's buff icon for court.
            # Only this positively identified map authorizes its native back.
            self.click(GameUiAssets.I_BACK_YOLLOW)
        else:
            self.ui_goto(page_main)
        if not self._wait(self._courtyard, 20) or not self._two(self._courtyard):
            self._retry_navigation('wrapup_courtyard', '体力不足后未确认真正返回庭院，未进入成就或消费')
        self._evidence('wrapup_courtyard_confirmed')
        self._clear_navigation_recovery('wrapup_courtyard')

    def _wrap_up(self):
        self.progress.require_resolved_purchase()
        if self.progress.done('resource_wrapup_finished'):
            return
        if not self.progress.done('insufficient_ap'):
            self._fail('未确认体力不足，不能提前领取成就或消费')
        self._ensure_wrapup_courtyard()
        self._achievements()
        # 先收邮件再读勾玉判定礼包：邮件里的勾玉要计入余额，否则会用偏低的
        # 勾玉误判"不符合礼包条件"，错过本可购买的礼包。该方法自身幂等、
        # 30秒节流、且要求经验妖怪结束+等级>15，不满足时快速返回不影响收尾。
        if self._harvest_mail_after_experience_if_ready():
            self._ensure_wrapup_courtyard()
        options = self.config.account_starter.account_starter_config
        if options.pack_choice != 'free_only':
            if not self._same_role():
                self._fail('购买前未能重新确认当前角色，未进入商店')
            self._purchase()
            self._ensure_wrapup_courtyard()
        self._level_dirty = True
        self.progress.mark('resource_wrapup_finished', screenshot=self._evidence('resource_wrapup_finished'))
        # Try normal story again: achievements/pack may have supplied AP. The
        # next positively confirmed exhaustion finishes without another claim.

    def _same_role(self):
        # Revalidate after navigation before authorizing any spend.
        for i in range(2):
            if i:
                self.screenshot()
            if not self._courtyard():
                return False
            names = self._courtyard_name_candidates()
            if (
                len(names) != 1
                or self.progress.identity != 'courtyard_role:' + self.config.config_name + ':' + names.pop()
            ):
                return False
        return True

    def _finish(self):
        self.config.store.patch_user_field(
            self.config.config_name, ('account_starter', 'scheduler', 'enable'), False
        )
        self.config.account_starter.scheduler.enable = False
        raise TaskEnd('AccountStarter')

    def run(self):
        original_device = self.device
        self.device = RangedDevice(original_device)
        try:
            return self._run_starter()
        except StarterStateError as error:
            self._fail(str(error))
        finally:
            self.device = original_device

    def _run_starter(self):
        # Native task reloads may reuse the imported vision helper. Refresh
        # this task's resource cache once at its boundary, never every frame.
        vision.resources.cache_clear()
        vision.template.cache_clear()
        vision.claim_motion_templates.cache_clear()
        options = self.config.account_starter.account_starter_config
        self.progress = None
        self._verified_level = 0
        self._tutorial_xp_seen = False
        self._level_dirty = True
        self._level_cache = 0
        self._name_failures = 0
        self._starter_mail_last_try = -30
        self._starter_unbound_tutorial_win = None
        self._starter_xp_return_deadline = None
        self._starter_tutorial_result_clicked = False
        self.mail_flag = True
        self._starter_bootstrap_steps = {}
        self._starter_borrow_verified = False
        self._starter_borrow_entry_given_up = False
        self._starter_borrow_entry_deferred_until = 0
        self._starter_borrow_entry_deferrals = 0
        self.plotline_main_flag = False
        self._starter_team_verified = set()
        self._starter_team_scans = 0
        self.plotline_conf = self.config.plotline.model_copy(deep=True)
        self.plotline_conf.plotline_config.switch_system_shikigami = options.switch_system_shikigami
        self.plotline_conf.plotline_config.exploration_battle_lock = options.exploration_battle_lock
        self.plotline_conf.plotline_config.experience_youkai_battle = False
        self.experience_youkai_battle = False
        self._reset_shikigami_switch_flags(options.switch_system_shikigami)
        duration = options.limit_time
        self._starter_deadline = (
            time.monotonic() + duration.hour * 3600 + duration.minute * 60 + duration.second
        )
        logger.info('一键起号，当前角色，首次经验 1 场、普通经验 2 场，礼包策略 %s', options.pack_choice)
        while time.monotonic() < self._starter_deadline:
            try:
                self.screenshot()
                if vision.page(self.device.image, 'book'):
                    # Native restart may leave the existing handbook open.
                    # Return to bind the actual courtyard role before resuming.
                    if self._two(lambda: vision.page(self.device.image, 'book')):
                        self._back_from_known_page()
                    continue
                if self._dismiss_xiaobai_intro():
                    continue
                if self._advance_starter_explanation():
                    continue
                if self._confirm_exploration_exit_modal() or self._advance_xiaobai_dialogue():
                    continue
                scene = self.get_current_scene()
                self.unknow_cnt = self.unknow_cnt + 1 if scene == PlotlineScene.PLOTLINE_SCENE_UNKNOWN else 0
                self.handle_scene(scene)
            except StarterReborrowRequired as reason:
                self._recover_missing_borrowed_unit(reason)
                continue
            except PlotlineInsufficientAP:
                self._on_exhaustion()
            except TaskEnd as end:
                if str(end) == 'AccountStarter':
                    raise
                logger.info('主线子流程结束，继续核对一键起号目标')
        self._fail('达到本任务运行时限，保留断点')

    def _on_exhaustion(self):
        if self.progress is None:
            self._fail('体力不足但角色身份尚未绑定')
        if self.progress.done('resource_wrapup_finished'):
            self.progress.mark('complete', reason='再次确认体力不足', screenshot=self._evidence('complete'))
            self._finish()
        self.progress.mark('insufficient_ap', screenshot=self._evidence('insufficient_ap'))
        self._wrap_up()
