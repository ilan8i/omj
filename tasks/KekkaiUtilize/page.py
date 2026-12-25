from tasks.Component.Costume.config import CarpBannerType
from tasks.Component.ReplaceShikigami.assets import ReplaceShikigamiAssets
from tasks.GameUi.assets import GameUiAssets
from tasks.GameUi.matcher import all_of, any_of, not_
from tasks.GameUi.page import Page, page_guild, random_click
from tasks.GlobalGame.assets import GlobalGameAssets
from tasks.KekkaiUtilize.assets import KekkaiUtilizeAssets


def _carpbanner_selected(task) -> bool:
    """当前配置是否选择了非默认鲤鱼旗皮肤。

    默认皮肤继续走 OCR 识别，只在套用皮肤时使用图片规则，避免改变既有行为。
    """
    try:
        costume = task.config.model.global_game.costume_config
    except AttributeError:
        return False
    return costume.costume_carpbanner_type != CarpBannerType.COSTUME_CARPBANNER_DEFAULT


def _click_realm_plaque(task, image_rule, ocr_rule) -> bool:
    """点击结界界面上的文字牌匾：优先使用可选皮肤图片，失败回退 OCR。"""
    if _carpbanner_selected(task) and task.appear_then_click(image_rule, interval=0.8):
        return True
    return task.ocr_appear_click(ocr_rule, interval=0.8)


def _click_growth_plaque(task) -> bool:
    return _click_realm_plaque(task, KekkaiUtilizeAssets.I_SHI_GROWN, KekkaiUtilizeAssets.O_R_SHIKIGAMI)


def _click_card_plaque(task) -> bool:
    return _click_realm_plaque(task, KekkaiUtilizeAssets.I_SHI_CARD, KekkaiUtilizeAssets.O_R_REALM)

# 寮结界主界面
page_guild_realm = Page(KekkaiUtilizeAssets.I_REALM_SHIN)
page_guild_realm.connect(page_guild, GlobalGameAssets.I_UI_BACK_YELLOW, key="page_guild_realm->page_guild")
page_guild.connect(page_guild_realm, KekkaiUtilizeAssets.I_GUILD_REALM, key="page_guild->page_guild_realm")
# 放置结界卡界面
page_guild_card = Page(KekkaiUtilizeAssets.I_CHECK_GUILD_CARD)
page_guild_card.connect(page_guild_realm, GlobalGameAssets.I_UI_BACK_RED, key="page_guild_card->page_guild_realm")
page_guild_realm.connect(page_guild_card, _click_card_plaque, key="page_guild_realm->page_guild_card")
# 结界育成界面（右下「式神录」图标在好友寄养页同样存在，必须排除竖排「好友寄养」特征）
page_guild_realm_growth = Page(
    all_of(
        ReplaceShikigamiAssets.I_RS_RECORDS_SHIKI,
        not_(KekkaiUtilizeAssets.I_CHECK_FRIEND_REALM_3),
    )
)
page_guild_realm_growth.connect(page_guild_realm, GlobalGameAssets.I_UI_BACK_BLUE, key="page_guild_realm_growth->page_guild_realm")
page_guild_realm.connect(page_guild_realm_growth, _click_growth_plaque, key="page_guild_realm->page_guild_realm_growth")
# 结界育成寄养页面
page_guild_realm_utilize = Page(KekkaiUtilizeAssets.I_U_ENTER_REALM)
page_guild_realm_utilize.connect(page_guild_realm_growth, random_click, key="page_guild_realm_utilize->page_guild_realm_growth")
page_guild_realm_growth.connect(page_guild_realm_utilize, KekkaiUtilizeAssets.I_UTILIZE_ADD, key="page_guild_realm_growth->page_guild_realm_utilize")
# 好友结界页面
page_friend_realm = Page(KekkaiUtilizeAssets.O_R_FRIEND_REALM)
page_friend_realm.connect(page_guild_realm, GlobalGameAssets.I_UI_BACK_YELLOW, key="page_friend_realm->page_guild_realm")


def _confirm_pending_utilize_popup(task) -> bool:
    """离开好友寄养页受阻时，处理残留的「确认寄养所选式神？」弹窗。"""
    return bool(task.appear_then_click(ReplaceShikigamiAssets.I_U_CONFIRM_SMALL, interval=0.8))


# 好友寄养页面
page_friend_utilize = Page(
    recognizer=any_of(KekkaiUtilizeAssets.I_CHECK_FRIEND_REALM_1,
                      KekkaiUtilizeAssets.I_CHECK_FRIEND_REALM_2,
                      KekkaiUtilizeAssets.I_CHECK_FRIEND_REALM_3),
    priority=60,
)
page_friend_utilize.add_leave_failure_hooks(_confirm_pending_utilize_popup)
page_friend_utilize.connect(page_friend_realm, GlobalGameAssets.I_UI_BACK_BLUE, key="page_friend_utilize->page_friend_realm")
page_guild_realm_utilize.connect(page_friend_utilize, KekkaiUtilizeAssets.I_U_ENTER_REALM, key="page_guild_realm_utilize->page_friend_utilize")
page_friend_realm.connect(page_friend_utilize, KekkaiUtilizeAssets.O_R_SHIKIGAMI, key="page_friend_realm->page_friend_utilize")
# 体力食盒
page_gr_ap_box = Page(KekkaiUtilizeAssets.I_AP_EXTRACT, priority=75)
page_gr_ap_box.connect(page_guild_realm, GlobalGameAssets.I_UI_BACK_RED, key="page_gr_ap_box->page_guild_realm")
page_guild_realm.connect(page_gr_ap_box, KekkaiUtilizeAssets.I_BOX_AP, key="page_guild_realm->page_gr_ap_box")
# 经验酒壶
page_gr_exp_jug = Page(KekkaiUtilizeAssets.I_EXP_EXTRACT, priority=75)
page_gr_exp_jug.connect(page_guild_realm, GlobalGameAssets.I_UI_BACK_RED, key="page_gr_exp_jug->page_guild_realm")
page_guild_realm.connect(page_gr_exp_jug, action=lambda task: \
    task.appear_then_click(KekkaiUtilizeAssets.I_BOX_EXP, interval=0.8) or \
    task.appear_then_click(KekkaiUtilizeAssets.I_BOX_EXP_MAX, interval=0.8), key="page_guild_realm->page_gr_exp_jug")
