"""离线起号回归。使用真实规则和内存画面，不创建 Device，不读用户配置。"""

import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

import numpy as np
from module.atom.image import RuleImage
from module.config.config_model import ConfigModel
from module.exception import GameStuckError, RequestHumanTakeover
from tasks.AccountStarter import story_assets as guide
from tasks.AccountStarter.script_task import ScriptTask
from tasks.AccountStarter.story import (
    PlotlineInsufficientAP,
    PlotlineScene,
    StarterStory,
    _ExplorationSession,
    _ResumeStory,
    _StarterExploration,
)
from tasks.Exploration.config import ExplorationLevel
from tasks.Exploration.solo import SoloExploration


def make_story():
    task = ScriptTask.__new__(ScriptTask)
    task.device = Mock(image=np.zeros((720, 1280, 3), dtype=np.uint8))
    task.interval_timer = {}
    task.screenshot = Mock()
    task.click = Mock(return_value=True)
    return task


class StoryTests(unittest.TestCase):
    def test_all_anchors_fit_and_match(self):
        rules = [r for r in vars(guide).values() if isinstance(r, RuleImage)]
        rules.extend(guide.ALLY_TARGETS)
        self.assertEqual(
            {Path(r.file).name for r in rules},
            {p.name for p in Path(guide.__file__).with_name('story_res').glob('*.png')},
        )
        for rule in rules:
            with self.subTest(name=rule.name):
                image = np.zeros((720, 1280, 3), np.uint8)
                x, y, w, h = rule.roi_front
                self.assertEqual(rule.image.shape, (h, w, 3))
                self.assertFalse(rule.match(image))
                image[y : y + h, x : x + w] = rule.image
                self.assertTrue(rule.match(image))

    def test_blue_reticle_must_be_unique(self):
        image = np.zeros((720, 1280, 3), np.uint8)
        image[300:340, 400:438] = guide.ALLY_TARGETS[0].image
        self.assertEqual(StarterStory._ally_target(image), (419, 320))
        image[300:340, 700:738] = guide.ALLY_TARGETS[2].image
        self.assertIsNone(StarterStory._ally_target(image))

    def test_ambiguous_or_moving_marker_does_not_click(self):
        task = make_story()
        rule = Mock()
        hit = (0.99, 14, 112, 23, 37)
        other = (0.96, 220, 120, 23, 37)
        rule.match_all_any.return_value = [hit, other]
        self.assertFalse(task._dialogue_marker(rule))
        rule.match_all_any.side_effect = [[hit], [other]]
        with patch('tasks.AccountStarter.story.time.sleep'):
            self.assertTrue(task._dialogue_marker(rule))
        task.device.click.assert_not_called()

    def test_level_consensus_and_cache(self):
        task = make_story()
        task.appear = Mock(return_value=True)
        task._level_cache = 7
        with (
            patch.object(task.O_CHARACTER_LEVEL, 'ocr', side_effect=[8, 8, 9, 10, 9]) as ocr,
            patch('tasks.AccountStarter.story.time.sleep'),
        ):
            self.assertEqual(task._get_level_cached(), 8)
            self.assertEqual(task._get_level_cached(), 8)
            self.assertEqual(ocr.call_count, 2)
            task._level_dirty = True
            self.assertEqual(task._get_level_cached(), 9)
            self.assertEqual(ocr.call_count, 5)
        for invalid in (True, None, -1, 1, 15, 75):
            self.assertFalse(task._is_valid_level(invalid))

    def test_low_level_uses_delayed_exploration_button(self):
        task = make_story()
        task._level_cache, task._level_dirty = 4, False
        task._dismiss_xiaobai_intro = Mock(return_value=False)
        task._close_courtyard_popup = Mock(return_value=False)
        task._wait_exploration_entrance_after_click = Mock()
        task.appear_then_click = Mock(side_effect=lambda rule, **kw: rule is task.I_CLICK_LV)
        task.appear = Mock(
            side_effect=lambda rule: (rule is task.I_CLICK_TO_EXPLORATION and task.screenshot.called)
        )
        task.handle_main_scene()
        self.assertTrue(task.exploration_flag)
        task.click.assert_called_once_with(task.I_CLICK_TO_EXPLORATION, interval=1)
        task._wait_exploration_entrance_after_click.assert_called_once()

    def test_party_checked_before_prepare(self):
        task = make_story()
        task.is_in_settlement = Mock(return_value=False)
        task._is_story_battle = Mock(return_value=False)
        task.is_in_prepare = Mock(return_value=True)
        task._requires_preparation_team_check = Mock(return_value=True)
        task._ensure_required_shikigami = Mock(side_effect=[False, True])
        task.appear_then_click = Mock(side_effect=lambda rule, **kw: rule is task.I_PREPARE_HIGHLIGHT)
        self.assertTrue(task.battle_before(None, None))
        self.assertEqual(task._ensure_required_shikigami.call_count, 2)
        self.assertEqual(
            task.appear_then_click.call_args_list.count(call(task.I_PREPARE_HIGHLIGHT, interval=0.8)), 1
        )

    def test_exploration_uses_private_configuration(self):
        model = ConfigModel()
        model.exploration.scrolls.scrolls_enable = True
        model.exploration.general_battle_config.lock_team_enable = True
        before = model.exploration.model_copy(deep=True)
        session = _ExplorationSession(SimpleNamespace(model=model), False)
        self.assertIs(session.exploration, session.model.exploration)
        self.assertFalse(session.exploration.scrolls.scrolls_enable)
        self.assertFalse(session.exploration.general_battle_config.lock_team_enable)
        self.assertEqual(session.exploration.exploration_config.exploration_level, ExplorationLevel.AUTO)
        self.assertEqual(session.exploration.exploration_config.minions_cnt, 5)
        self.assertEqual(model.exploration, before)

    def test_exploration_does_not_swallow_failures(self):
        task = make_story()
        for error in (
            RequestHumanTakeover(),
            GameStuckError(),
            PlotlineInsufficientAP(),
            Exception('Insufficient AP'),
            _ResumeStory(),
        ):
            with patch('tasks.AccountStarter.story._StarterExploration') as cls:
                task._level_dirty = False
                cls.return_value.run_solo.side_effect = error
                if isinstance(error, _ResumeStory):
                    self.assertFalse(StarterStory.handle_exploration_scene(task))
                else:
                    with self.assertRaises(type(error)) as raised:
                        StarterStory.handle_exploration_scene(task)
                    self.assertIs(raised.exception, error)
                self.assertTrue(task._level_dirty)
                self.assertIsNone(task._solo_exploration)
                task.click.assert_not_called()

    def test_ap_requires_two_frames_and_confirmed_close(self):
        solo = _StarterExploration.__new__(_StarterExploration)
        solo.screenshot, solo.click, solo.quit_explore = Mock(), Mock(), Mock()
        with (
            patch.object(SoloExploration, 'appear') as appear,
            patch('tasks.AccountStarter.story.time.sleep'),
        ):
            appear.side_effect = [True, False]
            self.assertFalse(solo.appear(solo.I_E_MAIN_SUSHI))
            solo.click.assert_not_called()
            appear.side_effect = [True, True, False]
            with self.assertRaises(GameStuckError):
                solo.appear(solo.I_E_MAIN_SUSHI)
            solo.click.assert_not_called()
            appear.side_effect = [True, True, True, False, False]
            with self.assertRaises(PlotlineInsufficientAP):
                solo.appear(solo.I_E_MAIN_SUSHI)
            solo.click.assert_called_once_with(solo.I_UI_BACK_RED)
            solo.quit_explore.assert_called_once_with(safe_solo=True)

    def test_return_to_settlement_invalidates_level(self):
        task = make_story()
        task._level_dirty = False
        task.handle_settlement_scene = Mock()
        task.handle_scene(PlotlineScene.PLOTLINE_SCENE_SETTLEMENT)
        task.handle_settlement_scene.assert_called_once()
        self.assertTrue(task._level_dirty)

    def test_combat_exit_does_not_select_targets_or_claim_a_victory(self):
        task = make_story()
        task._level_dirty = False
        task.appear = Mock(side_effect=lambda rule, **kw: rule is task.I_PAGE_MAIN)
        task.appear_then_click = Mock(return_value=False)
        task._tutorial_result_visible = Mock(return_value=False)
        task.is_in_settlement = Mock(return_value=False)
        self.assertFalse(task.battle_wait(False))
        self.assertTrue(task._level_dirty)
        task.device.click.assert_not_called()
        self.assertNotIn('_attack_buttons', task.__dict__)


if __name__ == '__main__':
    unittest.main()
