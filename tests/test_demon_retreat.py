from datetime import datetime
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from module.exception import TaskEnd
from tasks.DemonRetreat import script_task as dr_mod
from tasks.DemonRetreat.script_task import ScriptTask


class _FakeOcr:
    def __init__(self, values):
        self._values = list(values)
        self.calls = 0

    def ocr(self, image=None):
        idx = min(self.calls, len(self._values) - 1)
        self.calls += 1
        return self._values[idx]


class TestDemonRetreatGuard(unittest.TestCase):
    def _make_task(self, try_start=True, ocr_values=None):
        task = ScriptTask.__new__(ScriptTask)
        cfg = SimpleNamespace(
            switch_soul_config=SimpleNamespace(enable=False, enable_switch_by_name=False),
            process_manage=SimpleNamespace(try_start_abyss_shadows=try_start),
            general_battle=SimpleNamespace(),
            demon_retreat_time=SimpleNamespace(custom_run_time=datetime(2026, 12, 12, 20, 0, 0).time()),
            scheduler=SimpleNamespace(failure_interval=datetime(2026, 12, 12, 0, 1, 0) - datetime(2026, 12, 12, 0, 0, 0)),
        )
        task.config = SimpleNamespace(
            demon_retreat=cfg,
            model=SimpleNamespace(demon_retreat=cfg),
        )
        task.device = SimpleNamespace(
            image=object(),
            stuck_record_add=MagicMock(),
            stuck_record_clear=MagicMock(),
        )
        task.check_date = MagicMock(return_value=True)
        task.goto_demon_retreat = MagicMock(return_value=True)
        task.screenshot = MagicMock()
        task.goto_page = MagicMock()
        task.set_next_run = MagicMock()
        task.get_next_dt = MagicMock(return_value=datetime(2026, 12, 12, 21, 14, 0))
        task.appear_then_click = MagicMock(return_value=False)
        task.ui_click_until_disappear = MagicMock(return_value=False)
        task.wait_until_disappear = MagicMock()
        task.run_demon_battle = MagicMock(return_value=True)
        task.O_LATER_ENTER_CHECK = _FakeOcr(ocr_values or [""])
        return task

    def test_abort_when_open_abyss_fails_and_button_remains(self):
        task = self._make_task(try_start=True)
        task.open_abyss_shadows = MagicMock(return_value=False)
        task.appear = MagicMock(side_effect=lambda target: target is task.I_OPEN_ABYSS)
        task.demon_retreat = MagicMock()

        with self.assertRaises(TaskEnd):
            task.run()

        task.open_abyss_shadows.assert_called_once()
        task.demon_retreat.assert_not_called()
        task.run_demon_battle.assert_not_called()
        task.goto_page.assert_called_once_with(dr_mod.page_main)
        task.set_next_run.assert_called_once()

    def test_abort_when_not_auto_opening_and_open_button_visible(self):
        task = self._make_task(try_start=False)
        task.appear = MagicMock(side_effect=lambda target: target is task.I_OPEN_ABYSS)
        task.demon_retreat = MagicMock()

        with self.assertRaises(TaskEnd):
            task.run()

        task.screenshot.assert_called_once()
        task.demon_retreat.assert_not_called()
        task.run_demon_battle.assert_not_called()
        task.goto_page.assert_called_once_with(dr_mod.page_main)
        task.set_next_run.assert_called_once()

    def test_demon_retreat_returns_none_when_neither_gather_nor_enter_fire(self):
        task = self._make_task(try_start=False, ocr_values=[""])
        task.appear = MagicMock(return_value=False)
        task.ui_click_until_disappear = MagicMock(return_value=False)

        with patch.object(dr_mod, "sleep", return_value=None), patch.object(
            dr_mod, "Timer"
        ) as mock_timer_cls:
            mock_timer = MagicMock()
            mock_timer.reached.side_effect = [False, True]
            mock_timer_cls.return_value.start.return_value = mock_timer

            result = task.demon_retreat()

        self.assertIsNone(result)
        task.run_demon_battle.assert_not_called()

    def test_run_aborts_when_demon_retreat_returns_none(self):
        task = self._make_task(try_start=False)
        task.appear = MagicMock(return_value=False)
        task.demon_retreat = MagicMock(return_value=None)

        with self.assertRaises(TaskEnd):
            task.run()

        task.demon_retreat.assert_called_once()
        task.run_demon_battle.assert_not_called()
        task.goto_page.assert_called_once_with(dr_mod.page_main)
        task.set_next_run.assert_called_once()

    def test_arrive_later_enters_battle_when_enter_fire_present(self):
        task = self._make_task(try_start=False, ocr_values=[""])
        task.appear = MagicMock(side_effect=lambda target: target is task.I_ENTER_FIRE)
        task.ui_click_until_disappear = MagicMock(return_value=True)

        result = task.demon_retreat()

        self.assertTrue(result)
        task.ui_click_until_disappear.assert_called_once_with(task.I_ENTER_FIRE, interval=1)
        task.run_demon_battle.assert_called_once()

    def test_gather_phase_waits_and_enters_battle(self):
        task = self._make_task(try_start=False, ocr_values=["集结"])
        task.appear = MagicMock(return_value=False)

        with patch.object(dr_mod, "sleep", return_value=None):
            result = task.demon_retreat()

        self.assertTrue(result)
        task.wait_until_disappear.assert_called_once_with(task.I_DEMON_GATHER)
        task.run_demon_battle.assert_called_once()


if __name__ == "__main__":
    unittest.main()
