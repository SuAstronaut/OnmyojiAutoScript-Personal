# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
from cached_property import cached_property
import time
from module.exception import TaskEnd
from module.logger import logger
from module.base.timer import Timer
from tasks.Plotline.assets import PlotlineAssets
from tasks.GameUi.game_ui import GameUi
from tasks.GameUi.page import page_main, page_team, page_shikigami_records
from tasks.Component.GeneralBattle.general_battle import GeneralBattle
from tasks.Component.GeneralBattle.config_general_battle import GeneralBattleConfig
from tasks.Component.GeneralRoom.general_room import GeneralRoom
from tasks.Component.GeneralInvite.general_invite import GeneralInvite
from tasks.Component.SwitchSoul.switch_soul import SwitchSoul
from tasks.ExperienceYoukai.assets import ExperienceYoukaiAssets
from tasks.ExperienceYoukai.config import ExperienceYoukaiConfig
from tasks.Restart.assets import RestartAssets
from tasks.GameUi.assets import GameUiAssets 
class ScriptTask(GameUi, GeneralBattle, GeneralRoom, GeneralInvite, SwitchSoul, ExperienceYoukaiAssets):

    def run(self):
        # 切换御魂
        if self.config.experience_youkai.switch_soul.enable:
            self.ui_get_current_page()
            self.ui_goto(page_shikigami_records)
            self.run_switch_soul(self.config.experience_youkai.switch_soul.switch_group_team)

        if self.config.experience_youkai.switch_soul.enable_switch_by_name:
            self.ui_get_current_page()
            self.ui_goto(page_shikigami_records)
            self.run_switch_soul_by_name(self.config.experience_youkai.switch_soul.group_name,
                                         self.config.experience_youkai.switch_soul.team_name)

        # 开启加成
        con = self.config.experience_youkai.experience_youkai
        if con.buff_exp_50_click or con.buff_exp_100_click:
            self.ui_get_current_page()
            self.ui_goto(page_main)
            self.open_buff()
            if con.buff_exp_50_click:
                self.exp_50()
            if con.buff_exp_100_click:
                self.exp_100()
            self.close_buff()
        count = 0
        while count < 2:
            start_time = time.time()
            while time.time() - start_time < 5:
                self.screenshot()
                if self.appear_then_click(PlotlineAssets.I_PAGE_CLICK_ANY, interval=1):
                    start_time = time.time()
                    continue
                if self.appear_then_click(RestartAssets.I_LOGIN_LOGIN_GOTO_BIND_PHONE, interval=1):
                    start_time = time.time()
                    while time.time() - start_time < 5:
                        self.screenshot()
                        if self.appear_then_click(RestartAssets.I_LOGIN_LOGIN_CANCEL_BIND_PHONE):
                            logger.info("Close bind phone")
                            break
                    start_time = time.time()
            logger.info('Click I_MAIN_GOTO_SHIKIGAMI_RECORDS')
            # 入口最多观察五秒，然后交回页面导航，避免在式神录里无限等待。
            start_time = time.time()
            while time.time() - start_time < 5:
                self.screenshot()   
                if  self.appear(RestartAssets.I_LOGIN_COURTYARD, interval=0.2) or \
                    self.appear(RestartAssets.I_LOGIN_SCROOLL_CLOSE, interval=0.2):
                    if self.click(RestartAssets.C_LOGIN_SCROLL_CLOSE_AREA, interval=2):
                        logger.info('Click scroll close area because courtyard appears')
                        self.screenshot()  # 点击后立即获取最新截图，确保后续状态检查准确
                    continue
                if self.appear(GameUiAssets.I_MAIN_GOTO_SHIKIGAMI_RECORDS, interval=0.2):
                    break
            self.ui_get_current_page()
            self.ui_goto(page_team)
            self.check_zones('经验妖怪')
            # 开始
            if not self.create_room():
                self.experience_exit(con)
            self.ensure_public()
            self.create_ensure()
            # 进入到了房间里面
            wait_timer = Timer(50)
            wait_timer.start()
            while 1:
                self.screenshot()

                if not self.is_in_room():
                    continue
                if wait_timer.reached():
                    # 超过时间依然挑战
                    logger.warning('Wait for too long and start the challenge')
                    self.click_fire()
                    count += 1
                    self.run_general_battle()
                    break
                if not self.appear(self.I_ADD_5_1):
                    # 有人进来了，可以进行挑战
                    logger.info('There is someone in the room and start the challenge')
                    self.click_fire()
                    count += 1
                    self.run_general_battle()
                    break
        # 退出 (要么是在组队界面要么是在庭院)
        self.experience_exit(con)

    def battle_wait(self, random_click_swipt_enable: bool) -> bool:
        # 重写
        self.device.stuck_record_add('BATTLE_STATUS_S')
        self.device.click_record_clear()
        # 战斗过程 随机点击和滑动 防封
        logger.info("Start battle process")
        while 1:
            self.screenshot()
            if self.appear_then_click(self.I_PREPARE_HIGHLIGHT,interval=1):
                logger.info('click prepare')
            if self.appear(self.I_DE_WIN):
                logger.info('Win battle')
                self.ui_click_until_disappear(self.I_DE_WIN)
                return True
            if self.appear(self.I_EXP_WIN):
                logger.info('Win battle')
                self.ui_click_until_disappear(self.I_EXP_WIN)
                return True

            if self.appear(self.I_FALSE):
                logger.warning('False battle')
                self.ui_click_until_disappear(self.I_FALSE)
                return False

    def experience_exit(self, con):
        start_time = time.time()
        while time.time() - start_time < 5:
            self.screenshot()
            if self.appear_then_click(RestartAssets.I_LOGIN_LOGIN_GOTO_BIND_PHONE, interval=1):
                start_time = time.time()
                while time.time() - start_time < 5:
                    self.screenshot()
                    if self.appear_then_click(RestartAssets.I_LOGIN_LOGIN_CANCEL_BIND_PHONE):
                        logger.info("Close bind phone")
                        break
                start_time = time.time()
        self.ui_get_current_page()
        self.ui_goto(page_main)
        if con.buff_exp_50_click or con.buff_exp_100_click:
            self.open_buff()
            if con.buff_exp_50_click:
                self.exp_50(False)
            if con.buff_exp_100_click:
                self.exp_100(False)
            self.close_buff()

        self.set_next_run(task='ExperienceYoukai', success=True, finish=False)
        raise TaskEnd('ExperienceYoukai')

if __name__ == '__main__':
    from module.config.config import Config
    from module.device.device import Device

    c = Config('oas3')
    d = Device(c)
    t = ScriptTask(c, d)
    t.screenshot()
    t.experience_exit(c)
    #t.run()
