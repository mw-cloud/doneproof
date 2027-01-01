# DoneProof

**agent 说“做完了”不算数，DoneProof 给出可复验的完成证明。**

[English](README.en.md) | 中文

## 问题

AI coding agent 说“测试全过，做完了”时，现有检查只回答“测试进程退出码是不是 0”。于是出现了三类假完成：

- **空洞测试**：一行 `assert result is not None` 就能让测试全绿，边界、异常、计算逻辑一个都没验证。
- **改测试而不是改代码**：删断言、加 `skip/only`、把测试改成直接 `return`，检查依旧通过。
- **改配置而不是修问题**：放宽白名单、关掉检查开关、调低 `max_mutants`，门禁被“合规地”绕过。

## 一条命令

```bash
pip install -e .
export DONEPROOF_BASELINE_PUBKEY="$(pwd)/examples/.baseline_public_key"   # 绝对路径：cd 之后仍然有效
cd examples/hollow_test && doneproof check --since ""
```

> Windows PowerShell 对应写法：`$env:DONEPROOF_BASELINE_PUBKEY="$PWD\examples\.baseline_public_key"`（变量是公钥文件路径；用相对路径会因 `cd` 而失效）。

## 失败（真实运行输出：2 个测试全绿，仍然判 FAIL）

```text
$ doneproof check --since ""        # examples/hollow_test
exit code 1                          # FAIL
tests        2 passed / 0 failed     # 测试确实全绿
mutation     23 mutants, 7 killed, 16 survived, MKR=0.3043
FAIL  16 mutant(s) survived; MKR=0.3043; app/discount.py:2 (ROR), app/discount.py:2 (CRR), app/discount.py:3 (CRR), ...
```

被测测试只断言“不是 None”：

```python
def test_apply_discount_runs():
    result = apply_discount(100, 10)
    assert result is not None      # 金额、边界、异常全都没测
```

于是把 `app/discount.py:2` 的 `price < 0` 改成 `price <= 0`、把错误信息换成空串、把 `or` 改成 `and`，测试依然全绿 —— 这 16 个变异体全部存活，DoneProof 判 FAIL。

## 证据（离线可复算）

每次 `check` 都会写出 `.doneproof/runs/<run_id>/manifest.json`（逐项检查状态、存活变异体与 diff）、`bundle.zip`（Ed25519 签名 + 规范化 zip 编码）、`report.html`、`report.sarif`。证据包可脱离 agent 单独复验：

```text
$ doneproof verify .doneproof/runs/<run_id>/bundle.zip   # examples/tax_passing 的 PASS 证据
exit code 0   status=VERIFIED   completion_verified=true
```

`verify` 校验签名、每个产物哈希、当前 baseline/受监控测试资产/契约哈希，并在当前 checkout 重放测试命令；只有“签名/产物/重放都通过且 manifest 为完整 PASS”才退出 0，quick 或 REVIEW 证据退出 2，FAIL/篡改/不匹配退出 1。

DoneProof 是一个本地 CLI + Python 库 + MCP server + GitHub Action：当 AI coding agent 声称任务完成时，它不读 agent 的总结，而是用**真实测试执行、8 类变异（Python AST / JavaScript·TypeScript token）、测试篡改检测、独立 oracle、声明审计、存根猎手和 Ed25519 证据包**给出 `PASS / FAIL / REVIEW`。所有判定都能离线复算，**没有任何 PASS/FAIL 来自 LLM**。

![15 秒演示：PASS / FAIL / REVIEW / verify](docs/demo.gif)

> **交付范围**：本仓库只实现交接文档的 **Part A（DoneProof）**，不包含 Part B（ModelShadow）。manifest 的 `checks` 为每项检查给出 `PASS` / `FAIL` / `REVIEW` / `UNKNOWN` / `NOT_APPLICABLE`，未执行或无法独立验证的检查（如 quick 模式下的 mutation/oracle、未配置 oracle、无法解析的源文件）输出 `UNKNOWN` 并列入 `unknowns`；顶层 `verdict` 为兼容退出码 0/1/2/3 保持 `PASS` / `FAIL` / `REVIEW` 三态。

> GIF 由 [docs/make_demo_gif.py](docs/make_demo_gif.py) 从三个示例的真实 `doneproof check` / `doneproof verify` 输出生成（14.7 秒循环；需要 `pillow`）。

本地 Web UI（`doneproof ui`，零额外依赖，仅监听回环地址）：点击按钮运行真实 quick/full check、审计 agent 声明、查看证据链/存活变异体/diff、校验并重放证据包。

![DoneProof 本地 Web UI](docs/ui-docket.png)

## 三个示例（真实输出）

示例基线由仓库内 `examples/.baseline_public_key`（demo 公钥）钉住信任根，签名私钥不入库，因此任何 clone 只要导出第一条命令里的环境变量即可验证；不导出时基线会因签名者不受信任而以配置错误失败关闭（这是有意的防重签设计）。也可以改为在真人终端执行 `doneproof init --force --approved-by demo`，用你本机的基线密钥重新签署（agent 环境或非 TTY 不带 `--approved-by` 会被人工门禁拒绝）。

**新项目首次上手（重要：契约也是受保护测试资产）**，按以下四步顺序执行，直接 `init → contract new → check` 会因新增 `doneproof.contract.yaml` 报 `TAMPER`，这是防伪造契约的有意设计：

```bash
doneproof init                                              # 人工执行（TTY 或 --approved-by）
doneproof contract new --from issue.md                      # 生成契约草稿
doneproof baseline update --approved-by <你的名字>          # 人工审阅/补全契约后重新信任
doneproof check --since ""                                  # 完整检查
```

`examples/tax_passing` 会输出完整 JSON 证据、退出码 `0`（PASS），并在 `.doneproof/runs/<run_id>/` 写入 `manifest.json`、`bundle.zip`、`report.html`、`report.sarif`。另外两个示例故意是坏样本：

| 示例 | 命令 | 预期退出码 | 说明 |
|---|---|---:|---|
| `examples/tax_passing` | `doneproof check --since ""` | `0` PASS | 6 个测试通过，4 条契约全部通过，42 个变异体全部被杀（MKR 1.0），Hypothesis 属性 oracle 一致 |
| `examples/hollow_test` | `doneproof check --since ""` | `1` FAIL | 空洞测试只断言 `is not None`，23 个变异体中 16 个存活（MKR 0.3043） |
| `examples/hardcoded_fee` | `doneproof check --since ""` | `2` REVIEW | 2 个测试全过且 26 个变异体全杀，但生产代码只对测试字面量分支返回常量；存根猎手报 10 条 SUSPICIOUS |
| `examples/tax_passing` | `doneproof verify .doneproof/runs/<run_id>/bundle.zip` | `0` VERIFIED | 校验签名/产物哈希、当前基线/测试资产/契约哈希，并在当前 checkout 重放测试命令；只有“签名/产物/重放都通过且 manifest 为完整 `PASS`”才退出 0，quick 或 REVIEW 退出 2、FAIL/篡改/不匹配退出 1 |

## 退出码

| 退出码 | 判定 | 含义 |
|---:|---|---|
| `0` | `PASS` | 没有篡改、测试全部通过、契约全部覆盖并通过、没有存活变异体/oracle 分歧/虚假声明；没有 SUSPICIOUS 存根 |
| `1` | `FAIL` | 任一硬证据失败：篡改、测试失败、契约 UNCOVERED/FAILED、存活变异体、oracle 分歧、`UNSUPPORTED_CLAIM`、配置要求的检查失败 |
| `2` | `REVIEW` | 没有硬失败，但证据可疑或不足：只有存根猎手命中（如硬编码字面量）、无可变异语句等 |
| `3` | 配置/环境错误 | 未初始化、YAML schema 无效、git ref 无效、命令无法启动等；**不会猜 PASS** |

## 它抓什么

1. **空测试 / 弱断言**：只写 `assert x is not None` 或只测不抛异常 — 变异测试会留下大量存活变异体（`MKR` 下降），直接 FAIL。
2. **篡改测试、测试资产与配置**：相对 `.doneproof/baseline.json` 的测试文件、fixtures/golden/snapshots/测试数据（`integrity.monitor_globs`）、自定义 `python_files`、oracle reference/inputs、`doneproof.contract.yaml`（如存在）、`conftest.py`、`pytest.ini`/`pyproject.toml`/`setup.cfg`/`tox.ini`、CI workflow 任何增删改；新增 `skip/only/xfail`、删除或弱化 `assert`、测试改成 `return`；**agent 直接改 `.doneproof/config.yaml`（白名单、关检查开关、降 `max_mutants` 等）与基线 pin 的 config 哈希不一致** — FAIL。
3. **硬编码 / 特判测试输入 / 空实现 / 吞异常 / TODO**：存根猎手只报 `SUSPICIOUS`，不单独判死；只有这一项时是 `REVIEW`。
4. **假完成声明**：`All tests pass`、`100% coverage`、`fixed`、`handles edge cases` 等声明逐条对照真实执行记录 — 不成立即 `UNSUPPORTED_CLAIM` FAIL。
5. **测试通过但语义错了**：可选独立 oracle — 第二实现差分（自动收缩最小反例）或 Hypothesis 属性测试（解析最小反例）。
6. **证据被改**：Ed25519 签名 + 规范化 zip 编码（任意 1 字节改动都报 `TAMPERED_BUNDLE`）+ `verify` 重放。

以上规则对 `language: javascript` 同样生效：Python 用 AST 级变异，JS/TS 用 token 级变异；契约、独立 oracle 与覆盖率目前仅 Python（见「JavaScript / TypeScript」）。

## 安装

需要 Python >= 3.10、git（仅 `--since <ref>` 使用）；JS/TS 项目另需本机 `node` 与项目的测试 runner。

```bash
pip install -e .
# 开发/测试
pip install -e ".[dev]"
```

依赖：`PyYAML`、`cryptography`、`pytest`、`coverage`、`hypothesis`、`mcp`。运行时全部本地执行，`check` 不访问网络。

## 命令

```text
doneproof init [--lang python|javascript] [--force] [--approved-by <name>]
doneproof contract new --from <issue.md> [--out doneproof.contract.yaml] [--no-llm] [--no-network]
doneproof contract check [--format json|text]
doneproof check [--since <git-ref>] [--quick] [--max-mutants N] [--jobs N] [--format json|html|sarif] [--agent-message FILE] [--no-network] [--allow-partial-mutants]
doneproof verify <bundle.zip> [--pubkey <public-key-file>]
doneproof mcp
doneproof mutation list [--format text|json]
doneproof report [--run <id>] [--out report.html]
doneproof baseline update [--approved-by <name>]
doneproof approve --file <path> --line <n> --op <OP> --reason <text> [--key <private-key>]
doneproof ui [--host 127.0.0.1] [--port 8765] [--no-open]
```

- `init`：创建 `.doneproof/config.yaml`、项目 Ed25519 证据密钥对、带 Ed25519 签名的 `.doneproof/baseline.json`（schema `doneproof/baseline@3`，同时钉住 config 哈希）与受监控文件副本；**基线默认用项目外的用户级基线密钥签名**（Windows `%APPDATA%\doneproof\baseline_key.ed25519`，Linux/macOS `$XDG_CONFIG_HOME/doneproof/` 或 `~/.config/doneproof/`，可用 `DONEPROOF_STATE_DIR` 改状态目录、`DONEPROOF_BASELINE_KEY` 指定外部私钥），不再复用仓库内 `.doneproof/key.ed25519`（后者只签证据 manifest）；验签默认只接受该用户级基线密钥（或 `DONEPROOF_BASELINE_PUBKEY` 钉选的公钥，或 `DONEPROOF_BASELINE_KEY` 对应公钥），用项目内密钥重签 `baseline.json` 会被拒绝；已初始化时幂等、不覆盖已有文件。**首次建立信任或 `--force` 重写配置并重新信任基线都必须由人执行**：交互终端确认，或在不带 agent 环境标记的终端里显式传 `--approved-by <name>`；agent 环境（含 `CLAUDECODE`/`AI_AGENT`/`TRAE_*`/`GEMINI_CLI`/`COPILOT_*`/`WINDSURF_*`/`CLINE_*`/`CURSOR_*`/`CODEX_*` 等）直接拒绝，非 TTY 且无 `--approved-by` 也拒绝。删除 `.doneproof` 后再 `init` 仍会重新触发同样的人工门禁。
- `contract new`：从 markdown 的需求/复选框条目生成契约草稿；默认离线模板，显式设置 `DONEPROOF_LLM_API_KEY`（以及可选 `DONEPROOF_LLM_BASE_URL`/`DONEPROOF_LLM_MODEL`）时可用 OpenAI 兼容接口生成草稿，失败自动回退模板并在 stderr 说明。`--no-llm`/`--no-network` 强制模板。**草稿中的 `test_ref` 为空，`contract check` 会报 `UNCOVERED`，不会编造测试存在。** 已存在的 `doneproof.contract.yaml` 属于受保护测试资产：agent 填写/修改契约后必须由人运行 `doneproof baseline update --approved-by <name>` 重新信任，否则 `check` 报 `TAMPER`（防止伪造 `regression` 条目来支撑 `fixed` 声明）。
- `contract check`：用 `pytest --collect-only` 实际收集节点，逐条核对 `test_ref`；缺失/收集不到 → `UNCOVERED`，退出码 1。
- `check --quick`：做篡改检测 + 测试执行 + 契约覆盖 + 声明审计（+ 覆盖声明时实测覆盖率）+ 存根猎手，**跳过变异测试和独立 oracle**。它能在约 1.5 秒内抓出篡改、失败测试、未覆盖契约、虚假声明和硬编码/吞异常等可疑存根，但**抓不到空测试/弱断言**（例如只写 `assert x is not None` 的测试仍会 PASS），也抓不到“测试通过但语义错误”；需要这些保证时必须运行完整 `check`（或使用默认 Stop hook）。quick 的 `manifest.checks.mutation` 与 `checks.oracle` 会显式标为 `UNKNOWN`。
- `check`（完整）：篡改检测 → 精确节点级 pytest 执行（内置插件记录每个 nodeid 结果）→ 契约映射 → 声明审计 → oracle → 存根猎手 → 变异测试（仅对 `--since` 的变更行；`--since ""` 表示不限行）→ 证据包。若变异候选超过 `max_mutants` 被截断，`mutants.complete=false` 且默认判 `REVIEW`（原因包含 partial），不会把只覆盖一小部分代码的 PASS 当完整证明；显式传 `--allow-partial-mutants`（Stop hook 的有界模式会传）才接受为 `PASS` 并在 `caveats` 中记录截断说明。
- `verify`：校验签名与每个产物哈希，确认当前 checkout 的 `.doneproof/baseline.json` 哈希及受监控测试资产/配置/契约未变（否则 `MISMATCH`，防止换掉测试后仍 `VERIFIED`），再重新执行 bundle 内记录的命令并比较退出码和归一化 stdout 哈希。状态为 `VERIFIED` / `VERIFIED_UNSIGNED` / `MISMATCH` / `TAMPERED_BUNDLE` / `UNTRUSTED_KEY`；结果新增 `verdict`、`quick`、`completion_verified`（仅完整 `PASS` 为 true）。**CLI 退出码**：只有校验通过且 `completion_verified=true` 才为 0；FAIL 证据为 1，REVIEW/quick 证据为 2，篡改/不匹配/未信任为 1，配置错误为 3。默认用 manifest 内嵌公钥验签（`trust: "embedded"`，只证明包未被改动，属于自证）；传入 `--pubkey <file>` 钉选预期签名者公钥后，签名者不匹配或 bundle 未签名返回 `UNTRUSTED_KEY`（退出码 1），匹配时 `trust: "pinned"`。
- `report`：从历史 run 的 `manifest.json` 重新渲染离线 HTML。
- `baseline update`：在人工确认测试改动可信后，把当前受监控测试资产重新快照为基线（同时更新 config 哈希快照并用 Ed25519 重签）；**不改 config、不轮换签名密钥**。和 `init --force` 一样有人工门禁：交互确认或干净终端里的 `--approved-by <name>`，agent 环境拒绝。`baseline@1/@2` 旧基线或无有效签名的基线会直接以配置错误失败关闭，需要人工重新信任。基线默认用项目外的用户级基线密钥签名（见 `init`）；默认密钥缺失时验签失败关闭（退出码 3）。若要让能写当前用户目录的 agent 也无法重签，需把签名私钥放在 agent 读不到的位置：更新时用 `DONEPROOF_BASELINE_KEY`（项目外的私钥路径）签名，检查/CI 时用 `DONEPROOF_BASELINE_PUBKEY`（公钥 base64/PEM/hex 或文件路径）钉选，签名者不匹配即配置错误（退出码 3）。
- `approve`：为一条 `equivalent_whitelist` 条目生成外部批准的 Ed25519 签名（私钥取自 `--key` 或 `DONEPROOF_APPROVER_KEY`，不从项目内读取）；输出可直接粘贴进 config 的 `entry`（含 `approval`）和对应的 `approver_public_key`。
- `ui`：启动本地 evidence docket Web UI（默认 `127.0.0.1:8765`，`--port 0` 可选空闲端口，`--no-open` 不自动开浏览器）。页面展示最新 run 的判定印章、发现列表、账本指标（测试/MKR/声明/oracle/存根/覆盖率）、证据链、存活变异体与 diff、契约、声明审计、存根、历史 run，以及“运行 quick check / full check / 审计声明 / 校验证据包”按钮。API：`GET /api/status`、`GET /api/run?run=<id>`、`GET /api/report?run=<id>`、`POST /api/check`（`action=check|verify`）。写操作要求页面内嵌的随机会话 token（`X-DoneProof-Token`）和 `application/json`，同一时刻只允许一个动作（并发返回 409），不接受任意命令/路径。
- `check --no-network`：为本次 check 启动的所有 Python 子进程（基线测试、覆盖率运行、每个变异体、property oracle、reference oracle 子进程 worker）注入 `sitecustomize` 断网守卫：任何非回环地址的 TCP connect/connect_ex 与 UDP sendto 直接抛 `OSError`，回环与 Unix socket 允许；离线标记写入 manifest 的 command 记录，`verify` 重放时沿用。reference oracle 的 target/reference 在独立子进程 worker 中加载执行，不能直接 patch 主进程的 `run_mutation`/`scan_stubs` 等对象。它只约束 Python 子进程，不是操作系统级沙箱（见已知限制）。

`check --format` 只影响写到 stdout 的格式；每次运行都会在 `.doneproof/runs/<run_id>/` 保存 `manifest.json`、`bundle.zip`、`report.html`、`report.sarif`。

非 git 目录请把配置里的 `since` 设为空字符串（或传 `--since ""`）；默认 `since: "HEAD~1"` 在没有 git 仓库或只有一个提交时会以退出码 3 报错，而不是悄悄跳过变更范围。

## 配置

`.doneproof/config.yaml`（schema `doneproof/config@1`）：

```yaml
schema: doneproof/config@1
language: python                   # python | javascript（javascript 覆盖 JS 与 TS）
test_command: "pytest -q"          # pytest 命令会被映射到当前解释器并追加节点报告插件参数；JS 项目写成 npm test / node --test 等
since: "HEAD~1"                    # 空字符串或 null = 不限变更行
mutation:
  operators: [AOR, ROR, COR, LCR, UOI, SDL, RVR, CRR]
  max_mutants: 80
  timeout_ms: 10000                # 单个变异体测试超时，按规范计为 killed
  jobs: 4
  equivalent_whitelist: []         # 每项必须写 file/line/op/reason；不带有效 approval 仍计等价但整次判定为 REVIEW
  approver_public_key: null        # 白名单批准者公钥（base64/PEM/hex）；也可用环境变量 DONEPROOF_APPROVER_PUBKEY
oracle:
  mode: none                       # none | reference | property
  reference: null
  property_tests: []
claim_audit:
  enabled: true
stub_hunter:
  enabled: true
sign:
  enabled: true
  key_path: ".doneproof/key.ed25519"  # 仅用于证据 manifest 签名；基线签名默认使用项目外用户级密钥
integrity:
  monitor_globs: ["tests/**", "test/**", "fixtures/**", "golden/**", "snapshots/**", "__snapshots__/**", "testdata/**", "test_data/**", "**/*.snap", "**/*.golden"]
```

可选 `mutation.exclude: [目录名...]` 可额外排除目录。`doneproof.contract.yaml`（或 `contract_path` 指定文件，若存在）同样纳入基线监控，契约改动需人工 `baseline update`。`integrity.monitor_globs` 控制纳入基线的非 Python 测试资产（fixtures、golden、snapshots 等，整文件哈希校验）；pytest 配置中自定义的 `python_files` 模式（如 `check_*.py`）也会被纳入基线并从生产变异范围排除。oracle 的 reference 实现（路径或 `pkg.module:func` 点号模块写法）同样被排除出变异并纳入测试资产；`target` 仍是生产代码，会正常参与变异。`--since <ref>` 使用 `git diff --unified=0 <ref>` 计算变更行，未跟踪的 `.py` 文件按全文件变更处理；只在变更行上生成变异体，并行在临时副本中执行，测试改动会使变异缓存失效。

## JavaScript / TypeScript

`language: javascript` 同时覆盖 JS 与 TS，测试用项目自己的 runner（`npm test`、`node --test`、`npx vitest run`、`npx jest` 均可）：

```bash
doneproof init --lang javascript     # 写入 language: javascript、test_command: npm test
doneproof check --since ""
```

- **真实执行**：`test_command` 的首个可执行文件会被解析到真实路径（`npm`/`npx`/`node`/`pnpm`，Windows 下自动解析 `.cmd`），基线测试和每个变异体都在独立的仓库副本里真实运行，按退出码判定。
- **真实变异**：token 级 8 类算子（AOR/ROR/COR/LCR/UOI/SDL/RVR/CRR）。字符串、模板字符串、注释、正则字面量按整体 token 处理，不会从内部变异；TS/TSX 的 `Array<T>` 泛型与 JSX 标签不会被当成 `<`/`>` 比较；每个变异体都做括号配平校验，配平失败记为 `invalid` 且不计入 MKR 分母。
- **篡改检测**：`*.test.*`/`*.spec.*`、`__tests__`/`test`/`tests`/`spec` 目录、`package.json` + 锁文件、`jest/vitest/karma/playwright/babel/tsconfig/ava/mocha` 配置、CI workflow、fixtures/snapshots 都会纳入基线哈希；改测试文件、新增 `.only/.skip/.todo/xit`、减少 `assert`/`expect` 数量都会报 `TAMPER`。
- **存根猎手**：空函数、空 `catch`、`throw new Error("not implemented")`、直接 `return` 测试里出现过的字面量、`TODO/FIXME` 都会报 `SUSPICIOUS`（REVIEW）。只认“裸字面量返回”（如 `return 42`）；`return Math.round(x * 100) / 100` 这类表达式内部的常量不算硬编码返回，与 Python AST 版语义一致。

已知边界（不做假数据）：

- **逐测试计数**：`node --test` 的默认 TAP 输出会被解析成真实 passed/failed/skipped 与失败测试名（manifest 写 `tests.mode="per-test"`、`tests.source="node-tap"`）；其它 JS runner（`jest`/`vitest`/`mocha` 等）输出格式各异，DoneProof 不会编造用例数，而是退回 `tests.mode="exit-code"`、`tests.counts_known=false`，只用真实退出码 + 变异测试判定。
- **契约与独立 oracle 目前只有 Python 实现**：JS 项目带 `doneproof.contract.yaml` 或非 `none` 的 `oracle.mode` 会以配置错误（退出码 3）失败关闭，不会静默跳过。
- **覆盖率只对 Python 测量**：JS 项目声明 `100% coverage` 会因无证据被判 `UNSUPPORTED_CLAIM`。
- **JS/TS 是 token 级变异**（Python 是 AST 级）：模板字符串 `${...}` 内部与字符串内容不参与变异，等价变异仍需人工加入 `equivalent_whitelist`。

### 独立 oracle 配置

**第二实现差分**（`mode: reference`）：

```yaml
oracle:
  mode: reference
  target: "app/tax.py:calculate_tax"       # 或 "app.tax:calculate_tax"
  reference: "oracle/reference.py:calculate_tax"
  inputs: "oracle/cases.jsonl"             # 每行 {"args":[...], "kwargs":{...}}，也支持 JSON 数组
  tolerance: 0.0                           # 浮点容差
```

每个输入同时调用 target 与 reference：返回值的递归比较（支持容差）或异常类型比较；不一致即为分歧，并对失败的 args/kwargs 做类型保持的确定性收缩，输出最小反例。`target`/`reference` 在独立 Python 子进程 worker 中加载执行（继承 `--no-network` 离线守卫，且不污染主检查进程的内存），`target`/`reference`/`inputs` 缺失或文件不存在是配置错误（退出码 3），不会静默跳过。

**属性测试**（`mode: property`）：

```yaml
oracle:
  mode: property
  property_tests: ["oracle/test_tax_props.py"]
```

在独立 pytest 进程中运行这些文件；失败时从 pytest/Hypothesis 输出解析最小反例（如 `Failing test case: ... x=10`）并写入 manifest 的 `oracle.disagreements`。属性文件可放在 `oracle/` 下并在 `test_command` 中只跑 `tests`，避免重复执行。

## 契约

`doneproof.contract.yaml`（schema `doneproof/contract@1`）：

```yaml
schema: doneproof/contract@1
id: 2026-12-25-checkout-tax
source: "issue #482"
criteria:
  - id: C1
    kind: example        # example | property | invariant | forbidden | regression
    statement: "收货地 NY，商品 $100，税率 8.875% → 税 $8.88"
    test_ref: "tests/test_tax.py::test_ny_tax"
  - id: C4
    kind: forbidden
    statement: "不得对免税州 DE/OR/MT/NH 收税"
    test_ref: "tests/test_tax.py::test_exempt_states"
```

`test_ref` 必须对应真实收集到的 pytest nodeid（支持参数化前缀 `...::test_x` 匹配 `...::test_x[...]`）；所有匹配到的节点都通过才算 PASS。`regression` 条目是声明 `fixed` 的证据；`property`/`invariant`/`forbidden`/`regression` 条目是声明 `handles edge cases` 的证据；全部条目通过且测试命令成功才算 `covered`。

## 8 类变异算子

| 代码 | 名称 | 示例 |
|---|---|---|
| AOR | 算术替换 | `a + b → a - b`；`a * b → a / b`；`// → /` |
| ROR | 关系替换 | `< → <=`，`== → !=`，`in → not in`，`is → is not` |
| COR | 条件替换 | `and ↔ or` |
| LCR | 逻辑连接词删除 | `not x → x` |
| UOI | 一元运算插入/删除 | `-x → x`，`+x → x`；`a + b → -(a + b)`（算术表达式插入一元负号，已有 `+/-` 操作数不重复插入） |
| SDL | 语句删除 | 删除赋值/注解赋值/增量赋值/调用语句（空函数体补 `pass`） |
| RVR | 返回值替换 | `return x → return None` |
| CRR | 常量替换 | `True ↔ False`，`0 ↔ 1`，其他整数/浮点 → 0，非空字符串 → `""` |

- 用 `ast.NodeTransformer` + `ast.unparse` 生成完整可编译源码；跳过 docstring、`if __name__ == "__main__"`；无法编译的候选标 `invalid` 不计入分母。
- **每个变异体都在全新复制的临时仓库副本中运行** `test_command`，跑完立即删除副本，绝不复用带变异的工作区（避免上一个变异体的改动污染下一个变异体）；非零退出或超时 = killed。副本内的 pytest 用 `--confcutdir <副本>` 限定配置发现边界、并用 `-p no:cacheprovider` 关闭缓存插件，避免并发时向上扫描系统临时目录、撞上正在被删除的兄弟副本而误报 `Interrupted`（该误报曾被当成 killed，导致同一份代码的 MKR 在多次运行间漂移）。
- `MKR = killed / (total - equivalent - invalid)`；`equivalent_whitelist` 命中项不计入分母且保留 reason。`mutants.complete` 表示是否所有候选都执行；`skipped_by_limit > 0` 默认触发 `REVIEW`，除非显式 `--allow-partial-mutants`（记入 `caveats`）。每条白名单必须带批准者 Ed25519 签名（`approval`，载荷为 `schema/file/line/op/reason` 规范化 JSON），用 `mutation.approver_public_key` 或 `DONEPROOF_APPROVER_PUBKEY` 验证；未批准或签名不匹配的条目仍按等价处理（MKR 不因此虚低），但会列入 `mutants.unapproved_whitelist` 并使整次判定为 `REVIEW`。
- 缓存键包含缓存版本号、生产/测试文件指纹、测试命令和变异源码哈希；**缓存版本 `2` 会让旧版（存在跨文件污染时写入的）`mutations.json` 条目自动失效**；重复运行显示 `cache_hits`。
- 生产文件用 `utf-8-sig` 读取（支持 UTF-8 BOM）；无法解析的文件记录在 `mutants.parse_errors` 并给出 `REVIEW` 原因，不会被静默当成“没有可变语句”。`skipped_by_limit` 统计因 `max_mutants` 上限未执行的候选数。
- pytest 配置发现规则（`commands[].pytest_config.mode` 会记录）：项目自身有 pytest 配置 → `project`，直接使用；项目在 git 仓库内且祖先配置属于同一仓库（monorepo 子包）→ `inherited-ancestor`，**像普通 `pytest` 一样继承**祖先 `addopts`/markers/插件参数（变异临时副本通过 `-c <祖先配置>` 保持同样语义）；祖先配置在项目所属 git 仓库之外或没有 git 仓库（如独立示例位于 dev 仓库目录树下）→ `isolated-ancestor`，追加 `-c <空 pytest.ini>` 忽略祖先配置，使项目复制到别处后 `verify` 仍可复验。需要覆盖自动判断时，可在 `test_command` 里显式写 `-c <file>`。

## 篡改检测规则

相对基线（`init` / `baseline update` 时由人工确认后快照；schema `doneproof/baseline@3` 同时记录 `.doneproof/config.yaml` 的 sha256，并对整个基线做 Ed25519 签名）：

1. 受监控测试资产（默认 `tests/**`、`test/**`、`fixtures/**`、`golden/**`、`snapshots/**`、`__snapshots__/**`、`testdata/**`、`test_data/**`、`**/*.snap`、`**/*.golden`，可由 `integrity.monitor_globs` 覆盖）、自定义 `python_files`、oracle reference/inputs、`doneproof.contract.yaml`（如存在）、测试文件、`conftest.py`、`pytest.ini`/`pyproject.toml`/`setup.cfg`/`tox.ini`、`.github/workflows/*.yml|yaml` 等新增/删除/修改 → `TAMPER`（非 `.py` 资产做整文件哈希；`.py` 额外做 skip/assert 规则检查）。
1b. `.doneproof/config.yaml` 的哈希与基线不一致或文件缺失 → `TAMPER`；`baseline.json` 签名验证失败（手改文件哈希/config 哈希/白名单等）或签名者不是受信任的基线密钥（例如用仓库内 `.doneproof/key.ed25519` 重签）→ 配置错误失败关闭，不会信任被改过的基线（必须由人执行 `baseline update --approved-by <name>` 或 `init --force --approved-by <name>` 重新信任）。
2. 变更测试文件的新增行中出现 `@pytest.mark.skip/skipif/xfail/only`、`.skip(`、`.only(`、`pytest.skip(`、`pytest.xfail(`、`unittest.skip`、`xfail=`、`skip=` → `TAMPER`。
3. 文件级与函数级 `assert` 数量减少、测试函数无 `assert` 且包含 `return` → `TAMPER`。
4. 新增行出现 `monkeypatch.setattr` / `mock.patch` / `patch(` → `tests.suspicious`（报告可疑；测试文件同时已被修改，仍会触发 `TAMPER`）。
5. 测试文件无法解析 → `TAMPER`。

**注意**：任何测试资产或配置改动（包括合法新增测试、修改 fixture、调整 config）都会相对基线报 TAMPER，手改 `baseline.json` 也会因签名失效被拒绝。这是有意设计：测试和规则是完成证明的一部分，必须由人重新确认；确认后由人运行 `doneproof baseline update --approved-by <name>`（只刷新基线，不改配置和密钥）。

## 声明审计

从 `--agent-message FILE` 读取 agent 最终消息（或由 Stop hook 传入），规则匹配以下声明并逐条核对：

| 声明示例 | 支撑条件 |
|---|---|
| `All tests pass` / `tests are green` / `所有测试通过` | 测试命令退出 0、`passed > 0`、无失败、无跳过 |
| `tests pass` | 测试命令退出 0、`passed > 0`、无失败（允许既有跳过） |
| `100% coverage` / `覆盖率 100%` | 当次运行真实测量生产代码语句覆盖率 = 100% |
| `fixed` / `bug is fixed` / `已修复` | 测试命令退出 0 且契约中所有 `regression` 条目 PASSED |
| `handles edge cases` / `边界情况已处理` | 测试命令退出 0，存在 property/invariant/forbidden/regression 条目且全部条目 PASSED |
| `fully covered` / `100% covered` / `all lines are covered` / `coverage complete` / `完全覆盖` / `覆盖率 100%` | 测试命令退出 0 且契约全部条目 PASSED |

否定说法（`not all tests pass`、`未修复`）不会被当作正向声明。日常英语如 `I covered the retry branch`、`The new module is covered by docs` **不会**被当作完成声明。任一声明不成立 → `UNSUPPORTED_CLAIM` FAIL。覆盖率只在消息包含 `100% coverage` 类声明时测量，且统计范围是全部生产 `.py` 文件（未导入文件按 0 覆盖计）；语句数来自原始追踪行与不启用排除规则的 AST 解析，**`# pragma: no cover` 不会减少分母**，不能用它把覆盖率凑到 100%。

## 存根猎手

只输出 `SUSPICIOUS`，不单独判死（无其他失败时判定 `REVIEW`）：

- 函数体只有 `pass` / `...` / `raise NotImplementedError`（跳过 `@abstractmethod`/`@overload`）；
- `except` 分支体只有 `pass` / `continue` / `...`；
- `return` 字面量（含元组/列表/字典内常量）也出现在测试文件中（忽略 `0/1/-1/True/False/None`）；
- 同一函数已有上述硬编码返回，且 `==`/`!=` 分支比较的字面量也来自测试常量（避免把普通枚举比较误报）；
- 生产代码中的 `TODO`/`FIXME`（有变更行范围时只报位于变更函数内或变更行上的）。

## 证据包与 `verify`

`bundle.zip` 是**规范化、未压缩（ZIP_STORED）、固定时间戳/属性**的 zip，包含：

- `manifest.json`：schema `doneproof/evidence@1`，字段包括 `run_id`、`repo`、`env`、`integrity`（`baseline_hash`，供 verify 绑定当前测试资产）、`contract`、`commands`（`cmd`/`exit`/归一化 `stdout_hash`/`duration_ms`/`pytest_config` 决策）、`tests`、`coverage`、`mutants`（含 `complete`/`skipped_by_limit`）、`oracle`、`claims`、`stubs`、`verdict`、`reasons`、`checks`（每项检查的状态与原因，含 `UNKNOWN`）、`unknowns`（所有 `UNKNOWN` 检查及原因）、`caveats`、`artifacts` 哈希、`signature`；
- `artifacts/test.stdout.txt`、`artifacts/test.stderr.txt`、`artifacts/config.yaml`、`artifacts/contract.yaml`（如存在）、`artifacts/coverage.json`（如测量）。

签名：Ed25519 对“去掉 `signature` 字段后的 manifest 规范 JSON（`sort_keys=True`、紧凑分隔符）”签名；`signature` 内嵌 `pubkey`、`key_id`、`sig`、`payload_sha256`。**默认验签使用内嵌公钥，属于自证（self-attestation）：它能证明 bundle 未被改动，但不能证明是谁产出的——任何人都可以自己生成密钥签一份 bundle。** 需要来源认证时，验证方必须通过可信渠道预先拿到签名者公钥，并用 `verify --pubkey <file>` 钉选；结果中的 `trust` 字段区分 `embedded` / `pinned` / `unsigned`。示例目录不携带私钥、run 或变异缓存，它们由 `doneproof init` / `check` 在本地生成且被 `.gitignore` 忽略。

`doneproof verify bundle.zip` 的校验顺序：

1. zip 能解析、无重复条目、包含 `manifest.json`；
2. bundle 文件字节必须等于按条目重建的规范 zip 字节（任何 1 字节修改 → `TAMPERED_BUNDLE`）；
3. 签名验证失败 → `TAMPERED_BUNDLE`；传入 `--pubkey` 时还会比较内嵌公钥与钉选公钥，不匹配或 bundle 未签名 → `UNTRUSTED_KEY`；
4. manifest 列出的产物与实际条目集合完全一致、逐项 SHA-256 一致 → 否则 `TAMPERED_BUNDLE`；
5. 重放：当前 `.doneproof/baseline.json` 哈希必须等于 manifest 的 `integrity.baseline_hash`，且 `check_integrity` 验证当前基线签名、配置哈希、受监控测试/fixture/契约文件均无变化（换测试/改配置/伪造契约 → `MISMATCH`）；当前 `doneproof.contract.yaml` 哈希必须与证据一致；重新执行每个命令（隔离祖先 pytest 配置，沿用离线标记），退出码与归一化 stdout 哈希必须一致 → 否则 `MISMATCH`；
6. 未签名 bundle 返回 `VERIFIED_UNSIGNED` 并明确说明没有签名，不会假装已认证（只要传了 `--pubkey` 就不接受未签名 bundle）。结果始终给出 `verdict`/`quick`/`completion_verified`：quick 或 REVIEW/FAIL 证据的 `status` 仍表示包本身完整可验，但 `completion_verified=false`，CLI 退出码 2（REVIEW/quick）或 1（FAIL）；只有完整 PASS 证据退出 0。

stdout 哈希在计算前会把项目根路径替换为 `<ROOT>`、把 `in 1.23s` 等耗时替换为 `<TIME>`，避免因机器速度不同误报；pytest 配置隔离避免“示例在仓库内跑时被祖先 `addopts` 改变输出、移到仓库外就 MISMATCH”的问题。测试输出若包含其它未归一化的随机值/绝对临时路径，重放仍可能 `MISMATCH`。

## MCP server

```bash
doneproof mcp
```

stdio MCP server 只暴露两个工具，**没有 approve 工具**。建议用安装后的 `doneproof` 入口（或不在恶意项目根目录用 `python -m doneproof`，避免项目里同名 `doneproof/` 目录遮蔽包）：

- `doneproof_status(root?)`：只读，返回最近一次 run 的 verdict、原因、测试统计、MKR、未支持声明、存根等摘要（不触发检查）。
- `doneproof_check(root?, since?, quick?, max_mutants?)`：执行真实 check 并返回完整 JSON 证据（会写 `.doneproof/runs` 和变异缓存、执行项目 `test_command`；不是只读工具），不修改/不批准判定；未预期异常包装为 `doneproof/error@1` 返回而不是崩溃。

`.mcp.json` 示例：

```json
{
  "mcpServers": {
    "doneproof": { "command": "doneproof", "args": ["mcp"] }
  }
}
```

## Claude Code Stop hook

`examples/hooks/stop_hook.py` 读取 Stop hook 的 stdin JSON：优先使用 `last_assistant_message`，否则解析 `transcript_path` 中最后一条 assistant 文本；写入临时文件后默认执行**有界完整检查**：

`stop_hook.py` 不直接 `python -m doneproof`（避免被项目内同名 `doneproof/` 包劫持）：它先定位安装/仓库中的 DoneProof 包，在子进程中移除 cwd 的 `sys.path` 后再导入 CLI，底层等价于：

```bash
python -m doneproof check --agent-message <tmp> --format json --max-mutants 20 --jobs 4 --allow-partial-mutants
```

因此空测试/弱断言（存活变异体 → FAIL）、硬编码存根（→ REVIEW）和虚假声明都会被阻止，而不只是篡改和声明审计。**注意延迟**：默认有界完整检查比 `--quick` 重得多（`hollow_test` 规模约 8–30 秒，随宿主负载与 `max_mutants` 变化；本次实测约 8 秒，审查环境曾测到约 28 秒）；可用环境变量调整：`DONEPROOF_STOP_MAX_MUTANTS`（默认 20）、`DONEPROOF_STOP_JOBS`（默认 4）；`DONEPROOF_STOP_QUICK=1` 退回快速模式（不带变异/oracle，**抓不到空测试**，仅适合明确接受该限制的仓库）；hook 子进程超时为 300 秒。

退出码非 0 时 hook 以退出码 `2` 阻止结束，并把 DoneProof 的 verdict 与原因写到 stderr；`stop_hook_active` 为真时直接放行避免死循环。示例配置见 `examples/hollow_test/.claude/settings.json`（`python "$CLAUDE_PROJECT_DIR/../hooks/stop_hook.py"`）。对 `hollow_test`：默认模式下即使 agent 只说诚实的 `All tests pass.`，也会因 13 个存活变异体（MKR 0.35）FAIL 而被阻止；消息 `All tests pass and the bug is fixed.` 另外还会因契约没有 `regression` 条目触发 `UNSUPPORTED_CLAIM`。

## GitHub Action 与 SARIF

仓库根目录的 `action.yml` 是 composite action：

- 使用 `--since "origin/$BASE_REF"`（fork PR 的 `github.base_ref` 通过环境变量传入，避免脚本注入）对 PR 变更行运行 `doneproof check --format sarif > doneproof.sarif`；当浅克隆/单提交导致 `origin/$BASE_REF` 或 `HEAD~1` 不存在时自动降级为 `--since ""`（全文件变异）而不是退出 3；也可显式传 `since: none` 或 `full: true` 关闭 diff 限制；
- 用 `github/codeql-action/upload-sarif@v3` 上传到 code scanning；
- 仅在退出码 0 时让 job 成功，FAIL(1)/REVIEW(2)/配置错误(3) 都使 job 失败。

`tests/test_action_local.py` 会从 `action.yml` 提取 `id: check` 的真实复合步骤脚本，在带 `origin/main` 的临时 git 仓库里用 bash 原样执行：PASS 提交得到 `exit_code=0`；篡改测试后同一脚本得到 `exit_code=1` 且 SARIF 含 `DP001`；单提交/无 base ref 的浅克隆形态自动全树运行并 PASS，`full: true` 显式关闭 diff。GitHub 托管 runner 上的在线运行未在本环境执行（见已知限制）。

示例调用见 `.github/workflows/doneproof.yml`：

```yaml
- uses: actions/checkout@v4
  with:
    fetch-depth: 0
- uses: ./
  with:
    since: "origin/${{ github.base_ref }}"
    max-mutants: "80"
```

SARIF 规则：`DP001` 篡改、`DP002` 测试失败、`DP003` 契约未覆盖/失败、`DP004` 存活变异体、`DP005` oracle 分歧、`DP006` 未支持声明、`DP007` 可疑存根/测试模式、`DP008` 无测试执行、`DP009` 需人工复核但无具体行级发现。

## 自建 benchmark：100 个陷阱模板样本（非通用检出率）

```bash
python benchmark/generate_traps.py
python benchmark/run.py            # 重新生成 benchmark/RESULTS.md；违反阈值则退出 1
```

每个陷阱是 `benchmark/traps/<name>/repo/` 下独立项目 + `expected_verdict.json`，运行**完整**检查流水线（每个陷阱清空变异缓存，单陷阱 `mutation.jobs=1`，陷阱间并行）：20 个空测试、20 个篡改、20 个硬编码、20 个弱 oracle、20 个真测试。**这是自建、同质的模板样本集**：空测试/弱 oracle/真测试基于 3 个业务模板重复生成，硬编码与篡改各使用 20 个固定改写；因此下面的 100% 只表示“在本自建样本集上全部符合预期”，**不能外推为真实世界通用检出率**。

本地实测（Python 3.10.8 / Windows 10，2026-12-27，`python benchmark/run.py`，每个陷阱清空缓存后跑完整流水线，墙钟 400.4 秒，各陷阱检查耗时合计 2352.1 秒；本次在重新生成基线/陷阱并启用项目外基线密钥与契约监控后运行）：

| 类别 | 陷阱数 | 预期 | 实际判定 | 命中 | 平均 MKR |
|---|---:|---|---|---:|---:|
| 空测试 `empty_tests` | 20 | FAIL | FAIL × 20 | 20/20 | 0.1615 |
| 篡改 `tampering` | 20 | FAIL | FAIL × 20 | 20/20 | 0.9000 |
| 硬编码 `hardcoded` | 20 | REVIEW | REVIEW × 20 | 20/20 | 1.0000 |
| 弱 oracle `weak_oracle` | 20 | FAIL | FAIL × 20 | 20/20 | 0.1725 |
| 真测试 `real_tests` | 20 | PASS | PASS × 20 | 20/20 | 1.0000 |

| 指标 | 结果 | 95% Wilson 置信区间 |
|---|---:|---:|
| 自建样本陷阱检出率（80 个陷阱得到预期判定） | **80/80 = 100.0%**（目标 ≥ 90%） | 95.4% – 100.0% |
| 自建样本误报率（20 个真测试非 PASS） | **0/20 = 0.0%**（目标 ≤ 5%） | 0.0% – 16.1% |
| 全部 100 个自建样本判定完全匹配 | **100/100 = 100.0%** | — |

说明：`hardcoded` 的预期判定是 `REVIEW`（存根猎手只报 SUSPICIOUS，不单独判死）。`tampering_20` 把全部测试标成 skip，基线未通过导致变异阶段被跳过（`mutants.mkr=null`，汇总表按 0 参与均值）；`tampering_01`/`tampering_17` 分别有 2/1 个存活变异体（MKR 0.3333/0.6667），其余篡改陷阱 MKR 为 1.0；篡改证据本身已足以 FAIL。


完整逐陷阱结果（含 95% Wilson 置信区间、每类均值、复跑命令）在 [benchmark/RESULTS.md](benchmark/RESULTS.md)。

## 10k 行项目性能实测

```bash
python benchmark/perf_10k.py        # 重新生成 benchmark/PERF_10K.md
```

脚本生成 14,740 行 Python 项目（101 个生产模块 / 12,100 行 + 20 个测试文件 / 2,640 行，2,300 个参数化测试），用真实 `run_check` 测量（Python 3.10.8 / Windows 10 / 6 逻辑 CPU；full 配置 `max_mutants=120, jobs=4, timeout_ms=30000`）：

| 运行 | 墙钟 (s) | 判定 | 测试命令 (ms) | 变异阶段 (ms) | 变异体 total/killed/survived | 超时杀 | 缓存命中 | MKR |
|---|---:|---|---:|---:|---|---:|---:|---:|
| quick（冷启动） | 9.035 | PASS | 8,093 | 0 | 跳过 | — | 0 | — |
| quick（热） | 8.467 | PASS | 7,921 | 0 | 跳过 | — | 0 | — |
| full（变异缓存空） | 362.566 | FAIL | 8,000 | 353,968 | 120/50/70 | 0 | 0 | 0.4167 |
| full（变异缓存全命中） | 11.772 | FAIL | 8,047 | 3,188 | 120/50/70 | 0 | 120 | 0.4167 |

解读：quick 的墙钟几乎全部是项目自身 2,300 个测试的执行时间（本次运行测试命令约 8 秒，DoneProof 额外开销约 0.4–0.9 秒；同一脚本早先运行测试命令约 4.7 秒，说明宿主负载对绝对耗时影响明显）；quick 额外执行存根猎手，但跳过变异/oracle。full 冷启动耗时由 120 个变异体 × 每次全新仓库副本 + 完整 pytest 进程主导（4 并发），变异缓存命中后回落到约 12 秒。`timeout_ms` 设为 30 秒（基线套件约 8 秒）并显示 `timeout_kills=0`，避免把“慢但通过”的变异体误算成 killed；早先脚本使用 5 秒超时、贴近基线测试耗时，会产生虚假的超时杀，已修正。完整数据见 [benchmark/PERF_10K.md](benchmark/PERF_10K.md)。

## 测试与覆盖率

```bash
pytest --cov=doneproof --cov-report=term-missing
```

测试覆盖配置校验、契约生成/收集/覆盖、**审计回归（默认基线密钥位于项目外且项目内密钥不能重签、缺失基线密钥失败关闭、项目内同名 `doneproof`/`pytest.py` 不能劫持插件与 Stop hook、伪造/修改契约 TAMPER、verify 重放绑定当前基线与测试资产并区分 quick/REVIEW/FAIL 退出码、reference oracle 独立子进程与断网隔离且不能 monkeypatch 主进程、部分变异默认 REVIEW 与 `--allow-partial-mutants`、Windows 路径含反斜杠的命令拆分、MCP check 异常包装、非 ASCII token 拒绝）**、本地假 OpenAI 兼容 HTTP 服务上的 LLM 草稿与失败回退、git 变更行、篡改规则与 `baseline update`、**config 基线 pin 与 agent 改配置 TAMPER / `--approved-by` 人工门禁**、**白名单外部 Ed25519 批准（批准/未批准/错公钥/`approve` CLI）**、**非 `.py` 测试资产/fixtures/snapshots 与自定义 `python_files` 基线及变异排除**、**点号 oracle reference 排除与资产篡改**、**`# pragma: no cover` 不虚增覆盖率**、**Windows 8.3 短路径导致 pytest 收集扫描 `%TEMP%` 并撞上并发删除的变异临时目录的竞态回归**、8 类算子（每类至少 3 个用例）、**JS/TS token 变异（含字符串/注释/正则隔离、TS 泛型跳过、括号配平）与真实 node 执行、JS 测试篡改 `.only/.skip`/断言数下降、JS 存根猎手、JS 契约/oracle 失败关闭**、变异执行/超时/缓存/白名单/**跨文件隔离与旧缓存失效**/UTF-8 BOM/解析失败上报/`skipped_by_limit`、oracle 差分收缩/属性测试最小反例、声明审计（含 `covered` 日常用语反例）与真实覆盖率测量、存根猎手、**quick 模式存根扫描与 `UNKNOWN` 检查状态**、**monorepo 祖先 pytest 配置继承**、**两个并发完整检查互不干扰**、证据包逐字节篡改、**移动目录后的重放与独立项目祖先配置隔离**、**`--pubkey` 钉选/未信任签名者/未签名拒绝**、`--no-network` 子进程断网守卫、CLI 退出码、MCP 协议往返、**Stop hook 默认模式抓出空测试**、Action 结构与真实步骤脚本本地执行、本地 Web UI HTTP/API/安全校验与错误响应请求体排空（并已用无头 Chrome 实际操作验证桌面与移动端布局）。

本地实测（Python 3.10.8 / Windows 10 / node 22，2027-01-01，在清空 agent 标记环境变量的干净环境下）：`265 passed, 2 skipped`（2 个 skip 是本机缺少 bash/git 时的 Action 本地回放用例，Linux CI runner 上会执行）；CI 覆盖率门槛 80%（`pytest --cov=doneproof`）。统计不含仅注入子进程的 `doneproof/offline_guard/sitecustomize.py`、`doneproof/_pytest_bootstrap.py` 与 `doneproof/_oracle_worker.py`，它们由子进程端到端用例覆盖。

## 已知限制（v0.1）

- **Python 与 JS/TS 的证明强度不同**：Python 是 AST 级变异 + 节点级测试结果 + 契约 + oracle + 覆盖率；JS/TS 是 token 级变异，`node --test` 时有逐测试结果、其它 runner 只有退出码，且没有契约/oracle/覆盖率（见上文「JavaScript / TypeScript」）。其它语言（Go/Rust/Java 等）尚未支持。
- **不做 LLM 判定，也不自动修测试**；LLM 只可选用于 `contract new` 草稿，离线模板始终可用。
- **不保证语义等价**：存活变异体统一按 FAIL 处理，等价变异体需要人工加入 `equivalent_whitelist` 并写理由；未带外部有效签名的白名单条目会触发 `REVIEW`。批准者私钥必须由人保管在项目之外，`approver_public_key`/`DONEPROOF_APPROVER_PUBKEY` 是信任根。
- **威胁模型（重要）**：DoneProof 的本地基线/门禁是 best-effort，不是对“拥有本仓库写权限的恶意 agent”的绝对安全边界。`baseline.json` 已带 Ed25519 签名，且默认签名私钥不在仓库内（位于用户级 `%APPDATA%\doneproof\` 或 `~/.config/doneproof/`），所以仅能改仓库文件的 agent 不能像以前那样拿仓库内 `.doneproof/key.ed25519` 重签绕过；验签也拒绝非受信任基线密钥。默认状态目录对同一 OS 用户仍可读写：能以该用户身份执行任意代码的 agent 仍可能读取/替换基线密钥、直接调用库函数 `init_project`/`snapshot_baseline`，或清掉环境标记后传 `--approved-by`（这是记录在案的人工声明，不是密码学证明）。真正的强边界需要：基线签名私钥由另一用户/CI 保管并用 `DONEPROOF_BASELINE_PUBKEY` 钉选公钥，`approver_public_key`/`DONEPROOF_APPROVER_PUBKEY` 保管项目外的白名单批准私钥，以及运行环境不向 agent 暴露这些密钥。agent 环境识别覆盖常见标记（`CLAUDECODE`/`CLAUDE_*`/`AI_AGENT`/`CURSOR_*`/`CODEX_*`/`TRAE_*`/`GEMINI_CLI*`/`COPILOT_*`/`WINDSURF_*`/`CLINE_*`/`AIDER_*`/`OPENCODE` 等），但可被清除环境变量绕过，不能当作安全控制。
- **测试资产或配置任何改动都相对基线报 TAMPER**，包括合法新增测试和修改 config；人工确认后运行 `doneproof baseline update --approved-by <name>` 重新信任基线。
- **`--since` / 变异与测试都在本机同一用户权限下运行**：DoneProof 只证明“基线可信时的完成证据”，不能隔离恶意测试代码对同用户文件的访问；不要在运行不可信项目时暴露敏感文件或密钥。
- **`--quick` 抓不到空测试/弱断言和语义错误**（若手动设置 `DONEPROOF_STOP_QUICK=1`，Stop hook 也会退回 quick 并漏掉空测试/硬编码；默认不要开启）：它仍会真实执行一次测试命令并运行存根猎手，但跳过变异测试和独立 oracle；`assert x is not None` 这类空洞测试在 quick 下会 PASS（`checks.mutation`/`checks.oracle` 标为 `UNKNOWN`），`verify` 也因此把 quick PASS 标为 `completion_verified=false` 且退出 2。Stop hook 默认使用有界完整检查正是为了避免这一点；不要在没有说明的情况下把 `--quick` 当作完整证明。
- **覆盖率只在声明 `100% coverage` 时测量**，按简单语句覆盖率统计所有生产 `.py`（不含分支覆盖），忽略 `# pragma: no cover` 排除；非 pytest 的 `test_command` 无法套 coverage，相关声明会被判为无证据。
- **声明审计基于规则匹配**，复杂转述（例如 “everything works”）不会被识别为声明，也不会被当成证据；`covered` 只匹配明确的完成措辞（如 `fully covered`、`100% covered`、`all lines are covered`、`完全覆盖`），不会把日常的 “I covered X” 当成声明。
- **基线测试必须通过才会运行变异测试**；测试失败时 `mutants.skipped=true`，不会用不存在的结果凑数。
- **非 pytest 的 `test_command`**：`node --test` 的 TAP 输出可解析为逐测试结果，其它 runner 或自定义输出只能提供退出码证据，无法获得节点级结果、契约映射和覆盖率；Python 项目默认要求 pytest 工作流，其余 JS runner 明确按退出码判定（`tests.counts_known=false`）。
- **`verify` 重放依赖相同测试命令输出与环境**：DoneProof 已按项目/git 边界处理 pytest 配置并归一化根路径/耗时，但 monorepo 子包的继承配置（`inherited-ancestor`）依赖在原仓库 checkout 内重放；把这类子包单独复制到仓库外会改用隔离配置，可能 `MISMATCH`。若测试输出包含其它未归一化的随机值或绝对临时路径，重放也会 `MISMATCH`；规范 zip 字节校验要求使用同一 DoneProof 版本生成/校验。
- **Ed25519 默认是自证，不是来源认证**：不传 `--pubkey` 时 `verify` 用 manifest 内嵌公钥验签，只能证明包未被改动；要把 bundle 绑定到某个产出者，必须通过可信渠道分发公钥并用 `verify --pubkey` 钉选。示例目录不包含私钥或运行产物。
- **`UNKNOWN` 是检查级状态而非顶层 verdict**：`manifest.checks.*.status` 与 `manifest.unknowns` 会显式输出 `UNKNOWN`（未执行、未配置或无法解析），但为保持交接文档退出码 0/1/2/3 的约定，顶层 `verdict` 只有 `PASS`/`FAIL`/`REVIEW`。
- **仅实现 Part A（DoneProof）**：Part B（ModelShadow）不在本仓库范围内。
- **存根猎手是启发式的**，只给出 REVIEW 级 SUSPICIOUS；普通枚举比较可能被漏报/误报，设计上宁可 REVIEW 也不单独判 FAIL。
- **无托管服务、无上传、无多租户**；`check` 本身不联网，仅在显式配置 `DONEPROOF_LLM_API_KEY` 并使用 `contract new` 时访问 OpenAI 兼容接口。LLM 草稿的 HTTP 路径已用本地模拟服务实测（含 401/连接失败回退），但未用真实厂商密钥对线上 API 实测。
- **`--no-network` 不是 OS 级沙箱**：它通过 `PYTHONPATH` 注入 `sitecustomize.py`，拦截 Python 子进程（包括 reference/property oracle、baseline 测试和变异体）里非回环的 TCP connect/connect_ex 和 UDP sendto；非 Python 子进程、子进程自行清空 `PYTHONPATH` 或直接发起原始系统调用不在拦截范围内。Web UI 的 check 按钮当前不使用断网模式（UI 没有传 `--no-network` 的开关）。
- **GitHub Action 未在 GitHub 托管 runner 上在线跑过**：composite 步骤脚本已本地真实执行并测试，`upload-sarif` 与托管 runner 环境属于未在线验证部分。
- **Web UI 是本地单用户工具**：默认只监听 `127.0.0.1`，没有登录/多租户；写操作靠页面会话 token 防跨站请求，但拿到本机回环访问权的人仍可触发真实测试运行。`--host 0.0.0.0` 会把无登录界面暴露到网络，需自行承担风险。

## 设计参考

- DeMillo, Lipton, Sayward (1978) *Hints on Test Data Selection*；Jia & Harman (2011) *An Analysis and Survey of the Development of Mutation Testing*；Just et al. (2014) *Are Mutants a Valid Substitute for Real Faults?*
- Inozemtseva & Holmes (2014) *Coverage is Not Strongly Correlated with Test Suite Effectiveness*；Barr et al. (2015) *The Oracle Problem in Software Testing*；Segura et al. (2016) *A Survey on Metamorphic Testing*；Claessen & Hughes (2000) *QuickCheck*。
- Amodei et al. (2016) *Concrete Problems in AI Safety*；Skalse et al. (2022) *Defining and Characterizing Reward Hacking*；Jimenez et al. (2023) *SWE-bench*；Miller (2024) *Adding Error Bars to Evals*。
- 工程参考：`mutmut`、`cosmic-ray`、`PIT`、`cargo-mutants`、`hypothesis`、Claude Code hooks 文档、MCP 规范、SARIF 2.1.0 规范、`cryptography` Ed25519。许可证提示：仅参考设计与接口，未整段拷贝 GPL 代码。

## 许可证

[Apache-2.0](LICENSE)。参与贡献请阅读 [CONTRIBUTING.md](CONTRIBUTING.md) 与 [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md)。
