# Scientific Analysis Auditor 提交说明

## 好任务

科研表格分析的风险不只在于统计方法选择，还在于导入、缺失值识别、重复记录处理、查询连接、统计口径、绘图和报告回填之间的连续失配。一个最终图形可能样式正确，却因为默认 NA 转换、重复行删除或连接扇出而使用错误分母；只返回结论也无法定位错误发生在哪一步。

本作品面向 CSV/TSV、JSON/JSONL、Excel 和 SQLite 的小中型科研表格任务，将字段核对、清洗、常见统计分析、可视化和报告组织为可复跑流程。它重点解决三个可检查的问题：每个原始行最终去向是否明确，每个报告数字是否能回到计算表和源数据，以及失败是否被准确保留为失败。它不预置 Concrete、Iris、Wine 或任何正式案例的答案。

## 好作品

根目录 `SKILL.md` 是 Agent 执行入口，`GUIDE.md` 给出安装、调用、输入输出、边界和失败处理，`references/` 分别定义执行计划与统计决策规则。三个 Python 脚本承担确定性工作：

1. `scripts/inspect_case.py`：记录输入 SHA-256、原始快照、字段类型、缺失、重复、异常候选、SQLite 模式和外键检查；SQLite 使用 `mode=ro`。
2. `scripts/run_workflow.py`：按显式 JSON 计划依次执行清洗、描述统计、独立组比较、相关、列联分析和 OLS/HC3 回归，输出效应量、诊断、Holm 校正、PNG/SVG 图形及图形源数据。清洗生成 `row_lineage.csv`、`value_changes.csv` 和 `excluded_rows.csv`，并关闭 pandas 默认 NA 推断，避免静默转换。
3. `scripts/validate_result.py`：检查 `case_id`、原 `output_contract` 字段、状态、来源、不确定性、变更记录和已声明产物路径，并核对分析/运行状态。

标准调用为：

```bash
python3 /skills/weekly-skill/scripts/inspect_case.py --input /input --work /app/work --snapshot /app/output/evidence/raw
python3 /skills/weekly-skill/scripts/run_workflow.py --plan /app/work/analysis_plan.json --input /input --output /app/output
python3 /skills/weekly-skill/scripts/validate_result.py --case /input/case.json --result /app/output/result.json --output /app/output
```

Agent 仍须阅读真实任务、数据字典和材料，选择与设计匹配的方法，生成任务特定的 `report.md` 和 `result.json`。对配对/重复测量、生存、调查权重、因果识别等未覆盖设计，流程要求使用经过验证的定制代码或返回有边界的部分结果，而不是套用独立组检验。依赖版本见 `requirements.txt`；`examples/minimal/` 是明确标注的合成接口示例。

## 好效果

本地验证使用 Python 3.12.4、NumPy 2.3.2、pandas 2.3.1、SciPy 1.16.1、Matplotlib 3.10.9、openpyxl 3.1.5 和 xlrd 2.0.2，覆盖以下可复核检查：

- 16 行合成输入经一次精确重复删除后保留 15 行；4 项分析和 3 类图形全部完成，缺失标记、数值转换和插补均写入变更表。
- 输入审计识别 5 个文件和 2 张表，正确跳过嵌套分析计划 JSON；SQLite 只读查询返回预期的 9 行并保存 SQL 与源哈希。
- 12 项独立回归覆盖无表头 `.data`、包装 JSON、无穷值、全删后零行、双结局 Holm、区间随 alpha 变化、秩检验事后比较、空变更表、混合类型组、纯清洗删空、派生溢出和未定义热图，全部通过。
- 合成契约正向验证无错误；负向测试能拒绝顶层/嵌套类型错误、required-only 字段遗漏、空来源、未知来源路径、只有哈希而无路径，以及位于 `/app/work` 的正式产物。
- 仅以公开官方格式样本验证导入：Iris 为 150 行、Wine 为 178 行、旧式 Concrete `.xls` 为 1030 行；这些读取测试不构成正式案例答案或统计结论。
- 非法数值输入返回退出码 2并定位源数据行；零方差 Welch 比较传播为 `partial`，空 SQLite 查询为 `failed`，均保留错误证据。
- Skill 规范检查通过；提交资源受题目 50 个 UTF-8 文本文件、单文件 500 KB、总计 2 MB、无符号链接约束。

这些测试证明接口、谱系和错误处理按设计运行，不是平台固定案例成绩，也不证明相对基础 Agent 的数值增益。本题未在本地提供组织方三个正式案例任务或基础 Agent 对照，因此本说明不声称官方得分、质量提升比例或耗时改善；实际效果由平台在相同输入和权限下的对照运行判定。

公开作品位置见提交根目录的 `GITHUB_URL.txt`。该文件由提交前取得的有效 GitHub 公开链接生成，仓库内容与本提交 Skill 保持一致。
