# Personal Skills

个人 Codex 技能集。可按需单独安装。

| 技能 | 用途 |
| --- | --- |
| [`archive-project`](archive-project/SKILL.md) | 精简打包当前工作区，保留源码、开发文档和未提交改动。校验后可清理构建产物，也可按明确要求移除整个原项目。 |
| [`kinetic-slide-essay`](kinetic-slide-essay/SKILL.md) | 把论点做成点击推进的动态排版短片式演示：拆掉无聊幻灯片、同一对象连续变形、数据变物理尺度、空白页收束。适配 Codex、Claude 与 Muse，附单文件 HTML 模板。 |
| [`resume-session`](resume-session/SKILL.md) | 在同一个工作目录中找回上次 Codex 会话的目标、改动和验证进度，接着完成工作。 |

## 安装

复制其中一条给 Codex。archive-project 与 resume-session 只使用 Python 3.9+ 标准库；kinetic-slide-essay 为纯文档加 HTML 模板。

```text
请用 $skill-installer 从 https://github.com/BevalZ/personal-skill/tree/main/archive-project 安装 archive-project，检查 SKILL.md、agents/openai.yaml 和 scripts/ 下的两个 Python 文件，运行 archive.py --help 验证安装。不要清理或删除当前项目。
```

```text
请用 $skill-installer 从 https://github.com/BevalZ/personal-skill/tree/main/resume-session 安装 resume-session，检查 SKILL.md、agents/openai.yaml 和 scripts/session.py，运行 session.py --help 验证安装。
```

也可以把需要的技能目录完整复制到 `${CODEX_HOME:-$HOME/.codex}/skills/`。只想在当前仓库使用时，可放在 `.agents/skills/` 下。已有同名目录时，先比对本地改动。安装后在下一轮对话中调用。

## 清理并归档项目

在目标项目中，按需要选择一条。第一条只读，最后一条会删除原目录。

```text
用 $archive-project 预览当前项目。列出能重新生成的文件、预计排除的大小和需要人工判断的目录，不要写入。
```

```text
用 $archive-project 打包当前项目，保留源码、开发文档和现场改动，排除编译产物、依赖和缓存。校验后只清理原目录里的这些产物，保留项目。
```

```text
用 $archive-project 将当前项目精简打包到父目录，保留源码、开发文档、Git 历史、未提交改动和项目内的技能。试解压并核对内容，确认可以恢复后删除整个原项目目录。返回归档路径、SHA-256 和恢复命令。
```

- 默认产出带项目根目录的 `.tar.gz`。仅要求打包时，原项目保持不变。可用 `--keep` 保留例外，用 `--artifact` 标记已核实的自定义构建产物。详见[技能说明](archive-project/SKILL.md)。
- Git 工作树需要 Git。脚本保留已跟踪文件，按项目类型识别常见构建目录、依赖与缓存。无法确认的文件优先保留，打包前请检查预览。清理与删除需要 Linux、macOS 或 WSL。
- **归档是本地私有备份。** 可能包含 `.git`、`.env`、密钥和本地数据，不要直接公开。符号链接保留为链接，外部目标不会复制进包。恢复时将归档解压到空目录，再按项目文档安装依赖。

```text
请用 $skill-installer 从 https://github.com/BevalZ/personal-skill/tree/main/kinetic-slide-essay 安装 kinetic-slide-essay，检查 SKILL.md、agents/openai.yaml 和 assets/template.html。Claude 用户把该目录复制到 ~/.claude/skills/ 即可。
```

## 接续上次会话

```text
用 $resume-session 找回当前目录上次会话的进度，核对现场后接着做。
```

## 测试与许可

在仓库根目录运行 `python3 -B -m unittest discover -s tests -v`。归档测试只操作隔离的临时项目。

[MIT License](LICENSE)
