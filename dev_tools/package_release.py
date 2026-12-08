# This Python file uses the following encoding: utf-8
"""构建面向用户的 OMJ 发布包。

组成：
    - git 跟踪的代码；
    - toolkit 基础运行环境（Python 解释器 + 标准库 + Git，不含第三方依赖）；
    - site-packages 中仅保留 pip/setuptools/wheel，供用户自行安装依赖；
    - toolkit/.paddlex 下的 OCR 中模型（det + rec）。

输出：
    dist/release/OMJ/...                          解包目录
    dist/OMJ-release-<version>.zip               发布包
    dist/OMJ-release-<version>.sha256            zip 与模型文件校验值

用法：
    python dev_tools/package_release.py
"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import zipfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist"
STAGING_PARENT = DIST / "release"
STAGING = STAGING_PARENT / "OMJ"

EXCLUDE_PREFIXES = (
    ".git/",
    ".github/",
    ".claude/",
    ".agents/",
    "tests/",
    "dev_tools/",
    "log/",
    "data/",
    "build/",
    "dist/",
    ".update/",
)
EXCLUDE_FILES = {".env", "VERSION"}

# site-packages 中只保留 pip 工具链，其余第三方依赖由用户自行安装。
SITE_PACKAGES_ALLOW_PREFIXES = (
    "pip",
    "setuptools",
    "wheel",
    "pkg_resources",
    "_distutils_hack",
    "distutils-precedence.pth",
)

MODEL_DIRS = ("PP-OCRv6_medium_det_onnx", "PP-OCRv6_medium_rec_onnx")
MODEL_FILES = ("inference.onnx", "inference.yml")
MODEL_MIN_SIZE = {"inference.onnx": 1024 * 1024, "inference.yml": 128}

REQUIRED_RUNTIME = (
    "toolkit/python.exe",
    "toolkit/pythonw.exe",
    "toolkit/python310.dll",
    "toolkit/DLLs",
    "toolkit/Lib/encodings",
)

DEPLOY_YAML = """\
Deploy:
  Git:
    Repository: https://gitee.com/ialn8i/omj.git
    Branch: myself
    GitExecutable: ./toolkit/Git/mingw64/bin/git.exe
    GitProxy: null
    AutoUpdate: false
    KeepLocalChanges: true

  Python:
    PythonExecutable: ./toolkit/python.exe
    PypiMirror: https://mirrors.aliyun.com/pypi/simple
    InstallDependencies: false
    RequirementsFile: requirements.txt

  Adb:
    AdbExecutable: ./toolkit/Lib/site-packages/adbutils/binaries/adb.exe
    ReplaceAdb: true
    AutoConnect: true
    InstallUiautomator2: false

  Webui:
    Language: zh-CN
    WebuiPort: 22267
"""

INSTALL_DEPS_BAT = """\
@echo off
cd /d "%~dp0"
set "PYTHONPATH=%~dp0"
echo Installing OMJ dependencies ...
"%~dp0toolkit\\python.exe" -m pip install --disable-pip-version-check --no-warn-script-location --prefer-binary -r requirements.txt -i https://mirrors.aliyun.com/pypi/simple
if errorlevel 1 (
  echo.
  echo Dependency installation failed. Check network/proxy and retry.
  pause
  exit /b 1
)
echo.
echo Dependencies installed. You can start OmjHelper / start-omj.bat now.
pause
"""


def _info(message: str) -> None:
    print(f"[package] {message}")


def _git_files() -> list[str]:
    output = subprocess.check_output(["git", "-C", str(ROOT), "ls-files", "-z"])
    return [item.decode("utf-8") for item in output.split(b"\x00") if item]


def _copy_file(source: Path, target: Path) -> int:
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)
    return source.stat().st_size


def _copy_code() -> tuple[int, int]:
    count = 0
    total = 0
    for relative in _git_files():
        normalized = relative.replace("\\", "/")
        if normalized in EXCLUDE_FILES:
            continue
        if any(normalized.startswith(prefix) for prefix in EXCLUDE_PREFIXES):
            continue
        source = ROOT / relative
        if not source.is_file():
            continue
        total += _copy_file(source, STAGING / relative)
        count += 1
    return count, total


def _is_skipped_toolkit_file(relative: Path, name: str) -> bool:
    posix = relative.as_posix()
    if name.endswith(".pyc") or "/__pycache__/" in posix:
        return True
    if posix == "toolkit/.paddlex/official_models.zip":
        return True
    if "/.paddlex-repair-" in posix:
        return True
    return False


def _copy_toolkit() -> tuple[int, int]:
    count = 0
    total = 0
    toolkit = STAGING / "toolkit"
    site_packages_root = ROOT / "toolkit" / "Lib" / "site-packages"

    for dirpath, dirnames, filenames in os.walk(ROOT / "toolkit"):
        current = Path(dirpath)
        rel_dir = current.relative_to(ROOT)
        dirnames[:] = [
            d
            for d in dirnames
            if d != "__pycache__" and not d.startswith(".paddlex-repair-")
        ]
        # site-packages 顶层只保留 pip 工具链，其余依赖不入包；
        # 允许目录内部的子目录（如 pip/_vendor）继续完整复制。
        if current == site_packages_root:
            dirnames[:] = [
                d
                for d in dirnames
                if d.startswith(SITE_PACKAGES_ALLOW_PREFIXES)
            ]
            filenames = [
                f for f in filenames
                if f.startswith(SITE_PACKAGES_ALLOW_PREFIXES)
            ]

        for filename in filenames:
            source = current / filename
            relative = source.relative_to(ROOT)
            if _is_skipped_toolkit_file(relative, filename):
                continue
            target = STAGING / relative
            total += _copy_file(source, target)
            count += 1

    # 保留空的 site-packages，方便用户 pip 安装依赖。
    keep = toolkit / "Lib" / "site-packages" / ".keep"
    keep.parent.mkdir(parents=True, exist_ok=True)
    keep.write_text(
        "Third-party dependencies are installed by the user.\n", encoding="utf-8"
    )
    return count, total


def _check_required_runtime() -> list[str]:
    missing = []
    for relative in REQUIRED_RUNTIME:
        if not (STAGING / relative).exists():
            missing.append(relative)
    return missing


def _check_models() -> list[str]:
    issues = []
    official = STAGING / "toolkit" / ".paddlex" / "official_models"
    for model_dir in MODEL_DIRS:
        for filename in MODEL_FILES:
            path = official / model_dir / filename
            if not path.is_file():
                issues.append(f"missing:{model_dir}/{filename}")
                continue
            size = path.stat().st_size
            if size < MODEL_MIN_SIZE[filename]:
                issues.append(
                    f"truncated:{model_dir}/{filename}:{size}<"
                    f"{MODEL_MIN_SIZE[filename]}"
                )
    return issues


def _write_runtime_files() -> None:
    config_dir = STAGING / "config"
    config_dir.mkdir(parents=True, exist_ok=True)
    (config_dir / "deploy.yaml").write_text(DEPLOY_YAML, encoding="utf-8")
    (STAGING / "install-deps.bat").write_text(
        INSTALL_DEPS_BAT, encoding="ascii", newline="\r\n"
    )


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write_sha256_manifest(version: str, zip_path: Path) -> Path:
    manifest = DIST / f"OMJ-release-{version}.sha256"
    lines = [f"{_sha256(zip_path)}  {zip_path.name}"]
    for model_dir in MODEL_DIRS:
        for filename in MODEL_FILES:
            relative = Path("toolkit/.paddlex/official_models") / model_dir / filename
            lines.append(f"{_sha256(STAGING / relative)}  {relative.as_posix()}")
    manifest.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return manifest


def _make_zip(version: str) -> Path:
    zip_path = DIST / f"OMJ-release-{version}.zip"
    with zipfile.ZipFile(
        zip_path, "w", zipfile.ZIP_DEFLATED, allowZip64=True
    ) as archive:
        for path in sorted(STAGING.rglob("*")):
            if path.is_file():
                archive.write(path, path.relative_to(STAGING).as_posix())
    return zip_path


def _dir_size(path: Path) -> int:
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())


def main() -> int:
    if STAGING_PARENT.exists():
        shutil.rmtree(STAGING_PARENT)
    STAGING_PARENT.mkdir(parents=True)
    DIST.mkdir(parents=True, exist_ok=True)

    _info("复制代码...")
    code_count, code_size = _copy_code()
    _info(f"复制 toolkit 运行环境与模型...")
    toolkit_count, toolkit_size = _copy_toolkit()
    _write_runtime_files()

    missing = _check_required_runtime()
    if missing:
        print("运行环境缺少文件：", file=sys.stderr)
        for item in missing:
            print(f"  {item}", file=sys.stderr)
        return 1

    model_issues = _check_models()
    if model_issues:
        print("OCR 模型不完整：", file=sys.stderr)
        for item in model_issues:
            print(f"  {item}", file=sys.stderr)
        print("请先在 toolkit/.paddlex/official_models 放入完整模型。", file=sys.stderr)
        return 1

    version = datetime.now().strftime("%Y%m%d-%H%M%S")
    release_info = (
        f"version: {version}\n"
        f"built_at: {datetime.now().isoformat(timespec='seconds')}\n"
        f"commit: {subprocess.check_output(['git', '-C', str(ROOT), 'rev-parse', 'HEAD']).decode().strip()}\n"
        f"branch: {subprocess.check_output(['git', '-C', str(ROOT), 'rev-parse', '--abbrev-ref', 'HEAD']).decode().strip()}\n"
    )
    (STAGING / "RELEASE_INFO.txt").write_text(release_info, encoding="utf-8")

    _info(f"代码 {code_count} 个文件 / {code_size / 1048576:.1f} MB")
    _info(f"toolkit {toolkit_count} 个文件 / {toolkit_size / 1048576:.1f} MB")
    _info("压缩发布包（可能需要 1-2 分钟）...")
    zip_path = _make_zip(version)
    manifest = _write_sha256_manifest(version, zip_path)

    staged_size = _dir_size(STAGING)
    _info(f"解包目录: {STAGING} ({staged_size / 1048576:.1f} MB)")
    _info(f"发布包: {zip_path} ({zip_path.stat().st_size / 1048576:.1f} MB)")
    _info(f"校验清单: {manifest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
