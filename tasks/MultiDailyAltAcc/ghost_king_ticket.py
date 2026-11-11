"""Farm the current role's Super Demon summon materials."""

import re
from time import monotonic

from module.atom.click import RuleClick
from module.atom.image import RuleImage
from module.atom.ocr import RuleOcr
from module.exception import GamePageUnknownError
from module.logger import logger
from tasks.BondlingFairyland.assets import BondlingFairylandAssets
from tasks.Component.GeneralBattle.config_general_battle import GeneralBattleConfig
from tasks.Component.GeneralBattle.general_battle import GeneralBattle
from tasks.EvoZone.assets import EvoZoneAssets
from tasks.EvoZone.config import Layer
from tasks.GameUi.game_ui import GameUi
from tasks.GameUi.page import page_awake_zones, page_bondling_fairyland, page_exploration, page_main
from tasks.MultiDailyAltAcc.config import GhostKingTicketMode


TICKET_CAP = 50
UNCONFIRMED_WIN_LIMIT = 2
ASSET_DIR = './tasks/MultiDailyAltAcc/ghost_king_ticket_assets'
I_TICKET_EXPLORATION = RuleImage(
    # The map scrolls behind the translucent resource bar. Match the feather interior.
    roi_front=(889, 26, 20, 17), roi_back=(877, 12, 45, 41),
    method='Template matching', threshold=0.8, file=f'{ASSET_DIR}/ticket_exploration_icon.png',
)
I_TICKET_SETTLEMENT = RuleImage(
    roi_front=(1080, 5, 34, 33), roi_back=(1068, 0, 57, 47),
    method='Template matching', threshold=0.8, file=f'{ASSET_DIR}/ticket_icon.png',
)
O_TICKET_EXPLORATION = RuleOcr(
    roi=(925, 16, 95, 32), area=(925, 16, 95, 32),
    mode='Single', method='Default', keyword='', name='ghost_king_ticket_exploration',
)
O_TICKET_SETTLEMENT = RuleOcr(
    roi=(1130, 4, 104, 33), area=(1130, 4, 104, 33),
    mode='Single', method='Default', keyword='', name='ghost_king_ticket_settlement',
)
I_TICKET_DROP = RuleImage(
    roi_front=(610, 241, 56, 65), roi_back=(600, 231, 76, 85),
    method='Template matching', threshold=0.8, file=f'{ASSET_DIR}/ticket_drop_popup.png',
)
O_TICKET_DROP = RuleOcr(
    roi=(598, 388, 83, 33), area=(598, 388, 83, 33),
    mode='Single', method='Default', keyword='', name='ghost_king_ticket_drop',
)
C_TICKET_DROP_CONTINUE = RuleClick(
    roi_front=(578, 665, 123, 20), roi_back=(578, 665, 123, 20), name='ghost_king_ticket_drop_continue',
)
C_AWAKENING_BACK = RuleClick(
    roi_front=(26, 24, 26, 25), roi_back=(26, 24, 26, 25), name='ghost_king_awakening_back',
)
I_WIND_KIRIN_DESKTOP = RuleImage(
    roi_front=(542, 113, 73, 177), roi_back=(520, 80, 114, 245),
    method='Template matching', threshold=0.8, file=f'{ASSET_DIR}/wind_kirin_desktop.png',
)
I_SELECTED_FIRST_FLOOR = RuleImage(
    roi_front=(96, 110, 95, 34), roi_back=(90, 97, 150, 62),
    method='Template matching', threshold=0.8, file=f'{ASSET_DIR}/selected_first_floor.png',
)


def parse_ticket_count(text: str) -> int | None:
    match = re.fullmatch(r'(0|[1-9][0-9]?)/50', ''.join(text.split()).replace('／', '/'))
    if match and (count := int(match[1])) <= TICKET_CAP:
        return count
    return None


class GhostKingTicketFarm(GeneralBattle, GameUi, EvoZoneAssets, BondlingFairylandAssets):
    _settlement_count = None
    _settlement_ocr_failed = False
    _settlement_saw_drop = False

    def run_for_role(self, mode: GhostKingTicketMode) -> bool:
        if not self.ui_goto_page(page_exploration, skip_first_screenshot=False):
            raise GamePageUnknownError('无法进入探索读取鬼王探查门票')
        logger.info(f'刷鬼王探查门票：{mode.value}')
        complete = self._farm_tickets(mode)
        self.ui_return_to_main(
            'ghost_king_ticket', extra_back=(self.I_UI_CANCEL, self.I_UI_CANCEL_SAMLL, self.I_BACK_YOLLOW))
        return complete

    def _read_ticket_count(self, icon: RuleImage, counter: RuleOcr) -> int | None:
        if self.appear(icon):
            return parse_ticket_count(counter.ocr_single_line(self.device.image))
        return None

    def _read_exploration_count(self) -> int | None:
        deadline = monotonic() + 5
        previous = None
        while monotonic() < deadline:
            self.screenshot()
            if not self.appear(self.I_CHECK_EXPLORATION):
                continue
            count = self._read_ticket_count(I_TICKET_EXPLORATION, O_TICKET_EXPLORATION)
            if count is not None and count == previous:
                return count
            previous = count
        logger.warning('探索页未确认鬼王探查门票计数')
        return None

    def _enter_route(self, mode: GhostKingTicketMode) -> bool:
        if mode == GhostKingTicketMode.BONDLING:
            return self.ui_goto(page_bondling_fairyland) and self.wait_until_appear(
                self.I_BF_STORE, wait_time=8)

        if not self.ui_goto(page_awake_zones):
            return False
        if not (self.appear_then_click(self.I_WIND_KIRIN)
                or self.appear_then_click(I_WIND_KIRIN_DESKTOP)):
            return False
        if not self.wait_until_appear(self.I_FORM_TEAM, wait_time=8):
            return False
        if not self.appear(I_SELECTED_FIRST_FLOOR):
            floor = self.list_find(self.L_LAYER_LIST, Layer.ONE.value, max_swipe=6)
            if not floor:
                return False
            self.device.click(*floor, control_name='ghost_king_first_floor')
            if not self.wait_until_appear(I_SELECTED_FIRST_FLOOR, wait_time=6):
                return False
        return True

    def _battle_ready(self, challenge: RuleImage) -> bool:
        deadline = monotonic() + 10
        while monotonic() < deadline:
            self.screenshot()
            if self.appear(self.I_EVOZONE_BUY_AP_CLOSE):
                self.appear_then_click(self.I_EVOZONE_BUY_AP_CLOSE)
                logger.warning('刷鬼王探查门票：体力不足')
                return False
            if self.appear(self.I_PET_PRESENT):
                self.appear_then_click(self.I_PET_PRESENT, action=self.C_WIN_3, interval=1)
                continue
            if self.appear(challenge):
                return True
        return False

    def _start_ticket_battle(self, challenge: RuleImage) -> bool:
        if not self.appear_then_click(challenge):
            return False
        deadline = monotonic() + 12
        while monotonic() < deadline:
            self.screenshot()
            if self.appear(self.I_EVOZONE_BUY_AP_CLOSE):
                self.appear_then_click(self.I_EVOZONE_BUY_AP_CLOSE)
                logger.warning('刷鬼王探查门票：体力不足')
                return False
            if (self.is_in_prepare(False) or self.is_in_battle(False)
                    or self.appear(self.I_REWARD, threshold=0.6)):
                return True
        logger.warning(f'刷鬼王探查门票：点击 {challenge.name} 后未识别到战斗')
        return False

    def _record_settlement_count(self, counter: RuleOcr) -> None:
        if self._settlement_ocr_failed:
            return
        try:
            count = parse_ticket_count(counter.ocr_single_line(self.device.image))
        except Exception:
            # Keep the reward dismissal working even when OCR is unavailable.
            logger.exception('本场结算的鬼王门票计数识别失败')
            self._settlement_ocr_failed = True
            return
        if count is None:
            return
        if self._settlement_count is None or count > self._settlement_count:
            self._settlement_count = count

    def settlement_click(self, target, action, interval=None, threshold=None) -> bool:
        if target is self.I_REWARD:
            if self.appear(I_TICKET_DROP):
                self._settlement_saw_drop = True
                self._record_settlement_count(O_TICKET_DROP)
                if self._settlement_count is None and self.appear(I_TICKET_SETTLEMENT):
                    self._record_settlement_count(O_TICKET_SETTLEMENT)
                if self._settlement_cd_ready() and self.click(C_TICKET_DROP_CONTINUE, interval=1):
                    self._settlement_cd_touch()
                return True
            if self.appear(I_TICKET_SETTLEMENT):
                self._record_settlement_count(O_TICKET_SETTLEMENT)
        return super().settlement_click(target, action, interval=interval, threshold=threshold)

    def _back_to_exploration(self, mode: GhostKingTicketMode) -> bool:
        if mode == GhostKingTicketMode.BONDLING:
            return self.ui_goto_page(page_exploration, timeout=15)

        deadline = monotonic() + 10
        while monotonic() < deadline:
            self.screenshot()
            if self.appear(self.I_CHECK_EXPLORATION):
                self.ui_current = page_exploration
                return True
            if self.appear(self.I_CHECK_AWAKE):
                self.ui_current = page_awake_zones
                return self.ui_goto(page_exploration, timeout=15)
            if self.ui_main_confirmed():
                self.ui_current = page_main
                return self.ui_goto(page_exploration, timeout=15)
            if self.appear(self.I_FORM_TEAM):
                self.appear_then_click(self.I_BACK_Y, action=C_AWAKENING_BACK, interval=2)
        logger.warning('刷鬼王探查门票：觉醒返回后未识别到觉醒之塔、探索或庭院')
        return False

    def _farm_tickets(self, mode: GhostKingTicketMode) -> bool:
        count = self._read_exploration_count()
        if count is None:
            return False
        logger.info(f'鬼王探查门票：{count}/{TICKET_CAP}')
        if count == TICKET_CAP:
            return True

        if mode == GhostKingTicketMode.BONDLING:
            challenge, lock, unlock = self.I_BF_SEARSH, self.I_BF_LOCK, self.I_BF_UNLOCK
        else:
            challenge, lock, unlock = self.I_EVOZONE_FIRE, self.I_EVOZONE_LOCK, self.I_EVOZONE_UNLOCK
        if not self._enter_route(mode):
            logger.warning('刷鬼王探查门票：无法进入所选副本')
            return False

        consecutive_losses = 0
        unconfirmed_wins = 0
        while self._battle_ready(challenge):
            # Both dungeons can start with the role's current lineup setting.
            locked = self.appear(lock)
            if not locked and not self.appear(unlock):
                logger.warning('刷鬼王探查门票：无法确认阵容锁定状态')
                return False
            if not self._start_ticket_battle(challenge):
                return False
            self._settlement_count = None
            self._settlement_ocr_failed = False
            self._settlement_saw_drop = False
            won = self.run_general_battle(GeneralBattleConfig(lock_team_enable=locked))
            consecutive_losses = 0 if won else consecutive_losses + 1
            if consecutive_losses >= 3:
                logger.warning('刷鬼王探查门票：连续三场战斗失败')
                return False
            if not won:
                continue

            observed = self._settlement_count
            if observed is not None and observed > count:
                count = observed
                unconfirmed_wins = 0
                logger.info(f'鬼王探查门票：{count}/{TICKET_CAP}')
                if count == TICKET_CAP:
                    return True
                continue
            if observed == count and not self._settlement_saw_drop:
                unconfirmed_wins = 0
                logger.info(f'鬼王探查门票：{count}/{TICKET_CAP}，本场未增加，继续挑战')
                continue

            # An unreadable settlement may recover in the next battle.
            unconfirmed_wins += 1
            if unconfirmed_wins < UNCONFIRMED_WIN_LIMIT:
                continue
            logger.warning('连续两场胜利未能确认门票计数，回探索读取进度')
            if not self._battle_ready(challenge):
                logger.warning('刷鬼王探查门票：结算后未回到副本挑战界面')
                return False
            if not self._back_to_exploration(mode):
                return False
            count = self._read_exploration_count()
            if count is None:
                return False
            logger.info(f'鬼王探查门票：{count}/{TICKET_CAP}')
            if count == TICKET_CAP:
                return True
            unconfirmed_wins = 0
            if not self._enter_route(mode):
                return False
        logger.warning('刷鬼王探查门票：未回到可挑战界面')
        return False
