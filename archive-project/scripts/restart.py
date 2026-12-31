#!/usr/bin/env python3
"""Generate RESTART.md: the handoff a fresh agent needs to rebuild and continue.

Reads the same inventory as archive.py. Kept files are the source of truth;
excluded files must be re-derivable from them, and this file says how.
"""
import argparse
import json
import subprocess
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

sys.dont_write_bytecode = True
from inventory import Inventory

STACK = [
    ("Cargo.toml", "Rust/Cargo", "cargo build --release", "cargo test"),
    ("package.json", "Node", "npm install && npm run build", "npm test"),
    ("pyproject.toml", "Python", "pip install -e .", "pytest"),
    ("requirements.txt", "Python", "pip install -r requirements.txt", "pytest"),
    ("go.mod", "Go", "go build ./...", "go test ./..."),
    ("pom.xml", "Java/Maven", "mvn package", "mvn test"),
    ("build.gradle", "Java/Gradle", "gradle build", "gradle test"),
    ("CMakeLists.txt", "C/C++ CMake", "cmake -B build && cmake --build build", "ctest --test-dir build"),
    ("Makefile", "Make", "make", "make test"),
    ("tauri.conf.json", "Tauri", "npm run tauri build", ""),
    ("Dockerfile", "Docker", "docker build .", ""),
]
DOCS = ("SPEC.md", "HANDOFF.md", "README.md", "STATUS.md", "AGENTS.md", "CLAUDE.md")


def git(root, *args):
    try:
        out = subprocess.run(["git", "-C", str(root), "--no-optional-locks", *args],
                             capture_output=True, text=True, timeout=30)
        return out.stdout.strip() if out.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=".")
    ap.add_argument("--keep", action="append", default=[])
    ap.add_argument("--artifact", action="append", default=[])
    ap.add_argument("--out", help="输出路径，默认项目根 RESTART.md")
    args = ap.parse_args()
    root = Path(args.root).expanduser().resolve(strict=True)
    tree = Inventory(root, args.keep, args.artifact)
    kept = [p for p in tree.entries if p not in tree.excluded and p.parts]
    excluded = [p for p in tree.excluded if p.parts]
    kept_files = [p for p in kept if (root / p).is_file() and not (root / p).is_symlink()]
    names = {p.name for p in kept_files}
    stacks = [s for s in STACK if s[0] in names]
    docs = [d for d in DOCS if (root / d).is_file()]
    exts = Counter(p.suffix or "(无扩展名)" for p in kept_files)
    top = Counter(p.parts[0] for p in kept_files)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    lines = [
        f"# RESTART — {root.name}",
        "",
        f"归档于 {now}。本包只含核心源码、工程构建与 spec 文档；编译产物、依赖与中间缓存已去除，"
        "全部可由保留文件重新生成，对后续开发与二次制作无影响。新 agent 从本文展开。",
        "",
        "## 先读",
        "",
    ]
    lines += [f"- `{d}`" for d in docs] or ["- （无 SPEC/HANDOFF/README，先读源码入口）"]
    lines += ["", "## 技术栈与重建", ""]
    if stacks:
        for marker, name, build, test in stacks:
            lines.append(f"- **{name}**（`{marker}`）：构建 `{build}`" + (f"；测试 `{test}`" if test else ""))
    else:
        lines.append("- 未识别标准构建文件，按保留的构建脚本/配置判断。")
    lines += ["", "## 保留内容", "",
              f"- 文件 {len(kept_files)} 个；顶层分布：" +
              "、".join(f"`{k}` {v}" for k, v in top.most_common(12)),
              "- 主要类型：" + "、".join(f"{k} {v}" for k, v in exts.most_common(10))]
    branch, head = git(root, "branch", "--show-current"), git(root, "log", "-1", "--format=%h %cs %s")
    status = git(root, "status", "--short")
    if head:
        lines += ["", "## Git 状态（归档时）", "",
                  f"- 分支 `{branch or '(detached)'}`，HEAD `{head}`",
                  f"- 未提交变更 {len(status.splitlines()) if status else 0} 项（已随包保留）"]
    lines += ["", "## 已去除（可重建）", ""]
    if excluded:
        groups = Counter(p.parts[0] for p in excluded)
        lines += [f"- `{k}` 等 {v} 项" for k, v in groups.most_common(15)]
        lines.append("- 重建方式：按上文构建命令重新生成依赖与产物；锁文件已保留，版本可复现。")
    else:
        lines.append("- 无。")
    lines += ["", "## 展开顺序（新 agent）", "",
              "1. 读上文文档，确认当前阶段、决策门与未完成块。",
              "2. 按构建命令装依赖、跑测试，确认基线绿。",
              "3. 从 spec 的第一个未完成块继续；不要重做已完成块。",
              "4. 凭据/密钥不在包内，按文档所述位置重新配置。", ""]
    out = Path(args.out).expanduser() if args.out else root / "RESTART.md"
    out.write_text("\n".join(lines), encoding="utf-8")
    print(json.dumps({"restart": str(out), "kept_files": len(kept_files),
                      "excluded": len(excluded), "stacks": [s[1] for s in stacks],
                      "docs": docs}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
