# Exp 10 支持周期留出候选 · 2026-12-12

仅开放双人独立标注。未取得人工提交及裁定，未运行正式评测。

来源为 [endoflife.date 项目](https://github.com/endoflife-date/endoflife.date) 的原始 Markdown 文件，非厂商公告。按产品文档族隔离，所有周期和兄弟版本一并保留。对 benchmarks/fixtures 和 benchmarks/evidence 下既有 182 份 JSON 类文件检查仓库名、路径和原件 SHA-256，未命中。该检查仅覆盖已登记材料。后续开发不得使用这些家族。Windows Server 和 Surface 同属微软，做发行方敏感性分析时合并。全批共享一个编辑来源。

以 extend EOL 搜索提交，抽查 11 族。Unity、CakePHP 有布尔期限，Drupal 缺统一 releaseDate，暂缓。纳入 DuckDB、Firefox、Windows Server、Symfony、Nutanix Prism、Surface、MediaWiki、Fairphone 共 8 族，16 件，12 处日期变化。该批偏向延长支持期限，不代表所有修订。

[采集清单](../benchmarks/fixtures/exp10-lifecycle.json) 的原件地址按 https://github.com/endoflife-date/endoflife.date/blob/{ref}/{path} 生成。GitHub 按提交读取原始字节，核对 Git 对象哈希、长度与 SHA-256。另读新版 ref^ 的同路径文件，确认对象与旧快照相同，旧快照本身不一定是直接父提交。recorded 取 GitHub 提交记录 created_at，旧版只从选定记录起算，非首次发布或上线时刻。日期来自原文同周期字段，业务区间按日，记录区间按 UTC 秒。[行号和包摘要](../benchmarks/evidence/exp10-lifecycle/audit.json) 与[题干](../benchmarks/evidence/exp10-lifecycle/questions.json) 分开冻结。每处取两版结束日及各自前一天，交叉修订记录前一秒和当秒。无真实撤回事件，不计撤回分母。

原件归来源贡献者，第三方权利及再分发范围待核，仅限本地核验，勿公开上传标注包。原件在 benchmarks/datasets/exp10/{blob}.md。使用 .venv/bin/python benchmarks/prepare_exp10_lifecycle.py 离线复核并生成 A、B 子目录。仅分别开放对应目录，隔离提交。原始提交分别计算 SHA-256 锁定后才可互比。

按[规范](LIVINGDOCBENCH_SPEC.md)分层报告原始一致率、可见性 κ ≥ 0.80 和逐题引文集合宏 F1 ≥ 0.85。96 题共享 12 个变更，不能把重复题当独立变更。变更类别单一且不足 20，须补充异类修订后再核验变更 κ。未达门槛重盲标。第三人查原件裁定，保留两份原标、分歧、理由及签署记录。冻结裁定、查询和运行配置后方可正式评测。逐题逐臂逐重复保留题号、家族、两个时点、期望与实际版本、引用行号、完整排名、过期与未来泄漏、错误和耗时，按家族重采样。
