"""可选中文向量检索。显式安装，服务本身不下载模型；--check 只用虚构资料离线验收。"""
from __future__ import annotations

import argparse
import asyncio
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from anzhuo.config import DATA_DIR
from anzhuo.memory_vectors import VectorIndex, location, python_path, version_key
from anzhuo.memory_vector_worker import FILES, REVISION, verify

BASE = f"https://huggingface.co/Xenova/bge-small-zh-v1.5/resolve/{REVISION}"
DEPENDENCIES = ("numpy==2.5.5", "onnxruntime==1.32.0", "tokenizers==0.22.1")


def install(root: Path):
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    for name in FILES:
        try:
            verify(root / name)
            continue
        except (FileNotFoundError, ValueError):
            pass
        url = BASE + ("/onnx/" if name.endswith(".onnx") else "/") + name
        with tempfile.TemporaryDirectory(dir=root) as folder:
            tmp = Path(folder) / name
            subprocess.run(["curl", "-fsSL", "--proto", "=https", "--retry", "2",
                            "--connect-timeout", "15", "--max-time", "180", "-o", str(tmp), url], check=True)
            verify(tmp)
            tmp.replace(root / name)
    if not python_path(root).is_file():
        subprocess.run(["uv", "venv", "--python", sys.executable, str(root / "runtime")], check=True)
    subprocess.run(["uv", "pip", "install", "--python", str(python_path(root)),
                    "--only-binary", ":all:", *DEPENDENCIES], check=True)


async def check(root: Path):
    for name in FILES:
        verify(root / name)
    if not python_path(root).is_file():
        raise SystemExit("尚未安装本机向量运行环境")
    rows = [{"id": i, "owner": "example", "project": "", "kind": "fact", "distilled": 1, "text": text}
            for i, text in enumerate(("早餐喜欢用烤箱烘焙面包。", "业余时间常在泳池练习自由泳。", "飞行器着陆前放下起落架。"))]
    service = VectorIndex(root, lambda: {version_key(r): r["text"] for r in rows})
    try:
        await asyncio.wait_for(service.ready.wait(), 30)
        scores = await asyncio.to_thread(service.search, "早上吃什么？", rows, explicit=True)
        if not scores or scores[0][0] != 0 or len(scores) != len(rows):
            raise SystemExit("向量召回验收失败")
    finally:
        await service.close()


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--check", action="store_true", help="只做本机离线检查")
    group.add_argument("--disable", action="store_true", help="下次启动时只用关键词检索，保留模型和记忆")
    args = parser.parse_args()
    root = location(DATA_DIR)
    marker = root / "enabled"
    if args.disable:
        marker.unlink(missing_ok=True)
        print("下次启动将停用向量检索")
        return
    if not args.check:
        install(root)
    asyncio.run(check(root))
    if not args.check:
        marker.touch(mode=0o600)
    print("本机向量模型校验和检索通过。", "启动时启用" if marker.is_file() else "未启用")


if __name__ == "__main__":
    main()
