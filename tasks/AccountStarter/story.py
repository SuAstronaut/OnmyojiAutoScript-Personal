"""起号专用的剧情、引导与单人探索适配，普通 Plotline 仍用原实现。"""

import time
from copy import copy
from datetime import time as clock_time
from datetime import timedelta
from enum import Enum, auto
from functools import cached_property

import cv2
from module.atom.image import RuleImage
from module.exception import GameStuckError, TaskEnd
from tasks.AccountStarter import story_assets as guide
from tasks.ExperienceYoukai.assets import ExperienceYoukaiAssets
from tasks.Exploration.assets import ExplorationAssets
from tasks.Exploration.base import Scene
from tasks.Exploration.config import AutoRotate, ExplorationLevel, UpType
from tasks.Exploration.solo import SoloExploration
from tasks.GameUi.assets import GameUiAssets
from tasks.Plotline.script_task import PlotlineScene
from tasks.Plotline.script_task import ScriptTask as PlotlineTask
from tasks.Restart.assets import RestartAssets


class PlotlineInsufficientAP(TaskEnd):
    """仅在有明确的体力耗尽证据时通知外层领取资源。"""


class _GuideScene(Enum):
    HANDLED = auto()
    CART = auto()


class _ResumeStory(Exception):
    """新手引导接管了探索画面，必须原地交回主循环。"""


class _ExplorationSession:
    """同时隔离 open_expect_level 读取的 .exploration 和 _config 使用的 .model。"""

    def __init__(self, source, lock_team):
        self._source = source
        self.exploration = source.model.exploration.model_copy(deep=True)
        self.model = source.model.model_copy(update={'exploration': self.exploration})
        options = self.exploration.exploration_config
        options.exploration_level = ExplorationLevel.AUTO
        options.auto_rotate = AutoRotate.no
        options.up_type = UpType.ALL
        options.minions_cnt = 5
        options.limit_time = clock_time(minute=10)
        self.exploration.scrolls.scrolls_enable = False
        battle = self.exploration.general_battle_config
        battle.lock_team_enable = lock_team
        battle.preset_enable = False
        battle.green_enable = False

    def __getattr__(self, name):
        return getattr(self._source, name)


class _StarterExploration(SoloExploration):
    """保留本地单刷的章节选择、首领退场和安全返回。"""

    _returning = False

    def __init__(self, owner):
        self.owner = owner
        lock = (
            owner.plotline_conf.plotline_config.exploration_battle_lock
            and not owner._requires_preparation_team_check()
        )
        super().__init__(_ExplorationSession(owner.config, lock), owner.device)
        self.limit_time = timedelta(minutes=10)

    @property
    def _config(self):
        # BaseExploration 首次访问会强制锁队，起号时须先让式神上场。
        return self.config.exploration

    def screenshot(self):
        # 父任务统一检查运行时限、体力购买弹窗和角色进度。
        self._reward_safe_rules = None
        return self.owner.screenshot()

    def battle_before(self, *args, **kwargs):
        return self.owner.battle_before(*args, **kwargs)

    def battle_wait(self, *args, **kwargs):
        return self.owner.battle_wait(*args, **kwargs)

    def get_current_scene(self, reuse_screenshot=True):
        scene = super().get_current_scene(reuse_screenshot)
        if not self._returning and scene in (Scene.UNKNOWN, Scene.WORLD, Scene.TEAM):
            if (
                self.owner._cart_visible()
                or self.owner._is_plotline_guide()
                or (scene == Scene.UNKNOWN and self.owner._courtyard())
            ):
                raise _ResumeStory
        return scene

    def quit_explore(self, *args, **kwargs):
        self._returning = True
        try:
            return super().quit_explore(*args, **kwargs)
        finally:
            self._returning = False

    def appear(self, target, *args, **kwargs):
        # run_solo 原生分支在单帧命中时直接关闭并抛出普通 Exception。
        # 在同一检测点复核，拒绝用任意异常、超时或一次动画帧触发成就领取。
        found = super().appear(target, *args, **kwargs)
        if not found or target is not self.I_E_MAIN_SUSHI:
            return found
        time.sleep(0.35)
        self.screenshot()
        if not super().appear(target):
            return False
        if not super().appear(self.I_UI_BACK_RED):
            raise GameStuckError('体力提示未确认关闭按钮，停止探索')
        self.click(self.I_UI_BACK_RED)
        for _ in range(8):
            self.screenshot()
            if not super().appear(target):
                self.screenshot()
                if not super().appear(target):
                    self.quit_explore(safe_solo=True)
                    raise PlotlineInsufficientAP('探索连续两帧确认体力不足')
        raise GameStuckError('体力提示关闭未确认')


class StarterStory(PlotlineTask):
    """由 AccountStarter 管理角色和断点，剧情只负责推进当前场景。"""

    def handle_exploration_scene(self):
        self._current_battle_type = 'exploration'
        solo = _StarterExploration(self)
        self._solo_exploration = solo
        try:
            solo.run_solo()
        except _ResumeStory:
            return False
        finally:
            self._level_dirty = True
            self._solo_exploration = None
            self.exploration_flag = False
        return True

    def _return_from_exploration(self):
        if self._confirm_exploration_exit_modal():
            return
        if any(
            self.appear(rule)
            for rule in (
                ExplorationAssets.I_E_MAIN_FLAG,
                ExplorationAssets.I_E_SETTINGS_BUTTON,
                ExplorationAssets.I_E_AUTO_ROTATE_ON,
                ExplorationAssets.I_E_AUTO_ROTATE_OFF,
            )
        ):
            _StarterExploration(self).quit_explore(safe_solo=True)

    def _confirm_exploration_exit_modal(self):
        def visible():
            return all(self.appear(r) for r in (guide.EXIT_TITLE, guide.EXIT_CANCEL, guide.EXIT_OK))

        if not visible():
            return False
        self.screenshot()
        if not visible():
            return True
        self.click(guide.EXIT_OK)
        deadline = time.monotonic() + 8
        absent = 0
        while time.monotonic() < deadline:
            self.screenshot()
            absent = 0 if visible() else absent + 1
            if absent == 2:
                return True
        raise GameStuckError('退出探索确认后弹窗未消失')

    def _is_valid_level(self, level):
        previous = self._level_cache
        return type(level) is int and 1 <= level <= 60 and (not previous or previous <= level <= previous + 5)

    def get_character_level_with_multiple_attempts(self):
        # 等级会决定领取、借用和建房。两个新帧一致即可，第三帧只用来裁决分歧。
        levels = set()
        for attempt in range(3):
            if attempt:
                time.sleep(0.2)
            self.screenshot()
            if not self.appear(self.I_PAGE_MAIN):
                continue
            for rule in (self.O_CHARACTER_LEVEL, guide.LEVEL_BADGE, guide.LEVEL_WIDE):
                level = rule.ocr(self.device.image)
                if self._is_valid_level(level):
                    if level in levels:
                        return level
                    levels.add(level)
                    break
        return 0

    def change_main_scene(self):
        if self.appear(self.I_PLOTLINE_OLD_MAIN_CHECK):
            return True
        if not (
            self.appear(guide.CATALOG)
            or self.appear(self.I_PLOTLINE_NEW_MAIN_CHECK)
            or self.appear(self.I_PLOTLINE_NEW_MAIN_CHECK_2)
        ):
            return False
        deadline = time.monotonic() + 45
        selected = applied = False
        while time.monotonic() < deadline:
            self.screenshot()
            if self.appear(guide.CATALOG):
                if applied:
                    self.appear_then_click(self.I_UI_BACK_YELLOW, interval=1)
                elif self.appear(self.I_PAGE_MAIN_CHANGE):
                    if selected and self.appear(self.I_FLAG_USED):
                        applied = True
                    elif selected and self.appear(guide.APPLY):
                        self.click(guide.APPLY, interval=1)
                    elif self.appear_then_click(self.I_MAIN_SELECT, interval=1):
                        selected = True
                    elif not selected and self.appear(self.I_SWIPE_START):
                        swipe = copy(self.S_SWIPE_MAIN_CHANGE)
                        swipe.roi_front = tuple(self.I_SWIPE_START.roi_front)
                        self.swipe(swipe, interval=2)
                else:
                    for tab in (guide.COURTYARD, guide.SCENES, guide.INTERFACE):
                        if self.appear(tab):
                            self.click(tab, interval=1)
                            break
            elif self.appear(self.I_PAGE_MAIN):
                if applied or self.appear(self.I_PLOTLINE_OLD_MAIN_CHECK):
                    return True
                if not self._close_courtyard_popup() and not self.appear_then_click(
                    self.I_TO_COLLET_2, interval=1
                ):
                    self.appear_then_click_leftmost(self.I_TO_COLLET, interval=1)
            time.sleep(0.2)
        raise GameStuckError('45 秒内未确认切换经典庭院')

    def _advance_xiaobai_dialogue(self):
        def spoken_line():
            if not self.appear(guide.SPEAKER):
                return ''
            return ''.join(guide.LINE.detect_text(self.device.image).split())

        line = spoken_line()
        if sum('\u4e00' <= ch <= '\u9fff' for ch in line) < 4:
            return False
        if time.monotonic() >= getattr(self, '_next_line_at', 0):
            self.screenshot()
            if spoken_line() == line:
                self.device.click(640, 630, control_name='STARTER_XIAOBAI')
                self._next_line_at = time.monotonic() + 1.2
        return True

    def _cinema(self):
        # 标题、另一按钮和目标按钮需同时出现，防止在无关确认框上盲点。
        for rules in (
            (guide.AUDIO, guide.AUDIO_OK, guide.AUDIO_CANCEL),
            (guide.DLC, GameUiAssets.I_DLC_EXIT),
            (guide.SUMMARY, guide.SUMMARY_CANCEL, guide.SUMMARY_OK),
            (guide.MOVIE_SEND, guide.MOVIE_SKIP),
        ):
            if all(self.appear(r) for r in rules):
                self.screenshot()
                if all(self.appear(r) for r in rules):
                    self.click(rules[-1], interval=2)
                return True
        return False

    def _dialogue_marker(self, *rules):
        """移动中的目标要在新帧上再次定位，多个不相交的目标都不点击。"""
        if time.monotonic() < getattr(self, '_walking_until', 0):
            return True

        def locate(rule):
            matches = rule.match_all_any(self.device.image)
            if not matches:
                return None
            _, x, y, w, h = max(matches, key=lambda m: m[0])
            if any(abs(x - mx) >= w or abs(y - my) >= h for _, mx, my, _, _ in matches):
                return None
            return int(x + w // 2), int(y + h // 2)

        for rule in rules:
            first = locate(rule)
            if first is None:
                continue
            time.sleep(0.15)
            self.screenshot()
            second = locate(rule)
            if second and max(abs(a - b) for a, b in zip(first, second)) <= 8:
                self.device.click(*second, control_name=rule.name)
                self._walking_until = time.monotonic() + 2
            return True
        return False

    def _is_plotline_guide(self):
        return any(
            self.appear(rule)
            for rule in (
                self.I_CHECK_YOUKI,
                self.I_CLICK_CURSOR,
                self.I_PAGE_CLICK_ANY2,
                self.I_PAGE_CLICK_ANY3,
            )
        )

    def _cart_visible(self):
        return any(
            self.appear(r) for r in (guide.CART_START, guide.CART_FIRST, guide.CART_NEXT, guide.CART_END)
        )

    def _cart_step(self):
        if self.appear(guide.CART_END):
            self.appear_then_click(self.I_BACK_YOLLOW, interval=1)
        elif self.appear(guide.CART_START):
            self.screenshot()
            if self.appear(guide.CART_START, interval=7):
                self.device.long_click(
                    *guide.CART_START.front_center(), duration=5, control_name=guide.CART_START.name
                )
        elif self.appear(guide.CART_FIRST):
            self.click(guide.CART_FIRST, interval=1)
        else:
            self.appear_then_click(guide.CART_NEXT, interval=1)

    def _advance_dialogue(self):
        if self._enter_exploration():
            return True
        if self.appear(self.I_PAGE_SKIP):
            if self.appear(self.I_CHECK_TICK):
                self.click(self.I_PAGE_SKIP, interval=1)
            else:
                self.appear_then_click(self.I_CHECK_UNTICK, interval=1)
            return True
        for rule in (self.I_CLICK_JUMP, self.I_CLICK_JUMP2):
            if self.appear(rule):
                self._walking_until = 0
                self._search_moves = 0
                self.click(rule, interval=1)
                return True
        extra = (guide.RIGHT_EDGE,) if self.appear(self.I_BACK_BATTLE) else ()
        if self._dialogue_marker(self.I_CLICK_DIALOGUE_2, guide.QUESTION, *extra, self.I_CLICK_CURSOR):
            return True
        for rule in (
            self.I_PAGE_CLICK_ANY2,
            self.I_PAGE_CLICK_ANY3,
            ExperienceYoukaiAssets.I_EXP_WIN,
            self.I_CLICK_EYE,
            self.I_CLICK_EYE_2,
            self.I_CLICK_SPEED_X2,
            self.I_PAGE_CLICK_ANY,
            self.I_CLICK_CV,
            GameUiAssets.I_CLICK_REFUSE,
            RestartAssets.I_LOGIN_LOGIN_CANCEL_BIND_PHONE,
        ):
            if self.appear(rule):
                self.click(rule, interval=1)
                return True
        return False

    def _enter_exploration(self):
        if not self.appear(self.I_CLICK_TO_EXPLORATION):
            return False
        if self.click(self.I_CLICK_TO_EXPLORATION, interval=1):
            self.exploration_flag = True
            self.page_main_timeout = 0
            self._wait_exploration_entrance_after_click()
        return True

    def get_current_scene(self):
        """每帧只分派一次，动作后由外层重新截图，避免重复扫描旧帧。"""
        if self._cinema():
            return _GuideScene.HANDLED
        if self.appear(ExplorationAssets.I_E_ENTRANCE) and self.appear(
            ExplorationAssets.I_E_EXPLORATION_CLICK
        ):
            self.exploration_flag = True
            return PlotlineScene.PLOTLINE_SCENE_EXPLORATION
        if self.is_in_settlement() or self._tutorial_result_visible():
            return PlotlineScene.PLOTLINE_SCENE_SETTLEMENT
        if self._is_story_battle():
            return PlotlineScene.PLOTLINE_SCENE_BATTLE
        if self._cart_visible():
            return _GuideScene.CART
        if self.appear(guide.CATALOG):
            # 断点重启恰在图鉴时，先回庭院重新确认身份。
            self.appear_then_click(self.I_UI_BACK_YELLOW, interval=1)
            return _GuideScene.HANDLED
        if self._advance_dialogue() or self.appear(self.I_CHECK_YOUKI):
            return _GuideScene.HANDLED
        if self.appear(self.I_PAGE_EXP_BATTLE):
            return PlotlineScene.PLOTLINE_SCENE_TEAM
        if any(
            self.appear(r)
            for r in (
                self.I_PREPARE_HIGHLIGHT,
                self.I_CLICK_TO_AUTO,
                ExplorationAssets.I_NORMAL_BATTLE_BUTTON,
                ExplorationAssets.I_BOSS_BATTLE_BUTTON,
                self.I_CLICK_BATTLE,
            )
        ):
            return PlotlineScene.PLOTLINE_SCENE_BATTLE
        if self.exploration_flag and (
            self.appear(ExplorationAssets.I_E_EXPLORATION_CLICK) or self.appear(self.I_CHECK_EXPLORATION)
        ):
            return PlotlineScene.PLOTLINE_SCENE_EXPLORATION
        if self.appear(self.I_PAGE_PRIVILEGES):
            return PlotlineScene.PLOTLINE_SCENE_PRIVILEGES
        if self.appear(self.I_PAGE_MAIN):
            return PlotlineScene.PLOTLINE_SCENE_MAIN
        if any(
            self.appear(r) and self.appear_rgb(r)
            for r in (self.I_PAGE_SUMMON, self.I_PAGE_SUMMON2, self.I_PAGE_SUMMON_2, self.I_PAGE_SUMMON_DRAW)
        ):
            return PlotlineScene.PLOTLINE_SCENE_SUMMON
        if self._dialogue_marker(self.I_CLICK_DIALOGUE_1, guide.LEFT_EDGE):
            return _GuideScene.HANDLED
        if self.appear_then_click(self.I_CLICK_LV, interval=1):
            self.exploration_flag = True
            return _GuideScene.HANDLED
        return PlotlineScene.PLOTLINE_SCENE_UNKNOWN

    def handle_scene(self, scene):
        if scene == PlotlineScene.PLOTLINE_SCENE_SETTLEMENT:
            self._level_dirty = True
        if scene == _GuideScene.HANDLED:
            time.sleep(0.2)
        elif scene == _GuideScene.CART:
            self._cart_step()
        else:
            super().handle_scene(scene)

    def handle_main_scene(self):
        # 借用、经验、邮件均由起号层决定，避免父类再借跑一次独立任务。
        if self._enter_exploration() or self._close_courtyard_popup():
            self.page_main_timeout = 0
            return
        if self.appear_then_click(self.I_CLICK_LV, interval=1):
            self.exploration_flag = True
            self.page_main_timeout = 0
            # 点击“提升等级”后前往按钮可能延迟出现。页面变化时退出，避免点底层控件。
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                self.screenshot()
                if self._enter_exploration() or not self.appear(self.I_PAGE_MAIN):
                    break
                time.sleep(0.2)
            return
        if self._dialogue_marker(self.I_CLICK_DIALOGUE_1, guide.LEFT_EDGE):
            self.page_main_timeout = 0
            return
        self.page_main_timeout += 1
        if self.page_main_timeout >= 30:
            raise GameStuckError('庭院剧情目标持续未出现')
        time.sleep(0.3)

    def handle_unknown_scene(self):
        if self.unknow_cnt < 3:
            time.sleep(0.3)
            return
        if self.appear(self.I_BACK_BATTLE):
            moves = getattr(self, '_search_moves', 0)
            if moves >= 4:
                raise GameStuckError('未找到被遮挡的剧情目标')
            self.device.click(100 if moves < 2 else 1180, 500, control_name='STARTER_SEARCH_NPC')
            self._search_moves = moves + 1
            self._walking_until = time.monotonic() + 2
        elif not self.appear(GameUiAssets.I_CHECK_TEAM):
            if not self.appear_then_click(self.I_CLICK_BACK_RED, interval=3):
                self.appear_then_click(self.I_UI_BACK_YELLOW, interval=3)

    def _is_story_battle(self):
        # 新手战斗不一定有倍速图标。退出图标同时存在于准备页，不能单用。
        return self.is_in_real_battle(False) or (
            self.appear(self.I_CLICK_AUTO)
            and self.appear(self.I_EXIT)
            and not self.appear(self.I_PREPARE_HIGHLIGHT)
        )

    def handle_team_scene(self):
        # 不能用普通剧情的直接准备，必须经过起号的上场检查。
        if self.is_in_prepare(False) or self._is_story_battle():
            self._current_battle_type = 'exploration'
            self.run_general_battle()
        else:
            time.sleep(0.2)

    def handle_battle_scene(self):
        self._current_battle_type = 'plotline'
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            self.screenshot()
            if self._confirm_exploration_exit_modal() or self.is_in_settlement():
                return
            if self._is_story_battle() or self.appear(self.I_CLICK_TO_AUTO) or self.is_in_prepare(False):
                self.run_general_battle()
                return
            for rule in (
                ExplorationAssets.I_NORMAL_BATTLE_BUTTON,
                ExplorationAssets.I_BOSS_BATTLE_BUTTON,
                self.I_CLICK_BATTLE,
            ):
                if self.appear_then_click(rule, interval=1):
                    break

    def battle_before(self, buff, config, timeout=10):
        """子类负责两只式神的上场证据及重借。未确认时绝不点击准备。"""
        deadline = time.monotonic() + timeout
        team_deadline = None
        while time.monotonic() < deadline:
            self.screenshot()
            if self._is_story_battle() or self.is_in_settlement():
                return True
            if self.appear_then_click(self.I_DISABLE_7DAYS_DIFF_SOUL, interval=0.6) or self.appear_then_click(
                self.I_CONFIRM_CLOSE_DIFF_SOUL, interval=0.6
            ):
                continue
            if self.is_in_prepare(False) or (team_deadline and self._starter_team_panel_visible()):
                if self._requires_preparation_team_check():
                    if team_deadline is None:
                        team_deadline = deadline = time.monotonic() + 45
                    if not self._ensure_required_shikigami():
                        continue
                if self.appear_then_click(self.I_PREPARE_HIGHLIGHT, interval=0.8):
                    self._mark_shikigami_switched()
                    if self._solo_exploration is not None:
                        self._solo_exploration._config.general_battle_config.lock_team_enable = (
                            self.plotline_conf.plotline_config.exploration_battle_lock
                        )
                    return True
            elif self.appear(self.I_CLICK_TO_AUTO):
                return True
            time.sleep(0.2)
        if self._requires_preparation_team_check():
            raise GameStuckError('未确认借用阵容，保留断点且不点击准备')
        return False

    @staticmethod
    def _ally_target(image):
        """守护的蓝色目标会闪烁。只在施放后搜索六种明暗变体，并排除非蓝色和多个目标。"""
        candidates = []
        for rule in guide.ALLY_TARGETS:
            for score, x, y, w, h in rule.match_all_any(image):
                hsv = cv2.cvtColor(image[y : y + h, x : x + w], cv2.COLOR_RGB2HSV)
                if cv2.countNonZero(cv2.inRange(hsv, (80, 80, 150), (110, 255, 255))) >= 400:
                    candidates.append((score, int(x + w // 2), int(y + h // 2)))
        if candidates:
            _, x, y = max(candidates)
            if all(abs(tx - x) <= 12 and abs(ty - y) <= 12 for _, tx, ty in candidates):
                return x, y
        return None

    def _guard_prompt(self):
        return self.appear(guide.GUARD) and (self.appear(guide.HAND) or self.appear(guide.FINGER))

    def _basic_prompt(self):
        if not self.appear(guide.BASIC):
            return False
        text = ''.join(guide.INSTRUCTION.detect_text(self.device.image).split())
        return '选择释放' in text and '基础术式' in text

    def _manual_instruction(self):
        """确定教学要求后独占当前帧。闪烁、冷却和过渡期间不能选中背景上的其他目标。"""
        now = time.monotonic()
        if self._guard_deadline:
            if now >= self._guard_deadline:
                raise GameStuckError('守护教程 15 秒内未确认友方目标')
            first = self._ally_target(self.device.image)
            if first:
                if now >= self._tutorial_next:
                    self.screenshot()
                    second = self._ally_target(self.device.image)
                    if second and max(abs(a - b) for a, b in zip(first, second)) <= 8:
                        self._tutorial_click('ally', second)
                return True
            if self._tutorial_counts.get('ally') and now >= self._tutorial_next:
                self.screenshot()
                if not self.appear(guide.GUARD) and not self._ally_target(self.device.image):
                    self._guard_deadline = 0
                return True
            if not self._guard_prompt():
                return True
        for label, rule, visible in (
            ('guard', guide.GUARD, self._guard_prompt),
            ('basic', guide.BASIC, self._basic_prompt),
        ):
            if visible():
                if now >= self._tutorial_next:
                    self.screenshot()
                    if visible():
                        self._tutorial_click(label, rule.front_center())
                        if label == 'guard' and not self._guard_deadline:
                            self._guard_deadline = time.monotonic() + 15
                return True
        return False

    def _tutorial_click(self, label, position):
        count = self._tutorial_counts.get(label, 0)
        if count >= 3:
            raise GameStuckError(f'战斗教程 {label} 已点击三次，停止重试')
        self.device.click(*position, control_name='STARTER_TUTORIAL_' + label.upper())
        self._tutorial_counts[label] = count + 1
        self._tutorial_next = time.monotonic() + 2

    def _close_battle_rewards(self):
        # 本地 Plotline 对缺失奖励框的等待没有时限，探索中部分战斗会直接回地图。
        deadline = time.monotonic() + 20
        empty_since = None
        while time.monotonic() < deadline:
            if self.is_in_settlement() or self._tutorial_result_visible():
                self.handle_settlement_scene()
                empty_since = None
            elif self.appear(ExplorationAssets.I_E_MAIN_FLAG) or self.appear(self.I_PAGE_MAIN):
                return
            elif self.reward_grid_appear():
                self.handle_settlement_scene()
                empty_since = None
            elif empty_since is None:
                empty_since = time.monotonic()
            elif time.monotonic() - empty_since > 5:
                return
            self.screenshot()
        raise GameStuckError('战斗已结算，奖励页未退出')

    @cached_property
    def _attack_buttons(self):
        # 限定选敌范围，排除底部技能及肖像。每个任务实例只解码一次，不改共享规则。
        return tuple(
            RuleImage(
                tuple(r.roi_front),
                (0, 40, 1280, 440),
                r.method,
                max(0.75, r.threshold) if r is self.I_CLICK_ATTACK else r.threshold,
                r.file,
            )
            for r in (self.I_CLICK_ATTACK1, self.I_CLICK_ATTACK2, self.I_CLICK_ATTACK3, self.I_CLICK_ATTACK)
        )

    def battle_wait(self, random_click_swipt_enable):
        self.device.stuck_record_add('BATTLE_STATUS_S')
        self._level_dirty = True
        self._tutorial_counts = {}
        self._tutorial_next = self._guard_deadline = 0
        next_attack = 0
        attempts = 0
        deadline = time.monotonic() + 300
        unseen_deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            self.screenshot()
            if self.appear(self.I_FALSE, threshold=0.8):
                self.click(self.I_FALSE)
                return False
            if self.is_in_settlement() or self._tutorial_result_visible():
                self._close_battle_rewards()
                return True
            if self._manual_instruction():
                unseen_deadline = time.monotonic() + 30
                continue
            if self.appear(self.I_CLICK_AUTO):
                unseen_deadline = time.monotonic() + 30
                continue
            if self.appear_then_click(self.I_CLICK_BATTLE_SPEED_X1, interval=1):
                continue
            if attempts < 4 and self.appear(self.I_CLICK_TO_AUTO):
                if self.click(self.I_CLICK_TO_AUTO, interval=1):
                    attempts += 1
                continue
            if self.is_in_real_battle(False) or self.appear(self.I_CLICK_TO_AUTO):
                unseen_deadline = time.monotonic() + 30
            else:
                # 准备超时、剧情跳转或提前回到地图时，不允许在未知页挑选攻击目标。
                if time.monotonic() >= unseen_deadline or any(
                    self.appear(rule)
                    for rule in (
                        self.I_PAGE_MAIN,
                        ExplorationAssets.I_E_MAIN_FLAG,
                        self.I_CLICK_DIALOGUE_2,
                        self.I_CLICK_DIALOGUE_1,
                        self.I_CLICK_EYE,
                        self.I_CLICK_EYE_2,
                    )
                ):
                    return False
                if not (self.appear(self.I_EXIT) and self.appear(self.I_CLICK_SKILL)):
                    continue
            if time.monotonic() >= next_attack:
                if any(self.appear_then_click(rule) for rule in self._attack_buttons):
                    next_attack = time.monotonic() + 0.5
                    continue
                self.appear_then_click(self.I_CLICK_SKILL, interval=1)
        raise GameStuckError('起号战斗 300 秒内未出现结算')
