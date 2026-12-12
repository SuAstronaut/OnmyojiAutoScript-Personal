"""Offline starter XP regressions. No real device, user configuration or OCR."""

import ast
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call

SOURCE = Path(__file__).resolve().parents[1] / 'tasks/AccountStarter/experience.py'


class Clock:
    now = 0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class NativeExperience:
    I_CREATE_ROOM, I_FIRE, I_ADD_5_1 = 'open', 'start', 'empty'
    I_EXP_WIN, I_DE_WIN, I_FALSE, I_PREPARE_HIGHLIGHT = 'win', 'win2', 'loss', 'prepare'
    I_ENSURE_PUBLIC, I_ENSURE_PUBLIC_2 = 'public', 'public2'
    I_ENSURE_PUBLIC_FALSE, I_ENSURE_PUBLIC_FALSE_2 = 'public_off', 'public_off2'
    I_ENSURE_PRIVATE_FALSE_2 = 'private_off'
    L_TEAM_LIST = 'team_list'

    def screenshot(self):
        self.clock.sleep(0.1)
        if self.frames:
            self.device.image = self.frames.pop(0)

    def appear(self, target, **kwargs):
        return target in self.device.image

    def appear_then_click(self, target, **kwargs):
        found = self.appear(target, **kwargs)
        if found:
            self.click(target)
        return found

    def set_next_run(self, *args, **kwargs):
        raise AssertionError('起号调用了独立任务调度')


def make_task():
    # 只隔离导入，执行文件中的全部生产类，避免在测试进程启动 OCR 和日志收集。
    tree = ast.parse(SOURCE.read_text(encoding='utf-8'))
    tree.body = [node for node in tree.body if isinstance(node, ast.ClassDef)]
    env = dict(
        ExperienceTask=NativeExperience,
        time=Clock(),
        page_team='team',
        page_main='main',
        PlotlineAssets=SimpleNamespace(I_CLICK_TO_AUTO='auto'),
        vision=SimpleNamespace(match=lambda frame, name: True if name in frame else None),
    )
    exec(compile(tree, str(SOURCE), 'exec'), env)
    task = env['StarterNormalExperience']()
    task.exceptions = SimpleNamespace(
        room=env['StarterExperienceRoomFailed'], quota=env['StarterExperienceUnavailable']
    )
    task.owner = Mock(
        _starter_deadline=600,
        _advance_starter_explanation=Mock(return_value=False),
        _starter_courtyard_header=Mock(return_value=False),
        _is_story_battle=Mock(return_value=False),
        _word=Mock(return_value=None),
    )
    task.owner._two.side_effect = lambda check: check() and check()
    task.owner._evidence.side_effect = lambda label: label
    task.progress = Mock(data={'tutorial_experience': 1, 'normal_experience': 0})
    task.clock = env['time']
    task.device = Mock(image=set())
    task.frames = []
    task.click = Mock(return_value=False)  # 本地 BaseTask.click 未传 interval 时固定返回 False。
    task.is_in_prepare = Mock(return_value=False)
    task.is_in_room = Mock(return_value=False)
    task.O_GR_ZONES_NAME = Mock(keyword='其他副本')
    task.O_GR_ZONES_NAME.ocr.return_value = '经验妖怪'
    task.list_find = Mock(return_value=(180, 460))

    def won(kind, evidence):
        task.progress.data[kind] += 1

    task.progress.record_victory.side_effect = won
    return task


class RoomTests(unittest.TestCase):
    def setUp(self):
        self.task = make_task()
        self.dialog = {
            'xp_create_title',
            'xp_create_permissions',
            'xp_create_levels',
            'xp_create_confirm_left',
        }

    def test_unknown_zone_title_times_out_after_one_click(self):
        task = self.task
        task.O_GR_ZONES_NAME.ocr.return_value = '金币妖怪'
        self.assertFalse(task.check_zones('经验妖怪'))
        self.assertLess(task.clock.now, 9)
        task.list_find.assert_called_once_with('team_list', '经验妖怪', max_swipe=6)
        task.device.click.assert_called_once()
        self.assertEqual(task.O_GR_ZONES_NAME.keyword, '其他副本')

    def test_tutorial_guide_has_priority_over_background_list(self):
        task = self.task
        task._guided_first = True
        task.frames = [{'xp_first_zone_highlight', 'xp_first_zone_pointer'}] * 2 + [
            {'xp_first_create_highlight'},
            self.dialog,
        ]
        self.assertTrue(task.check_zones('经验妖怪'))
        self.assertTrue(task.create_room())
        task.list_find.assert_not_called()
        self.assertEqual(
            [c.args[1] for c in task.owner._click_area.call_args_list],
            ['starter_first_xp_select_zone', 'starter_first_xp_open_create'],
        )

    def test_private_requires_positive_permission_and_saves_before_single_submission(self):
        task = self.task
        task._guided_first = True
        task.device.image = self.dialog
        self.assertFalse(task.create_ensure())
        task.owner._click_area.assert_not_called()
        task.device.image = self.dialog | {'xp_private_checked'}
        task.progress.done.side_effect = lambda step: task.progress.mark.called
        task.owner._click_area.side_effect = lambda *args: self.assertTrue(task.progress.mark.called)
        task.owner._wait.return_value = False
        self.assertTrue(task.ensure_private())
        self.assertFalse(task.create_ensure())
        self.assertFalse(task.create_ensure())
        task.progress.mark.assert_called_once_with(
            'tutorial_experience_create_submitted', screenshot='first_xp_create_submit'
        )
        task.owner._click_area.assert_called_once()
        task.progress.record_victory.assert_not_called()

    def test_public_room_ignores_background_button_under_modal(self):
        task = self.task
        task.frames = [{'open'}, {'open'}, self.dialog | {'open', 'public'}]
        self.assertTrue(task.create_room())
        task.click.assert_called_once_with('open')
        self.assertTrue(task.ensure_public())
        task.is_in_room.return_value = True
        self.assertTrue(task.create_ensure())
        task.owner._click_area.assert_called_once()

    def test_failed_open_is_bounded_and_never_repeated(self):
        task = self.task
        task.device.image = {'open'}
        self.assertFalse(task.create_room())
        task.click.assert_called_once_with('open')
        self.assertLess(task.clock.now, 21)
        task.progress.record_victory.assert_not_called()

    def test_pending_permission_change_is_never_repeated(self):
        task = self.task
        task.device.image = self.dialog | {'public_off'}
        self.assertFalse(task.ensure_public())
        task.click.assert_called_once_with('public_off')
        task.owner._click_area.assert_not_called()

    def test_explicit_quota_is_propagated_without_victory(self):
        task = self.task
        task.device.image = {'open'}
        task.owner._check_normal_xp_quota.side_effect = task.exceptions.quota
        with self.assertRaises(task.exceptions.quota):
            task.create_room()
        task.progress.record_victory.assert_not_called()

    def test_room_disappeared_before_start_never_counts(self):
        task = self.task
        self.assertFalse(task._start_public_battle())
        self.assertLess(task.clock.now, 61)
        task.click.assert_not_called()

    def test_member_arrives_before_timeout_single_challenge(self):
        task = self.task
        task.frames = [{'empty', 'start'}, {'start'}, {'start'}, {'prepare'}]
        task.is_in_room.side_effect = lambda _: 'start' in task.device.image
        task.is_in_prepare.side_effect = lambda _: 'prepare' in task.device.image
        self.assertTrue(task._start_public_battle())
        task.click.assert_called_once_with('start')
        self.assertLess(task.clock.now, 5)


class VictoryTests(unittest.TestCase):
    def test_disappearing_win_and_loss_are_not_victories(self):
        task = make_task()
        task.frames = [{'win'}, set(), {'loss'}]
        self.assertFalse(task.battle_wait(False))
        task.progress.record_victory.assert_not_called()

    def test_courtyard_false_positive_is_rejected(self):
        task = make_task()
        task.owner._starter_courtyard_header.return_value = True
        task.frames = [{'win'}, {'win'}, {'loss'}]
        self.assertFalse(task.battle_wait(False))
        task.progress.record_victory.assert_not_called()

    def test_unverified_party_is_not_prepared(self):
        task = make_task()
        task.owner._requires_preparation_team_check.return_value = True
        task.frames = [{'prepare'}, {'loss'}]
        self.assertFalse(task.battle_wait(False))
        task.click.assert_not_called()

    def test_two_frames_save_before_dismissal_and_count_once(self):
        task = make_task()
        task.frames = [{'win'}, {'win2'}, {'win2'}, set()]
        task.click.side_effect = lambda *args: self.assertEqual(task.progress.data['normal_experience'], 1)
        self.assertTrue(task.battle_wait(False))
        self.assertTrue(task.owner._level_dirty)
        task.progress.record_victory.assert_called_once_with(
            'normal_experience',
            {'frames': ['normal_experience_victory_first', 'normal_experience_victory_second']},
        )

    def _session(self, before):
        task = make_task()
        task.progress.data['normal_experience'] = task._experience_completed_count = before
        task._return_to_navigation = Mock()
        for method in (
            'ui_goto',
            'check_zones',
            'create_room',
            'ensure_public',
            'create_ensure',
            '_start_public_battle',
        ):
            setattr(task, method, Mock(return_value=True))
        task.frames = [{'win'}, {'win'}, set()] * (2 - before)
        task.run_general_battle = Mock(side_effect=lambda: task.battle_wait(False))
        return task

    def test_replay_only_remaining_rounds_without_scheduling(self):
        for before in range(3):
            with self.subTest(before=before):
                task = self._session(before)
                self.assertTrue(task.run())
                self.assertEqual(task.run_general_battle.call_count, 2 - before)
                self.assertEqual(task.progress.data['normal_experience'], 2)
                self.assertEqual(
                    task.ui_goto.call_args_list,
                    [call('team')] * (2 - before) + ([call('main')] if before < 2 else []),
                )

    def test_no_room_or_victory_on_unconfirmed_entry(self):
        task = self._session(1)
        task.check_zones.return_value = False
        self.assertFalse(task.run())
        task.create_room.assert_not_called()
        task.run_general_battle.assert_not_called()
        task.owner._retry_navigation.assert_called_once()

    def test_failed_permission_does_not_confirm(self):
        task = self._session(1)
        task.ensure_public.return_value = False
        with self.assertRaises(task.exceptions.room):
            task.run()
        task.create_ensure.assert_not_called()
        self.assertEqual(task.progress.data['normal_experience'], 1)

    def test_unconfirmed_native_return_does_not_start_next_room(self):
        task = self._session(0)
        task.run_general_battle = Mock(return_value=True)
        self.assertFalse(task.run())
        task.run_general_battle.assert_called_once()
        self.assertEqual(task.progress.data['normal_experience'], 0)

    def test_no_public_room_before_tutorial_victory(self):
        task = self._session(0)
        task.progress.data['tutorial_experience'] = 0
        with self.assertRaises(ValueError):
            task.run()
        task.ui_goto.assert_not_called()


if __name__ == '__main__':
    unittest.main()
