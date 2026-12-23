# This Python file uses the following encoding: utf-8
"""版本活动（喵喵剧场 · 巡回演出）的页面定义与庭院入口查找。

页面结构：庭院 -> 活动主界面 -> 战斗准备界面，两级都能退回庭院。
入口在庭院右侧的活动栏目里，需要逐轮切换栏目才能找到，所以活动主界面挂了
`I_TOGGLE_BUTTON` 作为进入失败的处置动作，另外也提供了显式查找函数
`find_version_entry`（流程里先用它定位，避免依赖导航器的重试次数）。
"""
import time

from module.logger import logger

from tasks.Component.RightActivity.assets import RightActivityAssets
from tasks.GameUi.action import conditional_action
from tasks.GameUi.default_pages import random_click
from tasks.GameUi.page import Page, page_main
from tasks.GlobalGame.assets import GlobalGameAssets
from tasks.VersionActivity.assets import VersionActivityAssets

# 版本活动主界面
page_version_lobby = Page(VersionActivityAssets.I_VERSION_LOBBY, priority=75)
# 战斗准备界面（活动主界面「巡回演出」进入）
page_version_battle = Page(VersionActivityAssets.I_VERSION_BATTLE, priority=75)

page_version_lobby.add_enter_failure_hooks(
    # 庭院右侧活动栏目切换（入口不一定在第一栏）
    RightActivityAssets.I_TOGGLE_BUTTON,
    # 活动奖励弹窗
    conditional_action(GlobalGameAssets.I_UI_REWARD, random_click),
    # 遮挡的关闭按钮 / 剧情页
    GlobalGameAssets.I_UI_BACK_RED,
)
page_main.connect(
    page_version_lobby, VersionActivityAssets.I_VERSION_ENTRY, key="page_main->page_version_lobby"
)
page_version_lobby.connect(
    page_main, GlobalGameAssets.I_UI_BACK_YELLOW, key="page_version_lobby->page_main"
)
page_version_lobby.connect(
    page_version_battle,
    VersionActivityAssets.I_VERSION_ENTER_BATTLE,
    key="page_version_lobby->page_version_battle",
)
page_version_battle.connect(
    page_version_lobby, GlobalGameAssets.I_UI_BACK_YELLOW, key="page_version_battle->page_version_lobby"
)


# 活动奖励弹窗最大连续关闭次数，避免识别异常时死循环
MAX_REWARD_POPUP_CLOSE = 5


def dismiss_version_reward_popup(task, max_times: int = MAX_REWARD_POPUP_CLOSE) -> bool:
    """关闭战斗结束后偶尔弹出的活动专属全屏「获得奖励」弹窗。

    :param task: 任意带 `screenshot` / `appear` / `click` 的任务实例
    :param max_times: 连续弹出时最多点击关闭的次数
    :return: 本次是否至少点击过一次关闭区域
    """
    closed = False
    for _ in range(max_times):
        task.screenshot()
        if not task.appear(VersionActivityAssets.I_VERSION_REWARD_POPUP):
            break
        logger.info("VersionActivity reward popup detected, click blank area to close")
        task.click(VersionActivityAssets.C_VERSION_REWARD_POPUP_CLOSE)
        closed = True
        time.sleep(0.5)
    return closed


def find_version_entry(task) -> bool:
    """在庭院右侧活动栏目里查找版本活动入口，最多切换八轮。

    :param task: 任意带 `screenshot` / `appear` / `appear_then_click` 的任务实例
    :return: 找到入口返回 True；不在庭院或找不到返回 False
    """
    switched = 0
    for _ in range(8):
        task.screenshot()
        if not task.appear(task.I_CHECK_MAIN):
            logger.warning("VersionActivity entry search: not on main page")
            return False
        if task.appear(VersionActivityAssets.I_VERSION_ENTRY):
            return True
        if task.appear(RightActivityAssets.I_TOGGLE_BUTTON):
            time.sleep(1.0)
            task.screenshot()
            if task.appear_then_click(RightActivityAssets.I_TOGGLE_BUTTON, interval=1):
                switched += 1
        time.sleep(0.5)
    task.screenshot()
    if task.appear(VersionActivityAssets.I_VERSION_ENTRY):
        return True
    logger.warning("VersionActivity entry not found after %s column switches", switched)
    return False
