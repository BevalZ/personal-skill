#!/usr/bin/env python3
"""Filtered workspace archives. Python 3.9+ and Git for Git working trees."""
import argparse
import gzip
import hashlib
import json
import os
import stat
import subprocess
import sys
import tarfile
import tempfile
import zlib
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

sys.dont_write_bytecode = True
from inventory import Inventory, mount_points, signature


def project_root(value):
    raw = Path(value).expanduser()
    if raw.is_symlink() or getattr(raw, "is_junction", lambda: False)():
        raise ValueError("请直接指定真实项目目录")
    root = raw.resolve(strict=True)
    home = Path.home().resolve()
    codex = Path(os.getenv("CODEX_HOME") or home / ".codex").expanduser().resolve()
    reserved = {home, home / ".agents", home / ".agents/skills", codex, codex / "skills",
                Path(tempfile.gettempdir()).resolve(), Path(sys.base_prefix).resolve()}
    if (not root.is_dir() or len(root.parts) < 3 or ".git" in root.parts or
            root in reserved or root in home.parents or
            root.is_mount() or str(root) in mount_points()):
        raise ValueError(f"请指定单个项目，拒绝系统目录、家目录或挂载根: {root}")
    return root


def outside(root, path):
    path = Path(path).expanduser()
    if path.is_symlink():
        raise ValueError("归档路径不能是符号链接")
    path = path.resolve(strict=True)
    if path == root or root in path.parents:
        raise ValueError("归档必须位于项目目录之外")
    return path


def digest(f):
    h = hashlib.sha256()
    for chunk in iter(lambda: f.read(1024 * 1024), b""):
        h.update(chunk)
    return h.hexdigest()


def checked(tree, p):
    path = tree.root / p
    if signature(path.lstat()) != signature(tree.entries[p]):
        raise ValueError(f"现场已变化，请重新规划: {p}")
    return path


@contextmanager
def source(tree, p):
    path = checked(tree, p)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(path, flags), "rb") as f:
        if signature(os.fstat(f.fileno())) != signature(tree.entries[p]):
            raise ValueError(f"读取前文件发生变化: {p}")
        yield f
    checked(tree, p)


def members(tree):
    for p, s in tree.entries.items():
        if p in tree.excluded:
            continue
        path = checked(tree, p)
        info = tarfile.TarInfo((Path(tree.root.name) / p).as_posix())
        info.mode = stat.S_IMODE(s.st_mode)
        info.mtime = s.st_mtime
        info.uid, info.gid = s.st_uid, s.st_gid
        if stat.S_ISDIR(s.st_mode):
            info.type = tarfile.DIRTYPE
        elif stat.S_ISLNK(s.st_mode):
            info.type = tarfile.SYMTYPE
            info.linkname = os.readlink(path)
        else:
            # Store hard-linked files independently for portable extraction.
            info.size = s.st_size
        yield p, info


def write_archive(tree, output):
    with tarfile.open(fileobj=output, mode="w:gz", format=tarfile.PAX_FORMAT, compresslevel=6) as tar:
        for p, info in members(tree):
            if info.isreg():
                with source(tree, p) as f:
                    tar.addfile(info, f)
            else:
                tar.addfile(info)
    output.flush()
    os.fsync(output.fileno())


def attributes(info):
    return (info.name, info.type, info.mode, info.linkname, info.size)


def verify(tree, path):
    """Re-read the entire compressed archive without extracting into the workspace."""
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError("归档必须是常规文件")
    with path.open("rb") as archive:
        before = signature(os.fstat(archive.fileno()))
        sha = digest(archive)
        archive.seek(0)
        with gzip.GzipFile(fileobj=archive) as stream, tarfile.open(fileobj=stream, mode="r|") as tar:
            for p, expected in members(tree):
                member = tar.next()
                if member is None or attributes(member) != attributes(expected):
                    raise ValueError(f"归档清单与现场不符: {p}")
                if member.isreg():
                    with source(tree, p) as local:
                        if digest(tar.extractfile(member)) != digest(local):
                            raise ValueError(f"归档内容与现场不符: {p}")
            if tar.next() is not None:
                raise ValueError("归档含额外条目")
            while stream.read(1024 * 1024):  # Also validate gzip CRC and end marker.
                pass
        if before != signature(path.lstat()):
            raise ValueError("校验期间归档发生变化")
    receipt = hashlib.sha256((tree.digest() + sha).encode()).hexdigest()
    return dict(archive=str(path), archive_bytes=before[3], sha256=sha, receipt=receipt)


def unchanged(args, tree):
    fresh = Inventory(tree.root, args.keep, args.artifact)
    if fresh.digest() != tree.digest():
        raise ValueError("项目在归档或校验时发生变化，保留原目录，请停止写入后重新打包")


def sync_parent(path):
    if hasattr(os, "O_DIRECTORY"):
        fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def pack(args, tree):
    directory = outside(tree.root, args.out_dir or tree.root.parent)
    now = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    fd, name = tempfile.mkstemp(prefix=f"{tree.root.name}-{now}-", suffix=".tar.gz", dir=directory)
    path = Path(name)
    created = os.fstat(fd)
    try:
        with os.fdopen(fd, "wb") as output:
            write_archive(tree, output)
        sync_parent(path)
        result = verify(tree, path)
        unchanged(args, tree)
        return result
    except BaseException:
        if os.path.lexists(path) and os.path.samestat(created, path.lstat()):
            path.unlink()
        raise


def erase(tree, remove_all):
    """Delete only inventoried entries, bottom up. Never recursively delete unknown paths."""
    if os.unlink not in os.supports_dir_fd or os.open not in os.supports_dir_fd or not hasattr(os, "O_NOFOLLOW"):
        raise ValueError("清理和删除需要支持 dir_fd、O_NOFOLLOW 的系统，请使用 Linux、macOS 或 WSL")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    root = tree.root
    os.chdir(root.parent)
    planned = tree.entries if remove_all else tree.excluded
    # Check every affected parent before the first unlink, including the
    # directory containing the project when removing the root itself.
    for directory in {(root / p).parent for p in planned}:
        if not os.access(directory, os.W_OK | os.X_OK):
            raise ValueError(f"缺少目录写入权限，未开始删除: {directory}")
    mounts = mount_points()
    if any(m == str(root) or m.startswith(str(root) + os.sep) for m in mounts):
        raise ValueError("检测到挂载点，已停止")
    children = {}
    for p in tree.entries:
        if p.parts:
            children.setdefault(p.parent, []).append(p)
    unlinked = set()

    def visit(parent_fd, p, name):
        expected = tree.entries[p]
        actual = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
        key = (actual.st_dev, actual.st_ino)
        # Removing a sibling hard link changes ctime and link count.
        fields = 5 if key in unlinked else 7
        if signature(expected)[:fields] != signature(actual)[:fields]:
            raise ValueError(f"删除期间现场改变，已停止: {p}")
        selected = remove_all or p in tree.excluded
        if stat.S_ISDIR(expected.st_mode):
            fd = os.open(name, flags, dir_fd=parent_fd)
            try:
                if signature(os.fstat(fd)) != signature(expected):
                    raise ValueError(f"删除期间目录改变，已停止: {p}")
                for child in children.get(p, ()):
                    visit(fd, child, child.name)
            finally:
                os.close(fd)
            if selected:
                os.rmdir(name, dir_fd=parent_fd)
        elif selected:
            os.unlink(name, dir_fd=parent_fd)
            if actual.st_nlink > 1:
                unlinked.add(key)

    parent_fd = os.open(root.parent, flags)
    try:
        visit(parent_fd, Path(), root.name)
    finally:
        os.close(parent_fd)


def run(args):
    root = project_root(args.root)
    if args.command == "remove" and args.confirm != str(root):
        raise ValueError("删除整个项目需要 --confirm 精确匹配真实绝对路径")
    tree = Inventory(root, args.keep, args.artifact)
    result = tree.report(args.details)
    if args.plan is not None and args.plan != result["plan"]:
        raise ValueError("清单已变化，请再次预览")
    if args.command == "plan":
        return result
    if args.command == "pack":
        return {**result, **pack(args, tree), "action": "packed"}
    if args.command == "remove" and tree.blockers:
        raise ValueError("项目存在共享或活动的 Git 元数据，保留原目录: " + ", ".join(tree.blockers))
    path = outside(root, args.archive)
    before = signature(path.lstat())
    proof = verify(tree, path)
    if args.command == "verify":
        proof.pop("receipt")
        return {**result, **proof, "action": "verified"}
    if proof["receipt"] != args.receipt:
        raise ValueError("归档或清理范围与打包回执不符，请重新预览、打包")
    unchanged(args, tree)
    if signature(path.lstat()) != before:
        raise ValueError("归档已改变，停止删除")
    erase(tree, args.command == "remove")
    return {**result, **proof, "action": "removed" if args.command == "remove" else "cleaned"}


def arguments():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    commands = parser.add_subparsers(dest="command", required=True)
    for cmd, help_text in (("plan", "只读预览"), ("pack", "生成并逐项校验精简归档"),
                           ("verify", "重新对比归档与工作区"), ("clean", "只删除已排除的产物"),
                           ("remove", "校验后删除整个原项目")):
        sub = commands.add_parser(cmd, help=help_text, allow_abbrev=False)
        sub.add_argument("--root", default=".", help="目标项目根目录，默认当前目录")
        sub.add_argument("--keep", action="append", default=[], metavar="REL", help="保留指定相对路径，可重复")
        sub.add_argument("--artifact", action="append", default=[], metavar="REL", help="经核实的额外构建产物，可重复")
        sub.add_argument("--details", action="store_true", help="列出所有排除项和待核实路径")
        sub.set_defaults(plan=None)
        if cmd == "pack":
            sub.add_argument("--plan", help="预览的 plan 值，清单改变时停止")
            sub.add_argument("--out-dir", help="已存在的外部目录，默认项目的父目录")
        elif cmd != "plan":
            sub.add_argument("--archive", required=True, help="pack 输出的 .tar.gz 路径")
            if cmd != "verify":
                sub.add_argument("--receipt", required=True, help="同一次 pack 输出的 receipt")
            if cmd == "remove":
                sub.add_argument("--confirm", required=True, help="已获明确删除授权的项目绝对路径")
    return parser.parse_args()


if __name__ == "__main__":
    try:
        result = json.dumps(run(arguments()), ensure_ascii=False, indent=2)
        sys.stdout.buffer.write((result + "\n").encode("utf-8", "backslashreplace"))
    except (ValueError, OSError, EOFError, zlib.error, tarfile.TarError, subprocess.SubprocessError, RecursionError) as e:
        print(json.dumps({"error": str(e)}, ensure_ascii=False), file=sys.stderr)
        sys.exit(1)
