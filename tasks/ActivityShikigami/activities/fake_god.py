import time

from tasks.ActivityShikigami.assets import ActivityShikigamiAssets
from tasks.ActivityShikigami.base_act import BaseAct
import tasks.ActivityShikigami.page as pages
from tasks.GlobalGame.assets import GlobalGameAssets


def _open_pass_from_map(task) -> bool:
    """
    地图页 -> 战斗事件页（门票）。

    战后回地图偶尔会弹“本层还有未领取的宝箱或道具，是否前往下一层”的模态框，
    它会吞掉所有点击；点“确定”后还要等下一层加载完成。
    这里先清弹窗，再持续尝试点横向“探索/牌中幻境”，直到战斗事件页出现。
    """
    deadline = time.time() + 30
    # 导航器执行动作前已经截过图（maybe_screenshot），首次直接复用，
    # 避免再等 0.3s 截图间隔。
    first = True
    while time.time() < deadline:
        if not first:
            task.screenshot()
        first = False
        if task.appear(ActivityShikigamiAssets.I_CLIMB_MODE_PASS):
            return True
        if task.appear_then_click(task.I_UI_CONFIRM, interval=0.8):
            continue
        task.appear_then_click(ActivityShikigamiAssets.I_AS_TO_PASS, interval=0.8)
    return False


class FakeGodAct(BaseAct):
    """伪神活动"""

    def before_run(self):
        super().before_run()
        page_act = self.navigator.resolve_page(pages.page_act)
        page_act_pass = self.navigator.resolve_page(pages.page_act_pass)
        page_act_ap = self.navigator.resolve_page(pages.page_act_ap)
        # 爬塔活动第2个页面
        page_act_2 = self.navigator.add_page(
            pages.Page(
                ActivityShikigamiAssets.I_AS_CHECK_MAIN_2,
                key="page_act_2",
                name="page_act_2",
                category="activity_shikigami",
                register=False,
            )
        )
        page_act_2.add_enter_success_hooks(GlobalGameAssets.I_UI_BACK_RED)
        # 地图页会弹“本层还有未领取的宝箱，是否前往下一层”的模态框，
        # 它会吞掉所有导航点击；离开该页失败时先点“确定”关掉它。
        page_act_2.add_leave_failure_hooks(GlobalGameAssets.I_UI_CONFIRM)
        page_act.connect(
            page_act_2,
            ActivityShikigamiAssets.I_TO_BATTLE_MAIN,
            key="page_act->page_act_2",
        )
        # 新版地图页左上返回是黄色圆钮（I_UI_BACK_CIRCLE 只覆盖旧 UI）
        page_act_2.connect(
            page_act, GlobalGameAssets.I_UI_BACK_YELLOW, key="page_act_2->page_act"
        )

        # 门票和活动页面2关联
        # 新版“战斗事件”页右上角关闭是红叉（I_UI_BACK_RED），不是黄色返回
        page_act_pass.connect(
            page_act_2,
            GlobalGameAssets.I_UI_BACK_RED,
            key="page_act_pass->page_act_2",
        )
        # 用函数动作代替单纯点 I_AS_TO_PASS：先清“前往下一层”弹窗并等下一层可点，
        # 避免导航器反复失败重试（每轮约 5 秒）和误报 warning。
        page_act_2.connect(
            page_act_pass,
            _open_pass_from_map,
            key="page_act_2->page_act_pass",
        )
        # 主界面和体力页面关联
        page_act.connect(
            page_act_ap,
            ActivityShikigamiAssets.I_TO_BATTLE_AP,
            key="page_act->page_act_ap",
        )
        # 100体和活动页面2关联
        pages.page_act_ap100.connect(
            page_act_2,
            GlobalGameAssets.I_UI_BACK_YELLOW,
            key="page_act_ap100->page_act_2",
        )
        page_act_2.connect(
            pages.page_act_ap100,
            ActivityShikigamiAssets.O_ENTER_AP100,
            key="page_act_2->page_act_ap100",
        )
        # # 爬塔暗黑页面
        # page_act_dark = self.navigator.add_page(pages.Page(ActivityShikigamiAssets.I_AS_CLOSE_EYE,
        #                                                    category='activity_shikigami', priority=75))
        # page_act_dark.add_enter_failure_hooks(GlobalGameAssets.I_UI_BACK_RED)
        # page_act_dark.add_enter_success_hooks(ActivityShikigamiAssets.I_AS_LOCATE)
        # page_act_dark.connect(page_act, GlobalGameAssets.I_UI_BACK_CIRCLE, key="page_act_dark->page_act")
        # page_act_2.connect(page_act_dark, ActivityShikigamiAssets.I_AS_OPEN_EYE, key="page_act_2->page_act_dark")
        # # 门票和暗黑页面关联
        # page_act_pass.connect(page_act_dark, GlobalGameAssets.I_UI_BACK_YELLOW, key="page_act_pass->page_act_2")
        # page_act_dark.connect(page_act_pass, ActivityShikigamiAssets.I_AS_TO_PASS, key="page_act_dark->page_act_pass")
        # # 主界面和体力页面关联
        # page_act.connect(page_act_ap, ActivityShikigamiAssets.I_TO_BATTLE_AP, key="page_act->page_act_ap")
        # # 100体和暗黑页面关联
        # pages.page_act_ap100.connect(page_act_dark, GlobalGameAssets.I_UI_BACK_YELLOW, key="page_act_ap100->page_act_2")
        # page_act_dark.connect(pages.page_act_ap100, ActivityShikigamiAssets.O_ENTER_AP100,
        #                       key="page_act_dark->page_act_ap100")
