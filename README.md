# Personal Skills

个人 Codex skills 集合。当前包含 `resume-session`，用于在同一工作目录中找回上一次 Codex 会话的目标、改动和验证进度，并接着完成工作。

## 目录结构

```text
resume-session/
├── SKILL.md
├── agents/openai.yaml
└── scripts/session.py
```

## 安装 `resume-session`

将仓库克隆到临时位置，再把 skill 目录复制到 Codex 的 skills 目录：

```sh
repo_dir="${TMPDIR:-/tmp}/personal-skill"
if [ -e "$repo_dir" ]; then
  echo "请先移走已有目录: $repo_dir" >&2
  exit 1
fi
git clone https://github.com/BevalZ/personal-skill.git "$repo_dir"
mkdir -p "${CODEX_HOME:-$HOME/.codex}/skills"
cp -R "$repo_dir/resume-session" "${CODEX_HOME:-$HOME/.codex}/skills/resume-session"
```

也可以直接把 `resume-session` 目录复制到 `${CODEX_HOME:-$HOME/.codex}/skills/`。安装后重新打开 Codex 会话以加载 skill。

## 使用

在目标工作目录中使用 `$resume-session`，例如：

```text
用 $resume-session 找回当前目录上次会话的进度，核对现场后接着做。
```

## 许可

MIT License，详见 [`LICENSE`](LICENSE)。
