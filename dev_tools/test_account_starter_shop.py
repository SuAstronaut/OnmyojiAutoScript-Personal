"""Offline shop flows using the real role journal and simulated UI observations."""

import importlib.util
import re
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

import numpy as np
from tasks.AccountStarter.progress import StarterProgress
from tasks.AccountStarter.purchase import affordable, spec


def isolated_shop():
    # Avoid game, logger, device and OCR initialization during test collection.
    assets = NS(
        I_BUY_RMB='rmb',
        I_BUY_ADD='add',
        I_BUY_PLUS=NS(roi_front='maximum'),
        C_BUY_MORE=NS(roi_front='confirm'),
        O_BUY_NUMBER=NS(roi='quantity'),
    )
    stubs = {
        'module.ocr.models': NS(get_ocr_model=Mock()),
        'tasks.AccountStarter.input': NS(inset=lambda rect: rect),
        'tasks.Component.Buy.assets': NS(BuyAssets=assets),
        'tasks.GameUi.page': NS(page_main='main', page_mall='mall'),
        'tasks.RichMan.mall.navbar': NS(MallNavbar=Mock()),
    }
    path = Path(__file__).resolve().parents[1] / 'tasks/AccountStarter/shop.py'
    loader = importlib.util.spec_from_file_location('isolated_starter_shop', path)
    module = importlib.util.module_from_spec(loader)
    with patch.dict(sys.modules, stubs):
        loader.loader.exec_module(module)
    return module


shop = isolated_shop()


class Review(Exception):
    pass


class Scenario(shop.StarterShop):
    def __init__(self, directory, choice, jade=500, stock=1, cap=200):
        self.progress = StarterProgress(directory, 'offline')
        self.progress.mark('insufficient_ap')
        self.progress.mark('achievements')
        self.settings = NS(pack_choice=choice)
        self.config = NS(account_starter=NS(account_starter_config=self.settings))
        self.device = NS(image=self)
        self.jade, self.stock, self.cap = jade, stock, cap
        self.event = choice == 'oni_30'
        self.title = '限定鬼王礼' if self.event else '超值体力礼盒'
        self.modal = self.rmb = self.bad_result = False
        self.button = None
        self.quantity = 1
        self.taps = []
        self.ui_goto = Mock(return_value=True)
        self._courtyard = Mock(return_value=True)
        self._click_word = Mock()
        self._dismiss_reward = Mock(return_value=False)
        self.screenshot = Mock()

    def _two(self, predicate, pause=0.25):
        if not predicate():
            return False
        self.screenshot()
        return bool(predicate())

    def _wait(self, predicate, seconds=12):
        return self._two(predicate)

    def _fail(self, reason):
        raise Review(reason)

    def _evidence(self, label):
        return label

    def appear(self, asset, **kwargs):
        return self.rmb if asset == 'rmb' else self.modal and self.event

    def _line_text(self, roi):
        return {
            shop.SHOP_JADE: str(self.jade),
            'quantity': str(self.quantity),
            (250, 277, 50, 42): '30',
            (140, 85, 220, 48): f'剩余购买次数：{self.stock}',
        }[roi]

    def _words(self, roi):
        return [(self.title, None), ('数量：1', None)] if self.modal else []

    def _word(self, pattern, roi):
        price = self.button or str(self.quantity * (30 if self.event else 498))
        rows = {
            shop.SPECIAL_TAB: '特殊',
            (150, 225, 200, 55): self.title,
            (150, 85, 190, 47): f'剩余购买次数：{self.stock}',
            (150, 80, 190, 80): '售罄' if not self.stock else '',
            (140, 85, 220, 85): '售罄' if not self.stock else '',
            (550, 482, 180, 80): price,
            (520, 510, 230, 85): price,
        }
        text = rows[roi]
        return (text, None) if re.fullmatch(pattern, text) else None

    def _template_click(self, name, hit):
        self._click_area(hit, name)

    def _click_area(self, rect, name):
        # Check durable state at the actual input boundary, including the first tap.
        saved = StarterProgress(self.progress.directory, 'offline').data['purchase']
        self.taps.append((name, saved['status']))
        if name in ('pack_price', 'starter_event_price_30'):
            self.modal = True
        elif name == 'starter_event_maximum':
            self.quantity = min(self.cap, self.stock, self.jade // 30)
        elif name in ('starter_pack_confirm_498', 'starter_event_confirm_purchase'):
            self.modal = False
            self.jade -= self.quantity * (30 if self.event else 498)
            if not self.bad_result:
                self.stock -= self.quantity
        else:
            raise AssertionError(name)


class ShopTests(unittest.TestCase):
    def setUp(self):
        ticks = iter(range(10000))
        clock = NS(monotonic=lambda: next(ticks), sleep=lambda _: None)
        fake = NS(
            match=lambda scene, name: None if scene.modal else {'rect': name},
            page=lambda scene, name: not scene.modal and bool(scene.stock),
            clean=shop.vision.clean,
            unique_integer=shop.vision.unique_integer,
        )
        mocks = patch.multiple(shop, time=clock, vision=fake)
        mocks.start()
        self.addCleanup(mocks.stop)

    def scenario(self, choice='newbie_498', **kwargs):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        return Scenario(temp.name, choice, **kwargs)

    def test_default_invalid_and_missing_choices_never_open_the_shop(self):
        task = self.scenario('free_only')
        task._purchase()
        del task.settings.pack_choice
        task._purchase()
        for invalid in (None, 'newbie', '498', True):
            task.settings.pack_choice = invalid
            with self.assertRaises(Review):
                task._purchase()
            self.assertFalse(affordable(invalid, 1000))
        task.ui_goto.assert_not_called()
        self.assertFalse(task.taps)

    def test_unresolved_journal_blocks_every_mode_even_after_restart(self):
        for phase in ('opening', 'submitted'):
            task = self.scenario('oni_30')
            task.progress.begin_event_open(90, 5, 'proof')
            if phase == 'submitted':
                task.progress.submit_purchase(90, 'proof', 'oni_30', 5, 3)
            task.progress = StarterProgress(task.progress.directory, 'offline')
            for choice in ('free_only', 'newbie_498', 'oni_30'):
                task.settings.pack_choice = choice
                with self.assertRaises(Review):
                    task._purchase()
            task.ui_goto.assert_not_called()

    def test_strict_balance_and_single_newbie_purchase(self):
        for jade in (497, 498, 499, 500, 501):
            with self.subTest(jade=jade):
                task = self.scenario(jade=jade)
                task.settings.pack_choice = NS(value='newbie_498')
                task._purchase()
                task._purchase()
                if jade <= 498:
                    self.assertTrue(task.progress.done('pack_not_eligible'))
                    self.assertFalse(task.taps)
                else:
                    self.assertEqual(task.jade, jade - 498)
                    self.assertEqual(
                        task.taps, [('pack_price', 'submitted'), ('starter_pack_confirm_498', 'submitted')]
                    )
                    self.assertEqual(task.progress.data['purchase']['status'], 'confirmed')
        for invalid in (True, 500.0, '500', None):
            self.assertFalse(affordable('newbie_498', invalid))

    def test_event_batches_use_game_limit_until_less_than_30_or_sold_out(self):
        for jade, stock, cap, batches in (
            (29, 3, 3, []),
            (30, 3, 3, [1]),
            (700, 40, 21, [21, 2]),
            (500, 3, 2, [2, 1]),
        ):
            with self.subTest(jade=jade):
                task = self.scenario('oni_30', jade=jade, stock=stock, cap=cap)
                task.title = spec('oni_30')['aliases'][1]
                task._purchase()
                task._purchase()
                data = task.progress.data
                journal = data.get('purchase_history', []) + [data['purchase']]
                self.assertEqual([p['quantity'] for p in journal if p['status'] == 'confirmed'], batches)
                self.assertEqual((task.jade, task.stock), (jade - sum(batches) * 30, stock - sum(batches)))
                self.assertTrue(task.progress.done('event_pack_finished'))
                self.assertEqual(
                    task.taps,
                    [
                        ('starter_event_price_30', 'opening'),
                        ('starter_event_maximum', 'opening'),
                        ('starter_event_confirm_purchase', 'submitted'),
                    ]
                    * len(batches),
                )

    def test_wrong_event_title_cannot_fall_back_to_newbie(self):
        task = self.scenario('oni_30')
        task.title = '其他限定礼'
        task._purchase()
        self.assertTrue(task.progress.done('event_pack_unavailable'))
        self.assertFalse(task.taps)

    def test_newbie_first_tap_can_spend_immediately(self):
        task = self.scenario()

        def direct(name, hit):
            task._click_area(hit, name)
            task.modal = False
            task.jade -= 498
            task.stock = 0

        task._template_click = direct
        task._purchase()
        self.assertEqual(task.taps, [('pack_price', 'submitted')])
        self.assertEqual(task.progress.data['purchase']['jade_after'], 2)

    def test_unknown_or_multiple_newbie_quantity_blocks_confirmation(self):
        for row in ('购买数量：2', '数量：10', '数量：?'):
            task = self.scenario()
            task._words = Mock(return_value=[(task.title, None), (row, None)])
            with self.assertRaises(Review):
                task._purchase()
            self.assertEqual(task.taps, [('pack_price', 'submitted')])

    def test_event_quantity_cannot_exceed_balance_or_stock(self):
        for jade, stock in ((59, 10), (500, 1)):
            task = self.scenario('oni_30', jade=jade, stock=stock)
            read = task._line_text
            task._line_text = lambda roi: '2' if roi == 'quantity' else read(roi)
            task.button = '60'
            with self.assertRaises(Review):
                task._purchase()
            self.assertEqual(task.progress.data['purchase']['status'], 'opening')
            self.assertFalse(any('confirm' in name for name, _ in task.taps))

    def test_bad_total_or_rmb_cannot_authorize_confirmation(self):
        for choice, total in (('newbie_498', '1498'), ('oni_30', '130')):
            for rmb in (False, True):
                with self.subTest(choice=choice, rmb=rmb):
                    task = self.scenario(choice)
                    task.rmb = rmb
                    task.button = None if rmb else total
                    with self.assertRaises(Review):
                        task._purchase()
                    self.assertFalse(task._in_pack_purchase)
                    self.assertFalse(any('confirm' in name for name, _ in task.taps))
                    if rmb:
                        self.assertFalse(task.taps)
                    self.assertEqual(task.jade, 500)

    def test_deduction_without_stock_change_never_replays(self):
        for choice in ('newbie_498', 'oni_30'):
            task = self.scenario(choice)
            task.bad_result = True
            with self.assertRaises(Review):
                task._purchase()
            self.assertEqual(task.progress.data['purchase']['status'], 'submitted')
            taps = list(task.taps)
            with self.assertRaises(Review):
                task._purchase()
            self.assertEqual(task.taps, taps)

    def test_full_observation_must_agree_on_two_consecutive_frames(self):
        task = self.scenario()
        observations = iter([(500, 1), (499, 1), (499, 2), None, (499, 2), (499, 2)])
        self.assertEqual(task._shop_pair(lambda: next(observations), 'unstable'), (499, 2))
        self.assertEqual(task.screenshot.call_count, 6)

    def test_single_line_requires_confidence_and_exact_integer(self):
        task = shop.StarterShop()
        task.device = NS(image=np.zeros((45, 75, 3), dtype=np.uint8))
        shop.get_ocr_model.return_value.ocr_single_line.side_effect = [
            ('500', 0.84),
            ('500元', 0.98),
            ('500', 0.85),
        ]
        self.assertEqual([task._line_number((0, 0, 75, 45)) for _ in range(3)], [None, None, 500])


if __name__ == '__main__':
    unittest.main()
