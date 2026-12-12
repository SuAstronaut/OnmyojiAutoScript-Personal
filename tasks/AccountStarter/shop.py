"""Optional jade purchases after achievements, bound to the active role's journal."""

import re
import time

from module.ocr.models import get_ocr_model
from tasks.AccountStarter import vision
from tasks.AccountStarter.input import inset
from tasks.AccountStarter.purchase import PACKS, affordable, spec
from tasks.Component.Buy.assets import BuyAssets
from tasks.GameUi.page import page_main, page_mall
from tasks.RichMan.mall.navbar import MallNavbar

SHOP_JADE = (972, 8, 75, 45)
SPECIAL_TAB = (1150, 80, 120, 500)
NEWBIE_TAB = (1160, 170, 110, 120)


class StarterShop:
    def _line_text(self, roi):
        x, y, w, h = roi
        text, score = get_ocr_model('ch').ocr_single_line(self.device.image[y : y + h, x : x + w])
        return vision.clean(text) if score >= 0.85 else ''

    def _line_number(self, roi):
        return vision.unique_integer(self._line_text(roi))

    def _shop_pair(self, read, reason, seconds=12):
        """The whole observation must agree on consecutive fresh frames."""
        deadline = time.monotonic() + seconds
        previous = None
        while time.monotonic() < deadline:
            self.screenshot()
            if self.appear(BuyAssets.I_BUY_RMB):
                self._fail('检测到魂玉支付按钮，禁止继续购物')
            current = read()
            if current is not None and current == previous:
                return current
            previous = current
            time.sleep(0.25)
        self._fail(reason)

    def _purchase(self):
        purchase = self.progress.data['purchase']
        # Check the journal before reading settings, including after switching
        # back to free mode. Never discard an unresolved spend on restart.
        if purchase.get('status') not in ('not_submitted', 'confirmed'):
            self._fail('礼包已打开或提交，结果不明，请先核对余额与库存')
        settings = self.config.account_starter.account_starter_config
        choice = getattr(settings, 'pack_choice', 'free_only')
        choice = getattr(choice, 'value', choice)
        if choice == 'free_only':
            return
        if not isinstance(choice, str) or choice not in PACKS:
            self._fail('未知礼包选项，停止购物')
        if purchase['status'] == 'confirmed':
            if choice != 'oni_30' or purchase.get('pack') != choice:
                return
        if not self.progress.done('achievements'):
            self._fail('成就尚未收尾，停止购物')
        terminal = (
            ('event_pack_finished', 'event_pack_unavailable')
            if choice == 'oni_30'
            else ('pack_not_eligible', 'pack_unavailable')
        )
        if any(self.progress.done(step) for step in terminal):
            return

        self._in_pack_purchase = True
        try:
            if not self._two(self._courtyard) or not self.ui_goto(page_mall):
                self._fail('未从已确认的庭院进入商店')
            MallNavbar(self.config, self.device)._enter_sundry()
            if not self._wait(lambda: vision.match(self.device.image, 'shop_sundry') is not None):
                self._fail('未确认杂货铺')
            self._click_word(spec(choice)['tab'], SPECIAL_TAB if choice == 'oni_30' else NEWBIE_TAB)
            if choice == 'oni_30':
                self._purchase_event()
            else:
                self._purchase_newbie()
            if not self.ui_goto(page_main):
                self._fail('礼包处理完毕，尚未返回庭院')
        finally:
            self._in_pack_purchase = False

    def _modal_words(self):
        words = [text for text, _ in self._words((300, 120, 700, 480))]
        text = ''.join(words)
        if self.appear(BuyAssets.I_BUY_RMB) or re.search(
            r'魂玉|充值|人民币|[¥￥]|RMB|CNY|[0-9]元', text, re.I
        ):
            self._fail('检测到非勾玉支付提示，禁止确认')
        if '勾玉不足' in text:
            self._fail('实际购买提示勾玉不足，保留当前记录')
        return words

    def _newbie_snapshot(self):
        image = self.device.image
        if not all(vision.match(image, name) for name in ('shop_sundry', 'shop_novice')):
            return None
        jade = self._line_number(SHOP_JADE)
        if jade is None:
            return None
        if self._word(r'剩余购买次数[:：]?0|已售罄|售罄', (150, 80, 190, 80)):
            return 'sold_out', jade
        if vision.page(image, 'pack'):
            if self._word(r'剩余购买次数[:：]?1', (150, 85, 190, 47)):
                return 'available', jade
            return None
        # A partially loaded or mispriced target card is ambiguous.
        if vision.match(image, 'pack_title') or vision.match(image, 'pack_icon'):
            return None
        return 'absent', jade

    def _newbie_modal(self):
        words = self._modal_words()
        if spec('newbie_498')['title'] not in words:
            return False
        if self.appear(BuyAssets.I_BUY_ADD) or self.appear(BuyAssets.I_BUY_PLUS):
            self._fail('单份礼包出现数量选择器，禁止确认')
        for index, word in enumerate(words):
            if '数量' in word:
                count = word.split('数量', 1)[1].lstrip(':：')
                if not count and index + 1 < len(words):
                    count = words[index + 1]
                if count != '1':
                    self._fail('单份礼包数量不为 1 或未读清，禁止确认')
        # Use only the price on the confirmation button. A description that
        # mentions 498 or a price such as 1498 must never authorize a click.
        return self._word('498', (550, 482, 180, 80)) is not None

    def _purchase_newbie(self):
        state, jade = self._shop_pair(self._newbie_snapshot, '新手页商品、剩余次数或余额未确认')
        if not affordable('newbie_498', jade):
            self.progress.mark('pack_not_eligible', jade=jade, reason='勾玉未严格大于498')
            return
        if state != 'available':
            self.progress.mark('pack_unavailable', reason=state, screenshot=self._evidence('pack_' + state))
            return

        # The price button can spend immediately. Persist before the first tap.
        hit = vision.match(self.device.image, 'pack_price')
        if not hit:
            self._fail('新手礼包价格按钮未确认')
        self.progress.submit_purchase(jade, self._evidence('pack_before_submit'))
        self._template_click('pack_price', hit=hit)
        expected = jade - spec('newbie_498')['price']
        confirmed_once = False

        def result():
            snapshot = self._newbie_snapshot()
            if snapshot is not None:
                state, balance = snapshot
                return 'done' if balance == expected and state in ('absent', 'sold_out') else None
            if not confirmed_once and self._newbie_modal():
                return 'confirm'
            self._dismiss_reward()
            return None

        reason = '新手礼包提交后未确认精确扣款和商品消失，禁止重买'
        if self._shop_pair(result, reason, 15) == 'confirm':
            confirmed_once = True
            self._click_area((560, 492, 160, 66), 'starter_pack_confirm_498')
            self._shop_pair(result, reason, 15)
        self.progress.confirm_purchase(expected, 0, self._evidence('pack_confirmed'))

    def _event_snapshot(self):
        image = self.device.image
        if not vision.match(image, 'shop_sundry') or not self._word('特殊', SPECIAL_TAB):
            return None
        jade = self._line_number(SHOP_JADE)
        if jade is None:
            return None
        if self._word('已售罄|售罄', (140, 85, 220, 85)):
            return jade, 0
        if not self._word('|'.join(spec('oni_30')['aliases']), (150, 225, 200, 55)):
            return jade, 'absent'
        row = self._line_text((140, 85, 220, 48))
        count = re.fullmatch(r'剩余购买次数[:：]?([0-9]{1,8})', row)
        if count is None:
            return None
        remaining = int(count.group(1))
        if remaining and (
            not vision.match(image, 'jade_currency')
            or self._line_number((250, 277, 50, 42)) != spec('oni_30')['price']
        ):
            return None
        return jade, remaining

    def _event_modal(self):
        words = self._modal_words()
        return (
            any(title in words for title in spec('oni_30')['aliases'])
            and self.appear(BuyAssets.I_BUY_PLUS, threshold=0.93)
            and self.appear(BuyAssets.I_BUY_ADD, threshold=0.93)
        )

    def _event_max_quantity(self, jade, remaining):
        if not self._wait(self._event_modal, 12):
            self._fail('限时礼包数量弹窗未确认，保留打开记录')
        self._click_area(inset(BuyAssets.I_BUY_PLUS.roi_front), 'starter_event_maximum')
        price = spec('oni_30')['price']

        def read():
            if not self._event_modal():
                return None
            quantity = self._line_number(BuyAssets.O_BUY_NUMBER.roi)
            if type(quantity) is not int or not 1 <= quantity <= min(jade // price, remaining):
                return None
            if self._word(str(quantity * price), (520, 510, 230, 85)):
                return quantity
            return None

        return self._shop_pair(read, '最大购买数量或限时礼包总价未确认', 10)

    def _purchase_event(self):
        jade, remaining = self._shop_pair(self._event_snapshot, '特殊页商品、剩余次数或余额未确认')
        if remaining == 'absent':
            self.progress.mark('event_pack_unavailable', screenshot=self._evidence('oni_not_found'))
            return
        previous = self.progress.data['purchase']
        if previous['status'] == 'confirmed':
            if (previous['jade_after'], previous['remaining_before'] - previous['quantity']) != (
                jade,
                remaining,
            ):
                self._fail('续购时勾玉或库存与上批结果不符')
        while remaining and affordable('oni_30', jade):
            # Opening a SKU is itself a possible spend. Each batch has two
            # durable checkpoints and requires an exact balance/stock change.
            self.progress.begin_event_open(jade, remaining, self._evidence('oni_before_open'))
            self._click_area((220, 280, 86, 30), 'starter_event_price_30')
            quantity = self._event_max_quantity(jade, remaining)
            self.progress.submit_purchase(
                jade,
                self._evidence('oni_maximum_before_submit'),
                pack='oni_30',
                remaining_before=remaining,
                quantity=quantity,
            )
            self._click_area(inset(BuyAssets.C_BUY_MORE.roi_front), 'starter_event_confirm_purchase')
            expected = jade - spec('oni_30')['price'] * quantity, remaining - quantity

            def result():
                # The lower edge of a live order button overlaps the area
                # used to dismiss a reward. Never dismiss through that dialog.
                if self.appear(BuyAssets.I_BUY_PLUS, threshold=0.93):
                    return None
                if self._dismiss_reward():
                    return None
                snapshot = self._event_snapshot()
                return snapshot if snapshot == expected else None

            jade, remaining = self._shop_pair(result, '限时礼包扣款或库存变更未确认，禁止重买', 20)
            self.progress.confirm_purchase(jade, remaining, self._evidence('oni_batch_confirmed'))
        self.progress.mark(
            'event_pack_finished',
            jade=jade,
            remaining=remaining,
            reason='售罄' if not remaining else '勾玉不足30',
        )
