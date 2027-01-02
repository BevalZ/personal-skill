---
name: archive-project
description: 精简归档当前项目或指定工作区，保留源码、开发文档、配置、Git 历史和未提交工作，过滤编译产物、依赖与中间缓存；打包校验后归档包放入项目上层目录的 Archive/，并删除原始项目目录。用于“把项目打包瘦身”“清理构建文件后归档”“打包校验后删除原项目”等请求，支持本技能就在项目内。普通发布构建、删除业务代码或卸载技能不适用。
---

# 清理并归档项目

先确定用户指定的项目根目录。默认以当前工作区为准，在子目录中结合 Git 根目录和项目标志核实范围。不要把技能安装目录当作目标。找到**当前这份 SKILL.md 同级**的 `scripts/archive.py`，以绝对路径赋给 `helper`。全局安装时可用下例。需要 Python 3.9+，Git 工作树还需要 Git，清理和删除使用 Linux、macOS 或 WSL。

```sh
root="$(pwd -P)"
helper="${CODEX_HOME:-$HOME/.codex}/skills/archive-project/scripts/archive.py"
python3 -B "$helper" plan --root "$root"
```

## 判断清理范围

- 只问预览时到此为止。核对 `groups`、`review`、构建配置和实际目录。Git 项目用 `git --no-optional-locks status --short --branch`，避免刷新索引。检查自定义输出目录、工作区子包和编译器残留，必要时用 `--details` 查看全部排除项和待核实路径。
- 保留所有源码、文档、测试、素材、配置、锁文件和本地工作。只有可重新生成的产物可以排除。`review` 默认保留，`partial` 表示组内有保留项。不能只凭 Git 忽略规则、目录名或扩展名认定可删除。尤其留意手写的打包脚本、迁移、厂商源码、截图、数据库和密钥。
- 按需重复使用 `--keep 相对路径` 保留例外，或 `--artifact 相对路径` 标记已确认可重建的额外产物。只用精确路径，调整后重新预览。每次命令沿用相同选项。存在无法确认的文件时保留并说明。停止并行写入后再操作，不要自行关闭其他任务。

## 打包与校验

归档包的默认落点是**项目上层目录的 `Archive/`**（不存在就先创建）：

```sh
archive_dir="$(dirname "$root")/Archive"
mkdir -p "$archive_dir"
python3 -B "$helper" pack --root "$root" --plan "$plan" --out-dir "$archive_dir"
```

把上次预览的 `plan` 值代入，生成带项目根目录的独立 `.tar.gz`。用户另行指定落点时才用其他 `--out-dir`。打包只读取项目，自动回读压缩包并逐项比对路径、类型、权限、链接和文件内容。按需用 `verify --root "$root" --archive "$archive"` 再核对。

归档包含隐藏文件、Git 历史、忽略文件中的本地配置和可能的凭据，按私有备份处理，不上传。符号链接原样保存，外部目标不打包。报告 `links_kept`、`remove_blockers` 和任何恢复依赖。

## 删除原始项目目录（默认收尾）

打包校验通过后，**默认删除原始项目目录**，归档包留在上层 `Archive/` 里作为唯一副本。仅当用户明确说只打包/只预览/保留原目录，或只要求清理产物时，才不删（清理产物用下面的 `clean`）。

删除前必须完成：1) pack 回读校验通过；2) 在空的外部临时目录试解压，核对源码、开发文档、未提交工作和项目内的技能都在；3) 确认归档包已位于 `Archive/` 且路径无歧义。任一步失败就停下保留原目录，报告原因，不用强制递归删除兜底。

仅使用同一次成功打包返回的 `archive` 和 `receipt`。

```sh
python3 -B "$helper" clean --root "$root" --archive "$archive" --receipt "$receipt"
```

```sh
(cd "$(dirname "$root")" && python3 -B "$helper" remove --root "$root" --archive "$archive" --receipt "$receipt" --confirm "$root")
```

技能在目标内时，使用它的绝对路径，从父目录启动最后一步。后续检查也从外部目录运行。删除前重新核对现场与归档。变化、校验失败、共享工作树或权限问题导致停止时，检查实际剩余内容，保留备份，不用强制递归删除兜底。

最后核实保留项、清理结果或原路径是否消失，给出归档绝对路径、SHA-256、大小、已处理范围、剩余例外和恢复方法。恢复到空目录可用 `tar -xzf "$archive" -C "$empty_dir"`。项目依赖和构建输出按开发文档重建。

## 最小归档与重启交接（RESTART.md）

项目到一定程度需要封存仓储时：先生成重启交接，再打包，包即最小核心。

```sh
python3 -B "$(dirname "$helper")/restart.py" --root "$root"
python3 -B "$helper" plan --root "$root"
archive_dir="$(dirname "$root")/Archive"; mkdir -p "$archive_dir"
python3 -B "$helper" pack --root "$root" --plan "$plan" --out-dir "$archive_dir"
# 试解压核对后，按上一节 remove 删除原始项目目录
```

- `restart.py` 与 `archive.py` 共用同一份清单，写出项目根 `RESTART.md`：先读文档（SPEC/HANDOFF/README/STATUS/AGENTS）、识别的技术栈与构建/测试命令、保留内容分布、归档时 Git 分支/HEAD/未提交变更、已去除项及重建方式、新 agent 展开顺序。
- 判定标准：被去除的只能是能由保留文件完整重新生成的（编译产物、依赖、中间缓存）；不能推导、删了影响后期开发或二次制作的，一律保留并在 RESTART.md 说明。`review` 项默认保留，确认可重建才用 `--artifact` 排除。
- RESTART.md 随包一起归档；后期启动时新 agent 先读它，再按展开顺序恢复基线、接续 spec 未完成块。
- 交付时报告：`Archive/` 下的压缩包路径、SHA-256、大小、保留/去除计数、RESTART.md 要点、原目录已删除的确认。归档按私有备份处理，不上传。
