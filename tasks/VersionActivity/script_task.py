# This Python file uses the following encoding: utf-8
"""限时活动：版本活动（喵喵剧场 · 巡回演出）。

本期流程：庭院活动栏入口 -> 活动主界面 ->「巡回演出」-> 战斗准备界面 ->「挑战」循环。
按本地 `BaseAct`（`tasks/ActivityShikigami/base_act.py`）的状态机写法实现：
用异常做流程控制（次数上限 / 时间上限），主体在 `run_version_activity` 里
「定位入口 -> 进活动主界面 -> 进战斗准备界面 -> 读剩余票数 -> 点挑战 -> 打一场」循环。
开跑前若 `switch_soul_config` 勾选，会先回式神录按配置切换御魂（复用
`tasks/Component/SwitchSoul`）。

票数读取战斗准备界面的票数显示（纯数字）；票数为 0 或达到
`challenge_limit` 时结束本次运行。
"""
import re
import time
from datetime import datetime

from cached_property import cached_property

from module.base.protect import random_sleep
from module.base.timer import Timer
from module.exception import GamePageUnknownError, GameStuckError, TaskEnd
from module.logger import logger

from tasks.Component.GeneralBattle.config_general_battle import GeneralBattleConfig
from tasks.Component.GeneralBattle.general_battle import (
    BattleAction,
    BattleContext,
    ExitMatcher,
    GeneralBattle,
)
from tasks.Component.SwitchSoul.switch_soul import SwitchSoul
from tasks.GameUi.game_ui import GameUi
from tasks.GameUi.page import page_main, page_shikigami_records
from tasks.VersionActivity.assets import VersionActivityAssets
from tasks.VersionActivity.config import VersionActivity
import tasks.VersionActivity.page as pages

# 点击挑战后等待进入战斗的超时（秒）
ENTER_BATTLE_TIMEOUT = 30


class LimitCountOut(Exception):
    """挑战次数已用完。"""


class LimitTimeOut(Exception):
    """运行时间已达上限。"""


class ScriptTask(GeneralBattle, GameUi, SwitchSoul, VersionActivityAssets):
    """版本活动（喵喵剧场 · 巡回演出）：按剩余票数与时间上限循环挑战。"""

    conf: VersionActivity = None
    count: int = 0

    @cached_property
    def conf(self) -> VersionActivity:
        return self.config.model.version_activity

    # ------------------------------------------------------------------ 流程控制

    def update_status(self):
        """每次挑战前检查次数与时间上限，超出则抛异常结束。"""
        if self.count >= self.conf.version_activity_config.challenge_limit:
            logger.info(
                'VersionActivity challenge count reached: %s/%s',
                self.count,
                self.conf.version_activity_config.challenge_limit,
            )
            raise LimitCountOut
        if (
            datetime.now() - self.start_time
            >= self.conf.version_activity_config.limit_time_v
        ):
            logger.info('VersionActivity time limit reached')
            raise LimitTimeOut

    def run(self):
        self.count = 0
        # 导航遇到未知页时优先尝试关闭活动专属弹窗（奖励 / 商店）
        self.navigator.add_unknown_closer(pages.dismiss_version_popups)
        self.switch_soul()
        try:
            self.run_version_activity()
        except (LimitCountOut, LimitTimeOut) as e:
            logger.info(f'VersionActivity finished this run: {type(e).__name__}')
        self.finish_activity_task()

    def dismiss_popups(self) -> bool:
        """关闭战斗结束后可能弹出的活动弹窗（奖励 / 商店，支持连弹）。"""
        return pages.dismiss_version_popups(self)

    def switch_soul(self):
        """按配置在式神录切换御魂。

        组号队伍号与按名称两种方式各自独立判断（与其它任务一致），都不勾选则不做任何操作。
        """
        cfg = self.conf.switch_soul_config
        if cfg.enable:
            logger.hr('Switch soul by group team', 2)
            self.goto_page(page_shikigami_records)
            self.run_switch_soul(cfg.switch_group_team)
        if cfg.enable_switch_by_name:
            logger.hr('Switch soul by name', 2)
            self.goto_page(page_shikigami_records)
            self.run_switch_soul_by_name(cfg.group_name, cfg.team_name)

    def run_version_activity(self):
        logger.hr('Start activity: 喵喵剧场', 1)
        self.goto_page(page_main)
        if not pages.find_version_entry(self):
            raise GamePageUnknownError('Cannot find VersionActivity entry')
        self.goto_page(pages.page_version_battle)
        # 首次进入巡回演出可能立刻弹出「演出邀请」（不遮挡底层标题识别，导航不会触发关闭），主动清一次
        self.dismiss_popups()
        first_battle = True
        while True:
            # 战斗结束后偶尔会弹出全屏奖励/商店弹窗，先清掉再判断次数/识别页面
            self.dismiss_popups()
            self.update_status()
            # 上一场打完会回到战斗准备界面；若被挤到别处（结算/奖励页）由导航器带回
            self.goto_page(pages.page_version_battle)
            self.dismiss_popups()
            self.enter_version_battle()
            self.count += 1
            if self.conf.version_activity_config.random_sleep:
                random_sleep(probability=0.2)
            self.run_general_battle(
                config=self.build_battle_conf(first_battle),
                battle_key='version_activity',
                exit_matcher=self.I_VERSION_BATTLE,
            )
            first_battle = False

    def finish_activity_task(self):
        """回到庭院，按配置整理御魂，并安排下次运行。"""
        self.dismiss_popups()
        self.goto_page(page_main)
        if self.conf.version_activity_config.active_souls_clean:
            self.set_next_run(
                task='SoulsTidy', success=False, finish=False, target=datetime.now()
            )
        self.set_next_run(task='VersionActivity', success=True, finish=True)
        raise TaskEnd('VersionActivity')

    # ------------------------------------------------------------------ 战斗

    def _handle_missing_battle_page(
        self,
        context: BattleContext,
        config: GeneralBattleConfig,
        exit_matcher: ExitMatcher | None,
    ) -> BattleAction:
        """战斗结算等待退出识别期间，先处理可能弹出的活动奖励/商店弹窗。"""
        if self.dismiss_popups():
            # 弹窗遮挡期间不能按结算超时提前退出，重置等待计时继续识别退出条件
            context.reward_no_battle_ts = None
            return BattleAction.CONTINUE
        return super()._handle_missing_battle_page(context, config, exit_matcher)

    def build_battle_conf(self, first_battle: bool) -> GeneralBattleConfig:
        """只在第一场用预设出战、不锁阵容、不连续战斗。"""
        source = self.conf.battle_conf
        return source.model_copy(
            update={
                'preset_enable': source.preset_enable and first_battle,
                'lock_team_enable': False,
                'continuous_battle': False,
                'max_continuous': 0,
            }
        )

    def _read_remaining_times_once(self) -> int | None:
        """读取一次剩余票数；区域不存在/文字为空时返回 None。"""
        self.screenshot()
        text = ''.join(
            str(self.O_VERSION_REMAIN_TIMES.ocr_single(self.device.image) or '').split()
        )
        if not text:
            return None
        match = re.search(r'(\d+)', text)
        if match is None:
            raise GameStuckError(
                f'VersionActivity remaining tickets unreadable: [{text}]'
            )
        return int(match.group(1))

    def read_remaining_times(self) -> int:
        """读取剩余票数；连续两次读不到才视为 0。"""
        value = self._read_remaining_times_once()
        if value is not None:
            logger.info(f'VersionActivity remaining tickets: {value}')
            return value
        # 页面刷新/动画/弹窗遮挡时可能暂时读不到，先尝试关弹窗再确认一次
        self.dismiss_popups()
        time.sleep(0.3)
        value = self._read_remaining_times_once()
        if value is None:
            logger.info(
                'VersionActivity remaining tickets area is absent; treat as 0'
            )
            return 0
        logger.info(f'VersionActivity remaining tickets: {value}')
        return value

    def enter_version_battle(self):
        """在战斗准备界面确认还有次数后点击挑战，并等待进入战斗。"""
        # 首次进入巡回演出可能弹出「演出邀请」遮挡画面（底层标题仍能被匹配），
        # 必须先清弹窗并确认战斗页无遮挡后再读票数、点挑战。
        self.dismiss_popups()
        self.screenshot()
        if not self.appear(self.I_VERSION_BATTLE) or pages.invite_popup_visible(self):
            self.dismiss_popups()
            self.screenshot()
        if not self.appear(self.I_VERSION_BATTLE) or pages.invite_popup_visible(self):
            raise GameStuckError('VersionActivity challenge page is not visible')
        remaining = self.read_remaining_times()
        if remaining == 0:
            logger.info('VersionActivity remaining tickets is 0')
            raise LimitCountOut
        self.dismiss_popups()
        if not self.appear_then_click(self.I_VERSION_CHALLENGE, interval=1):
            raise GameStuckError(
                'VersionActivity challenge button is not visible or click was blocked'
            )
        deadline = Timer(ENTER_BATTLE_TIMEOUT).start()
        popup_retry = 0
        while not deadline.reached():
            self.screenshot()
            if self.is_in_battle(False):
                return
            # 点击挑战后也可能弹出商店等弹窗遮挡画面：先关闭，回到准备界面后重新点击挑战
            if self.dismiss_popups():
                if popup_retry < 3:
                    popup_retry += 1
                    deadline.reset()
                if self.appear(self.I_VERSION_BATTLE):
                    self.appear_then_click(self.I_VERSION_CHALLENGE, interval=1)
                continue
            time.sleep(0.3)
        raise GameStuckError('VersionActivity did not enter battle after challenge')


if __name__ == '__main__':
    from module.config.config import Config
    from module.device.device import Device

    c = Config('omj1')
    d = Device(c)
    t = ScriptTask(c, d)
    t.screenshot()

    t.run()
