#!/usr/bin/env python3
"""压缩文件/目录为压缩包。

用法:
  python compress.py --source <路径> [路径2 ...] [--output <压缩包路径>] [--format zip|tar|tar.gz|tar.bz2|tar.xz|7z]

zip/tar 系列使用标准库；7z 需要可选库 py7zr（缺失时自动 pip 安装，需网络）。
"""
import argparse
import os
import sys
import tarfile
import zipfile

FORMATS = {
    "zip": ".zip",
    "tar": ".tar",
    "tar.gz": ".tar.gz",
    "tar.bz2": ".tar.bz2",
    "tar.xz": ".tar.xz",
    "7z": ".7z",
}


def collect(source, base_dir):
    """收集待压缩文件，返回 (绝对路径, 归档内相对名) 列表。"""
    source = os.path.abspath(source)
    if os.path.isfile(source):
        return [(source, os.path.basename(source))], None
    if not os.path.isdir(source):
        raise FileNotFoundError(f"路径不存在: {source}")
    parent = os.path.dirname(source) or base_dir
    pairs = []
    for root, dirs, files in os.walk(source):
        dirs.sort()
        for name in sorted(files):
            full = os.path.join(root, name)
            arcname = os.path.relpath(full, parent)
            pairs.append((full, arcname.replace(os.sep, "/")))
    if not pairs:
        # 目录为空也保留目录结构
        pairs.append((source, os.path.basename(source) + "/"))
    return pairs, parent


def write_zip(output, entries):
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as zf:
        for full, arcname in entries:
            if arcname.endswith("/"):
                continue
            zf.write(full, arcname)


def write_tar(output, entries, mode):
    with tarfile.open(output, mode) as tf:
        for full, arcname in entries:
            tf.add(full, arcname=arcname)


def write_7z(output, entries):
    import importlib
    import subprocess
    py7zr = None
    try:
        py7zr = importlib.import_module("py7zr")
    except ImportError:
        print("[INFO] 未安装 py7zr，尝试 pip 自动安装（需要网络）...")
        r = subprocess.run(
            [sys.executable, "-m", "pip", "install", "--disable-pip-version-check",
             "--quiet", "py7zr"], capture_output=True, text=True, timeout=240)
        if r.returncode == 0:
            importlib.invalidate_caches()
            try:
                py7zr = importlib.import_module("py7zr")
            except ImportError:
                pass
    if py7zr is None:
        raise RuntimeError(
            "无法创建 7z：py7zr 自动安装失败（沙箱可能无网络）。请改用 zip 或 tar.gz 格式。")
    filters = [{"id": py7zr.FILTER_LZMA2, "preset": 7 | py7zr.PRESET_EXTREME}]
    with py7zr.SevenZipFile(output, "w", filters=filters) as z:
        for full, arcname in entries:
            if arcname.endswith("/"):
                z.writeall(full, arcname)  # 保留空目录
            else:
                z.write(full, arcname)


def main():
    parser = argparse.ArgumentParser(description="压缩文件或目录")
    parser.add_argument("--source", nargs="+", required=True, help="要压缩的文件/目录（可多个）")
    parser.add_argument("--output", help="输出压缩包路径")
    parser.add_argument("--format", default="zip", choices=FORMATS.keys(), help="压缩格式，默认 zip")
    args = parser.parse_args()

    ext = FORMATS[args.format]
    output = args.output
    if not output:
        first = os.path.abspath(args.source[0])
        stem = os.path.basename(first.rstrip("/\\"))
        output = os.path.join(os.path.dirname(first), stem + ext)
    output = os.path.abspath(output)
    out_parent = os.path.dirname(output)
    if out_parent and not os.path.isdir(out_parent):
        os.makedirs(out_parent, exist_ok=True)

    entries = []
    seen = set()
    for src in args.source:
        pairs, _ = collect(src, out_parent)
        for full, arcname in pairs:
            if arcname not in seen:
                seen.add(arcname)
                entries.append((full, arcname))

    if args.format == "zip":
        write_zip(output, entries)
    elif args.format == "7z":
        write_7z(output, entries)
    else:
        tar_modes = {
            "tar": "w",
            "tar.gz": "w:gz",
            "tar.bz2": "w:bz2",
            "tar.xz": "w:xz",
        }
        write_tar(output, entries, tar_modes[args.format])

    size = os.path.getsize(output)
    print(f"[OK] 已创建压缩包: {output} ({size / 1024:.1f} KB, {len(entries)} 个条目, 格式 {args.format})")
    for _, arcname in entries[:20]:
        print(f"  - {arcname}")
    if len(entries) > 20:
        print(f"  ... 以及另外 {len(entries) - 20} 个条目")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        sys.exit(1)
