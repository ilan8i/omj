import csv
import io

import numpy as np
from datetime import date, datetime, time, timedelta
from time import sleep

from module.base.timer import Timer
from module.logger import logger
from module.exception import GamePageUnknownError, RequestHumanTakeover, TaskEnd
from tasks.Component.SwitchAccount.switch_account import SwitchAccount
from tasks.EvoZone.config import Layer, KirinType
from tasks.EvoZone.script_task import ScriptTask as EvoZoneScriptTask
from tasks.GameUi.default_pages import random_click
from tasks.RealmRaid.script_task import ScriptTask as RealmRaidScriptTask
from tasks.DailyTrifles.script_task import ScriptTask as DailyTriflesScriptTask
from tasks.KekkaiUtilize.script_task import ScriptTask as KekkaiUtilizeScriptTask
from tasks.KekkaiUtilize.page import page_guild_realm
from tasks.GameUi.page import page_main, page_assist_battle, page_mall
from tasks.AssistBattle.page import page_sign_act
from tasks.WantedQuests.assets import WantedQuestsAssets
from tasks.WantedQuests.config import CooperationSelectMaskDescription, CooperationType
from tasks.WantedQuests.script_task import ScriptTask as WantedQuestsScriptTask
from tasks.AssistBattle.assets import AssistBattleAssets
from tasks.AssistBattle.config import AssistBattle, weekday_matches
from tasks.RichMan.mall.consignment import Consignment


class ScriptTask(
    EvoZoneScriptTask,
    RealmRaidScriptTask,
    DailyTriflesScriptTask,
    KekkaiUtilizeScriptTask,
    Consignment,
    AssistBattleAssets,
):

    conf: AssistBattle
    FIND_JADE_NONE = "无勾"
    FIND_JADE_NORMAL = "普勾"
    FIND_JADE_SPECIAL = "现勾"
    FIND_JADE_UNKNOWN = "未知"
    EVOZONE_TOTAL = 15
    REALMRAID_TOTAL = 3
    # 日常类功能的时间窗口, 开关关闭时不限
    DAILY_START = time(18, 0)
    DAILY_END = time(23, 0)

    def run(self):
        self.conf = self.config.model.assist_battle
        # 整轮固定: 跑到一半跨过 23:00 也不会变成有的号做日常、有的号不做
        self.daily_window = self.in_daily_window()
        results = self.run_switch_account()
        if results:
            self.run_push_result(results)
        self.set_next_run(task='AssistBattle', success=True, finish=True)
        raise TaskEnd('AssistBattle')

    def in_daily_window(self) -> bool:
        """日常类功能(邮件/寄售屋/庭院/商店签到)只在晚上执行, 白天那一轮只跑勾协"""
        if not self.conf.optimize_config.daily_time_window_enable:
            return True
        return self.DAILY_START <= datetime.now().time() < self.DAILY_END

    def format_account_name(self, result, mask: str) -> str:
        """拼接推送用的账号信息, full_name_enable 打开时账号/服务器/角色名都原样显示"""
        account = str(result['account'])
        svr = str(result['svr'])
        character = result['character']
        if not self.conf.push_config.full_name_enable:
            account = account[:4] + (mask if len(account) > 4 else '')
            svr = svr[-4:]
            character = mask + character[-2:]
        platform = '安卓' if result['apple_or_android'] else '苹果'
        return f'{account}-{platform}-{svr:　>4}-{character}'

    def is_assist_count_normal(self, result) -> bool:
        """协战次数是否正常: 觉醒打满 15 次、结界突破打满 3 次"""
        cfg = self.conf.assist_battle_config
        if cfg.evozone_enable and result['evozone_final'] < self.EVOZONE_TOTAL:
            return False
        if cfg.realmraid_enable and result['realmraid_final'] < self.REALMRAID_TOTAL:
            return False
        return True

    def format_assist_count(self, result) -> str:
        """拼接今日累计的协战次数"""
        message = ''
        if self.conf.assist_battle_config.evozone_enable:
            message += f"-觉醒{result['evozone_final']}次"
        if self.conf.assist_battle_config.realmraid_enable:
            message += f"-个突{result['realmraid_final']}次"
        return message

    def format_executed_suffix(self, result) -> str:
        """本次执行明细的后缀: 协战次数 → 勾协 → 寄售券余额, 每一项都由各自的开关控制"""
        message = ''
        if self.conf.push_config.executed_count_enable:
            if self.conf.assist_battle_config.evozone_enable:
                message += f"-觉醒{result['evozone_done']}次"
            if self.conf.assist_battle_config.realmraid_enable:
                message += f"-个突{result['realmraid_done']}次"
        if self.conf.daily_config.find_jade_enable:
            message += f"-{result['jade_flag']}"
        # 寄售券余额跟在勾协后面; 开启 CSV 模式时数据走文件, 文本里不显示
        ticket = result.get('consignment_ticket')
        if (
            ticket is not None
            and not self.conf.push_config.consignment_csv_enable
            and self.conf.push_config.consignment_ticket_enable
        ):
            message += f"-寄售券{ticket}"
        return message

    def format_executed_results(self, executed):
        """拼接"本次执行"的逐账号明细, 没内容可显示时返回空列表

        协战次数、勾协、寄售券余额共用一个判定: 三者任意一个启用并真的产出了内容,
        这一段才有推送的价值, 否则只剩账号名, 不推送。
        """
        if not executed:
            return []
        lines = []
        has_content = False
        for result in executed:
            # 买了寄售券的账号必须完整推送, 不受勾协状态与"仅存在勾协推送"影响
            bought_consignment = result.get('consignment_ticket') is not None
            # 开启"仅存在勾协推送"时, 没有勾协的账号整行都不列
            if (
                not bought_consignment
                and self.conf.push_config.find_jade_push_clear_enable
                and result['jade_flag'] == self.FIND_JADE_NONE
            ):
                continue
            suffix = self.format_executed_suffix(result)
            if suffix:
                has_content = True
            # 账号取前4位，服务器取后4位，角色名取后2位；开了完整显示就原样输出
            lines.append(self.format_account_name(result, '**') + suffix)
        if not has_content:
            return []
        return lines

    def format_resumed_jade_results(self, results):
        """断点续跑时, 把之前已记录、本次被跳过的账号的勾协结果一并列出

        只跑勾协时没有"今日协战任务"那一段, 跳过的账号本来完全不进推送,
        中断恢复后就只剩本次执行的那几个号, 前面查到的勾协结果丢了。
        只列已确认过的状态, "未知"表示上轮没查到, 推出来没有意义。
        """
        confirmed = (self.FIND_JADE_NONE, self.FIND_JADE_NORMAL, self.FIND_JADE_SPECIAL)
        lines = []
        for result in results:
            if not result['skipped']:
                continue
            flag = result['jade_flag']
            if flag not in confirmed:
                continue
            if (
                self.conf.push_config.find_jade_push_clear_enable
                and flag == self.FIND_JADE_NONE
            ):
                continue
            lines.append(self.format_account_name(result, '…') + f"-{flag}")
        return lines

    def build_consignment_csv(self, results):
        """本轮寄售券数据生成 CSV 字节(带 BOM, Excel 直开), 内存生成不落盘。

        :return: (文件名, 字节内容) 或 None(没有买券数据)
        """
        rows = [
            (
                result.get('character', ''),
                result.get('svr', ''),
                result.get('account', ''),
                result.get('consignment_ticket'),
            )
            for result in results
            if not result.get('skipped') and result.get('consignment_ticket') is not None
        ]
        if not rows:
            return None
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(['角色', '服务器', '账号', '寄售券数量'])
        writer.writerows(rows)
        filename = f'寄售券_{self.config.config_name}.csv'
        # utf-8-sig 带 BOM, Excel 直接打开中文不乱码
        return filename, ('\ufeff' + buf.getvalue()).encode('utf-8')

    def format_consignment_summary(self, results) -> str:
        """寄售券汇总行: 账号数 + 合计张数"""
        tickets = [
            result.get('consignment_ticket')
            for result in results
            if not result.get('skipped') and result.get('consignment_ticket') is not None
        ]
        if not tickets:
            return ''
        return f"寄售券汇总：{len(tickets)}个账号买券，合计 {sum(tickets)} 张"

    def run_push_result(self, results):
        """输出协战结果: 今日总进度只列次数不正常的账号"""
        logger.hr('AssistBattle Result', 2)
        push_content = []
        # 切换失败的账号单独列出, 避免用户去日志里翻
        failed = getattr(self, 'switch_failed_accounts', [])
        if failed:
            push_content.append(f"切换失败（{len(failed)}个账号）：")
            for account in failed:
                message = self.format_account_name(
                    {
                        'account': account.account,
                        'character': account.character,
                        'svr': account.svr,
                        'apple_or_android': account.apple_or_android,
                    },
                    '**',
                )
                logger.info(message)
                push_content.append(message)
        # 当天已完成的账号不算"本次执行", 只在下面的总进度里体现
        executed = [result for result in results if not result['skipped']]
        executed_lines = self.format_executed_results(executed)
        if executed_lines:
            push_content.append(f"本次执行任务（{len(executed)}个账号）：")
            for message in executed_lines:
                logger.info(message)
                push_content.append(message)
        # 断点续跑: 补上此前记录过的勾协结果
        if self.conf.daily_config.find_jade_enable:
            resumed_lines = self.format_resumed_jade_results(results)
            if resumed_lines:
                push_content.append(f"此前已记录勾协（{len(resumed_lines)}个账号）：")
                for message in resumed_lines:
                    logger.info(message)
                    push_content.append(message)
        # 未开启协战则不推送总进度
        if (
            self.conf.assist_battle_config.evozone_enable
            or self.conf.assist_battle_config.realmraid_enable
        ):
            # 次数正常的账号不再逐个列出, 只推送次数不正常的账号和明细
            abnormal = [r for r in results if not self.is_assist_count_normal(r)]
            if abnormal:
                push_content.append(f"今日协战任务（{len(results)}个账号）：")
            else:
                push_content.append(
                    f"今日协战任务（{len(results)}个账号）：次数全部正常"
                )
            for result in abnormal:
                message = self.format_account_name(result, '…')
                message += self.format_assist_count(result)
                logger.info(message)
                push_content.append(message)
        # 推送协战完成结果: 超过渠道单条上限时, 完整明细走文件
        if self.conf.push_config.result_push_enable:
            # 寄售券 CSV: 开启且有买券数据时必发(文本里已不含券数, 数量从文件获取)
            csv_file = (
                self.build_consignment_csv(results)
                if self.conf.push_config.consignment_csv_enable
                else None
            )
            content = '{}\n{}'.format(
                self.config.config_name,
                '\n'.join(push_content),
            )
            # 超过渠道单条上限(约 4KB): 先发文件, 成功才发摘要, 失败退回全文
            if len(content.encode('utf-8')) > 3800:
                if csv_file:
                    bought = sum(
                        1 for r in results
                        if not r.get('skipped')
                        and r.get('consignment_ticket') is not None
                    )
                    if self.config.notifier.push_file(*csv_file):
                        summary = [
                            line for line in push_content
                            if line.startswith('切换失败')
                        ]
                        summary.append(
                            f'明细过长，寄售券数据（{bought}个账号）已以 CSV 文件发送'
                        )
                        self.config.notifier.push(
                            title='多号任务完成',
                            content='{}\n{}'.format(
                                self.config.config_name,
                                '\n'.join(summary),
                            ),
                        )
                        return
                    logger.warning('Push csv file failed, fallback to plain text (may be truncated)')
                    self.config.notifier.push(title='多号任务完成', content=content)
                    return
                # 未开启 CSV: 完整内容写 txt 文件发送
                txt_name = f'协战明细_{datetime.now():%Y%m%d_%H%M%S}.txt'
                if self.config.notifier.push_file(
                    txt_name, content.encode('utf-8')
                ):
                    summary = [
                        line for line in push_content
                        if line.startswith('切换失败')
                    ]
                    summary.append('明细过长，完整内容已以文件发送')
                    self.config.notifier.push(
                        title='多号任务完成',
                        content='{}\n{}'.format(
                            self.config.config_name,
                            '\n'.join(summary),
                        ),
                    )
                    return
                logger.warning('Push txt file failed, fallback to plain text (may be truncated)')
                self.config.notifier.push(title='多号任务完成', content=content)
                return
            # 未超限: 单条文本推送
            self.config.notifier.push(title='多号任务完成', content=content)
            # 寄售券 CSV: 无论账号多少, 开启且有数据就发文件
            if csv_file:
                self.config.notifier.push_file(*csv_file)

    def run_switch_account(self):
        """切换账号并执行协战任务"""
        accounts = [account for account in self.conf.account_list if account.is_valid()]
        results = []
        # 最终切换失败的账号(重试后仍失败, 或未开启重试时首轮失败), 供推送使用
        self.switch_failed_accounts = []
        if not accounts:
            logger.info('No AssistBattle account configured, exit')
        else:
            failed_accounts = []
            for account in accounts:
                if not self.run_one_account(account, results):
                    failed_accounts.append(account)
            # 切号失败的账号在最后再尝试一次, 切换角色时滑动幅度过大个别账号会被跳过
            if (
                failed_accounts
                and self.conf.optimize_config.retry_failed_account_enable
            ):
                logger.hr(
                    'Retry %s account(s) which failed to switch' % len(failed_accounts),
                    2,
                )
                still_failed = []
                for account in failed_accounts:
                    if not self.run_one_account(account, results):
                        still_failed.append(account)
                failed_accounts = still_failed
            if failed_accounts:
                self.switch_failed_accounts = list(failed_accounts)
                logger.warning(
                    'Still failed to switch %s account(s): %s',
                    len(failed_accounts),
                    ', '.join(
                        '%s-%s' % (account.character, account.svr)
                        for account in failed_accounts
                    ),
                )
        return results

    def run_one_account(self, account, results) -> bool:
        """切换账号并执行协战任务, 切换成功返回 True"""
        if self.is_account_done_today(account):
            logger.info(
                'Skip %s-%s, assist battle is already done today at %s',
                account.character,
                account.svr,
                account.last_complete_time,
            )
            self.append_skipped_result(account, results)
            return True
        logger.hr('Run AssistBattle for %s-%s' % (account.character, account.svr), 2)
        if not SwitchAccount(self.config, self.device, account).switchAccount():
            logger.warning(
                'Switch to %s-%s failed; skip it',
                account.character,
                account.svr,
            )
            return False
        (
            evozone_done,
            realmraid_done,
            evozone_final,
            realmraid_final,
            jade_flag,
            jade_checked,
            consignment_ticket,
        ) = self.run_current_account()
        self.mark_account_done(
            account, evozone_final, realmraid_final, jade_checked, jade_flag
        )
        results.append(
            {
                'account': account.account,
                'character': account.character,
                'svr': account.svr,
                'apple_or_android': account.apple_or_android,
                'evozone_done': evozone_done,
                'realmraid_done': realmraid_done,
                'evozone_final': evozone_final,
                'realmraid_final': realmraid_final,
                'jade_flag': jade_flag,
                'consignment_ticket': consignment_ticket,
                'skipped': False,
            }
        )
        return True

    def append_skipped_result(self, account, results) -> None:
        """当天已完成的账号不登录确认, 按当前开启的协战类型推算结果计入总进度"""
        cfg = self.conf.assist_battle_config
        results.append(
            {
                'account': account.account,
                'character': account.character,
                'svr': account.svr,
                'apple_or_android': account.apple_or_android,
                'evozone_done': 0,
                'realmraid_done': 0,
                'evozone_final': self.EVOZONE_TOTAL if cfg.evozone_enable else 0,
                'realmraid_final': self.REALMRAID_TOTAL if cfg.realmraid_enable else 0,
                # 跳过的账号读上次记录的勾协状态(中断恢复也靠它)
                'jade_flag': self._skipped_jade_flag(account),
                'consignment_ticket': None,
                'skipped': True,
            }
        )

    def _skipped_jade_flag(self, account) -> str:
        """跳过账号显示的勾协状态: 确认过的原样显示, 没确认过显示未知"""
        valid = (
            self.FIND_JADE_NONE,
            self.FIND_JADE_NORMAL,
            self.FIND_JADE_SPECIAL,
        )
        if account.jade_status in valid:
            return account.jade_status
        # 本周期还没确认过(初始 none 或中断), 显示未知以区别于真正的无勾
        return self.FIND_JADE_UNKNOWN

    def count_done_jade(self) -> int:
        """统计已经完成过普勾的账号数, 只算本周期(5/18 点刷新)内的"""
        # 必须从 self.config.model 取: 悬赏子流程 set_next_run 会触发 reload
        # 替换整个 model, run() 里绑定的 self.conf 会陈旧, 看不到本轮写入的标记
        count = 0
        refresh_point = self._jade_refresh_point(datetime.now())
        for account in self.config.model.assist_battle.account_list or []:
            if account.jade_status != self.FIND_JADE_NORMAL:
                continue
            if account.jade_complete_time <= refresh_point:
                continue
            count += 1
        return count

    def jade_limit_reached(self, jade_limit: int) -> bool:
        """勾协执行次数是否已经用满(用满后打开悬赏面板标记完就直接退出)"""
        if jade_limit <= 0:
            return False
        return self.count_done_jade() >= jade_limit

    def is_account_done_today(self, account) -> bool:
        """联合判定: 协战按 0 点、勾协按 5/18 点各看各的时间戳, 都完成才跳过"""
        if not self.conf.optimize_config.skip_completed_account_enable:
            return False
        battle_enabled = (
            self.conf.assist_battle_config.evozone_enable
            or self.conf.assist_battle_config.realmraid_enable
        )
        jade_enabled = self.conf.daily_config.find_jade_enable
        if not (battle_enabled or jade_enabled):
            return False
        now = datetime.now()
        if battle_enabled and account.last_complete_time.date() != now.date():
            return False
        if jade_enabled and account.jade_complete_time <= self._jade_refresh_point(now):
            return False
        return True

    @staticmethod
    def _jade_refresh_point(now: datetime) -> datetime:
        """勾协最近一次刷新时刻(每天 5 点/18 点), 完成时间晚于它才算本周期。"""
        points = [datetime.combine(now.date(), time(h, 0)) for h in (5, 18)]
        passed = [p for p in points if p <= now]
        if passed:
            return max(passed)
        return datetime.combine(now.date() - timedelta(days=1), time(18, 0))

    def _current_model_account(self, account):
        """从当前 config.model 找回账号对象（防中途 reload 导致写旧 model、save 落新 model）"""
        current_conf = self.config.model.assist_battle
        for candidate in current_conf.account_list or []:
            if (
                candidate.character == account.character
                and candidate.svr == account.svr
                and candidate.account == account.account
            ):
                return candidate
        return None

    def mark_account_done(
        self,
        account,
        evozone_final: int,
        realmraid_final: int,
        jade_checked: bool = False,
        jade_flag: str = FIND_JADE_NONE,
    ) -> None:
        """协战、勾协各自记各自的时间戳, 写入前重取当前 model 的账号对象"""
        battle = self.conf.assist_battle_config
        jade_enable = self.conf.daily_config.find_jade_enable
        if not self.conf.optimize_config.skip_completed_account_enable:
            return
        battle_all_done = (
            (battle.evozone_enable or battle.realmraid_enable)
            and (evozone_final >= self.EVOZONE_TOTAL or not battle.evozone_enable)
            and (realmraid_final >= self.REALMRAID_TOTAL or not battle.realmraid_enable)
        )
        jade_done = jade_enable and jade_checked
        if not (battle_all_done or jade_done):
            return
        now = datetime.now()
        # 从当前 model 重取对象（防中途 reload 错位），写不进就跳过
        current = self._current_model_account(account)
        if current is None:
            logger.warning(
                'mark_account_done: %s-%s not found in current config model, skip writing',
                account.character,
                account.svr,
            )
            return
        # 各写各的: 协战时间只在打满时写, 勾协时间只在确认过时写
        if battle_all_done:
            current.last_complete_time = now
        if jade_checked:
            current.jade_complete_time = now
            current.jade_status = jade_flag
        self.config.save()
        if battle_all_done:
            logger.info(
                'Assist battle of %s-%s is done today, it will be skipped until next day',
                account.character,
                account.svr,
            )
        if jade_done:
            logger.info(
                'Jade quests of %s-%s checked this cycle, it will be skipped until next refresh',
                account.character,
                account.svr,
            )

    def run_current_account(self):
        # 执行任务前先获取本账号协战剩余次数以检查是否执行过前置任务，觉醒协战已做完将不再执行日常任务
        evozone_done, realmraid_done = 0, 0
        evozone_final, realmraid_final = 0, 0
        jade_flag = self.FIND_JADE_NONE
        jade_checked = False
        consignment_ticket = None
        # 不执行协战任务时，可以用来小号挂日常
        start_evozone = 1
        # 获取协战次数
        if (
            self.conf.assist_battle_config.evozone_enable
            or self.conf.assist_battle_config.realmraid_enable
        ):
            start_evozone, start_realmraid = self.get_assist_battle_count()

        # TODO 限时活动强力式神免费领
        if (
            self.conf.daily_config.courtyard_affairs_enable
            and start_evozone > 0
            and self.daily_window
        ):
            self.run_sign_act()
            self.goto_page(page_main)

        # 邮件领取
        if (
            self.conf.daily_config.email_enable
            and weekday_matches(self.conf.daily_config.email_weekday, date.today())
            and self.daily_window
        ):
            self.run_pickup_email()
            self.goto_page(page_main)

        # 寄售屋
        if (
            self.conf.daily_config.consignment_enable
            and weekday_matches(
                self.conf.daily_config.consignment_weekday, date.today()
            )
            and self.daily_window
        ):
            self.config.rich_man.consignment.enable = True
            self.config.rich_man.consignment.buy_sale_ticket = True
            self.goto_page(page_mall, confirm_wait=2.5)
            self.execute_consignment()
            # 买完停在寄售屋弹窗里，此时立即读券数；不要先 goto_page，
            # 那样会把弹窗关掉，ROI 落到商城页读到别的内容。
            ticket_count = self.get_consignment_ticket_count()
            if ticket_count is not None:
                consignment_ticket = ticket_count
            self.goto_page(page_main)

        # 结界寄养
        if self.conf.daily_config.kekkaiutilize_enable and start_evozone > 0:
            # 进入寮结界
            self.goto_page(page_guild_realm)
            self.check_utilize_add()
            self.goto_page(page_main)

        # 庭院事务
        if (
            self.conf.daily_config.courtyard_affairs_enable
            and start_evozone > 0
            and self.daily_window
        ):
            try:
                self.run_courtyard_affairs()
                self.goto_page(page_main)
            except GamePageUnknownError:
                logger.warning('Courtyard affairs return failed, click left area to close popup')
                for _ in range(3):
                    self.click(random_click(ltrb=(True, False, False, False)))
                    sleep(0.5)
                self.device.click_record_clear()
                self.goto_page(page_main)

        # 商店签到
        if (
            self.conf.daily_config.store_sign_enable
            and start_evozone > 0
            and self.daily_window
        ):
            # 重置done状态
            self.config.daily_trifles.done_record.store_sign_dt = datetime(2023, 1, 1)
            self.run_store_sign()
            self.goto_page(page_main)

        # 寻找勾协
        if self.conf.daily_config.find_jade_enable:
            jade_flag = self.find_jade()
            jade_limit = self.conf.daily_config.jade_execute_count
            if jade_flag == self.FIND_JADE_NORMAL and (
                self.conf.daily_config.find_jade_finish_enable
                and not self.jade_limit_reached(jade_limit)
            ):
                self.run_own_wanted_quests()
            elif jade_flag == self.FIND_JADE_NORMAL:
                # 次数够了, 相当于没开"顺带完成协作任务": 标记完有勾协就直接退出
                logger.info(
                    '勾协已完成 %s 个, 达到上限 %s, 只标记不执行',
                    self.count_done_jade(),
                    jade_limit,
                )
            self.ui_click_until_disappear(self.I_UI_BACK_RED, interval=1)
            self.goto_page(page_main)
            # 页面打开过才算确认(未知 = 没打开, 不记, 下轮重查)
            jade_checked = jade_flag != self.FIND_JADE_UNKNOWN

        # 执行觉醒副本任务
        if self.conf.assist_battle_config.evozone_enable and start_evozone > 0:
            self.run_evozone(start_evozone)
            self.goto_page(page_main)

        # 执行结界突破任务
        if self.conf.assist_battle_config.realmraid_enable and start_realmraid > 0:
            self.run_realmraid(start_realmraid)
            self.goto_page(page_main)

        # 统计本次执行完成的协战任务
        if (
            self.conf.assist_battle_config.evozone_enable
            or self.conf.assist_battle_config.realmraid_enable
        ):
            end_evozone, end_realmraid = self.get_assist_battle_count()
            evozone_done = start_evozone - end_evozone
            realmraid_done = start_realmraid - end_realmraid
            # 今天已经完成的任务
            evozone_final = self.EVOZONE_TOTAL - end_evozone
            realmraid_final = self.REALMRAID_TOTAL - end_realmraid
            if self.conf.assist_battle_config.evozone_enable:
                logger.info(
                    "本次协战完成：觉醒 %s 次，结界突破 %s 次",
                    evozone_done,
                    realmraid_done,
                )
            if self.conf.assist_battle_config.realmraid_enable:
                logger.info(
                    "最终协战完成：觉醒 %s 次，结界突破 %s 次",
                    evozone_final,
                    realmraid_final,
                )

        return (
            evozone_done,
            realmraid_done,
            evozone_final,
            realmraid_final,
            jade_flag,
            jade_checked,
            consignment_ticket,
        )

    def find_jade(self):
        """寻找勾协并标记，返回 无勾/普勾/现勾/未知"""
        if self.get_current_page() != page_main:
            self.goto_page(page_main)
        # 打开悬赏封印 界面
        open_timer = Timer(8)
        open_timer.start()
        while 1:
            self.screenshot()
            if self.appear(WantedQuestsAssets.I_TRACE_ENABLE) or self.appear(
                WantedQuestsAssets.I_TRACE_DISABLE
            ):
                break
            if self.appear_then_click(WantedQuestsAssets.I_WQ_SEAL, interval=1):
                continue
            if self.appear_then_click(WantedQuestsAssets.I_WQ_DONE, interval=1):
                continue
            if open_timer.reached():
                self.ui_click_until_disappear(self.I_UI_BACK_RED)
                # 页面没打开, 无法确认有没有勾, 不能当"无勾"记
                logger.warning('悬赏封印页面 15 秒未打开, 勾协状态记为未知')
                return self.FIND_JADE_UNKNOWN

        # 页面刚打开时槽位图片可能还没渲染完（页面框架先出、任务图后加载），
        # 必须连续两帧判定一致才采信
        prev = None
        invited = False
        for _ in range(10):
            invited = bool(
                self.appear(WantedQuestsAssets.I_WQ_INVITE_1)
                or self.appear(WantedQuestsAssets.I_WQ_INVITE_2)
                or self.appear(WantedQuestsAssets.I_WQ_INVITE_3)
            )
            if prev is not None and invited == prev:
                break
            prev = invited
            sleep(0.5)
            self.screenshot()

        if not invited:
            logger.info("there is no cooperation quest")
            return self.FIND_JADE_NONE
        # 存在勾协即返回对应类型
        self.screenshot()
        if self.appear(WantedQuestsAssets.I_WQ_INVITE_1):
            if self.appear(WantedQuestsAssets.I_WQ_COOPERATION_TYPE_JADE_1):
                if self.appear(self.I_PRESENT_WORLD_JADE_ASSIST_1):
                    return self.FIND_JADE_SPECIAL
                return self.FIND_JADE_NORMAL
        if self.appear(WantedQuestsAssets.I_WQ_INVITE_2):
            if self.appear(WantedQuestsAssets.I_WQ_COOPERATION_TYPE_JADE_2):
                if self.appear(self.I_PRESENT_WORLD_JADE_ASSIST_2):
                    return self.FIND_JADE_SPECIAL
                return self.FIND_JADE_NORMAL
        if self.appear(WantedQuestsAssets.I_WQ_INVITE_3):
            if self.appear(WantedQuestsAssets.I_WQ_COOPERATION_TYPE_JADE_3):
                if self.appear(self.I_PRESENT_WORLD_JADE_ASSIST_3):
                    return self.FIND_JADE_SPECIAL
                return self.FIND_JADE_NORMAL
        return self.FIND_JADE_NONE

    def run_own_wanted_quests(self):
        """发现普通勾协: 先触发勾协, 再让悬赏任务自己把协作任务做完"""
        wq_conf = self.config.wanted_quests.wanted_quests_config
        cooperation_only_backup = wq_conf.cooperation_only
        cooperation_type_backup = wq_conf.cooperation_type
        # 只完成协作任务, 且不自动邀请好友(邀请由用户自己来)
        wq_conf.cooperation_only = True
        wq_conf.cooperation_type = CooperationSelectMaskDescription.NoInvite
        try:
            wq = WantedQuestsScriptTask(self.config, self.device)
            # 只追踪勾协(邀请交给用户自己)
            wq.trace_cooperation(CooperationType.Jade)
            wq.run()
        except TaskEnd as e:
            logger.info(f"WantedQuests finished: {e}")
        except RequestHumanTakeover:
            raise
        except Exception as e:
            logger.error(e)
        finally:
            wq_conf.cooperation_only = cooperation_only_backup
            wq_conf.cooperation_type = cooperation_type_backup

    def get_consignment_ticket_count(self):
        """读取寄售屋弹窗里的寄售券数量，读不到返回 None。

        照搬日常任务 read_title_value 的做法：裁掉 ROI 左右空白让数字居中，
        再直调底层模型并校验置信度，不足则回退普通 ocr()。
        """
        rule = self.O_CONSIGNMENT_TICKTS
        image = self.device.image
        result = None
        try:
            x, y, w, h = rule.roi
            crop = rule.pre_process(image[y : y + h, x : x + w])
            crop = self._trim_ocr_margin(crop)
            raw, score = rule.model.ocr_single_line(crop)
            if raw and score >= rule.score:
                result = rule.after_process(raw)
                logger.info('寄售券数量(裁边识别): %r score=%.2f', raw, score)
        except Exception as e:
            logger.warning('寄售券裁边识别异常，回退普通流程: %s', e)

        if result is None:
            result = rule.ocr(image)

        count = self._parse_ticket_ocr(result)
        if count is None:
            logger.warning('寄售券数量读取失败: %r', result)
            return None
        logger.info('寄售券数量: %s（原始 %r）', count, result)
        return count

    @classmethod
    def _trim_ocr_margin(cls, image, threshold: int = 130, pad: int = 2):
        """裁掉左右纯背景空白列，各保留 pad 像素（同 DailyTrifles）。"""
        column_max = image.max(axis=2).max(axis=0)
        ink = np.where(column_max > threshold)[0]
        if not len(ink):
            return image
        x0 = max(0, int(ink[0]) - pad)
        x1 = min(image.shape[1], int(ink[-1]) + 1 + pad)
        return image[:, x0:x1]

    @staticmethod
    def _parse_ticket_ocr(raw):
        """把 OCR 结果统一成整数；无法解析返回 None。"""
        if isinstance(raw, bool):
            return None
        if isinstance(raw, int):
            return raw
        if isinstance(raw, str):
            digits = ''.join(ch for ch in raw if ch.isdigit())
            return int(digits) if digits else None
        return None

    def get_assist_battle_count(self):
        """获取当前账号剩余的协战次数。"""
        self.goto_page(page_assist_battle)
        # 切换界面可能卡顿等个动画
        sleep(0.5)
        self.screenshot()
        _, evozone_res, _ = self.O_NORMAL_ASSIST_COUNT.ocr(self.device.image)
        _, realmraid_res, _ = self.O_REALMRAID_ASSIT_COUNT.ocr(self.device.image)

        return evozone_res, realmraid_res

    def run_evozone(self, count: int):
        """运行觉醒协战"""
        logger.hr('Run Evozone AssistBattle', 3)
        self.config.evo_zone.evo_zone_config.layer = Layer.FIVE
        self.config.evo_zone.evo_zone_config.kirin_type = KirinType.LIGHTNINGKIRIN
        self.config.evo_zone.general_battle_config.lock_team_enable = True
        self.current_count = 0
        self.limit_count = count
        self.limit_time = timedelta(hours=10)
        self.run_alone()

    def run_realmraid(self, count: int):
        """运行结界突破"""
        logger.hr('Run RealmRaid AssistBattle', 3)

        con = self.config.realm_raid

        con.raid_config.number_attack = count
        if self.conf.assist_battle_config.realmraid_easy_enable:
            con.raid_config.exit_four = False
            con.raid_config.order_attack = '0 > 1 > 2 > 3 > 4 > 5'
        con.general_battle_config.lock_team_enable = True
        con.switch_soul_config.enable = False
        if self.conf.assist_battle_config.switch_soul_enable:
            con.switch_soul_config.enable = True
        self.run_realmraid_core(con)

    def _click_leftmost_reward_box(self) -> bool:
        """签到奖励可能有多个宝箱, 只点最左边那个。"""
        matches = self.I_REWARD_BOX.match_all_any(
            self.device.image, frame_id=self.device.image_frame_id
        )
        if not matches:
            return False
        # matches: (score, x, y, w, h), x 为匹配框左上角
        _, x, y, w, h = min(matches, key=lambda m: m[1])
        self.device.click(
            x=int(x + w / 2),
            y=int(y + h / 2),
            control_name=self.I_REWARD_BOX.name,
        )
        return True

    def run_sign_act(self):
        """运行签到领式神活动"""
        logger.hr('Run Sign Act', 3)
        try:
            self.goto_page(page_sign_act)
            while 1:
                self.screenshot()
                if self.appear(
                    self.I_REWARD_EXIST, interval=0.8
                ) and self._click_leftmost_reward_box():
                    logger.info('Sign act get reward')
                    sleep(2)
                    continue
                if self.appear_then_click(self.I_CANCEL_DOWNLOAD, interval=0.8):
                    continue
                if self.appear(self.I_SUMMON_OVER, interval=0.8) or self.appear(
                    self.I_UI_REWARD, interval=0.8
                ):
                    self.click(random_click(ltrb=(False, False, True, False)))
                    logger.info('Sign Act finished')
                    continue
                if self.appear_then_click(self.I_UI_BACK_RED, interval=0.8):
                    continue
                if not self.appear(self.I_CHECK_SIGN_ACT):
                    logger.info('Wait for summon over')
                    continue
                if not self.appear(self.I_REWARD_EXIST, interval=0.8) and self.appear(
                    self.I_CHECK_SIGN_ACT, interval=0.8
                ):
                    logger.info('Sign Act finished')
                    break
            self.goto_page(page_main)
            return
        except Exception as e:
            logger.warning('无法前往式神领取界面，应该不是新角色不符合领取条件: %s', e)


if __name__ == '__main__':
    from module.config.config import Config
    from module.device.device import Device

    c = Config('oas1')
    d = Device(c)
    t = ScriptTask(c, d)
    t.screenshot()

    t.run()
