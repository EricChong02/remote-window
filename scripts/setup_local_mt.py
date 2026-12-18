"""Apple Silicon 上安装或离线验收可选的中韩翻译模型。模型文件不进仓库。"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import os
from pathlib import Path
import platform
import subprocess
import tarfile
import tempfile

from anzhuo.config import DATA_DIR
from anzhuo.local_mt import BINARY, MODEL, LocalMT

ROOT = DATA_DIR / "vendor" / "translation"
REV = "265b2e615a7dc9b06c435dc878829ad99a512ba2"
HF = f"https://huggingface.co/tencent/HY-MT1.5-1.8B-GGUF/resolve/{REV}"
MODEL_SHA = "6789b06d0902f2f5312c0e1703d56ccbddfcfb6c653d22519b7c720f7db9a98e"
RELEASE = "https://github.com/ggml-org/llama.cpp/releases/download/b13332/llama-b13332-bin-macos-arm64.tar.gz"
RELEASE_SHA = "566feba8cb9ff2acc12f8120766843767ed6cfbe34424d9f141f2ca9778e60dd"


def verify(path: Path, expected: str):
    with path.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != expected:
            raise SystemExit(f"{path.name} 校验未通过，未启用")


def fetch(url: str, dest: Path, sha: str = ""):
    part = dest.with_suffix(dest.suffix + ".part")
    subprocess.run(["curl", "-fLS", "--proto", "=https", "--retry", "3", "--connect-timeout", "15",
                    "-C", "-", "-o", str(part), url], check=True)
    if sha:
        verify(part, sha)
    part.replace(dest)


def install():
    os.umask(0o077)
    ROOT.mkdir(parents=True, exist_ok=True, mode=0o700)
    if not (ROOT / BINARY).exists():
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            archive = Path(tmp) / "llama.tar.gz"
            fetch(RELEASE, archive, RELEASE_SHA)
            with tarfile.open(archive) as package:
                package.extractall(tmp, filter="data")
            binary = Path(BINARY)
            (Path(tmp) / binary.parent).rename(ROOT / binary.parent)
    if not (ROOT / "HY-License.txt").exists():
        fetch(f"{HF}/License.txt", ROOT / "HY-License.txt")
    if not (ROOT / MODEL).exists():
        fetch(f"{HF}/{MODEL}", ROOT / MODEL, MODEL_SHA)


async def check():
    service = LocalMT(ROOT)
    if not service.ready:
        raise SystemExit("本地模型或运行程序缺失")
    verify(ROOT / MODEL, MODEL_SHA)
    try:
        result = await service.translate("将以下文本翻译为韩语，注意只需要输出翻译后的结果，不要额外解释：\n\n你好。", 32, 25)
        if not result or "안녕" not in result:
            raise SystemExit("韩语翻译未通过")
        result = await service.translate("将以下文本翻译为简体中文，注意只需要输出翻译后的结果，不要额外解释：\n\n안녕하세요.", 32, 10)
        if not result or not ("你好" in result or "您好" in result):
            raise SystemExit("中文翻译未通过")
    finally:
        await service.close()
    print("本机模型完整性和双向翻译通过")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="只做本机验收，不下载")
    args = parser.parse_args()
    if not args.check:
        if (platform.system(), platform.machine()) != ("Darwin", "arm64"):
            raise SystemExit("安装脚本仅用于 Apple Silicon Mac")
        install()
    asyncio.run(check())
