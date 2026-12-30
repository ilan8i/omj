import time

from datetime import datetime, timedelta
import random
from tasks.Component.GeneralBattle.general_battle import (
    GeneralBattle,
    ExitMatcher,
    BattleContext,
    BattleAction,
    BattleTimedInspection,
)
from cached_property import cached_property

from module.atom.image import RuleImage
from module.base.protect import random_sleep
from module.base.timer import Timer
from module.exception import TaskEnd
from module.logger import logger

from tasks.base_task import BaseTask
from tasks.ActivityShikigami.assets import ActivityShikigamiAssets
from tasks.ActivityShikigami.config import BossBattleConfig, GeneralBattleConfig, ActivityShikigami
from tasks.Component.SwitchSoul.switch_soul import SwitchSoul
from tasks.GameUi.game_ui import GameUi
import tasks.ActivityShikigami.page as pages
from typing import Optional, Callable


class LimitTimeOut(Exception):
    pass


class LimitCountOut(Exception):
    pass


class TicketsNotEnough(Exception):
    pass


class StateMachine(BaseTask):
    run_idx: int = 0  # 当前爬塔类型
    _count_map = None
    _pre_tickets_map = None
    switch_souled: dict[str, bool] = {}

    @cached_property
    def conf(self) -> ActivityShikigami:
        return self.config.model.activity_shikigami

    @property
    def climb_type(self) -> str:
        if self.run_idx >= len(self.conf.run_sequence_v):
            return self.conf.run_sequence_v[-1]
        return self.conf.run_sequence_v[self.run_idx]

    @property
    def count_map(self) -> dict[str, int]:
        """
        :return: key: climb type, value: run count
        """
        if not getattr(self, "_count_map", None):
            self._count_map = {
                climb_type: 0 for climb_type in self.conf.run_sequence_v
            }
        return self._count_map

    @property
    def pre_tickets_map(self) -> dict[str, int]:
        """
        :return: key: climb type, value: pre tickets num
        """
        if not getattr(self, "_pre_tickets_map", None):
            self._pre_tickets_map = {
                climb_type: -1 for climb_type in self.conf.run_sequence_v
            }
        return self._pre_tickets_map

    def update_status(self):
        """
        更新全局状态
        """

        def get_count() -> int:
            return self.count_map[self.climb_type]

        def get_limit() -> int:
            limit = getattr(self.conf.general_config, f"{self.climb_type}_limit", 0)
            return 0 if not limit else limit

        # 超过运行时间
        if datetime.now() - self.start_time >= self.conf.general_config.limit_time_v:
            logger.info(f"Climb type {self.climb_type} time out")
            raise LimitTimeOut
        # 次数达到限制
        if get_count() >= get_limit():
            logger.info(f"Climb type {self.climb_type} count limit reached")
            raise LimitCountOut

    def switch_next(self):
        """
        切换下一种爬塔类型
        :return: True 切换成功 or False
        """
        self.run_idx += 1
        if self.run_idx >= len(self.conf.run_sequence_v):
            logger.info("All climbing activities have been completed")
            return False
        # 切换爬塔类型了, 恢复所有状态
        self.current_count = 0
        logger.hr(f"Climb switch to {self.climb_type}", 2)
        return True


class BaseAct(StateMachine, GameUi, GeneralBattle, SwitchSoul, ActivityShikigamiAssets):
    """爬塔活动基类"""

    def _exit_matcher(self) -> ExitMatcher | None:
        return self.I_ACT_FIRE

    def _get_timed_battle_inspections(
        self, config: GeneralBattleConfig, battle_key: str
    ) -> tuple[BattleTimedInspection, ...]:
        inspections = super()._get_timed_battle_inspections(config, battle_key)
        if not isinstance(config, BossBattleConfig):
            return inspections
        condition = config.generate_quit_condition()
        if condition is None:
            return inspections
        return inspections + (
            BattleTimedInspection(
                name="boss_exit",
                interval=1,
                action=lambda context: self._inspection_boss_exit(context, condition),
            ),
        )

    def _inspection_boss_exit(self, context: BattleContext, condition) -> None:
        """首领战巡检：满足退出策略的时间或伤害条件时请求退出战斗。"""
        if context.quick_exit:
            return
        damage = None
        if condition.is_need_damage_value():
            damage = self.O_BOSS_DAMAGE.ocr_digit(self.device.image)
        if not condition.is_valid(damage):
            return
        logger.info(f"Boss exit condition reached, damage: {damage}")
        context.quick_exit = True

    def _handle_result(
        self, context: BattleContext, config: GeneralBattleConfig
    ) -> BattleAction:
        if self.climb_type == "boss":
            self.appear_then_click(self.I_UI_BACK_RED, interval=1.5)
        return super()._handle_result(context, config)

    def before_run(self):
        pages.page_battle_result = self.navigator.resolve_page(pages.page_battle_result)
        pages.page_battle_result.recognizer = pages.any_of(
            self.I_UI_BACK_RED, pages.page_battle_result.recognizer
        )

    @property
    def act_page_handle_dict(self) -> dict[pages.Page, Callable]:
        """活动页面和处理器的映射"""
        return {
            pages.page_act_pass: self._run_pass,
            pages.page_act_ap: self._run_ap,
            pages.page_act_ap100: self._run_ap100,
            pages.page_act_boss: self._run_boss,
            pages.page_battle_prepare: lambda: self.run_general_battle(
                getattr(self.conf, f"{self.climb_type}_battle_conf"),
                battle_key=f"act_{self.climb_type}",
            ),
            pages.page_battle: lambda: self.run_general_battle(
                getattr(self.conf, f"{self.climb_type}_battle_conf"),
                battle_key=f"act_{self.climb_type}",
            ),
            pages.page_reward: lambda: self.click(
                pages.random_click(ltrb=(False, False, True, False)), interval=1.5
            ),
        }

    def run(self):
        self.before_run()
        for climb_type in self.conf.run_sequence_v:
            logger.hr(f"Start run {self.climb_type}", 1)
            dest_page: Optional[pages.Page] = getattr(
                pages, f"page_act_{climb_type}", None
            )
            if not dest_page:
                logger.warning(f"{climb_type} page is not supported")
                continue
            # 进入目标页面前先清掉“是否前往下一层”等确认弹窗，
            # 否则模态框会吞掉导航点击，导致 goto_page 一直失败。
            self.screenshot()
            if self.appear_then_click(self.I_UI_CONFIRM, interval=1):
                time.sleep(0.5)
            self.goto_page(dest_page)
            cur_battle_conf = getattr(self.conf, f"{climb_type}_battle_conf")
            if cur_battle_conf is None:
                logger.warning(f"{climb_type} battle config is not supported")
                continue
            self.lock_team(cur_battle_conf)
            try:
                while True:
                    self.screenshot()
                    self.update_status()
                    # 本层结束后可能弹出“还有未领取的宝箱，是否前往下一层”等确认框，
                    # 统一点“确定”继续（取消会停留本层，导致后续点击都落在弹窗上）。
                    if self.appear_then_click(self.I_UI_CONFIRM, interval=1):
                        continue
                    current_page = self.get_current_page()
                    if current_page is None:
                        time.sleep(0.5)
                        continue
                    handle = self.act_page_handle_dict.get(current_page, None)
                    if handle is None:
                        self.goto_page(dest_page)
                        continue
                    handle()
            except (LimitCountOut, LimitTimeOut, TicketsNotEnough):
                pass
            finally:
                self.switch_next()  # 切换下一个爬塔类型
        self.goto_page(pages.page_main)
        if self.conf.general_config.active_souls_clean:
            self.set_next_run(
                task="SoulsTidy", success=False, finish=False, target=datetime.now()
            )
        self.set_next_run(task="ActivityShikigami", success=True)
        raise TaskEnd

    def _run_pass(self):
        if self.conf.general_config.pass_use_sakura:
            self._run_pass_sakura()
            return
        self._run_common()

    def _run_pass_sakura(self):
        """门票爬塔使用游戏内置樱饼挂机，仅在门票页无票或独立超时时退出。"""
        if not self.check_tickets_enough():
            logger.warning("No pass tickets left before sakura start")
            raise TicketsNotEnough
        self.switch_soul(self.I_BATTLE_MAIN_TO_RECORDS)
        if not self._start_pass_sakura():
            logger.warning("Cannot start pass sakura")
            raise TicketsNotEnough

        limit_seconds = int(
            self.conf.general_config.pass_sakura_limit_time_v.total_seconds()
        )
        sakura_timer = Timer(max(1, limit_seconds)).start()
        check_timer = Timer(10).start()
        zero_ticket_count = 0
        max_zero_hits = 3

        self.device.screenshot_interval_set("combat")
        try:
            while True:
                self.screenshot()
                self.device.stuck_record_clear()
                if sakura_timer.reached():
                    logger.info("Pass sakura reached independent time limit, exit")
                    raise LimitTimeOut
                if self.appear_then_click(
                    self.I_UI_CONFIRM_SAMLL, interval=1.5
                ) or self.appear_then_click(self.I_UI_CONFIRM, interval=1.5):
                    continue
                if not check_timer.reached_and_reset():
                    time.sleep(1)
                    continue
                if not self.appear(self.I_CLIMB_MODE_PASS):
                    continue
                remain = self._read_remain_tickets()
                logger.info(f"Pass sakura check tickets: {remain}")
                if remain is None:
                    continue
                if remain <= 0:
                    zero_ticket_count += 1
                    if zero_ticket_count >= max_zero_hits:
                        logger.info("Pass tickets exhausted during sakura, exit")
                        raise TicketsNotEnough
                else:
                    zero_ticket_count = 0
        finally:
            self.device.screenshot_interval_set()
            self._stop_pass_sakura()

    def _start_pass_sakura(self) -> bool:
        """开启门票页游戏内置樱饼挂机（仅依赖静止的 OFF 图标反向判定，避开旋转动态图标）。"""
        sakura_off = getattr(self, "I_PASS_SAKURA_OFF", None)
        if sakura_off is None:
            logger.warning(
                "Missing I_PASS_SAKURA_OFF asset, please annotate pass_sakura_off first"
            )
            return False

        timer = Timer(15).start()
        click_times, max_click_times = 0, 3
        off_missing_hits = 0
        while not timer.reached():
            self.screenshot()
            if self.appear_then_click(
                self.I_UI_CONFIRM_SAMLL, interval=1
            ) or self.appear_then_click(self.I_UI_CONFIRM, interval=1):
                off_missing_hits = 0
                continue
            if self.appear(sakura_off):
                off_missing_hits = 0
                if click_times >= max_click_times:
                    logger.warning(
                        f"Pass sakura click reached max times ({max_click_times}), maybe out of tickets or sakura limit"
                    )
                    return False
                if self.appear_then_click(sakura_off, interval=1.5):
                    click_times += 1
                    logger.info(
                        f"Try start pass sakura ({click_times}/{max_click_times})"
                    )
                    time.sleep(0.6)
                continue
            # 未看到静止 OFF 图标：在门票页连续 2 帧确认消失，视为已进入旋转开启态
            if self.appear(self.I_CLIMB_MODE_PASS):
                off_missing_hits += 1
                if off_missing_hits >= 2:
                    logger.info(
                        "Pass sakura started"
                        if click_times > 0
                        else "Pass sakura already running"
                    )
                    return True
            else:
                off_missing_hits = 0
            time.sleep(0.3)
        return False

    def _stop_pass_sakura(self) -> None:
        """退出时若仍在门票页且 OFF 图标不可见，按固定按钮位置点停樱饼。"""
        sakura_off = getattr(self, "I_PASS_SAKURA_OFF", None)
        if sakura_off is None:
            return
        if not self.appear(self.I_CLIMB_MODE_PASS):
            return
        if self.appear(sakura_off):
            return
        x, y = sakura_off.coord()
        self.device.click(x=x, y=y, control_name="STOP_PASS_SAKURA")
        logger.info("Stop pass sakura by fixed button position")

    def _run_ap(self):
        self._run_common()

    def _run_ap100(self):
        self._run_common()

    def _run_boss(self):
        self._run_common()

    def _run_common(self):
        if not self.check_tickets_enough():
            logger.warning(f"No tickets left, wait for next time")
            raise TicketsNotEnough
        self.switch_soul(self.I_BATTLE_MAIN_TO_RECORDS)
        if self.conf.general_config.random_sleep:
            random_sleep(probability=0.2)
        if self.enter_battle():
            self.count_map[self.climb_type] += 1
            self.run_general_battle(
                getattr(self.conf, f"{self.climb_type}_battle_conf"),
                battle_key=f"act_{self.climb_type}",
            )

    def enter_battle(self):
        click_times, max_times = 0, random.randint(3, 5)
        last_fire_ts = 0.0
        while True:
            self.screenshot()
            if self.is_in_battle(False):
                return True
            if click_times >= max_times:
                logger.warning(
                    f"{self.climb_type} cannot enter battle, click reach max times"
                )
                raise TicketsNotEnough
            if self.appear_then_click(
                self.I_UI_CONFIRM_SAMLL, interval=1
            ) or self.appear_then_click(self.I_UI_CONFIRM, interval=1):
                continue
            # 先尝试点“挑战”：新版挑战页（战斗事件）自身常驻右上角红色关闭按钮，
            # 若先判 I_UI_BACK_RED 会被页面自带的关闭按钮误判成门票不足而直接退出。
            if self.ocr_appear_click(self.O_FIRE, interval=1.5):
                self.device.click_record_clear()
                click_times += 1
                last_fire_ts = time.time()
                logger.info(f"Try click fire, remain times[{max_times - click_times}]")
                continue
            # 点过“挑战”后给页面过渡留时间：过渡期间画面仍是带红叉的挑战页，
            # 且 O_FIRE 处于识别冷却，立即判红叉会再次误报门票不足。
            if time.time() - last_fire_ts < 5:
                time.sleep(0.5)
                continue
            if self.appear(self.I_UI_BACK_RED, interval=1):
                logger.warning(
                    f"{self.climb_type} cannot enter battle, appear red close button, maybe not enough tickets"
                )
                raise TicketsNotEnough

    def switch_soul(self, enter_button: RuleImage):
        if self.switch_souled.get(self.climb_type, False):
            return
        self.switch_souled[self.climb_type] = True
        conf = self.conf.switch_soul_config
        enable_switch = getattr(conf, f"enable_switch_{self.climb_type}", False)
        enable_by_name = getattr(
            conf, f"enable_switch_{self.climb_type}_by_name", False
        )
        if not enable_switch and not enable_by_name:
            return
        logger.hr("Start switch soul", 2)
        conf.validate_switch_soul()
        self.ui_click(enter_button, stop=self.I_CHECK_RECORDS, interval=1)
        if enable_by_name:
            group, team = getattr(conf, f"{self.climb_type}_group_team_name").split(",")
            self.run_switch_soul_by_name(group, team)
        elif enable_switch:
            group_team = getattr(conf, f"{self.climb_type}_group_team")
            self.run_switch_soul(group_team)
        self.goto_page(getattr(pages, f"page_act_{self.climb_type}"))

    def lock_team(self, battle_conf: GeneralBattleConfig):
        """
        根据配置判断当前爬塔类型是否锁定阵容, 并执行锁定或解锁
        """
        enable = battle_conf.lock_team_enable
        # 新版“战斗事件”页上没有旧版的阵容锁图标，ui_click 是死循环会一直卡住，
        # 这里改成带超时：图标存在就点，不存在（或换版）就直接继续进战斗。
        if enable:
            logger.info(f"Lock {self.climb_type} team")
            match self.climb_type:
                case "ap":
                    self.ui_click_until_appear_or_timeout(
                        self.I_AP_UNLOCK, stop=self.I_AP_LOCK, interval=1.5, timeout=3
                    )
                case _:
                    self.ui_click_until_appear_or_timeout(
                        self.I_UNLOCK, stop=self.I_LOCK, interval=1.5, timeout=3
                    )
            return
        logger.info(f"Unlock {self.climb_type} team")
        match self.climb_type:
            case "ap":
                self.ui_click_until_appear_or_timeout(
                    self.I_AP_LOCK, stop=self.I_AP_UNLOCK, interval=1.5, timeout=3
                )
            case _:
                self.ui_click_until_appear_or_timeout(
                    self.I_LOCK, stop=self.I_UNLOCK, interval=1.5, timeout=3
                )

    def _read_remain_tickets(self):
        """读取剩余门票数量；完全没有识别到文本时返回 None（与识别到 0 区分）。"""
        img = self.device.image
        if self.climb_type == "boss":
            _, remain_times, _ = self.O_REMAIN_BOSS.ocr_digit_counter(img)
            return remain_times
        if self.climb_type == "pass":
            text = self.O_REMAIN_PASS.ocr_single(img)
        elif self.climb_type == "ap":
            text = self.O_REMAIN_AP.ocr_single(img)
        elif self.climb_type == "ap100":
            text = self.O_REMAIN_AP100.ocr_single(img)
        else:
            return None
        if not text:
            return None
        digits = "".join(char for char in text if char.isdigit())
        return int(digits) if digits else None

    def check_tickets_enough(self) -> bool:
        """
        判断当前爬塔门票是否足够
        :return: True 可以运行 or False
        """
        logger.hr(f"Check {self.climb_type} tickets")
        self.screenshot()
        remain_times = self._read_remain_tickets()
        # 刚进入页面/过场动画期间可能读不到数字，多等一会儿再判定，
        # 避免明明还有票却直接结束任务。
        for _ in range(5):
            if remain_times is not None:
                break
            time.sleep(1.0)
            self.screenshot()
            remain_times = self._read_remain_tickets()
        if remain_times is None:
            # 连续读不到数字：无法判断余量。有上一轮记录就沿用；首次则继续进战斗，
            # 由 enter_battle 的红叉/次数兜底判断是否真的没票。
            previous = self.pre_tickets_map[self.climb_type]
            logger.warning(f"Ticket OCR unavailable, previous={previous}")
            return previous != 0
        # 上一次识别的票的数量和这一次识别的数量差距大于1, 则认为票数量有误, 允许继续挑战
        if self.pre_tickets_map[self.climb_type] - remain_times > 1:
            self.pre_tickets_map[self.climb_type] -= 1
            return True
        self.pre_tickets_map[self.climb_type] = remain_times
        return remain_times > 0
