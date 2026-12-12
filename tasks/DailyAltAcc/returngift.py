# This Python file uses the following encoding: utf-8
import cv2
from time import monotonic, sleep
from module.atom.image import RuleImage
from module.atom.ocr import RuleOcr
from module.logger import logger
from tasks.ReturnGift.assets import ReturnGiftAssets
from tasks.GameUi.page import page_main, page_guild
from tasks.DailyAltAcc.utils import DailyAltAccBase, guild_popup_guard


def gift_dialog_visible(rule, frame):
    text = "".join("".join(item.ocr_text.split()) for item in rule.detect_and_ocr(frame))
    return "一键感谢" in text and ("是否" in text or "全部" in text)


def gift_confirm_center(frame):
    hsv = cv2.cvtColor(frame, cv2.COLOR_RGB2HSV)
    def buttons(low, high):
        mask = cv2.inRange(hsv, low, high)
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        return [(x, y, w, h) for x, y, w, h in map(cv2.boundingRect, contours)
                if 75 <= w <= 230 and 24 <= h <= 85 and 2 <= w / h <= 5.5
                and 330 <= y + h / 2 <= 510]
    pairs = [(x + w // 2, y + h // 2)
             for x, y, w, h in buttons((12, 85, 120), (35, 255, 255))
             for rx, ry, rw, rh in buttons((0, 95, 115), (11, 255, 255))
             if 635 < x + w / 2 < 905 and 380 < rx + rw / 2 < 640
             and 0 < x - (rx + rw) < 130 and abs(y + h/2 - ry - rh/2) < 10
             and abs(w - rw) < 30]
    return pairs[0] if len(pairs) == 1 else None


class Returngift(DailyAltAccBase):
    I_THANK_ALL_SMALL = RuleImage(
        roi_front=(930, 613, 29, 28), roi_back=(880, 560, 150, 130),
        threshold=0.8, method="Template matching",
        file="./tasks/DailyAltAcc/returngift/thank_all_small.png",
    )

    def _close_gift_piece_picker(self):
        if not self.appear(ReturnGiftAssets.I_PAGE_PIECE, threshold=0.86):
            return False
        if self.appear(self.I_H_BACK_RED2, threshold=0.84):
            x, y = self.I_H_BACK_RED2.front_center()
            self.device.click(x, y, control_name="returngift_close_piece_picker")
            sleep(0.8)
        # Suppress underlying buttons even while the X is still animating.
        return True

    def _open_gift_records(self):
        if not self.appear(self.I_TO_THINK, threshold=0.92):
            return False
        x, y = self.I_TO_THINK.front_center()
        self.device.click(x, y, control_name="returngift_open_records")
        sleep(1.2)
        return True

    @guild_popup_guard
    def run_returngift(self):
        self.screenshot()
        if self.ui_get_current_page() != page_main:
            self.ui_goto(page_main)
        self.ui_goto(page_guild)
        deadline = monotonic() + 45
        while monotonic() < deadline:
            self.screenshot()
            if self._close_gift_piece_picker():
                continue
            if self._open_gift_records():
                break
            if self.appear_then_click(self.I_SUDDEN, action=self.C_BACK_RED, interval=1):
                continue
            self.appear_then_click(self.I_QIYUAN, interval=1)
        else:
            raise RuntimeError("Return gift: could not enter the thanks list")

        title = RuleOcr(roi=(320, 170, 640, 260), area=(0, 0, 100, 100),
                        mode="Full", method="Default", keyword="一键感谢", name="gift_confirm_title")
        deadline = monotonic() + 60
        pending = False
        confirmed = False
        stable_since = None
        while monotonic() < deadline:
            # Inspect the modal before the generic guild popup handler can click Back.
            self.device.screenshot()
            if self._close_gift_piece_picker():
                stable_since = None
                continue
            frame = self.device.image
            if confirmed:
                if gift_dialog_visible(title, frame):
                    sleep(0.3)
                    continue
                if self.appear(self.I_FLAG_THINK) or self.appear(self.I_PAGE_TK):
                    logger.info("Return gift confirmed")
                    break
                sleep(0.3)
                continue
            if pending or not self.appear(self.I_FLAG_THINK):
                if gift_dialog_visible(title, frame):
                    point = gift_confirm_center(frame)
                    if point is None and self.appear(self.I_BTN_ENSURE, threshold=0.9):
                        point = self.I_BTN_ENSURE.front_center()
                    if point is not None:
                        self.device.click(*point, control_name="returngift_confirm")
                        confirmed = True
                    stable_since = None
                    sleep(0.5)
                    continue
            on_list = self.appear(self.I_FLAG_THINK)
            thank_all = None
            if on_list:
                if self.appear(self.I_BTN_THINK, threshold=0.9):
                    thank_all = self.I_BTN_THINK
                elif self.appear_multi_scale(self.I_THANK_ALL_SMALL, scale_range=(0.65, 1.9, 0.05)):
                    thank_all = self.I_THANK_ALL_SMALL
            if on_list and not thank_all:
                if stable_since is None:
                    stable_since = monotonic()
                if monotonic() - stable_since >= 2 and not pending:
                    break
            else:
                stable_since = None
            if not pending and thank_all:
                x, y = thank_all.front_center()
                self.device.click(x, y, control_name="returngift_thank_all")
                pending = True
                continue
            if self.appear_then_click(self.I_PAGE_TK, action=self.C_BACK_RED, interval=1):
                continue
            if self.appear_then_click(self.I_SUDDEN, action=self.C_BACK_RED, interval=1):
                continue
            if not pending and not self.appear(self.I_FLAG_THINK):
                self._open_gift_records()
            sleep(0.2)
        else:
            raise RuntimeError("Return gift: confirmation or return to the thanks list timed out")
        while 1:
            self.screenshot()
            if self.appear_then_click(self.I_H_BACK_RED2, interval=1):
                continue
            if self.appear_then_click(self.I_BACK_YELLOW, interval=1):
                continue
            if self.appear_then_click(self.I_SUDDEN, action=self.C_BACK_RED, interval=1):
                logger.info(f"I_SUDDEN found ")
                continue
            if self.ui_get_current_page() == page_main:
                break
            else:
                self.ui_goto(page_main)


if __name__ == "__main__":
    from module.config.config import Config
    from module.device.device import Device
    c = Config('oas2')
    d = Device(c)
    self = Returngift(c, d)
    self.screenshot()
    self.run_returngift()
