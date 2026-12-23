# Layered Review Agent

本机 Git 分层代码评审 Agent：导入本地仓库变更 → L1–L5 流水线 → 浏览器看板人工闸门。

## 能力

| 层 | 作用 |
|----|------|
| L1 Gate | 体量上限、CI 作弊模式检测 |
| L2 Intent | 验收标准 ↔ 变更意图（LLM 或 FakeLLM） |
| L3 Risk | R0–R3 路径/关键词分级与路由；Markdown/可见文本走略读，不再自动完成 |
| L4 Review | 机械扫描 + 仓规摘录 + Human Attention Packet |
| L5 Knowledge | 作者口述（输入法语音）→ LLM 整理要点 → 复述确认；**须人工填写**变更动机与安全回滚后方可 Done |

R0（锁文件/格式化/生成资源）在 Gate 通过后自动 Done；纯 Markdown 走 R1 略读。R2/R3 进入 Waiting Human 精读。L4 注意力包含 **用户面爆炸半径**（若变更有误会破坏哪些面向用户的功能），不再以 diff 行数衡量风险。L4 对 R2/R3（以及关键路径 ≥ 3 步的 R1）生成 **diff 范围时序图**（PlantUML + 看板内 Mermaid），不新增看板列。绑定仓库后会机械读取 `AGENTS.md` / `ARCHITECTURE.md` 等仓规，把点名本次路径的条款放进简报。

**拆卡**：按「一个可独立验证的逻辑步骤」拆，不按行数或「尽量小」。同一 diff 出现多个逻辑主题时，简报会提示拆卡建议。批量导入同一批 commit 时自动串成 **依赖栈**（每张卡 `depends_on` 上一张）；上层卡在下层仍在待人工时仍可 Run 到 L4，简报内联下层命题，人工闸门不互锁。

## 环境

- Python ≥ 3.12
- [uv](https://astral.sh/uv)
- 本机已安装 `git`

## 安装

```bash
cd layered-review-agent
uv sync --extra dev
cp config/agent.example.yaml config/agent.yaml
```

可选启用真实 LLM（OpenAI-compatible）：

```bash
export LRA_LLM_API_KEY=sk-...
# export LRA_LLM_BASE_URL=https://api.openai.com/v1
# export LRA_LLM_MODEL=gpt-4o-mini
```

未配置 key 时使用内置 FakeLLM，流水线仍可跑通。

## 运行看板

在工具目录：

```bash
uv run layered-review-agent serve
# 打开 http://127.0.0.1:8765/
```

从任意 git 仓库绑定该仓。`--repo` 会填顶栏路径，并**自动导入一张卡**（有未提交 → dirty；否则 `main…HEAD` 净 diff）。**不**自动跑 L1–L5。配置和 `review.db` 仍落在工具自己的 `data/`，不会写进被审仓库：

```bash
# 已在工具目录
uv run layered-review-agent serve --repo /path/to/other/repo

# 已在被审仓库根目录（-c 指向工具配置；也可设 LRA_CONFIG）
layered-review-agent -c /path/to/layered-review-agent/config/agent.yaml serve --repo .

# 只绑定路径、不建卡
layered-review-agent serve --repo . --no-import
```

若 8765 已有看板在跑，带 `--repo` 的命令会改绑现有进程（并按同样规则导入），不会再起一个端口。工作区干净且没有领先默认基线的提交时，不建卡。已有未结束的同范围卡会复用，不重复导入。

1. 顶栏 Repo 会优先用 `--repo` 解析出的 git 根；也可手改  
2. 选择 `dirty`（工作区）或 `branch`（base…head）  
3. **导入** → 卡片出现在 Inbox  
4. 点 **Run** 自动推进到下一人工闸门或 Done/Blocked  
5. Waiting Human：点 **完成精读** / **带着意见通过** / **有 critical，确认后再过**（文案随判断项严重级）；可点 **重审** 带着上次结论再跑 L4；L5：审阅者确认问题清单 → **审阅者已确认** / **讲不清**（口述整理可选）

## 测试

```bash
uv sync --extra dev
uv run ruff check src tests scripts
uv run mypy
uv run pytest -q
```

GitHub Actions 在 `main` 的 push 和 pull request 上跑同一组命令，并另开一个 job 跑看板验证、上传四张截图。

## 看板功能地图

改看板或按用户说法找控件时，先查 `layered_review_agent.web.feature_map`。`定位图`、`重审`、`L5` 这类叫法都能解析到唯一功能；图上的按钮文案必须还能在页面里找到。

## 看板验证

改看板 UI 或静态资源后必须重跑，并附上下面四张图：Inbox、审阅简报、变更定位图、L5。

```bash
uv sync --extra dev
uv run playwright install chromium
uv run python scripts/verify_board.py
```

脚本会在空闲端口拉起独立看板，绑定固定样例仓，走完导入 → Run → 待人工 → 填回滚 → Done，并把截图写到 `artifacts/board-verify/`。它不会占用或改绑 8765 上已有的进程。找控件时先查功能地图。

## 配置

见 [`config/agent.example.yaml`](config/agent.example.yaml)。

| 项 | 含义 |
|----|------|
| `gate.max_loc` | 有效增删行上限（默认 400） |
| `pipeline.run_concurrency` | 批量 Run 并行度（默认 2） |
| `pipeline.code_view` | L4 是否生成关键路径图（默认 true） |
| `pipeline.plantuml_render` | 若本机有 `plantuml`，额外写出 PNG（默认 true；失败则看板用 Mermaid） |
| `server.host/port` | 看板监听地址 |
| `llm.*` | OpenAI-compatible 接口 |

相对路径的 `data_dir` / `db_path` 相对 **配置文件所在目录** 解析，避免从被审仓库启动时把库写进对方仓库。也可用环境变量 `LRA_CONFIG` 指定 `agent.yaml`。

## 非目标（当前）

- 远程 GitHub/GitLab PR 同步  
- 自动 merge  
- 完整 CI/SAST 执行（仅 diff 内信号）
