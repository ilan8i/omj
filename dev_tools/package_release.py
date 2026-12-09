# This Python file uses the following encoding: utf-8
"""构建“一键下载”引导包（不含应用代码）。

包内只保留：
    toolkit/            基础运行环境（Python + Git + pip 工具链 + OCR 模型）
    deploy/             部署脚本
    config/             配置模板
    omj-install.bat     一键下载入口
    omj-install.ps1     一键下载入口

用户拿到后运行 omj-install.bat/ps1 下载最新代码并安装依赖；本包不包含
module/tasks/server.py 等应用代码，也不包含第三方 Python 依赖。

关键前提：toolkit/.omj_runtime 必须随包提供，且版本号与 omj-install.ps1 中的
$PyVersion 一致，否则一键下载会判定运行环境无效并删除整个 toolkit（含模型）。

输出：
    dist/release/OMJ/...
    dist/OMJ-bootstrap-<version>.zip
    dist/OMJ-bootstrap-<version>.sha256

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

BUILD_DIRS = ("toolkit", "deploy", "config")
BUILD_FILES = ("omj-install.bat", "omj-install.ps1")

# site-packages 中只保留 pip 工具链，其余第三方依赖由一键下载安装。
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
    "toolkit/.omj_runtime",
    "toolkit/Git/mingw64/bin/git.exe",
)


def _info(message: str) -> None:
    print(f"[package] {message}")


def _copy_file(source: Path, target: Path) -> int:
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)
    return source.stat().st_size


def _git_files() -> list[str]:
    output = subprocess.check_output(["git", "-C", str(ROOT), "ls-files", "-z"])
    return [item.decode("utf-8") for item in output.split(b"\x00") if item]


def _copy_tracked(prefixes: tuple[str, ...]) -> tuple[int, int, set[str]]:
    """复制 git 跟踪的指定前缀文件，避免带入用户数据。"""
    count = 0
    total = 0
    copied: set[str] = set()
    for relative in _git_files():
        normalized = relative.replace("\\", "/")
        if not any(
            normalized == prefix or normalized.startswith(prefix + "/")
            for prefix in prefixes
        ):
            continue
        source = ROOT / relative
        if not source.is_file():
            continue
        if "__pycache__" in normalized or normalized.endswith(".pyc"):
            continue
        total += _copy_file(source, STAGING / relative)
        count += 1
        copied.add(normalized)
    return count, total, copied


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
    site_packages_root = ROOT / "toolkit" / "Lib" / "site-packages"

    for dirpath, dirnames, filenames in os.walk(ROOT / "toolkit"):
        current = Path(dirpath)
        dirnames[:] = [
            d
            for d in dirnames
            if d != "__pycache__" and not d.startswith(".paddlex-repair-")
        ]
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
            total += _copy_file(source, STAGING / relative)
            count += 1

    keep = STAGING / "toolkit" / "Lib" / "site-packages" / ".keep"
    keep.parent.mkdir(parents=True, exist_ok=True)
    keep.write_text(
        "Third-party dependencies are installed by omj-install.\n",
        encoding="utf-8",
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


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write_sha256_manifest(version: str, zip_path: Path) -> Path:
    manifest = DIST / f"OMJ-bootstrap-{version}.sha256"
    lines = [f"{_sha256(zip_path)}  {zip_path.name}"]
    for model_dir in MODEL_DIRS:
        for filename in MODEL_FILES:
            relative = Path("toolkit/.paddlex/official_models") / model_dir / filename
            lines.append(f"{_sha256(STAGING / relative)}  {relative.as_posix()}")
    manifest.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return manifest


def _make_zip(version: str) -> Path:
    zip_path = DIST / f"OMJ-bootstrap-{version}.zip"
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

    _info("复制 toolkit 运行环境与模型...")
    toolkit_count, toolkit_size = _copy_toolkit()

    _info("复制 deploy/config 与一键下载入口...")
    tracked_count, tracked_size, copied = _copy_tracked(BUILD_DIRS)
    for filename in BUILD_FILES:
        source = ROOT / filename
        if source.is_file():
            tracked_size += _copy_file(source, STAGING / filename)
            tracked_count += 1

    missing = _check_required_runtime()
    if missing:
        print("运行环境缺少文件：", file=sys.stderr)
        for item in missing:
            print(f"  {item}", file=sys.stderr)
        return 1

    marker = (STAGING / "toolkit" / ".omj_runtime").read_text(
        encoding="utf-8"
    ).strip()
    if not marker:
        print("toolkit/.omj_runtime 为空，一键下载会删除运行环境。", file=sys.stderr)
        return 1

    model_issues = _check_models()
    if model_issues:
        print("OCR 模型不完整：", file=sys.stderr)
        for item in model_issues:
            print(f"  {item}", file=sys.stderr)
        print("请先在 toolkit/.paddlex/official_models 放入完整模型。", file=sys.stderr)
        return 1

    version = datetime.now().strftime("%Y%m%d-%H%M%S")
    _info(f"toolkit {toolkit_count} 个文件 / {toolkit_size / 1048576:.1f} MB")
    _info(f"deploy/config/脚本 {tracked_count} 个文件 / {tracked_size / 1048576:.1f} MB")
    _info(f"运行环境标记: {marker}")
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
