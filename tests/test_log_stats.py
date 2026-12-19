from module.server.log_stats import LogStatsParser


SIX_REALMS_BOUNDARY = [
    "════════════════════════════════════════════════════════════════════════════════\n",
    "───────────────────────────────────SIXREALMS────────────────────────────────────\n",
    "════════════════════════════════════════════════════════════════════════════════\n",
]

PURE_BUDDHA_BOUNDARY = [
    "═════════════════════════════════ PURE BUDDHA ══════════════════════════════════\n",
]

BATTLE_BOUNDARY = [
    "───────────────────────────── GENERAL BATTLE START ─────────────────────────────\n",
]


def _line(ts: str, message: str) -> str:
    return f"2026-12-14 {ts} | logger.py:0480 | INFO | {message}\n"


def _pure_buddha_round(start_ts: str, battle_ts_list: list[str], end_ts: str) -> list[str]:
    lines = list(PURE_BUDDHA_BOUNDARY)
    lines.append(_line(start_ts, "PURE BUDDHA"))
    for battle_ts in battle_ts_list:
        lines.extend(BATTLE_BOUNDARY)
        lines.append(_line(battle_ts, "GENERAL BATTLE START"))
    lines.append(_line(end_ts, "Pure Buddha task ended"))
    return lines


def test_pure_buddha_counts_each_battle_not_whole_round():
    lines = list(SIX_REALMS_BOUNDARY)
    lines.append(_line("15:10:19.648", "enter pure buddha"))
    lines.extend(_pure_buddha_round(
        "15:10:19.678",
        ["15:10:43.927", "15:10:50.000", "15:10:57.166"],
        "15:11:10.000",
    ))

    snapshot = LogStatsParser.parse_lines(lines)
    pure_buddha = snapshot["tasks"]["PureBuddha"]

    assert pure_buddha["run_count"] == 1
    assert pure_buddha["battle"]["count"] == 3
    assert pure_buddha["runs"][0]["battle"]["count"] == 3
    assert snapshot["total_battle_count"] == 3


def test_pure_buddha_multiple_rounds_are_counted_separately():
    lines = list(SIX_REALMS_BOUNDARY)
    lines.append(_line("15:10:19.648", "enter pure buddha"))
    lines.extend(_pure_buddha_round(
        "15:10:19.678",
        ["15:10:43.927", "15:10:50.000"],
        "15:11:10.000",
    ))
    lines.append(_line("15:11:10.500", "next round"))
    lines.extend(_pure_buddha_round(
        "15:11:10.600",
        ["15:11:30.000", "15:11:40.000"],
        "15:12:00.000",
    ))

    snapshot = LogStatsParser.parse_lines(lines)
    pure_buddha = snapshot["tasks"]["PureBuddha"]

    assert pure_buddha["run_count"] == 2
    assert pure_buddha["battle"]["count"] == 4
    assert [run["battle"]["count"] for run in pure_buddha["runs"]] == [2, 2]


def test_peacock_kingdom_keeps_separate_task_and_battle_count():
    lines = list(SIX_REALMS_BOUNDARY)
    lines.append(_line("12:45:15.136", "enter peacock kingdom"))
    lines.append("═════════════════════════════════ PEACOCK KINGDOM ══════════════════════════════════\n")
    lines.append(_line("12:45:15.166", "PEACOCK KINGDOM"))
    for battle_ts in ["12:45:43.702", "12:46:03.519"]:
        lines.extend(BATTLE_BOUNDARY)
        lines.append(_line(battle_ts, "GENERAL BATTLE START"))
    lines.append(_line("12:49:32.057", "Peacock Kingdom task ended"))

    snapshot = LogStatsParser.parse_lines(lines)
    peacock = snapshot["tasks"]["PeacockKingdom"]

    assert peacock["run_count"] == 1
    assert peacock["battle"]["count"] == 2
