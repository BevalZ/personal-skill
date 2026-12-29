"""End-to-end tests. All mutable paths live inside temporary fixture directories."""
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1] / "archive-project"


@unittest.skipUnless(os.name == "posix", "destructive actions require POSIX directory descriptors")
class ArchiveTests(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        self.base = Path(sandbox.name).resolve()
        self.root = self.base / "示例 project"
        self.root.mkdir()
        self.helper = SKILL / "scripts/archive.py"
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        self.env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        self.write("package.json", "{}")
        self.write("src/main.ts", "work in progress")
        self.write("dist/assets/main-40be64a2.js", "generated")

    def write(self, path, data="x"):
        f = self.root / path
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(data, encoding="utf-8")
        return f

    def git(self, *args):
        return subprocess.check_output(["git", "-c", "user.name=Fixture", "-c",
                                        "user.email=test@example.invalid", *args],
                                       cwd=self.root, env=self.env)

    def cli(self, cmd, *args, fails=False, cwd=None):
        r = subprocess.run([sys.executable, "-B", str(self.helper), cmd, *map(str, args)],
                           cwd=cwd or self.root, env=self.env, capture_output=True)
        if fails:
            self.assertNotEqual(r.returncode, 0)
            self.assertNotIn(b"Traceback", r.stderr)
            return r.stderr
        self.assertEqual(r.returncode, 0, r.stderr.decode())
        return json.loads(r.stdout)

    @staticmethod
    def proof(info):
        return ["--archive", info["archive"], "--receipt", info["receipt"]]

    def test_git_uncommitted_and_local_files(self):
        self.git("init", "-q")
        self.write(".gitignore", "dist/\n*.local\n")
        self.write("dist/owned.js")
        self.write("dist/staged-delete.js")
        self.git("add", "-f", "dist/owned.js", "dist/staged-delete.js", "src", "package.json")
        self.git("commit", "-qm", "initial")
        self.git("update-index", "--force-remove", "dist/staged-delete.js")
        self.write("dist/added.js")
        self.git("add", "-f", "dist/added.js")
        self.write("dist/owned.js", "local version")
        self.write("docs/未提交.md")
        self.write(".env.local", "SAMPLE=true")
        self.write("dist/handoff.md")
        self.write("dist/src/source.ts")
        before = self.git("--no-optional-locks", "status", "--porcelain")
        plan = self.cli("plan", "--details")
        self.assertEqual(set(plan["excluded"]), {"dist/assets", "dist/assets/main-40be64a2.js"})
        info = self.cli("pack", "--plan", plan["plan"])
        archive = Path(info["archive"])
        self.assertEqual(archive.parent, self.base)
        self.assertEqual(stat.S_IMODE(archive.stat().st_mode), 0o600)
        self.assertEqual(hashlib.sha256(archive.read_bytes()).hexdigest(), info["sha256"])
        self.assertTrue((self.root / "dist/assets").exists())
        self.cli("clean", *self.proof(info))
        self.assertFalse((self.root / "dist/assets").exists())
        self.assertEqual(before, self.git("--no-optional-locks", "status", "--porcelain"))
        self.assertEqual((self.root / "dist/owned.js").read_text(), "local version")
        self.assertTrue((self.root / ".env.local").is_file())
        self.cli("verify", "--archive", archive)

    def test_dependency_caches_and_generators(self):
        generated = ["node_modules/lib/src/app.ts", "node_modules/lib/README.md",
                     "src-tauri/target/debug/build/lib/out/probe.rs", "src-tauri/target/release/app",
                     "src-tauri/gen/schemas/acl-manifests.json", "src-tauri/gen/schemas/desktop-schema.json",
                     "src/__pycache__/app.cpython-312.pyc", ".mypy_cache/x.json", ".venv/pyvenv.cfg",
                     ".venv/lib/pkg/__init__.py", "tsconfig.tsbuildinfo", "tools/build/test.o",
                     "tools/build/CMakeCache.txt", "sub/target/lib.jar", "tools/.ruff_cache/abc"]
        kept = ["src-tauri/Cargo.toml", "src-tauri/Cargo.lock", "src-tauri/tauri.conf.json",
                "src-tauri/gen/schemas/custom.json", "src-tauri/gen/android/app/Main.kt",
                "src/__pycache__/notes.txt", "sub/pom.xml", "src-tauri/target/notes.md",
                "src-tauri/target/private.key", "tools/build/CMakeLists.txt", "tools/build/tool.py",
                "bin/dev.sh", "output/playwright/example.png", "docs/build/example.js", "fixtures/test.db",
                "vendor/lib.so", "src/build/main.ts", "testdata/custom.log", "dist/SPEC.md"]
        for p in generated + kept:
            self.write(p)
        info = self.cli("pack")
        self.cli("clean", *self.proof(info))
        for p in generated:
            self.assertFalse((self.root / p).exists(), p)
        for p in kept:
            self.assertTrue((self.root / p).is_file(), p)

    def test_custom_build_hint_preserves_ignored_files_by_default(self):
        self.git("init", "-q")
        self.write(".gitignore", "web-out/\n")
        self.write("web-out/assets/index.js")
        self.write("web-out/deployment.md")
        preview = self.cli("plan", "--details")
        self.assertIn("web-out", preview["review"])
        self.assertNotIn("web-out/assets/index.js", preview["excluded"])
        adjusted = self.cli("plan", "--artifact", "web-out", "--details")
        self.assertIn("web-out/assets/index.js", adjusted["excluded"])
        self.assertNotIn("web-out/deployment.md", adjusted["excluded"])

    def test_custom_artifacts_and_exceptions(self):
        self.write("build-new/sub/index.js")
        self.write("build-new/design.md")
        self.write("dist/local.js")
        opts = ["--artifact", "build-new", "--keep", "dist/local.js"]
        plan = self.cli("plan", *opts)
        info = self.cli("pack", "--plan", plan["plan"], *opts)
        self.cli("clean", *self.proof(info), fails=True)
        self.cli("clean", *self.proof(info), *opts)
        self.assertEqual((self.root / "build-new/design.md").read_text(), "x")
        self.assertTrue((self.root / "dist/local.js").is_file())
        self.assertFalse((self.root / "build-new/sub").exists())

    def test_remove_self_hosted_skill_round_trip(self):
        embedded = self.root / ".agents/skills/archive-project"
        shutil.copytree(SKILL, embedded)
        self.helper = embedded / "scripts/archive.py"
        self.write("docs/完整 手册.md", "important")
        self.write("scripts/builder").chmod(0o755)
        (self.root / "empty").mkdir()
        outside = self.base / "external"
        outside.mkdir()
        (outside / "sentinel").write_text("unchanged")
        (self.root / "external").symlink_to(outside, target_is_directory=True)
        (self.root / "missing").symlink_to("not-created")
        (self.root / "dist/a").symlink_to(outside, target_is_directory=True)
        os.link(self.root / "src/main.ts", self.root / "alias.ts")
        info = self.cli("pack")
        self.cli("remove", *self.proof(info), "--confirm", self.base, fails=True)
        self.assertTrue(self.root.is_dir())
        self.cli("remove", *self.proof(info), "--confirm", self.root, "--root", self.root,
                 cwd=self.base)
        self.assertFalse(self.root.exists())
        self.assertEqual((outside / "sentinel").read_text(), "unchanged")
        subprocess.run(["tar", "-xzf", info["archive"]], cwd=self.base, check=True)
        self.assertEqual(self.helper.read_bytes(), (SKILL / "scripts/archive.py").read_bytes())
        self.assertEqual((self.root / "docs/完整 手册.md").read_text(), "important")
        self.assertTrue(os.access(self.root / "scripts/builder", os.X_OK))
        self.assertTrue((self.root / "external").is_symlink())
        self.assertTrue((self.root / "missing").is_symlink())
        self.assertEqual((self.root / "alias.ts").read_bytes(), (self.root / "src/main.ts").read_bytes())
        self.assertTrue((self.root / "empty").is_dir())
        self.assertFalse((self.root / "dist").exists())
        self.cli("verify", "--archive", info["archive"])

    def test_project_scoped_codex_home_and_current_directory(self):
        codex = self.root / ".codex"
        self.env["CODEX_HOME"] = str(codex)
        embedded = codex / "skills/archive-project"
        shutil.copytree(SKILL, embedded)
        self.helper = embedded / "scripts/archive.py"
        self.cli("plan", "--root", codex, fails=True)
        info = self.cli("pack")
        self.cli("remove", *self.proof(info), "--confirm", self.root)
        self.assertFalse(self.root.exists())
        subprocess.run(["tar", "-xzf", info["archive"]], cwd=self.base, check=True)
        self.assertTrue((embedded / "SKILL.md").is_file())
        self.assertEqual(self.cli("plan")["excluded_entries"], 0)

    def test_changed_workspace(self):
        p = self.cli("plan")
        self.write("docs/plan.md")
        self.cli("pack", "--plan", p["plan"], fails=True)
        self.assertFalse(list(self.base.glob("*.tar.gz")))
        info = self.cli("pack")
        self.write("dist/late-file.js")
        self.cli("remove", *self.proof(info), "--confirm", self.root, fails=True)
        self.assertTrue((self.root / "dist/late-file.js").exists())
        fresh = self.cli("pack")
        self.write("src/main.ts", "new work")
        self.cli("clean", *self.proof(fresh), fails=True)
        self.cli("remove", *self.proof(fresh), "--confirm", self.root, fails=True)
        self.assertEqual((self.root / "src/main.ts").read_text(), "new work")
        self.assertTrue((self.root / "dist/assets").exists())

    def test_invalid_receipt_and_broken_archive(self):
        info = self.cli("pack")
        path = Path(info["archive"])
        self.cli("remove", "--archive", path, "--receipt", "old", "--confirm", self.root, fails=True)
        data = path.read_bytes()
        altered = bytearray(data)
        altered[len(data) // 2] ^= 0xFF
        for bad in (data[:-3], data[:30], altered, b"not an archive"):
            path.write_bytes(bad)
            self.cli("clean", *self.proof(info), fails=True)
            self.cli("remove", *self.proof(info), "--confirm", self.root, fails=True)
            self.assertTrue((self.root / "dist/assets").is_dir())
            self.assertTrue((self.root / "src/main.ts").is_file())

    def test_path_guards_and_special_files(self):
        self.cli("plan", "--root", Path.home(), fails=True)
        self.cli("plan", "--root", "/", fails=True)
        self.cli("pack", "--out-dir", self.root / "dist", fails=True)
        (self.base / "alias").symlink_to(self.root, target_is_directory=True)
        self.cli("plan", "--root", self.base / "alias", fails=True)
        self.cli("pack", "--out-dir", self.base / "alias/dist", fails=True)
        for extra in ("../other", ".", self.root, "src", "src/main.ts", "nonexistent"):
            self.cli("plan", "--artifact", extra, fails=True)
        os.mkfifo(self.root / "running.pipe")
        self.cli("pack", fails=True)
        self.assertFalse(list(self.base.glob("*.tar.gz")))

    def test_read_only_directory_fails_before_first_deletion(self):
        locked = self.write("dist/zz-locked/index.js").parent
        self.addCleanup(locked.chmod, 0o755)
        locked.chmod(0o555)
        if os.access(locked, os.W_OK):
            self.skipTest("execution account bypasses directory permissions")
        info = self.cli("pack")
        self.cli("clean", *self.proof(info), fails=True)
        self.cli("remove", *self.proof(info), "--confirm", self.root, fails=True)
        self.assertTrue((self.root / "dist/assets/main-40be64a2.js").exists())
        self.assertTrue((self.root / "src/main.ts").exists())
        self.assertTrue((self.root / "package.json").exists())

    def test_shared_repository(self):
        self.git("init", "-q")
        self.git("add", "src")
        self.git("commit", "-qm", "init")
        linked = self.base / "other"
        self.git("worktree", "add", "--quiet", "--detach", str(linked))
        for project in (self.root, linked):
            info = self.cli("pack", cwd=project)
            self.assertTrue(info["remove_blockers"])
            self.cli("remove", *self.proof(info), "--confirm", project, cwd=project, fails=True)
            self.assertTrue((project / "src/main.ts").is_file())


if __name__ == "__main__":
    unittest.main()
