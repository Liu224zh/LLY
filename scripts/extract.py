#!/usr/bin/env python3
"""通用解压缩脚本：三层降级策略，尽量覆盖常见压缩格式。

第 1 层  Python 标准库原生（离线可用）: zip(含 docx/epub/jar 等 zip 容器)、
         tar/tar.gz/tar.bz2/tar.xz、单文件 gz/bz2/xz
第 2 层  可选 Python 库（缺失时自动 pip 安装，需要网络）: 7z=py7zr, zst=zstandard, iso=pycdlib
第 3 层  系统命令兜底: bsdtar/libarchive(tar.exe)、7z/7za、Windows expand、cabextract、zstd

用法:
  python extract.py --archive <压缩包> [--output <目录>] [--list] [--password <密码>]
"""
import argparse
import bz2
import gzip
import importlib
import lzma
import os
import shutil
import subprocess
import sys
import tarfile
import zipfile

PIP_TIMEOUT = 240


class UnsupportedFormat(Exception):
    pass


# ---------------------------------------------------------------- 公共工具

def safe_join(root, arcname):
    """拒绝绝对路径与 .. 路径穿越。"""
    arcname = arcname.replace("\\", "/").lstrip("/")
    target = os.path.abspath(os.path.join(root, arcname))
    root_abs = os.path.abspath(root)
    if not (target == root_abs or target.startswith(root_abs + os.sep)):
        raise ValueError(f"压缩包内存在不安全路径，已阻止: {arcname}")
    return target


def fix_zip_name(info):
    """修复 zip 成员文件名的中文乱码（无 UTF-8 标志位时按 cp437→GBK 回转）。"""
    name = info.filename
    if info.flag_bits & 0x800:
        return name
    try:
        raw = name.encode("cp437")
    except UnicodeEncodeError:
        return name
    for enc in ("utf-8", "gbk", "big5"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return name


def ensure_module(import_name, pip_name):
    """导入可选库；缺失时尝试 pip 自动安装并重试一次。失败返回 None。"""
    try:
        return importlib.import_module(import_name)
    except ImportError:
        pass
    print(f"[INFO] 未安装 {pip_name}，尝试 pip 自动安装（需要网络）...")
    try:
        r = subprocess.run(
            [sys.executable, "-m", "pip", "install", "--disable-pip-version-check",
             "--quiet", pip_name],
            capture_output=True, text=True, timeout=PIP_TIMEOUT,
        )
        if r.returncode == 0:
            importlib.invalidate_caches()
            return importlib.import_module(import_name)
        print(f"[INFO] pip 安装失败: {(r.stderr or r.stdout).strip()[-200:]}")
    except Exception as exc:
        print(f"[INFO] pip 安装失败: {exc}")
    return None


def run_tool(cmd):
    return subprocess.run(cmd, capture_output=True, text=True)


def which_any(names):
    for n in names:
        p = shutil.which(n)
        if p:
            return p
    return None


def try_bsdtar(archive, output):
    """libarchive bsdtar（Windows 自带 tar.exe）支持读取 zip/tar/7z/rar/cab/iso/wim 等。"""
    if which_any(["tar", "bsdtar"]) is None:
        return False
    os.makedirs(output, exist_ok=True)
    r = run_tool(["tar", "-xf", archive, "-C", output])
    if r.returncode == 0:
        return True
    print(f"[INFO] tar 兜底失败: {(r.stderr or '').strip()[-200:]}")
    return False


# ---------------------------------------------------------------- 格式识别

EXT_MAP = [
    ((".tar.zst", ".tzst"), "tar_zst"),
    ((".tar.gz", ".tgz", ".tar.bz2", ".tbz2", ".tar.xz", ".txz"), "tar"),
    ((".tar",), "tar"),
    ((".zip", ".jar", ".apk", ".xapk", ".epub", ".docx", ".xlsx", ".pptx",
      ".odt", ".ods", ".odp", ".whl"), "zip"),
    ((".7z",), "7z"),
    ((".rar",), "rar"),
    ((".cab",), "cab"),
    ((".zst",), "zst"),
    ((".gz",), "gz"),
    ((".bz2",), "bz2"),
    ((".xz",), "xz"),
    ((".iso",), "iso"),
]


def detect_format(archive):
    """先按扩展名识别，识别不出再用魔数嗅探（防止后缀改名/无后缀）。"""
    name = os.path.basename(archive).lower()
    for exts, fmt in EXT_MAP:
        if any(name.endswith(e) for e in exts):
            return fmt
    return sniff_format(archive)


def sniff_format(path):
    with open(path, "rb") as f:
        head = f.read(268)
        f.seek(32769)
        iso_head = f.read(5)
    if head.startswith(b"PK\x03\x04") or head.startswith(b"PK\x05\x06"):
        return "zip"
    if head.startswith(b"Rar!\x1a\x07"):
        return "rar"
    if head.startswith(b"7z\xbc\xaf\x27\x1c"):
        return "7z"
    if head.startswith(b"MSCF"):
        return "cab"
    if head.startswith(b"\x1f\x8b"):
        return "gz"
    if head.startswith(b"BZh"):
        return "bz2"
    if head.startswith(b"\xfd7zXZ\x00"):
        return "xz"
    if head.startswith(b"\x28\xb5\x2f\xfd"):
        return "zst"
    if len(head) >= 262 and head[257:262] == b"ustar":
        return "tar"
    if iso_head == b"CD001":
        return "iso"
    return None


# ---------------------------------------------------------------- 标准库处理器

def list_zip(archive):
    with zipfile.ZipFile(archive) as zf:
        for info in zf.infolist():
            tag = "[dir ]" if info.is_dir() else f"[{info.file_size:>10} B]"
            print(f"  {tag} {fix_zip_name(info)}")


def extract_zip(archive, output, password=None):
    os.makedirs(output, exist_ok=True)
    count = 0
    pwd = password.encode() if password else None
    with zipfile.ZipFile(archive) as zf:
        for info in zf.infolist():
            name = fix_zip_name(info)
            target = safe_join(output, name)
            if info.is_dir() or name.endswith("/"):
                os.makedirs(target, exist_ok=True)
                continue
            os.makedirs(os.path.dirname(target), exist_ok=True)
            try:
                with zf.open(info, pwd=pwd) as src, open(target, "wb") as dst:
                    dst.write(src.read())
            except RuntimeError as exc:
                if "password" in str(exc).lower() or "encrypted" in str(exc).lower():
                    raise UnsupportedFormat(
                        "该 zip 已加密（仅支持传统 ZipCrypto；AES 加密请先在别处解密）") from exc
                raise
            count += 1
    return count


def list_tar(archive):
    with tarfile.open(archive) as tf:
        for m in tf:
            tag = "[dir ]" if m.isdir() else f"[{m.size:>10} B]"
            print(f"  {tag} {m.name}")


def extract_tar(archive, output, password=None):
    os.makedirs(output, exist_ok=True)
    with tarfile.open(archive) as tf:
        for m in tf.getmembers():
            safe_join(output, m.name)
        tf.extractall(output)
        count = sum(1 for m in tf.getmembers() if m.isfile())
    return count


SINGLE_OPENERS = {"gz": gzip.open, "bz2": bz2.open, "xz": lzma.open}


def is_tar_bytes(path):
    """检查解压出来的文件是否内嵌 tar（处理后缀误命名的 tar.gz 等）。"""
    try:
        with open(path, "rb") as f:
            f.seek(257)
            return f.read(5) == b"ustar"
    except OSError:
        return False


def extract_single(archive, output, opener):
    """单文件流压缩（.gz/.bz2/.xz）：还原为去掉后缀的原文件；若内容是 tar 则继续解包。"""
    os.makedirs(output, exist_ok=True)
    base = os.path.basename(archive)
    for ext in (".gz", ".bz2", ".xz"):
        if base.lower().endswith(ext):
            base = base[: -len(ext)]
            break
    target = safe_join(output, base)
    with opener(archive) as src, open(target, "wb") as dst:
        shutil.copyfileobj(src, dst)
    if base.lower().endswith(".tar") or is_tar_bytes(target):
        n = extract_tar(target, output)
        os.remove(target)
        return n
    return 1


# ---------------------------------------------------------------- 可选库 / 命令处理器

def via_py7zr(archive, output, password, do_list=False):
    py7zr = ensure_module("py7zr", "py7zr")
    if py7zr is None:
        return None
    try:
        with py7zr.SevenZipFile(archive, password=password or None) as z:
            if do_list:
                for f in z.list():
                    tag = "[dir ]" if f.is_directory else f"[{f.uncompressed:>10} B]"
                    print(f"  {tag} {f.filename}")
                return True
            z.extractall(output)
            return sum(1 for f in z.list() if not f.is_directory)
    except py7zr.exceptions.PasswordRequired:
        raise UnsupportedFormat("该 7z 已加密，请用 --password 提供密码") from None


def via_zstd(archive, output, do_list=False):
    if do_list:
        return None
    zstandard = ensure_module("zstandard", "zstandard")
    if zstandard is None:
        return None
    os.makedirs(output, exist_ok=True)
    base = os.path.basename(archive)
    for ext in (".zst",):
        if base.lower().endswith(ext):
            base = base[: -len(ext)]
            break
    target = safe_join(output, base)
    dctx = zstandard.ZstdDecompressor()
    with open(archive, "rb") as src, open(target, "wb") as dst:
        dctx.copy_stream(src, dst)
    if is_tar_bytes(target):
        n = extract_tar(target, output)
        os.remove(target)
        return n
    return 1


def via_tar_zst(archive, output, do_list=False):
    """tar.zst：先用 zstandard 还原为 tar，再走 tarfile。"""
    if do_list:
        return None
    zstandard = ensure_module("zstandard", "zstandard")
    if zstandard is None:
        return None
    os.makedirs(output, exist_ok=True)
    tmp_tar = os.path.join(output, os.path.basename(archive) + ".tmp.tar")
    dctx = zstandard.ZstdDecompressor()
    with open(archive, "rb") as src, open(tmp_tar, "wb") as dst:
        dctx.copy_stream(src, dst)
    try:
        count = extract_tar(tmp_tar, output)
    finally:
        os.remove(tmp_tar)
    return count


def via_pycdlib(archive, output, do_list=False):
    pycdlib = ensure_module("pycdlib", "pycdlib")
    if pycdlib is None:
        return None
    iso = pycdlib.PyCdlib()
    iso.open(archive)
    count = 0
    os.makedirs(output, exist_ok=True)
    try:
        for dirpath, dirlist, filelist in iso.walk(iso_path="/"):
            for d in dirlist:
                os.makedirs(safe_join(output, (dirpath + "/" + d).lstrip("/")), exist_ok=True)
            for fname in filelist:
                rel = (dirpath + "/" + fname).lstrip("/")
                target = safe_join(output, rel)
                os.makedirs(os.path.dirname(target), exist_ok=True)
                iso.extract_file(rel, target)
                count += 1
                if do_list:
                    print(f"  {rel}")
    finally:
        iso.close()
    return count if do_list else count


def via_expand_cab(archive, output):
    """Windows 自带 expand.exe 提取 cab。"""
    if which_any(["expand"]) is None:
        return False
    os.makedirs(output, exist_ok=True)
    r = run_tool(["expand", archive, "-F:*", output])
    return r.returncode == 0


def via_7z_cmd(archive, output):
    exe = which_any(["7z", "7za", "7za.exe"])
    if exe is None:
        return False
    os.makedirs(output, exist_ok=True)
    r = run_tool([exe, "x", "-y", f"-o{output}", archive])
    return r.returncode == 0


def via_zstd_cmd(archive, output):
    exe = which_any(["zstd"])
    if exe is None:
        return False
    os.makedirs(output, exist_ok=True)
    r = run_tool([exe, "-d", "-f", archive, "-o",
                  os.path.join(output, os.path.basename(archive)[:-4])])
    return r.returncode == 0


# ---------------------------------------------------------------- 分发

def layered_error(fmt, archive):
    raise UnsupportedFormat(
        f"无法解压 {os.path.basename(archive)}（{fmt}）：可选库自动安装失败（沙箱可能无网络），"
        f"且系统也没有可用的兜底工具（tar/7z）。请让用户改用 zip/tar.gz 格式。"
    )


def do_extract(fmt, archive, output, password):
    # 1) 标准库
    if fmt == "zip":
        return extract_zip(archive, output, password)
    if fmt in ("tar",):
        return extract_tar(archive, output, password)
    if fmt in SINGLE_OPENERS:
        return extract_single(archive, output, SINGLE_OPENERS[fmt])
    # 2) 可选库，3) 命令兜底
    if fmt == "7z":
        r = via_py7zr(archive, output, password)
        if r is not None:
            return r
        if try_bsdtar(archive, output) or via_7z_cmd(archive, output):
            return -1  # 数量未知
        layered_error(fmt, archive)
    if fmt == "rar":
        if try_bsdtar(archive, output) or via_7z_cmd(archive, output):
            return -1
        rarfile = ensure_module("rarfile", "rarfile")
        if rarfile is not None:
            try:
                os.makedirs(output, exist_ok=True)
                with rarfile.RarFile(archive, pwd=password or None) as rf:
                    rf.extractall(output)
                    return sum(1 for i in rf.infolist() if not i.is_dir())
            except Exception as exc:
                print(f"[INFO] rarfile 后端不可用（需要 unrar/unar/bsdtar 工具）: {exc}")
        layered_error(fmt, archive)
    if fmt == "cab":
        if try_bsdtar(archive, output) or via_expand_cab(archive, output) or via_7z_cmd(archive, output):
            return -1
        layered_error(fmt, archive)
    if fmt == "iso":
        if try_bsdtar(archive, output) or via_7z_cmd(archive, output):
            return -1
        r = via_pycdlib(archive, output)
        if r is not None:
            return r
        layered_error(fmt, archive)
    if fmt == "zst":
        r = via_zstd(archive, output)
        if r is not None:
            return r
        if via_zstd_cmd(archive, output) or try_bsdtar(archive, output) or via_7z_cmd(archive, output):
            return -1
        layered_error(fmt, archive)
    if fmt == "tar_zst":
        r = via_tar_zst(archive, output)
        if r is not None:
            return r
        if try_bsdtar(archive, output) or via_7z_cmd(archive, output):
            return -1
        layered_error(fmt, archive)
    raise UnsupportedFormat(f"未知格式: {fmt}")


def do_list(fmt, archive):
    if fmt == "zip":
        list_zip(archive)
        return
    if fmt == "tar":
        list_tar(archive)
        return
    if fmt == "7z":
        if via_py7zr(archive, None, None, do_list=True) is not None:
            return
        print("[INFO] 当前环境无法预览 7z 内容（未安装 py7zr 且无法自动安装）")
        return
    print(f"[INFO] {fmt} 格式暂不支持内容预览，可直接解压。")


def main():
    parser = argparse.ArgumentParser(description="通用解压工具（zip/tar/7z/rar/cab/iso/zst/gz/bz2/xz）")
    parser.add_argument("--archive", required=True, help="压缩包路径")
    parser.add_argument("--output", help="解压目标目录，默认为压缩包同目录下同名文件夹")
    parser.add_argument("--list", action="store_true", help="只列出内容，不解压")
    parser.add_argument("--password", help="加密压缩包密码（zip/7z/rar）")
    args = parser.parse_args()

    archive = os.path.abspath(args.archive)
    if not os.path.isfile(archive):
        print(f"[ERROR] 找不到压缩包: {archive}", file=sys.stderr)
        sys.exit(1)
    fmt = detect_format(archive)
    if fmt is None:
        print("[ERROR] 无法识别的格式（扩展名与魔数均未命中）。", file=sys.stderr)
        sys.exit(1)

    if args.list:
        do_list(fmt, archive)
        return

    output = os.path.abspath(args.output) if args.output else os.path.splitext(archive)[0]
    try:
        count = do_extract(fmt, archive, output, args.password)
    except UnsupportedFormat as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        sys.exit(1)
    if count == -1:
        print(f"[OK] 已解压（借助系统工具）到: {output}")
    else:
        print(f"[OK] 已解压 {count} 个文件到: {output}")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        sys.exit(1)
