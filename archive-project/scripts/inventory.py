"""Read-only project inventory. Unknown paths stay in the archive."""
import hashlib
import json
import os
import re
import stat
import subprocess
from collections import Counter
from pathlib import Path


VCS = {".git", ".hg", ".svn"}
DOC_DIRS = {"doc", "docs", "documentation", "design", "notes", "文档", "开发文档"}
DOC = set(".md .mdx .markdown .rst .adoc .org .tex .txt .doc .docx .odt .pdf .ppt .pptx .drawio .ipynb".split())
SOURCE = set(".py .pyi .rs .c .cpp .cc .h .hpp .go .java .kt .swift .cs .ts .tsx .jsx .vue .svelte .rb .sh .ps1 .sql .proto .gradle".split())
DATA = set(".db .sqlite .sqlite3 .pem .key .jks .pfx .p12 .keystore .kdbx .mobileprovision .gpg .crt".split())
CONFIG = {"package.json", "package-lock.json", "pnpm-lock.yaml", "yarn.lock", "bun.lock",
          "cargo.toml", "cargo.lock", "pyproject.toml", "poetry.lock", "uv.lock",
          "requirements.txt", "go.mod", "go.sum", "pom.xml", "cmakelists.txt", "makefile"}
CACHE = {".pytest_cache", ".mypy_cache", ".ruff_cache", ".pytype", ".hypothesis",
         ".parcel-cache", ".turbo", ".vite", ".sass-cache"}
REVIEW = {"dist", "build", "out", "target", "bin", "obj", "output", "gen", "generated",
          "coverage", "node_modules", ".cache", ".venv", "venv", ".gradle", ".tox", ".eggs"}
BINARY = set(".o .obj .so .dylib .a .lib .dll .pdb .exe .class .jar .war .whl .wasm .rlib .rmeta .apk .aab .ipa .deb .rpm .msi .dmg .appimage .log .tmp .map".split())


def signature(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns,
            info.st_ctime_ns, info.st_nlink)


def mount_points():
    """Linux bind mounts on the same device are invisible to ismount()."""
    table = Path("/proc/self/mountinfo")
    if not table.exists():
        return set()
    return {re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), line.split()[4])
            for line in os.fsdecode(table.read_bytes()).splitlines()}


def git_paths(root):
    # Protect both the index and HEAD, including a staged deletion with a local copy.
    if not any(os.path.lexists(p / ".git") for p in (root, *root.parents)):
        return set(), set()
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0", GIT_NO_LAZY_FETCH="1")

    def git(*args, check=True):
        return subprocess.run(["git", "-c", "core.fsmonitor=false", *args], cwd=root,
                              env=env, check=check, capture_output=True)

    args = ["ls-files", "-z", "--cached"]
    if git("rev-parse", "--verify", "--quiet", "HEAD", check=False).returncode == 0:
        args.append("--with-tree=HEAD")
    def paths(*flags):
        return {Path(os.fsdecode(p)) for p in git(*flags, "--", ".").stdout.split(b"\0") if p}

    ignored = paths("ls-files", "-z", "--others", "--ignored", "--directory", "--exclude-standard")
    return paths(*args), ignored


def relative(values, entries):
    paths = set()
    for value in values:
        p = Path(value)
        if p.is_absolute() or ".." in p.parts or not p.parts or p not in entries:
            raise ValueError(f"需要项目内存在的精确相对路径（不能穿过链接）: {value!r}")
        paths.add(p)
    return paths


def generated(p, directory, entries):
    """A directory name alone (e.g. build, target, bin) is often ambiguous."""
    name, base = p.name, p.parent
    if not directory:
        if name.endswith((".pyc", ".pyo", ".tsbuildinfo")) or name == ".eslintcache":
            return "缓存"
        return None
    if name == "__pycache__":
        return "Python 字节码"
    if name in CACHE or (name == "cache" and base.name == ".angular"):
        return "工具缓存"
    if name == "node_modules" and (base / "package.json" in entries or
                                   p / ".package-lock.json" in entries or p / ".pnpm" in entries):
        return "依赖"
    if name in (".venv", "venv") and p / "pyvenv.cfg" in entries:
        return "依赖"
    if name == "target" and (base / "Cargo.toml" in entries or p / ".rustc_info.json" in entries):
        return "Cargo"
    if name == "target" and base / "pom.xml" in entries:
        return "Maven"
    if name == "schemas" and base.name == "gen" and base.parent / "tauri.conf.json" in entries:
        return "Tauri"
    if base / "package.json" in entries and name in (
            ".next", ".nuxt", ".svelte-kit", ".astro", "dist", "dist-ssr"):
        return "前端构建"
    if name == "build" and (p / "CMakeCache.txt" in entries or
                            any(base / marker in entries for marker in
                                ("build.gradle", "build.gradle.kts", "pyproject.toml", "setup.py"))):
        return "构建"
    if name == "dist" and (base / "pyproject.toml" in entries or base / "setup.py" in entries):
        return "Python 分发包"
    if name in ("bin", "obj") and base in entries and any(
            f.parent == base and f.suffix in (".csproj", ".fsproj", ".vbproj") for f in entries):
        return ".NET"
    return None


def protected(p, group, kind):
    """Also retain local work inside otherwise disposable output trees."""
    name, suffix = p.name.lower(), p.suffix.lower()
    if (name == "skill.md" or name.startswith((".env", ".secrets")) or suffix in DATA
            or name.endswith((".local", "-journal", "-shm", "-wal"))
            or name in {".npmrc", ".netrc", "id_rsa", "id_ed25519", "id_ecdsa", "id_dsa"}):
        return True
    if kind == "构建" and name == "cmakecache.txt":
        return False
    if kind == "依赖" and p.parent != group:
        return False  # Package docs and code are part of the installed dependencies.
    if (suffix in DOC or name in CONFIG or name.startswith(("readme", "license", "changelog"))
            or name in DOC_DIRS or name in ("src", "source", "tests", "skills")):
        return True
    if kind == "Python 字节码" and p != group:
        return suffix not in {".pyc", ".pyo", ".nbc", ".nbi"}
    if kind == "Tauri" and p != group:
        return name not in {"acl-manifests.json", "capabilities.json"} and not name.endswith("-schema.json")
    if kind == "Cargo" and "build" in p.parts and "out" in p.parts:
        return False
    if kind == "前端构建" and name.endswith(".d.ts"):
        return False
    return suffix in SOURCE


class Inventory:
    def __init__(self, root, keep, artifact):
        self.root = root
        self.entries = {}
        self.excluded = {}
        self.review = []
        self.blockers = []
        self.links = []
        mounts = mount_points()

        def walk(p):
            here = root / p
            s = here.lstat()
            mode = s.st_mode
            if p.parts and (s.st_dev != self.entries[Path()].st_dev or str(here) in mounts
                            or getattr(here, "is_junction", lambda: False)()):
                raise ValueError(f"项目含挂载点或目录联接，请先分离: {p}")
            self.entries[p] = s
            if stat.S_ISDIR(mode):
                for name in sorted(os.listdir(here)):
                    walk(p / name)
            elif stat.S_ISLNK(mode):
                self.links.append(p)
            elif not stat.S_ISREG(mode):
                raise ValueError(f"发现特殊文件，请先停止写入并处理: {p}")

        walk(Path())
        entries = self.entries
        tracked, ignored = git_paths(root)
        keeps = relative(keep, entries)
        extra = relative(artifact, entries)
        frozen = set()
        for p in entries:
            if p.name in VCS:
                frozen.add(p if p.parent == Path() else p.parent)
            if p.name == "SKILL.md":
                frozen.add(p.parent)
            if p.name == ".git" and not stat.S_ISDIR(entries[p].st_mode):
                self.blockers.append(f"独立 Git 元数据或链接: {p}")
            if p.as_posix().endswith((".git/worktrees", ".git/objects/info/alternates", ".git/index.lock")):
                self.blockers.append(f"Git 正在使用或共享对象: {p}")

        groups = {}
        exempt = set()
        # Parents always precede children. A protected child also keeps its ancestors.
        for p, s in entries.items():
            if not p.parts:
                continue
            directory = stat.S_ISDIR(s.st_mode)
            if p in frozen or p in keeps or p.parent in exempt:
                exempt.add(p)
                continue
            if p in tracked:
                if directory:
                    exempt.add(p)
                continue
            group = groups.get(p.parent)
            if not group and not stat.S_ISLNK(s.st_mode):
                kind = "指定产物" if p in extra else generated(p, directory, entries)
                if kind:
                    group = (p, kind)
            if group:
                start, kind = group
                if protected(p, start, kind):
                    exempt.add(p)
                    continue
                groups[p] = group
                self.excluded[p] = group
            elif p in ignored or (directory and p.name in REVIEW) or p.suffix.lower() in BINARY:
                self.review.append(p)
        for p in reversed(entries):
            if p not in self.excluded:
                self.excluded.pop(p.parent, None)
        for p in extra:
            if not any(path == p or p in path.parents for path in self.excluded):
                raise ValueError(f"指定路径受保护或不是可清理的产物: {p}")

    def digest(self):
        h = hashlib.sha256(os.fsencode(self.root) + b"\0")
        for p, s in self.entries.items():
            h.update(json.dumps([str(p), signature(s), p in self.excluded]).encode())
        return h.hexdigest()

    def report(self, details=False):
        counts = Counter()
        sizes = Counter()
        kept_bytes = 0
        for p, s in self.entries.items():
            size = s.st_size if stat.S_ISREG(s.st_mode) else 0
            if p in self.excluded:
                group = self.excluded[p]
                sizes[group] += size
                counts[group] += 1
            else:
                kept_bytes += size
        result = dict(root=str(self.root), kept_entries=len(self.entries)-len(self.excluded),
                      kept_bytes=kept_bytes, excluded_entries=len(self.excluded),
                      excluded_bytes=sum(sizes.values()), plan=self.digest(),
                      groups=[dict(path=str(p), reason=k, entries=counts[p, k], bytes=n,
                                   partial=p not in self.excluded)
                              for (p, k), n in sizes.most_common()],
                      review_count=len(self.review), review=[str(p) for p in self.review[:40]],
                      links_kept=sum(p not in self.excluded for p in self.links),
                      remove_blockers=self.blockers)
        if details:
            result.update(excluded=[str(p) for p in self.excluded], review=list(map(str, self.review)))
        return result
