"""Cross-module starter checks. No device, account or user configuration is opened."""

import json
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

import numpy as np
from module.config.config_manual import ConfigManual
from module.config.config_menu import ConfigMenu
from module.config.config_model import ConfigModel
from module.config.config_validation import validate_persisted_config
from module.exception import GameStuckError, RequestHumanTakeover, TaskEnd
from tasks.AccountStarter import vision
from tasks.AccountStarter.config import AccountStarter, StarterPack
from tasks.AccountStarter.progress import StarterProgress, StarterStateError
from tasks.AccountStarter.script_task import ScriptTask
from tasks.AccountStarter.story import PlotlineInsufficientAP
from tasks.DailyAltAcc.assets import DailyAltAccAssets as Mail
from tasks.Plotline.config import Plotline
from tasks.Restart.assets import RestartAssets


class RegistrationTests(unittest.TestCase):
    def test_existing_config_and_frontend(self):
        previous = ConfigModel().model_dump(mode='json', exclude={'account_starter'})
        model, canonical = validate_persisted_config(previous, 'offline')
        self.assertFalse(canonical['account_starter']['scheduler']['enable'])
        self.assertIn('AccountStarter', ConfigManual.SCHEDULER_PRIORITY)
        self.assertIn('AccountStarter', ConfigMenu().menu['Liver Emperor Exclusive'])
        fields = model.script_task('AccountStarter')['account_starter_config']
        selection = next(f for f in fields if f['name'] == 'pack_choice')
        self.assertEqual(selection['default'], 'free_only')
        self.assertEqual(selection['enumEnum'], ['free_only', 'newbie_498', 'oni_30'])
        self.assertEqual(ConfigModel.type('account_starter'), 'AccountStarter')
        for locale in ('zh-CN', 'en-US'):
            data = json.loads(Path('assets/i18n', locale + '.json').read_text('utf8'))
            for key in ('AccountStarter', 'account_starter_config', 'pack_choice', *selection['enumEnum']):
                self.assertTrue(data[key])

    def test_templates_match_only_on_valid_frames(self):
        blank = np.zeros((720, 1280, 3), np.uint8)
        self.assertEqual(
            {v['file'] for v in vision.resources().values()},
            {f.name for f in (vision.ROOT / 'res').glob('*.png')},
        )
        for key, spec in vision.resources().items():
            with self.subTest(key=key):
                x, y, w, h = spec['roi']
                image = blank.copy()
                image[y : y + h, x : x + w] = vision.template(key)
                self.assertEqual(vision.match(image, key)['rect'], (x, y, w, h))
                self.assertIsNone(vision.match(blank, key))
                self.assertIsNone(vision.match(image[1:], key))

    def test_dim_shop_behind_modal_is_not_clickable(self):
        image = np.zeros((720, 1280, 3), np.uint8)
        for key in ('pack_title', 'pack_price', 'pack_icon', 'shop_sundry', 'shop_novice'):
            x, y, w, h = vision.resources()[key]['roi']
            image[y : y + h, x : x + w] = vision.template(key)
        self.assertTrue(vision.page(image, 'pack'))
        self.assertFalse(vision.page(image // 2, 'pack'))


class StarterTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        t = self.task = ScriptTask.__new__(ScriptTask)
        t.progress_dir = Path(tmp.name)
        t.device = NS(image=np.zeros((720, 1280, 3), np.uint8))
        t.config = NS(
            config_name='offline', account_starter=AccountStarter(), store=Mock(), plotline=Plotline()
        )
        t.plotline_conf = t.config.plotline.model_copy(deep=True)
        t.plotline_main_flag = True
        t._starter_bootstrap_steps = {}
        t.progress = StarterProgress(t.progress_dir, 'courtyard_role:offline:Alpha')
        t._evidence = Mock(return_value='offline.png')
        t.screenshot = Mock()
        t.click = Mock()
        t.ui_goto = Mock(return_value=True)
        t._courtyard = Mock(return_value=True)
        t._courtyard_name_candidates = Mock(return_value={'Alpha'})
        t._get_level_cached = Mock(return_value=16)
        t._starter_borrow_verified = True
        sleep = patch('time.sleep')
        sleep.start()
        self.addCleanup(sleep.stop)

    def test_two_frame_role_binding_and_resume(self):
        t = self.task
        t.progress.mark('level7_handbook')
        t.progress = None
        t._courtyard_name_candidates.side_effect = [
            {'Alpha', 'Beta'},
            {'Beta', 'Alpha'},
            {'Alpha', 'Beta'},
            {'Alpha'},
        ]
        self.assertFalse(t._bind_progress())
        self.assertIsNone(t.progress)
        self.assertTrue(t._bind_progress())
        self.assertTrue(t.progress.done('level7_handbook'))
        self.assertFalse(
            StarterProgress(t.progress_dir, 'courtyard_role:offline:Beta').done('level7_handbook')
        )

    def test_journal_rejects_damaged_data(self):
        p = self.task.progress
        p.mark('stage')
        for text in (
            '{',
            '[]',
            '{}',
            json.dumps(dict(p.data, normal_experience=3)),
            json.dumps(dict(p.data, identity='other')),
        ):
            p.path.write_text(text, encoding='utf8')
            with self.assertRaises(StarterStateError):
                StarterProgress(p.directory, p.identity)
            self.assertEqual(p.path.read_text('utf8'), text)

    def test_no_achievement_before_ap_or_duplicate_victories(self):
        p = self.task.progress
        with self.assertRaises(StarterStateError):
            p.begin_achievement_batch(True)
        with self.assertRaises(StarterStateError):
            p.record_victory('normal_experience', {'frames': [1, 2]})
        for key, n in (('tutorial_experience', 1), ('normal_experience', 2)):
            for _ in range(n):
                p.record_victory(key, {'frames': [1, 2]})
            with self.assertRaises(StarterStateError):
                p.record_victory(key, {'frames': [1, 2]})

    def test_free_wrapup_then_second_ap_disables_only_starter(self):
        t = self.task
        sequence = []
        t._achievements = Mock(side_effect=lambda: sequence.append('achievement'))
        t._harvest_mail_after_experience_if_ready = Mock(side_effect=lambda: sequence.append('mail'))
        t._purchase = Mock()
        t._on_exhaustion()
        t.progress = StarterProgress(t.progress_dir, t.progress.identity)
        t._wrap_up()
        self.assertTrue(t.progress.done('resource_wrapup_finished'))
        self.assertFalse(t.progress.done('complete'))
        with self.assertRaisesRegex(TaskEnd, 'AccountStarter'):
            t._on_exhaustion()
        self.assertTrue(t.progress.done('complete'))
        self.assertEqual(sequence, ['achievement', 'mail'])
        t._purchase.assert_not_called()
        t.config.store.patch_user_field.assert_called_once_with(
            'offline', ('account_starter', 'scheduler', 'enable'), False
        )

    def test_pending_purchase_survives_restart_and_switch_to_free(self):
        t = self.task
        t.progress.mark('insufficient_ap')
        t.progress.mark('achievements')
        t.progress.submit_purchase(500, 'proof')
        t.progress = None
        with self.assertRaises(StarterStateError):
            t._bind_progress()
        t.click.assert_not_called()
        t.ui_goto.assert_not_called()

    def test_role_change_before_shop_stops(self):
        t = self.task
        t.config.account_starter.account_starter_config.pack_choice = StarterPack.NEWBIE
        t.progress.mark('insufficient_ap')
        t.progress.mark('achievements')
        t._courtyard_name_candidates.side_effect = [{'Alpha'}, {'Beta'}]
        t._purchase = Mock()
        with self.assertRaises(RequestHumanTakeover):
            t._wrap_up()
        t._purchase.assert_not_called()

    def test_two_frame_ap_and_close_only(self):
        t = self.task
        t._words = Mock(return_value=[('购买体力', (1, 2))])
        t.appear = Mock(side_effect=[True, False])
        t._check_starter_ap(t.screenshot)
        t.click.assert_not_called()
        t.appear = Mock(side_effect=[True, True, False, False])
        with self.assertRaises(PlotlineInsufficientAP):
            t._check_starter_ap(t.screenshot)
        t.click.assert_called_once()
        self.assertFalse(t._checking_starter_ap)

    def test_child_exhaustion_is_not_counted_as_victory(self):
        t = self.task
        t.progress.mark('level7_handbook')
        t.progress.record_victory('tutorial_experience', {'frames': [1, 2]})
        with patch('tasks.AccountStarter.script_task.StarterNormalExperience') as cls:
            cls.return_value.run.side_effect = PlotlineInsufficientAP()
            with self.assertRaises(PlotlineInsufficientAP):
                t._run_experience_youkai_if_ready()
        self.assertEqual(t.progress.data['normal_experience'], 0)

    def test_guided_first_gating_and_no_duplicate_creation(self):
        t = self.task
        t.progress.mark('level7_handbook')
        t._get_level_cached.return_value = 9
        self.assertFalse(t._run_experience_youkai_if_ready())
        t.ui_goto.assert_not_called()
        t._get_level_cached.return_value = 10
        with patch('tasks.AccountStarter.script_task.StarterNormalExperience') as cls:
            self.assertTrue(t._run_experience_youkai_if_ready())
            self.assertTrue(cls.return_value._guided_first)
            cls.return_value.ensure_private.assert_called_once()
            self.assertEqual(t.progress.data['tutorial_experience'], 0)
            with self.assertRaises(GameStuckError):
                t._run_experience_youkai_if_ready()
            cls.return_value.create_ensure.assert_called_once()

    def test_mail_threshold_throttle_and_persistence(self):
        t = self.task
        t._claim_mail = Mock(side_effect=[False, True])
        self.assertFalse(t._harvest_mail_after_experience_if_ready())
        t.progress.mark('normal_experience_room_failed', date=date.today().isoformat())
        t._get_level_cached.return_value = 15
        self.assertFalse(t._harvest_mail_after_experience_if_ready())
        t._get_level_cached.return_value = 16
        self.assertFalse(t._harvest_mail_after_experience_if_ready())
        self.assertFalse(t._harvest_mail_after_experience_if_ready())
        self.assertFalse(t.progress.done('mail_harvested'))
        t._starter_mail_last_try -= 31
        self.assertTrue(t._harvest_mail_after_experience_if_ready())
        self.assertTrue(StarterProgress(t.progress_dir, t.progress.identity).done('mail_harvested'))
        self.assertFalse(t._harvest_mail_after_experience_if_ready())
        self.assertEqual(t._claim_mail.call_count, 2)

    def test_mail_needs_visible_reward(self):
        t = self.task
        t._wait = Mock(return_value=True)
        t._two = Mock(return_value=True)
        t.appear_rgb = Mock(return_value=True)
        t.appear_then_click = Mock(return_value=True)
        for reward in (False, True):
            frames = iter([Mail.I_M_PAGE_MAIL, Mail.I_M_BATCH_AWARD if reward else None, None])

            def shot():
                t.current = next(frames)

            t.screenshot.side_effect = shot
            t.appear = lambda target: target is t.current
            self.assertEqual(t._claim_mail(), reward)
        self.assertIs(t.appear_then_click.call_args_list[0].args[0], RestartAssets.I_HARVEST_MAIL_ALL)

    def test_ocr_is_reused_within_one_frame_only(self):
        t = self.task
        item = NS(score=0.99, box=[[0, 0], [10, 0], [10, 10], [0, 10]], ocr_text='测试')
        with patch('tasks.AccountStarter.screen.get_ocr_model') as ocr:
            recognize = ocr.return_value.detect_and_ocr
            recognize.return_value = [item]
            for _ in range(2):
                self.assertTrue(t._word('测试', (10, 10, 20, 20)))
            self.assertEqual(recognize.call_count, 1)
            t.device.image[11, 11] = 1
            t._word('测试', (10, 10, 20, 20))
            t.device.image = t.device.image.copy()
            t._word('测试', (10, 10, 20, 20))
            self.assertEqual(recognize.call_count, 3)

    def test_dispatch_restores_device_and_isolates_plotline(self):
        t = self.task
        original = t.device
        baseline = t.config.plotline.model_dump()
        t._ensure_wrapup_courtyard = Mock()
        t._achievements = Mock()
        t._harvest_mail_after_experience_if_ready = Mock()

        def simulate():
            t.progress = StarterProgress(t.progress_dir, 'courtyard_role:offline:Alpha')
            raise PlotlineInsufficientAP()

        t.screenshot.side_effect = simulate
        with self.assertRaisesRegex(TaskEnd, 'AccountStarter'):
            t.run()
        self.assertIs(t.device, original)
        self.assertEqual(t.config.plotline.model_dump(), baseline)
        self.assertTrue(t.progress.done('complete'))


if __name__ == '__main__':
    unittest.main()
