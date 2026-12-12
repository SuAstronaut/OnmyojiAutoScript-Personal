"""Real login/platform methods with an offline SDK state machine; no device or config writes."""
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock

from test_flag_update_20261028 import ROOT, image_namespace, load_methods
import ast
import cv2
import numpy as np


class Clock:
    now = 0.0

    def monotonic(self):
        return self.now


class Fixture:
    def __init__(self, initial='center', android=True):
        self.clock = Clock()
        cls, self.ns = load_methods('tasks/Component/SwitchAccount/login_account.py', 'LoginAccount',
                                   {'login', '_clear_login_form_popup', '_submit_account_for_platform',
                                    '_select_account_platform', '_open_account_roles'}, time=self.clock)
        self.task = task = cls()
        self.state, self.android = initial, android
        self.events = []
        self.inputs = []
        self.return_state = 'login'
        self.submit_state = 'platform'
        self.open_state = 'all_servers'
        self.tab_state = 'roles'
        self.click_allowed = True
        self.target_visible = True
        self.hide_at = None
        self.reveal_at = None
        self.frames = 0
        for attr in ('I_CHECK_LOGIN_FORM', 'I_SA_NETEASE_GAME_LOGO', 'I_SA_ACCOUNT_LOGIN_BTN',
                     'I_SA_SWITCH_ACCOUNT_BTN', 'I_SA_CHECK_SELECT_SVR_1', 'I_SA_LOGIN_FORM_APPLE',
                     'I_SA_LOGIN_FORM_ANDROID', 'I_SA_APPLE_BACK', 'C_SA_LOGIN_FORM_USER_CENTER',
                     'C_SA_LOGIN_FORM_CANCEL_SVR_SELECT', 'C_SA_LOGIN_FORM_USER_CENTER_CLOSE_BTN',
                     'I_SA_CANCEL_CHECK', 'I_SA_CANCEL_UPDATE'):
            setattr(task, attr, attr)
        for attr in ('I_SA_EXISTING_ROLES_UNSELECTED', 'C_SA_LOGIN_FORM_SWITCH_SVR_BTN'):
            setattr(task, attr, attr)
        task.O_SA_ACCOUNT_ACCOUNT_SELECTED = NS(keyword='')
        task.O_SA_LOGIN_FORM_USER_CENTER_ACCOUNT = NS(keyword='', ocr_single=Mock(return_value='offline'))
        task.device = NS(image='offline')
        task.screenshot = self.screenshot
        task.appear = self.appear
        task.click = self.click
        task.ui_click = self.ui_click
        task.ocr_appear = Mock(return_value=True)
        task.switch_character = self.switch_character
        task.selectAccount = Mock(return_value=True)
        task._ensure_game_alive = Mock()
        task.ui_click_until_disappear = Mock(side_effect=AssertionError('legacy unverified exit'))
        self.account = NS(account='offline', character='玄离8', svr='常世之国',
                          apple_or_android=android, is_valid=lambda: True,
                          is_account_alias=lambda value: True)

    def screenshot(self):
        self.frames += 1
        self.clock.now += 0.25
        self.events.append(('capture', self.state))
        if self.hide_at is not None and self.frames >= self.hide_at:
            self.state = 'login'
        if self.reveal_at is not None and self.frames >= self.reveal_at:
            self.target_visible = True

    def appear(self, rule, **kwargs):
        visible = {'I_CHECK_LOGIN_FORM'}
        if self.state == 'center':
            visible.add('I_SA_SWITCH_ACCOUNT_BTN')
        elif self.state == 'form':
            visible.update(('I_SA_NETEASE_GAME_LOGO', 'I_SA_ACCOUNT_LOGIN_BTN'))
        elif self.state == 'platform':
            visible.add('I_SA_LOGIN_FORM_APPLE')
            if self.target_visible:
                visible.add('I_SA_LOGIN_FORM_ANDROID')
        elif self.state == 'overlay':
            visible.update(('I_SA_NETEASE_GAME_LOGO', 'I_SA_ACCOUNT_LOGIN_BTN'))
        elif self.state == 'all_servers':
            visible.add('I_SA_EXISTING_ROLES_UNSELECTED')
        elif self.state == 'roles':
            visible.add('I_SA_CHECK_SELECT_SVR_1')
        return rule in visible

    def click(self, rule, interval=None):
        self.events.append(('click_request', rule))
        if not self.click_allowed:
            return False
        self.inputs.append(rule)
        if rule == 'I_SA_ACCOUNT_LOGIN_BTN':
            self.state = self.submit_state
        elif rule in ('I_SA_LOGIN_FORM_ANDROID', 'I_SA_LOGIN_FORM_APPLE'):
            self.state = self.return_state
        elif rule == 'I_SA_APPLE_BACK':
            self.state = 'form'
        elif rule == 'C_SA_LOGIN_FORM_USER_CENTER':
            self.state = 'center'
        elif rule == 'C_SA_LOGIN_FORM_SWITCH_SVR_BTN':
            self.state = self.open_state
        elif rule == 'I_SA_EXISTING_ROLES_UNSELECTED':
            self.state = self.tab_state
        return True

    def ui_click(self, rule, stop):
        self.events.append(('reauthenticate', rule))
        self.state = 'form'
        return True

    def switch_character(self, character, server):
        self.events.append(('search_role', character, server))
        return True

    def search_events(self):
        return [event for event in self.events if event[0] == 'search_role']


class LoginPlatformTests(unittest.TestCase):
    def test_same_email_must_resubmit_and_choose_android_before_role_search(self):
        f = Fixture(initial='center', android=True)
        self.assertTrue(f.task.login(f.account))
        self.assertEqual(f.inputs, ['I_SA_ACCOUNT_LOGIN_BTN', 'I_SA_LOGIN_FORM_ANDROID'])
        self.assertTrue(any(event[0] == 'reauthenticate' for event in f.events))
        self.assertEqual(f.search_events(), [('search_role', '玄离8', '常世之国')])
        f.task.ui_click_until_disappear.assert_not_called()

    def test_apple_accounts_keep_their_configured_platform(self):
        f = Fixture(initial='center', android=False)
        self.assertTrue(f.task.login(f.account))
        self.assertEqual(f.inputs, ['I_SA_ACCOUNT_LOGIN_BTN', 'I_SA_LOGIN_FORM_APPLE'])

    def test_resumed_platform_page_does_not_submit_an_unknown_account(self):
        f = Fixture(initial='platform')
        self.assertTrue(f.task.login(f.account))
        self.assertEqual(f.inputs, ['I_SA_APPLE_BACK', 'I_SA_ACCOUNT_LOGIN_BTN', 'I_SA_LOGIN_FORM_ANDROID'])

    def test_login_page_without_verified_session_reauthenticates(self):
        f = Fixture(initial='login')
        self.assertTrue(f.task.login(f.account))
        self.assertIn('C_SA_LOGIN_FORM_USER_CENTER', f.inputs)
        self.assertIn('I_SA_LOGIN_FORM_ANDROID', f.inputs)

    def test_submit_missing_platform_page_returns_failure_without_role_search(self):
        f = Fixture(initial='form')
        f.submit_state = 'login'
        self.assertFalse(f.task.login(f.account))
        self.assertFalse(f.search_events())
        self.assertLess(f.clock.now, 22)

    def test_platform_failure_never_falls_through_to_search(self):
        f = Fixture(initial='form')
        f.task._select_account_platform = Mock(return_value=False)
        self.assertFalse(f.task.login(f.account))
        self.assertFalse(f.search_events())

    def test_role_not_found_is_not_reported_as_login_success(self):
        f = Fixture(initial='form')
        f.task.switch_character = Mock(return_value=False)
        self.assertFalse(f.task.login(f.account))

    def test_invalid_account_performs_no_input(self):
        f = Fixture()
        f.account.is_valid = lambda: False
        self.assertFalse(f.task.login(f.account))
        self.assertFalse(f.inputs)
        self.assertFalse(f.events)


class PlatformSelectionTests(unittest.TestCase):
    def test_requires_actual_target_input_before_accepting_login(self):
        f = Fixture(initial='platform')
        f.target_visible = False
        f.hide_at = 2
        self.assertFalse(f.task._select_account_platform(True))
        self.assertFalse(f.inputs)
        self.assertLessEqual(f.clock.now, 15.25)

    def test_click_cooldown_is_not_a_successful_selection(self):
        f = Fixture(initial='platform')
        f.click_allowed = False
        f.hide_at = 2
        self.assertFalse(f.task._select_account_platform(True))
        self.assertFalse(f.inputs)

    def test_waits_for_target_icon_and_never_falls_back_to_apple(self):
        f = Fixture(initial='platform')
        f.target_visible = False
        f.reveal_at = 3
        self.assertTrue(f.task._select_account_platform(True))
        self.assertEqual(f.inputs, ['I_SA_LOGIN_FORM_ANDROID'])

    def test_target_remaining_visible_has_three_input_limit(self):
        f = Fixture(initial='platform')
        f.return_state = 'platform'
        self.assertFalse(f.task._select_account_platform(True))
        self.assertEqual(f.inputs, ['I_SA_LOGIN_FORM_ANDROID'] * 3)

    def test_background_login_marker_under_sdk_overlay_cannot_confirm(self):
        f = Fixture(initial='platform')
        f.return_state = 'overlay'
        self.assertFalse(f.task._select_account_platform(True))
        self.assertEqual(f.inputs, ['I_SA_LOGIN_FORM_ANDROID'])

    def test_success_requires_two_fresh_login_frames_after_input(self):
        f = Fixture(initial='platform')
        self.assertTrue(f.task._select_account_platform(True))
        captures = [event for event in f.events if event[0] == 'capture']
        self.assertEqual(captures, [('capture', 'platform'), ('capture', 'login'), ('capture', 'login')])

    def test_submit_stops_after_three_inputs_when_sdk_does_not_change(self):
        f = Fixture(initial='form')
        f.submit_state = 'form'
        self.assertFalse(f.task._submit_account_for_platform())
        self.assertEqual(f.inputs, ['I_SA_ACCOUNT_LOGIN_BTN'] * 3)
        self.assertLessEqual(f.clock.now, 20.25)

    def test_platform_prompt_without_our_submit_is_not_accepted(self):
        f = Fixture(initial='platform')
        self.assertFalse(f.task._submit_account_for_platform())
        self.assertFalse(f.inputs)


class RoleListTests(unittest.TestCase):
    def test_unopened_role_panel_never_reaches_role_ocr(self):
        f = Fixture(initial='login')
        cls, _ = load_methods('tasks/Component/SwitchAccount/login_account.py', 'LoginAccount',
                              {'switch_character'}, time=f.clock)
        f.task.device.click_record_clear = Mock()
        f.task.device.stuck_record_clear = Mock()
        f.task._open_account_roles = Mock(return_value=False)
        f.task.O_SA_SELECT_SVR_CHARACTER_LIST = NS(detect_and_ocr=Mock())
        self.assertFalse(cls.switch_character(f.task, '玄离8', '常世之国'))
        f.task.O_SA_SELECT_SVR_CHARACTER_LIST.detect_and_ocr.assert_not_called()

    def test_all_server_page_switches_tab_without_clicking_background(self):
        f = Fixture(initial='all_servers')
        self.assertTrue(f.task._open_account_roles())
        self.assertEqual(f.inputs, ['I_SA_EXISTING_ROLES_UNSELECTED'])

    def test_login_opens_panel_then_explicitly_selects_existing_roles(self):
        f = Fixture(initial='login')
        self.assertTrue(f.task._open_account_roles())
        self.assertEqual(f.inputs, ['C_SA_LOGIN_FORM_SWITCH_SVR_BTN', 'I_SA_EXISTING_ROLES_UNSELECTED'])

    def test_selected_tab_requires_no_additional_input(self):
        f = Fixture(initial='roles')
        self.assertTrue(f.task._open_account_roles())
        self.assertFalse(f.inputs)

    def test_unresponsive_open_is_bounded_to_three_inputs(self):
        f = Fixture(initial='login')
        f.open_state = 'login'
        self.assertFalse(f.task._open_account_roles())
        self.assertEqual(f.inputs, ['C_SA_LOGIN_FORM_SWITCH_SVR_BTN'] * 3)
        self.assertLessEqual(f.clock.now, 20.25)
        f.task._ensure_game_alive.assert_called()

    def test_unresponsive_tab_is_bounded_without_background_input(self):
        f = Fixture(initial='all_servers')
        f.tab_state = 'all_servers'
        self.assertFalse(f.task._open_account_roles())
        self.assertEqual(f.inputs, ['I_SA_EXISTING_ROLES_UNSELECTED'] * 3)

    def test_sdk_overlay_prevents_server_open_input(self):
        f = Fixture(initial='overlay')
        self.assertFalse(f.task._open_account_roles())
        self.assertFalse(f.inputs)

    def test_real_all_server_fixture_detects_unselected_not_selected_tab(self):
        ns = image_namespace()
        tree = ast.parse((ROOT/'tasks/Component/SwitchAccount/assets.py').read_text(encoding='utf-8'))
        rules = {}
        for cls in (n for n in tree.body if isinstance(n, ast.ClassDef)):
            for node in cls.body:
                if isinstance(node, ast.Assign) and node.targets[0].id in (
                        'I_SA_CHECK_SELECT_SVR_1', 'I_SA_EXISTING_ROLES_UNSELECTED'):
                    rule = eval(compile(ast.Expression(node.value), 'real assets', 'eval'), ns)
                    rule.file = str(ROOT/rule.file)
                    rules[node.targets[0].id] = rule
        path = ROOT/'dev_tools/fixtures/switch_account_platform/all_servers_unselected_real.png'
        frame = cv2.cvtColor(cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_COLOR), cv2.COLOR_BGR2RGB)
        self.assertFalse(rules['I_SA_CHECK_SELECT_SVR_1'].match(frame))
        self.assertTrue(rules['I_SA_EXISTING_ROLES_UNSELECTED'].match(frame))
        selected = rules['I_SA_CHECK_SELECT_SVR_1']
        opposite = np.zeros_like(frame)
        x, y, w, h = selected.roi_front
        opposite[y:y+h, x:x+w] = selected.image
        self.assertTrue(selected.match(opposite))
        self.assertFalse(rules['I_SA_EXISTING_ROLES_UNSELECTED'].match(opposite))


if __name__ == '__main__':
    unittest.main()
