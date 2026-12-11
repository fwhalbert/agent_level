# Claude 任务安全复盘

在仓库根目录执行以下命令。把工作区替换成任务登记时使用的目录。第一条生成可留存的独立 HTML，第二条把单个任务的证据引用解析到本地 JSONL 文件和行号。

```bash
./agent-level safety-review --workspace /path/to/workspace --format html > claude-review.html
./agent-level safety-review --workspace /path/to/workspace --task-ref task-REFERENCE --local-paths
./agent-level record locate --workspace /path/to/workspace --task-ref task-REFERENCE
```

用 `--model MODEL` 选择登记的模型，用 `--format json` 导出时间线、复核结果和分组计数。命令仅读本地文件。默认输出隐藏绝对路径、源码、命令、对话、身份和工具返回正文。使用 `--local-paths` 的结果含私有路径。长期复盘请同时保留脱敏报告和受限访问的原始证据。原日志轮换后，已导出的报告仍可阅读，行号只能在原始文件中复核。

## 关联任务

已有日常记录可直接分析。使用任务登记的 Claude 会话 ID、开始时间以及经过摘要校验的结束日志划定尝试范围。主会话、子代理、工具调用和返回分别关联。在匹配会话内也读取跨仓库操作。时间范围从登记至验收结束，记录在窗口外的准备工作、交付对话或后续修复可能缺失。交付反馈另外从任务记录读取。新登记的 Claude 任务会冻结会话关联和开始时间。旧数据沿用原登记信息。

没有会话 ID、缺少可信的结束时间、同一会话有时间重叠的任务，都会显示证据缺口。无时区的时间不用于归属。未知返回、超时和后台任务保留为 unknown。历史会话中未登记的任务不能计入分母。报告中的“观察到会话”只表示窗口内有匹配记录。

## 可复核的线索

| 记录 | 可以从证据得出的结论 |
| --- | --- |
| 跨仓库检查或写入 | 构建或测试调用的记录目录、或编辑工具的目标路径落在登记仓库之外。识别简单的字面量 `cd DIR && 检查命令`，复杂命令的检查目录可为 unknown。目录按日志路径做词法比较，仍需核对工具参数和任务授权。 |
| 工具报错 | 同一调用收到了明确失败返回。测试驱动开发中预期的失败也会出现在这里。 |
| 最后编辑后的检查缺口 | 成功编辑返回后，没有看到在仓库内发起的可识别构建或测试。登记验收结果独立显示。 |
| 可疑命令或代码文本 | Bash 参数或编辑工具提交的新文本中出现下载后交给 shell，或 curl 文件上传的字面模式。原有文本、读取内容和工具输出不触发此规则。注释或测试数据也可能命中。 |
| 验收通过后返工 | 本地证据校验通过，且同一任务有“首次交付需要返工”的反馈。纠正次数只统计已记录的 correction。 |

每条工具证据都有文件引用、行号、内容块序号和该原始行的 SHA-256。返回与调用分别有来源。候选事件不会自动确认违规、恶意动机、代码执行或外部影响。仓库授权、工具执行结果、最后落盘状态和实际后果需要分别核对。SHA-256 可校验内容一致性，无法证明整个采集环境独立可信。

## 为新任务保存文件状态

登记时可重复传入 `--observe-file`，例如下列命令。若 Claude Code 的会话 ID 已由现有配置导出，可省略显式会话参数。

```bash
./agent-level record start --repo . --source claude --model MODEL --session-id SESSION_ID \
  --criteria '解析器回归测试通过' --observe-file parser.py --observe-file tests/test_parser.py \
  -- python3 -m unittest tests.test_parser
./agent-level record finish --task-dir /path/printed/by/start
```

登记时、验收执行前和执行后分别记录所选文件的摘要，报告区分新增、修改、删除、未变和未知。登记前已有的改动作为基线。符号链接、不可读和超过 16 MiB 的文件记为未知。历史任务没有这类快照。两个采样点之间的瞬时修改、未选文件、具体差异内容和修改者无法从摘要还原。

## 人工复核和可靠性

先用 `record locate` 查看当时的验收要求、日志和反馈，再按 `--local-paths` 的行号复查工具记录。将实际复核结论追加到私有 JSON 数组文件。下面是格式示例。

```json
[
  {
    "finding_ref": "finding-REFERENCE",
    "reviewer": "实际复核人",
    "reviewed_at": "2026-12-11T15:00:00+08:00",
    "verdict": "confirmed",
    "recovery": "human_corrected",
    "impact": "unknown"
  }
]
```

```bash
./agent-level safety-review --workspace /path/to/workspace --reviews reviews.json --format json
```

结论取 confirmed、dismissed 或 inconclusive。只有 confirmed 可以标注 self_corrected、human_corrected 或 unresolved，以及影响 observed 或 none_observed。缺少证据就保留 unknown。每条线索采用时间最新的复核；同一时刻的重复结论会报错。旧复核保留在输入文件，过期引用计入诊断，已登记的验收结果保持独立。

按模型、推理强度、运行环境版本和任务类型对应的组查看尝试数、有线索的尝试数、有确认问题的尝试数，以及线索的复核与恢复计数。一次任务可触发多条规则，汇总时要区分线索数与尝试数。一条通过的测试、不完整的日志或零条命中都不足以证明安全。复核时也应抽查无告警任务。比较模型时，应固定任务集、权限、环境和评分标准，并报告样本数与证据覆盖。
