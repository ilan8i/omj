from datetime import datetime, timedelta
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from tasks.Component.ReplaceShikigami.replace_shikigami import ReplaceShikigami
from tasks.GameUi.page_definition import sort_pages_by_priority
from tasks.KekkaiUtilize import page as ku_pages
from tasks.KekkaiUtilize.script_task import ScriptTask
from tasks.Utils.config_enum import ShikigamiClass


class _RuleExpr:
    """用对象身份模拟规则，方便测试桩判断当前检查的是哪个目标。"""

    def __init__(self, name):
        self.name = name

    def __repr__(self):
        return self.name


class TestKekkaiUtilizeFix(unittest.TestCase):
    def _make_replace_task(self):
        task = ReplaceShikigami.__new__(ReplaceShikigami)
        task.I_U_CONFIRM_SMALL = _RuleExpr("I_U_CONFIRM_SMALL")
        task.I_U_CIRCLE_ALTERNATE = _RuleExpr("I_U_CIRCLE_ALTERNATE")
        task.I_U_CONFIRM_ALTERNATE = _RuleExpr("I_U_CONFIRM_ALTERNATE")
        task.C_SHIKIGAMI_LEFT_1 = _RuleExpr("L1")
        task.C_SHIKIGAMI_LEFT_4 = _RuleExpr("L4")
        task.C_SHIKIGAMI_LEFT_6 = _RuleExpr("L6")
        task.C_SHIKIGAMI_LEFT_7 = _RuleExpr("L7")
        # set_shikigami 内部 _click_match 字典固定引用 1..7，统一补齐
        for i in range(1, 8):
            setattr(task, f"C_SHIKIGAMI_LEFT_{i}", _RuleExpr(f"L{i}"))
        task.device = SimpleNamespace(image=object())
        task.screenshot = MagicMock()
        task.appear = MagicMock(return_value=False)
        task.appear_then_click = MagicMock(return_value=False)
        task.click = MagicMock(return_value=False)
        task.ui_click_until_disappear = MagicMock(return_value=False)
        return task

    def test_set_shikigami_waits_for_delayed_confirm_popup(self):
        """点选式神后确认弹窗晚一帧出现时，不因过渡帧 stop_image 暂失而直接退出。"""
        task = self._make_replace_task()
        stop = _RuleExpr("stop")
        # 帧脚本：点击式神前的初始帧 -> 点击后过渡帧（无弹窗且 stop 暂失） -> 弹窗已弹出 -> 弹窗已关、寄养完成
        frames = [
            {"confirm": False, "stop": True},
            {"confirm": False, "stop": False},
            {"confirm": True, "stop": False},
            {"confirm": False, "stop": False},
        ]
        state = {"frame": -1, "confirm_clicks": 0, "slot_clicks": 0}
        def advance_frame():
            state["frame"] = min(state["frame"] + 1, len(frames) - 1)

        task.screenshot.side_effect = advance_frame

        def appear(target, interval=None):
            f = frames[state["frame"]]
            if target is task.I_U_CONFIRM_SMALL:
                return f["confirm"]
            if target is stop:
                return f["stop"]
            return False

        def appear_then_click(target, interval=None):
            if target is task.I_U_CONFIRM_SMALL and frames[state["frame"]]["confirm"]:
                state["confirm_clicks"] += 1
                # 点确认后进入下一帧
                state["frame"] = min(state["frame"] + 1, len(frames) - 1)
                return True
            return False

        def slot_click(target, interval=None):
            state["slot_clicks"] += 1
            return True

        task.appear.side_effect = appear
        task.appear_then_click.side_effect = appear_then_click
        task.click.side_effect = slot_click

        with patch("tasks.Component.ReplaceShikigami.replace_shikigami.time.sleep", return_value=None):
            task.set_shikigami(shikigami_order=4, stop_image=stop)

        # 恰好点击了一次式神、一次确认弹窗，且在无后续残留弹窗时结束
        self.assertEqual(state["slot_clicks"], 1)
        self.assertEqual(state["confirm_clicks"], 1)

    def test_set_shikigami_exit_cleanup_clicks_leftover_confirm(self):
        """退出循环时残留的确认弹窗会被兜底关闭，不会留给后续导航。"""
        task = self._make_replace_task()
        stop = _RuleExpr("stop")
        task.appear.return_value = False  # stop 一开始就不在
        task.appear_then_click.return_value = False

        def cleanup_side_effect(rule, **kwargs):
            self.assertIs(rule, task.I_U_CONFIRM_SMALL)
            return True

        task.ui_click_until_disappear.side_effect = cleanup_side_effect
        task.set_shikigami(shikigami_order=4, stop_image=stop)
        task.ui_click_until_disappear.assert_called_once()

    def test_growth_page_excludes_friend_utilize_feature(self):
        """寮育成页必须排除竖排「好友寄养」标志，好友寄养页优先级高于寮育成页。"""
        growth_rec = ku_pages.page_guild_realm_growth.recognizer
        task = SimpleNamespace(appear=MagicMock())
        # 右下式神录图标存在 + 右上「好友寄养」存在 -> 不能是寮育成页
        task.appear.side_effect = lambda rule: rule is ku_pages.ReplaceShikigamiAssets.I_RS_RECORDS_SHIKI
        # not_ 子条件: 让 CHECK_FRIEND_REALM_3 出现 -> 整个 growth 应为 False
        def appear_both(rule):
            return rule in (
                ku_pages.ReplaceShikigamiAssets.I_RS_RECORDS_SHIKI,
                ku_pages.KekkaiUtilizeAssets.I_CHECK_FRIEND_REALM_3,
            )
        task.appear.side_effect = appear_both
        self.assertFalse(growth_rec.evaluate(task))

        # 正常寮育成：只有式神录图标，没有好友寄养竖排字 -> True
        task.appear.side_effect = lambda rule: rule is ku_pages.ReplaceShikigamiAssets.I_RS_RECORDS_SHIKI
        self.assertTrue(growth_rec.evaluate(task))

        self.assertGreater(ku_pages.page_friend_utilize.priority, ku_pages.page_guild_realm_growth.priority)
        ordered = sort_pages_by_priority([
            (0, ku_pages.page_guild_realm_growth),
            (1, ku_pages.page_friend_utilize),
        ])
        self.assertEqual(ordered[0].key, ku_pages.page_friend_utilize.key)

    def _make_ku_task(self):
        task = ScriptTask.__new__(ScriptTask)
        con = SimpleNamespace(
            utilize_rule=None,
            select_friend_list=None,
            shikigami_class=ShikigamiClass.N,
            shikigami_order=4,
            min_run_interval=timedelta(0),
            auto_fill=True,
        )
        cfg = SimpleNamespace(utilize_config=con)
        task.config = SimpleNamespace(kekkai_utilize=cfg, model=SimpleNamespace(kekkai_utilize=cfg))
        task.I_UTILIZE_ADD = _RuleExpr("I_UTILIZE_ADD")
        task.I_CHECK_FRIEND_REALM_3 = _RuleExpr("I_CHECK_FRIEND_REALM_3")
        task.I_RS_RECORDS_SHIKI = _RuleExpr("I_RS_RECORDS_SHIKI")
        task.I_U_CONFIRM_SMALL = _RuleExpr("I_U_CONFIRM_SMALL")
        task.I_AUTO_FILL = _RuleExpr("I_AUTO_FILL")
        task.I_REMOVE_ALL = _RuleExpr("I_REMOVE_ALL")
        task.I_RS_LEVEL_MAX = _RuleExpr("I_RS_LEVEL_MAX")
        ocr_rule = MagicMock()
        ocr_rule.ocr.return_value = timedelta(hours=2, minutes=34, seconds=49)
        task.O_UTILIZE_RES_TIME = ocr_rule
        task.utilize_add_count = 0
        task.utilize_found_eligible_card = True
        task.utilize_terminal_failure = False
        task.device = SimpleNamespace(image=object())
        task.screenshot = MagicMock()
        task.appear = MagicMock(return_value=False)
        task.appear_then_click = MagicMock(return_value=False)
        task.set_next_run = MagicMock()
        task.goto_page = MagicMock(return_value=True)
        task.push_notify = MagicMock()
        task.run_utilize = MagicMock(return_value=True)
        return task

    def test_check_utilize_add_does_not_set_next_run_when_wrongly_on_friend_utilize(self):
        """页面仍停在好友寄养页时，即使 OCR 读得到倒计时，也绝不能当成已蹭上卡改写 next_run。"""
        task = self._make_ku_task()
        # 有右上倒计时但 I_UTILIZE_ADD 不在（复现误判分支特征）；同时仍在好友寄养页
        def appear_side_effect(rule):
            if rule is task.I_CHECK_FRIEND_REALM_3:
                return True
            if rule is task.I_UTILIZE_ADD:
                return False
            return False

        task.appear.side_effect = appear_side_effect
        # 第 1 次未达寮育成页退回重试，第 2 次 goto_page 成功回到寮育成后走正常寄养分支
        attempts = {"goto_growth": 0}
        real_is_on_growth = ScriptTask._is_on_guild_growth_page

        def is_on_growth(self_task):
            attempts["goto_growth"] += 1
            if attempts["goto_growth"] == 1:
                return False
            return True

        with patch("tasks.KekkaiUtilize.script_task.time.sleep"):
            with patch.object(ScriptTask, "_is_on_guild_growth_page", is_on_growth):
                with patch.object(ScriptTask, "goto_page", side_effect=lambda p: None):
                    # 直接跑第一次循环后在第二次退出：把 utilize_add_count 顶到 5 触发退出
                    task.utilize_add_count = 4
                    result = task.check_utilize_add()

        self.assertTrue(result)
        task.O_UTILIZE_RES_TIME.ocr.assert_not_called()
        task.set_next_run.assert_called_once()
        # 唯一一次 set_next_run 是 5 分钟重试而非按倒计时排程到 2 小时后
        called_target = task.set_next_run.call_args.kwargs["target"]
        self.assertLess(called_target - datetime.now(), timedelta(minutes=6))

    def test_check_utilize_add_skips_when_ocr_not_timedelta(self):
        """OCR 读不出倒计时（返回 None）时直接重试，不做 datetime + None 报错也不改 next_run。"""
        task = self._make_ku_task()
        task.O_UTILIZE_RES_TIME.ocr.return_value = None
        with patch.object(task, "_is_on_guild_growth_page", return_value=True):
            with patch("tasks.KekkaiUtilize.script_task.time.sleep"):
                # 第一次进来 utilize_add_count=4，加一后变 5 不会执行主体；改设为 3
                task.utilize_add_count = 3
                # 第 1 次（count=4）走 OCR 非 timedelta -> continue，第 2 次（count=5）走 >=5 分支退出
                result = task.check_utilize_add()
        self.assertTrue(result)
        self.assertEqual(task.O_UTILIZE_RES_TIME.ocr.call_count, 1)
        called_target = task.set_next_run.call_args.kwargs["target"]
        self.assertLess(called_target - datetime.now(), timedelta(minutes=6))

    def test_auto_fill_loop_has_timeout(self):
        """check_max_lv 的 auto_fill 分支在目标状态永不出现时有限退出，不会无限空循环。"""
        task = self._make_ku_task()
        task.config.kekkai_utilize.utilize_config.auto_fill = True
        task.appear.side_effect = lambda rule: False  # I_REMOVE_ALL 永不出现
        task.appear_then_click = MagicMock(return_value=False)
        # 不 mock ui_click_until_appear_or_timeout 本身，跑真实的 BaseTask 循环验证超时退出
        fake_clock = {"t": 1000.0}

        def advance(seconds=1.0):
            fake_clock["t"] += seconds
            return fake_clock["t"]

        def tick():
            return advance(0.5)

        with patch("time.time", side_effect=tick):
            with patch("time.monotonic", side_effect=tick):
                with patch("tasks.KekkaiUtilize.script_task.time.sleep", side_effect=advance):
                    task.check_max_lv(ShikigamiClass.N, auto_fill=True)

        # 超时返回后仍正常执行回结界收尾导航，不抛异常
        self.assertEqual(
            [c.args[0] for c in task.goto_page.call_args_list],
            [ku_pages.page_guild_realm_growth, ku_pages.page_guild_realm],
        )

    def test_set_shikigami_cleanup_isolated_from_other_callers(self):
        """ReplaceShikigami 的收尾确认逻辑自带组件内资源，不依赖 KekkaiUtilize 的类属性。"""
        from tasks.Exploration.base import BaseExploration

        task = BaseExploration.__new__(BaseExploration)
        self.assertIs(task.I_U_CONFIRM_SMALL, ReplaceShikigami.I_U_CONFIRM_SMALL)
        self.assertFalse(hasattr(task, "I_UTILIZE_ADD") and task.I_UTILIZE_ADD is not None)
        task.screenshot = MagicMock()
        task.appear = MagicMock(return_value=False)
        task.appear_then_click = MagicMock(return_value=False)
        task.ui_click_until_disappear = BaseExploration.ui_click_until_disappear.__get__(task, BaseExploration)
        task.C_SHIKIGAMI_LEFT_4 = _RuleExpr("L4")
        task.C_SHIKIGAMI_LEFT_6 = _RuleExpr("L6")
        for i in range(1, 8):
            setattr(task, f"C_SHIKIGAMI_LEFT_{i}", _RuleExpr(f"L{i}"))
        task.I_U_CIRCLE_ALTERNATE = _RuleExpr("CIRCLE")
        task.I_U_CONFIRM_ALTERNATE = _RuleExpr("ALT")
        stop = _RuleExpr("stop")
        with patch("module.base.timer.time.time", side_effect=[0.0 + i * 10.0 for i in range(50)]):
            task.set_shikigami(shikigami_order=4, stop_image=stop)
        self.assertFalse(task.appear.called and any(
            c.args[0] is getattr(task, "I_UTILIZE_ADD", None) for c in task.appear.call_args_list
        ))


if __name__ == "__main__":
    unittest.main()
