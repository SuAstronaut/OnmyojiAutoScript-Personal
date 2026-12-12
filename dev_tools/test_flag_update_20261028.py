"""Offline regressions for the selected FLAG fixes; no Device, config or RPC startup."""
import ast
from functools import cached_property
import json
from pathlib import Path
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]


def load_methods(path, cls_name, names, **namespace):
    tree = ast.parse((ROOT / path).read_text(encoding='utf-8-sig'))
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == cls_name)
    body = [n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name in names]
    assert len(body) == len(names)
    for method in body:
        method.returns = None
        for arg in method.args.args + method.args.kwonlyargs:
            arg.annotation = None
    cls.bases, cls.keywords, cls.body = [], [], body
    namespace.setdefault('logger', Mock())
    exec(compile(ast.fix_missing_locations(ast.Module(body=[cls], type_ignores=[])), path, 'exec'), namespace)
    return namespace[cls_name], namespace


def image_namespace():
    namespace = dict(cv2=cv2, np=np, fromfile=np.fromfile, uint8=np.uint8,
                     float32=np.float32, int32=np.int32, Path=Path,
                     cached_property=cached_property, RuleImageMallResourceMixin=object,
                     logger=Mock(), get_current_humanizer=lambda: None)
    for path, name in [('module/atom/image.py', 'RuleImage'), ('module/atom/animate.py', 'RuleAnimate')]:
        tree = ast.parse((ROOT / path).read_text(encoding='utf-8'))
        cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == name)
        for dummy in ('RuleClick', 'RuleLongClick', 'RuleOcr'):
            namespace[dummy] = type(dummy, (), {})
        exec(compile(ast.Module(body=[cls], type_ignores=[]), path, 'exec'), namespace)
    return namespace


class AnimationTests(unittest.TestCase):
    def setUp(self):
        self.ns = image_namespace()
        self.rule = self.ns['RuleImage']((40, 30, 20, 16), (40, 30, 20, 16),
                                        'Template matching', 0.9, 'offline.png')
        self.animate = self.ns['RuleAnimate'](self.rule, threshold=0.9)
        self.frame = np.random.default_rng(246).integers(0, 255, (120, 180, 3), dtype=np.uint8)

    def test_identical_second_frame_is_stable_without_empty_crop(self):
        self.assertFalse(self.animate.stable(self.frame))
        self.assertTrue(self.animate.stable(self.frame.copy()))
        self.assertEqual(self.animate._last_image.shape, (16, 20, 3))
        self.assertEqual(self.animate.roi_front, [40, 30, 20, 16])

    def test_background_changes_do_not_move_target(self):
        self.animate.stable(self.frame)
        changed = np.zeros_like(self.frame)
        changed[30:46, 40:60] = self.frame[30:46, 40:60]
        self.assertTrue(self.animate.stable(changed))

    def test_changed_target_waits_for_next_stable_frame(self):
        self.animate.stable(self.frame)
        changed = np.random.default_rng(247).integers(0, 255, self.frame.shape, dtype=np.uint8)
        self.assertFalse(self.animate.stable(changed))
        self.assertTrue(self.animate.stable(changed))

    def test_refresh_requires_new_pair(self):
        self.animate.stable(self.frame)
        self.assertTrue(self.animate.stable(self.frame, refresh_after_stable=True))
        self.assertIsNone(self.animate._last_image)
        self.assertFalse(self.animate.stable(self.frame))
        self.assertTrue(self.animate.stable(self.frame))


class ChatError(Exception):
    pass


class ChatTests(unittest.TestCase):
    def task(self, frames):
        cls, ns = load_methods('tasks/base_task.py', 'BaseTask', {'_close_chat_panel'},
                               sleep=Mock(), GameStuckError=ChatError)
        task = cls()
        task.I_CHAT_CLOSE_BUTTON = 'chat'
        record = {'battle-watch'}
        task.device = NS(detect_record=record, screenshot=Mock())
        task.appear = Mock(side_effect=frames)
        task.click = Mock(side_effect=lambda rule: setattr(task.device, 'detect_record', set()))
        return task, ns, record

    def test_absent_panel_has_no_input_or_extra_capture(self):
        task, ns, record = self.task([False])
        self.assertFalse(task._close_chat_panel())
        task.click.assert_not_called()
        task.device.screenshot.assert_not_called()
        ns['sleep'].assert_not_called()

    def test_animation_rechecked_with_fresh_frames(self):
        task, ns, record = self.task([True, True, False])
        self.assertTrue(task._close_chat_panel())
        self.assertEqual(task.click.call_count, 2)
        self.assertEqual(task.device.screenshot.call_count, 2)
        self.assertIs(task.device.detect_record, record)
        self.assertEqual(ns['sleep'].call_count, 2)

    def test_persistent_panel_stops_at_five_and_restores_wait_evidence(self):
        task, ns, record = self.task([True] * 6)
        with self.assertRaisesRegex(ChatError, 'after 5 clicks'):
            task._close_chat_panel()
        self.assertEqual(task.click.call_count, 5)
        self.assertEqual(task.device.screenshot.call_count, 5)
        self.assertIs(task.device.detect_record, record)

    def test_capture_error_preserves_evidence(self):
        task, ns, record = self.task([True])
        task.device.screenshot.side_effect = RuntimeError('offline capture failure')
        with self.assertRaisesRegex(RuntimeError, 'capture failure'):
            task._close_chat_panel()
        self.assertIs(task.device.detect_record, record)

    def test_checkpoint_chat_and_invitation_order(self):
        cls, _ = load_methods('tasks/base_task.py', 'BaseTask', {'screenshot'})
        events = []
        task = cls()
        task.config = NS(refresh_hot_at_checkpoint=lambda task: events.append('hot'))
        task.device = NS(image='frame', screenshot=lambda: events.append('capture'))
        task._close_chat_panel = lambda: events.append('chat')
        task._burst = lambda: events.append('invitation')
        self.assertEqual(task.screenshot(), 'frame')
        self.assertEqual(events, ['hot', 'capture', 'chat', 'invitation'])


class LoginPopupTests(unittest.TestCase):
    def task(self):
        cls, _ = load_methods('tasks/Component/SwitchAccount/login_account.py', 'LoginAccount',
                              {'_clear_login_form_popup', 'jump2SelectAccount', 'get_svr_name'})
        task = cls()
        task.I_SA_CANCEL_CHECK, task.I_SA_CANCEL_UPDATE = 'checked', 'postpone'
        task.I_SA_NETEASE_GAME_LOGO, task.I_SA_ACCOUNT_LOGIN_BTN = 'logo', 'login'
        task.I_SA_SWITCH_ACCOUNT_BTN, task.I_CHECK_LOGIN_FORM = 'switch', 'form'
        task.C_SA_LOGIN_FORM_USER_CENTER = 'center'
        task.click = Mock(return_value=False)
        task.appear_then_click = Mock(return_value=False)
        task.screenshot = Mock()
        return task

    def test_checkbox_precedes_button_and_cooldown_still_blocks(self):
        task = self.task()
        task.appear = Mock(return_value=True)
        self.assertTrue(task._clear_login_form_popup())
        task.click.assert_called_once_with('checked', interval=1.5)
        task.appear.assert_called_once_with('checked')

    def test_button_remains_blocking_during_click_cooldown(self):
        task = self.task()
        task.appear = Mock(side_effect=lambda rule: rule == 'postpone')
        self.assertTrue(task._clear_login_form_popup())
        task.click.assert_called_once_with('postpone', interval=1.5)

    def test_no_popup_has_no_input(self):
        task = self.task()
        task.appear = Mock(return_value=False)
        self.assertFalse(task._clear_login_form_popup())
        task.click.assert_not_called()

    def test_account_jump_rechecks_new_frame_before_background_entry(self):
        task = self.task()
        state = {'frame': 0}
        task.screenshot.side_effect = lambda: state.update(frame=state['frame'] + 1)
        task.appear = Mock(side_effect=lambda rule: rule in (
            {'checked', 'postpone', 'form'} if state['frame'] == 1 else {'logo', 'login'}))
        task.jump2SelectAccount()
        self.assertEqual(task.screenshot.call_count, 2)
        task.click.assert_called_once_with('checked', interval=1.5)
        task.appear_then_click.assert_not_called()

    def test_restart_popup_blocks_other_rewards_and_courtyard(self):
        assets = NS(I_SA_CANCEL_CHECK='checked', I_SA_CANCEL_UPDATE='postpone')
        cls, _ = load_methods('tasks/Restart/login.py', 'LoginHandler', {'_login_popup_blocking'},
                              SwitchAccountAssets=assets)
        for visible in ('checked', 'postpone'):
            task = cls()
            task.appear = Mock(side_effect=lambda rule: rule == visible)
            task.click = Mock(return_value=False)
            task.appear_then_click = Mock(side_effect=AssertionError('background input'))
            self.assertTrue(task._login_popup_blocking())
            task.click.assert_called_once_with(visible, interval=1.5)

    def test_server_detection_joins_text_and_ignores_empty_results(self):
        task = self.task()
        task.device = NS(image='new frame')
        task.O_SA_LOGIN_FORM_SVR_NAME = NS(detect_and_ocr=Mock(return_value=[
            NS(ocr_text='猫川'), NS(ocr_text=''), NS(ocr_text='别馆')]))
        self.assertEqual(task.get_svr_name(), '猫川别馆')
        task.screenshot.assert_called_once()
        task.O_SA_LOGIN_FORM_SVR_NAME.detect_and_ocr.assert_called_once_with('new frame')


class DailyPopupTests(unittest.TestCase):
    def test_sign_modal_wins_over_background_award_even_when_click_is_throttled(self):
        cls, _ = load_methods('tasks/DailyAltAcc/utils.py', 'DailyAltAccBase', {'get_award_daliy'})
        for visible in ('sign', 'sign2'):
            task = cls()
            task.I_T_SIGN_FLAG, task.I_T_SIGN_FLAG2, task.C_T_EXIT_SIGN = 'sign', 'sign2', 'exit-sign'
            task.screenshot = Mock()
            task.appear = Mock(side_effect=lambda rule: rule == visible)
            task.appear_then_click = Mock(return_value=False)
            self.assertTrue(task.get_award_daliy())
            task.appear_then_click.assert_called_once_with(visible, action='exit-sign', interval=1)


class NavigationReached(Exception):
    pass


class ExperienceTests(unittest.TestCase):
    def test_missing_entry_reaches_normal_navigation_within_five_seconds(self):
        now = [0.0]
        ns = dict(time=NS(time=lambda: now[0]), page_team='team', page_main='main',
                  page_shikigami_records='records',
                  PlotlineAssets=NS(I_PAGE_CLICK_ANY='any'),
                  RestartAssets=NS(I_LOGIN_LOGIN_GOTO_BIND_PHONE='phone', I_LOGIN_COURTYARD='yard',
                                   I_LOGIN_SCROOLL_CLOSE='scroll', C_LOGIN_SCROLL_CLOSE_AREA='toggle'),
                  GameUiAssets=NS(I_MAIN_GOTO_SHIKIGAMI_RECORDS='records'))
        cls, _ = load_methods('tasks/ExperienceYoukai/script_task.py', 'ScriptTask', {'run'}, **ns)
        task = cls()
        task.config = NS(experience_youkai=NS(switch_soul=NS(enable=False, enable_switch_by_name=False),
                                            experience_youkai=NS(buff_exp_50_click=False, buff_exp_100_click=False)))
        task.screenshot = lambda: now.__setitem__(0, now[0] + 0.25)
        task.appear = Mock(return_value=False)
        task.appear_then_click = Mock(return_value=False)
        task.ui_get_current_page = Mock()
        task.ui_goto = Mock(side_effect=NavigationReached)
        with self.assertRaises(NavigationReached):
            task.run()
        task.ui_goto.assert_called_once_with('team')
        self.assertLessEqual(now[0], 10.5)  # existing popup window + bounded entry window


class ResourceTests(unittest.TestCase):
    def test_new_templates_match_in_declared_region_and_reject_noise(self):
        ns = image_namespace()
        for path, cls_name, names in [
            ('tasks/Component/SwitchAccount/assets.py', 'SwitchAccountAssets',
             {'I_SA_CANCEL_CHECK', 'I_SA_CANCEL_UPDATE'}),
            ('tasks/GameUi/assets.py', 'GameUiAssets', {'I_CHECK_FRIENDS_TAB'})]:
            tree = ast.parse((ROOT / path).read_text(encoding='utf-8'))
            cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == cls_name)
            for node in cls.body:
                if not isinstance(node, ast.Assign) or node.targets[0].id not in names:
                    continue
                rule = eval(compile(ast.Expression(node.value), path, 'eval'), ns)
                rule.file = str(ROOT / rule.file)
                frame = np.random.default_rng(42).integers(0, 255, (720, 1280, 3), dtype=np.uint8)
                self.assertFalse(rule.match(frame), node.targets[0].id)
                x, y, w, h = rule.roi_front
                frame[y:y+h, x:x+w] = rule.image
                self.assertTrue(rule.match(frame), node.targets[0].id)

    def test_safety_click_and_ocr_metadata_stay_in_sync(self):
        click = json.loads((ROOT/'tasks/WantedQuests/wq/click.json').read_text(encoding='utf-8'))
        target = next(item for item in click if item['itemName'] == 'wq_trace_one_close')
        self.assertEqual(target['roiBack'], '170,30,290,100')
        self.assertLess(170 + 290, 514)  # observed chat marquee begins around x=514
        data = json.loads((ROOT/'tasks/Component/SwitchAccount/res/ocr.json').read_text(encoding='utf-8'))
        self.assertEqual(data[0]['roiFront'], '495,510,190,38')

    def test_friends_route_accepts_both_empty_and_populated_friends_page(self):
        tree = ast.parse((ROOT/'tasks/GameUi/page.py').read_text(encoding='utf-8'))
        node = next(n for n in tree.body if isinstance(n, ast.Assign)
                    and any(isinstance(t, ast.Name) and t.id == 'page_friends' for t in n.targets))
        result = eval(compile(ast.Expression(node.value), 'friends', 'eval'),
                      {'Page': lambda rules: rules, 'G': NS(I_CHECK_FRIENDS='send', I_CHECK_FRIENDS_TAB='tab')})
        self.assertEqual(result, ['send', 'tab'])


if __name__ == '__main__':
    unittest.main()
