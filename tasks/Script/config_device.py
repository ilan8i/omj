# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
from enum import Enum
from typing import Union
from pydantic import BaseModel, ValidationError, Field, field_validator

from module.logger import logger


class PackageName(str, Enum):
    AUTO = 'auto'
    NETEASE_ONMYOJI = 'com.netease.onmyoji.wyzymnqsd_cps'  # 网易官方扫码版
    NETEASE_MI = 'com.netease.onmyoji.mi'  # 小米
    NETEASE = 'com.netease.onmyoji'     # 网易官方非扫码版
    NETEASE_HUAWEI = 'com.netease.onmyoji.huawei'
    NETEASE_BILIBILI = 'com.netease.onmyoji.bili' #哔哩哔哩渠道服
    NETEASE_VIVO = 'com.netease.onmyoji.vivo'  # vivo渠道服
    NETEASE_M4399 = 'com.netease.onmyoji.m4399'  # 4399渠道服
    NETEASE_NEARME = 'com.netease.onmyoji.nearme.gamecenter'  # OPPO渠道服
    TENCENT_YYS = 'com.tencent.tmgp.yys.zqb'  # 腾讯应用宝渠道阴阳师


class ScreenshotMethod(str, Enum):
    ADB = 'ADB'
    WINDOW_BACKGROUND = 'window_background'
    NEMU_IPC = 'nemu_ipc'


class ControlMethod(str, Enum):
    ADB = 'adb'
    MINITOUCH = 'minitouch'
    WINDOW_MESSAGE = 'window_message'
    # MuMu 12/15 专用：通过 external_renderer_ipc.dll 直接注入触摸，免 ADB
    NEMU_IPC = 'nemu_ipc'


class EmulatorInfoType(str, Enum):
    # module.device.platform2.emulator_base.EmulatorBase
    AUTO = 'auto'
    NoxPlayer = 'NoxPlayer'
    NoxPlayer64 = 'NoxPlayer64'
    BlueStacks4 = 'BlueStacks4'
    BlueStacks5 = 'BlueStacks5'
    BlueStacks4HyperV = 'BlueStacks4HyperV'
    BlueStacks5HyperV = 'BlueStacks5HyperV'
    LDPlayer3 = 'LDPlayer3'
    LDPlayer4 = 'LDPlayer4'
    LDPlayer9 = 'LDPlayer9'
    MuMuPlayer = 'MuMuPlayer'
    MuMuPlayerX = 'MuMuPlayerX'
    MuMuPlayer12 = 'MuMuPlayer12'
    MEmuPlayer = 'MEmuPlayer'


class Device(BaseModel):
    serial: str = Field(default="auto", description='serial_help')
    handle: str = Field(default='', description='handle_help')
    package_name: PackageName = Field(title='Package Name', default=PackageName.AUTO, description='package_name_help')
    screenshot_method: ScreenshotMethod = Field(
        default=ScreenshotMethod.NEMU_IPC,
        description='截图方案，默认 nemu_ipc：\n'
                    'nemu_ipc：MuMu 12/15 专用，通过 external_renderer_ipc.dll 直接截图，最快\n'
                    'ADB：通用，兼容所有模拟器/真机\n'
                    'window_background：Windows 窗口截图，速度快，但模拟器不能最小化')
    control_method: ControlMethod = Field(
        default=ControlMethod.MINITOUCH,
        description='触控方案，默认 minitouch：\n'
                    'minitouch：通用推荐，支持多点触控\n'
                    'ADB：兼容性最好但最慢\n'
                    'nemu_ipc：实验性，MuMu 12/15 的 IPC 注入在游戏内可能不响应当前点击\n'
                    'window_message：Windows 窗口消息，偶尔失效')
    adb_restart: bool = Field(default=False, description='adb_restart_help')
    emulatorinfo_type: EmulatorInfoType = Field(default=EmulatorInfoType.AUTO, description='emulatorinfo_type_help')
    emulatorinfo_name: str = Field(default='', description='emulatorinfo_name_help')
    emulatorinfo_path: str = Field(default='', description='emulatorinfo_path_help')
    # 举例, E:\ProgramFiles\MuMuPlayer-12.0\shell\MuMuPlayer.exe
    # 模拟器启动时最小化
    emulator_window_minimize: bool = Field(default=False, description='模拟器静默启动并最小化')
    # 启动时纯后台运行模拟器，不显示窗口和任务栏
    run_background_only: bool = Field(default=False, description='模拟器无UI后台运行，关掉后重启脚本会重新显示（无需重启OMJ）')

    @field_validator('screenshot_method', mode='before')
    @classmethod
    def _migrate_screenshot_method(cls, value):
        legacy = {'auto', 'ADB_nc', 'uiautomator2', 'DroidCast', 'DroidCast_raw', 'scrcpy'}
        if isinstance(value, str) and value in legacy:
            logger.warning(f'Screenshot method "{value}" is no longer supported, fallback to ADB')
            return ScreenshotMethod.ADB.value
        return value

    @field_validator('control_method', mode='before')
    @classmethod
    def _migrate_control_method(cls, value):
        if isinstance(value, str) and value == 'uiautomator2':
            logger.warning('Control method "uiautomator2" is no longer supported, fallback to minitouch')
            return ControlMethod.MINITOUCH.value
        return value


if __name__ == '__main__':
    d = Device()
    print(d.json())
    print(d.schema_json())
    try:
        d.control_method = 'adb'
    except ValidationError as e:
        print(e)
