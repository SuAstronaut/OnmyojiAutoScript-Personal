"""一键起号的经验妖怪流程。沿用本地组队、战斗资源，断点和调度归起号任务。"""

import time

from tasks.AccountStarter import vision
from tasks.ExperienceYoukai.script_task import ScriptTask as ExperienceTask
from tasks.GameUi.page import page_main, page_team
from tasks.Plotline.assets import PlotlineAssets
from tasks.Restart.assets import RestartAssets


class StarterExperienceUnavailable(RuntimeError):
    """游戏明确提示无法入场，实际胜场数不变。"""


class StarterExperienceRoomFailed(RuntimeError):
    """普通建房未完成，由主任务记录原因并返回庭院。"""


class StarterNormalExperience(ExperienceTask):
    owner = None
    progress = None
    _guided_first = False

    def screenshot(self):
        if time.monotonic() >= self.owner._starter_deadline:
            self.owner._fail('经验妖怪达到起号任务运行时限')
        super().screenshot()
        self.owner._check_starter_ap(self.screenshot)
        return self.device.image

    def _matches(self, name):
        return vision.match(self.device.image, name) is not None

    def _zone_guide(self):
        return self._matches('xp_first_zone_highlight') and self._matches('xp_first_zone_pointer')

    def _zone_selected(self):
        # 共享的 O_GR_ZONES_NAME.keyword 不能改写，避免影响下一个独立任务。
        title = self.O_GR_ZONES_NAME.ocr(self.device.image) or ''
        return '经验妖怪' in ''.join(title.split())

    def check_zones(self, name):
        """限定列表滑动次数和标题确认时间。新手遮罩存在时禁止滚动其背景。"""
        if name != '经验妖怪':
            return False
        self.screenshot()
        if self._guided_first and (self._zone_guide() or self._matches('xp_first_create_highlight')):
            return True
        if self._zone_selected():
            return True
        position = self.list_find(self.L_TEAM_LIST, name, max_swipe=6)
        if not position:
            return False
        self.device.click(*position, control_name='starter_xp_select_zone')
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            self.screenshot()
            if self._guided_first and (self._zone_guide() or self._matches('xp_first_create_highlight')):
                return True
            if self._zone_selected():
                return True
            time.sleep(0.25)
        return False

    def _guided_create_dialog(self):
        # 同一套标题、权限和等级模板必须同时命中，防止暗背景上的小按钮误报。
        return any(
            all(
                self._matches(key + suffix)
                for key in ('xp_create_title', 'xp_create_permissions', 'xp_create_levels')
            )
            for suffix in ('', '_bright')
        )

    def _create_button_visible(self):
        return (
            any(
                self._matches(key)
                for key in (
                    'xp_create_confirm_left',
                    'xp_create_button_edge_bright',
                    'xp_create_button_edge_guided',
                )
            )
            or self.owner._word('创建', (560, 480, 190, 70)) is not None
        )

    def create_room(self):
        """建房入口只点一次。先判断前景弹窗，再处理指引或普通组队页。"""
        deadline = time.monotonic() + (30 if self._guided_first else 20)
        opened = zone_clicked = False
        next_quota_check = 0
        while time.monotonic() < deadline:
            self.screenshot()
            if self._guided_first and self.owner._advance_starter_explanation():
                continue
            if self._guided_create_dialog():
                if self.owner._two(self._guided_create_dialog):
                    return True
                continue
            if self._guided_first:
                if not zone_clicked and self.owner._two(self._zone_guide):
                    self.owner._evidence('first_xp_zone_guide')
                    self.owner._click_area((185, 450, 125, 29), 'starter_first_xp_select_zone')
                    zone_clicked = True
                    opened = False
                elif not opened and self.owner._two(lambda: self._matches('xp_first_create_highlight')):
                    self.owner._click_area((1005, 605, 120, 34), 'starter_first_xp_open_create')
                    opened = True
            elif not opened and self.appear(self.I_CREATE_ROOM) and self._zone_selected():
                # BaseTask.click 未传 interval 时即便已发送输入也返回 False。
                self.click(self.I_CREATE_ROOM)
                opened = True
            elif time.monotonic() >= next_quota_check:
                # 只在等候弹窗时检查次数，避免每次截图都跑 OCR 或嵌套截图。
                self.owner._check_normal_xp_quota()
                next_quota_check = time.monotonic() + 0.5
            time.sleep(0.2)
        return False

    def _permission_checked(self):
        if self._guided_first:
            return self._matches('xp_private_checked') or self._matches('xp_private_checked_bright')
        return self.appear(self.I_ENSURE_PUBLIC) or self.appear(self.I_ENSURE_PUBLIC_2)

    def _set_permission(self, unchecked):
        deadline = time.monotonic() + 10
        clicked = False
        while time.monotonic() < deadline:
            self.screenshot()
            if self._guided_first and self.owner._advance_starter_explanation():
                continue
            if self._guided_create_dialog():
                if self._permission_checked():
                    return True
                if not clicked:
                    for rule in unchecked:
                        if self.owner._two(
                            lambda: self._guided_create_dialog() and self.appear(rule, threshold=0.93)
                        ):
                            self.click(rule)
                            clicked = True
                            break
            time.sleep(0.2)
        return False

    def ensure_private(self):
        return self._guided_first and self._set_permission((self.I_ENSURE_PRIVATE_FALSE_2,))

    def ensure_public(self):
        return not self._guided_first and self._set_permission(
            (self.I_ENSURE_PUBLIC_FALSE, self.I_ENSURE_PUBLIC_FALSE_2)
        )

    def create_ensure(self):
        def ready():
            return (
                self._guided_create_dialog() and self._permission_checked() and self._create_button_visible()
            )

        if not self.owner._two(ready):
            return False
        # 两个流程均使用同一版创建窗口。新手引导的手指会遮住按钮右半部分。
        if self._guided_first:
            step = 'tutorial_experience_create_submitted'
            if self.progress.done(step):
                return False
            self.progress.mark(step, screenshot=self.owner._evidence('first_xp_create_submit'))
        self.owner._click_area((570, 495, 58, 28), 'starter_xp_create_confirm')
        if self._guided_first:
            return self._enter_guided_battle()
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            self.screenshot()
            if self.is_in_room(False):
                return True
            self.owner._check_normal_xp_quota()
            time.sleep(0.4)
        return False

    def _enter_guided_battle(self):
        challenged = False

        def ready():
            nonlocal challenged
            if self.owner._advance_starter_explanation():
                return False
            if not challenged and self.owner._two(self.owner._first_xp_room):
                self.owner._tutorial_xp_seen = True
                self.owner._evidence('first_xp_private_room_before_challenge')
                self.owner._click_area((1165, 602, 80, 54), 'starter_first_xp_room_challenge')
                challenged = True
                return False
            return not self._guided_create_dialog() and (
                self.owner.is_in_prepare(False) or self.owner._is_story_battle()
            )

        return self.owner._wait(ready, 20)

    def _start_public_battle(self):
        # 原生组队等人 50 秒。即使房间识别一直失败，也必须在固定时限内返回。
        wait_until = time.monotonic() + 50
        deadline = wait_until + 10
        clicked = False
        while time.monotonic() < deadline:
            self.screenshot()
            if self.is_in_room(False):
                if not clicked and (time.monotonic() >= wait_until or not self.appear(self.I_ADD_5_1)):
                    clicked = self.appear_then_click(self.I_FIRE, threshold=0.7)
                    if clicked:
                        deadline = time.monotonic() + 15
            elif self.is_in_prepare(False) or self.owner._is_story_battle():
                return True
            time.sleep(0.25)
        return False

    def battle_before(self, *args, **kwargs):
        self.owner._current_battle_type = 'exploration'
        return self.owner.battle_before(*args, **kwargs)

    def _victory(self):
        return (
            self.appear(self.I_EXP_WIN, threshold=0.93) or self.appear(self.I_DE_WIN, threshold=0.93)
        ) and not self.owner._starter_courtyard_header()

    def battle_wait(self, random_click_swipt_enable):
        """两次独立截图确认胜利。先落盘，再点结算，避免重启时重复打已确认场次。"""
        self.device.stuck_record_add('BATTLE_STATUS_S')
        self.device.click_record_clear()
        auto_attempts = 0
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            self.screenshot()
            if self.appear(self.I_FALSE):
                return False
            if self._victory():
                first = self.owner._evidence('normal_experience_victory_first')
                self.screenshot()
                if not self._victory() or self.appear(self.I_FALSE):
                    continue
                second = self.owner._evidence('normal_experience_victory_second')
                self.progress.record_victory('normal_experience', {'frames': [first, second]})
                self.owner._level_dirty = True
                self.owner._clear_navigation_recovery('normal_xp_entry')
                self.owner._clear_navigation_recovery('normal_xp_battle_result')
                return self._dismiss_victory()
            if self.appear(self.I_PREPARE_HIGHLIGHT):
                if self.owner._requires_preparation_team_check():
                    return False
                self.click(self.I_PREPARE_HIGHLIGHT, interval=1)
            elif auto_attempts < 4 and self.appear_then_click(PlotlineAssets.I_CLICK_TO_AUTO, interval=1):
                auto_attempts += 1
        return False

    def _dismiss_victory(self):
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            if not self._victory():
                return True
            if not self.appear_then_click(self.I_EXP_WIN, interval=1, threshold=0.93):
                self.appear_then_click(self.I_DE_WIN, interval=1, threshold=0.93)
            self.screenshot()
        return False

    def _return_to_navigation(self):
        # 识别到庭院或组队页即交还导航，不在已知页面固定空等五秒。
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            self.screenshot()
            if self.appear_then_click(PlotlineAssets.I_PAGE_CLICK_ANY, interval=1):
                continue
            if self.appear_then_click(RestartAssets.I_LOGIN_LOGIN_CANCEL_BIND_PHONE, interval=1):
                continue
            if self.appear_then_click(RestartAssets.I_LOGIN_LOGIN_GOTO_BIND_PHONE, interval=1):
                continue
            if self.appear(self.I_CHECK_TEAM) or self.appear(RestartAssets.I_LOGIN_COURTYARD):
                break
            time.sleep(0.2)
        self.ui_get_current_page()

    def run(self):
        """只跑角色断点中缺少的普通胜场。起号沿用当前阵容，不改独立任务配置和调度。"""
        count = self.progress.data['normal_experience']
        if (
            self._guided_first
            or self.progress.data['tutorial_experience'] != 1
            or type(count) is not int
            or not 0 <= count <= 2
            or getattr(self, '_experience_completed_count', count) != count
        ):
            raise ValueError('经验妖怪断点与当前角色或阶段不一致')
        if count == 2:
            return True
        for before in range(count, 2):
            self._return_to_navigation()
            if not self.ui_goto(page_team) or not self.check_zones('经验妖怪'):
                self.owner._retry_navigation('normal_xp_entry', '普通经验妖怪组队页或副本名未确认')
                return False
            if not self.create_room() or not self.ensure_public() or not self.create_ensure():
                raise StarterExperienceRoomFailed('未确认普通经验妖怪公开房间创建成功')
            if not self._start_public_battle():
                raise StarterExperienceRoomFailed('普通经验妖怪未确认进入准备页或战斗')
            if self.run_general_battle() is not True or self.progress.data['normal_experience'] != before + 1:
                self.owner._retry_navigation(
                    'normal_xp_battle_result', '普通经验妖怪胜利或结算未确认，保留断点'
                )
                return False
        self._return_to_navigation()
        if not self.ui_goto(page_main):
            self.owner._retry_navigation('normal_xp_return', '普通经验妖怪结束后返回庭院失败')
            return False
        return True
