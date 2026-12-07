# 历史新闻正文与市场知识库召回

沿用现有日线路由。在给定 `daily_quotes` 绑定上，可选配置：

```yaml
daily_quotes:
  database: "/data/quotes-increment.sqlite"
  document_index: "/data/market-documents.sqlite"
  tenant_id: "default"
  collection: "ashare"
```

日线仍按证券代码、交易日精确读表。明确新闻日期或月初/月底时，用发布日期与发行人查找候选；明确报告期的财报题改按发行人和报告期选候选。混合问题先拆出行情，剩余问题单独匹配日期和发行人，避免将交易日错用作新闻日期。候选仍在已授权的知识库内做 RAG，使用原文档引用，并按文档（而非段落）分配排名名额。目录记录与最新文档版本不符、无可靠候选、显式文件/时态筛选时沿用原检索链。

正文从出版方公开页面的正文区域提取，保存在本地目录与导出 JSONL；不把导航、转载来源、广告和验证码页面当正文。查询只附正文摘录和原始来源。发布页日期冲突、未验证、不可访问时保留原有标题与 URL 并记状态，正文数据不提交到 Git。要关闭优化而保留精确日线，只删除 `daily_quotes.document_index` 并重启。

本实验固定证券宇宙、原 114 题和历史 80 题，不从题目或 qrels 选择新闻。补采先发现公开新闻索引，保留发现全集；优先解决 2024 年稀疏区间，并对随后月份按发行人分配抓取份额。严格区分「发现链接」「入库新闻」「成功验证正文」。新闻在知识库保有原始文档 ID/版本，目录负责存储用于召回和摘录的长文。

## 复现

- 采集脚本额外依赖 `beautifulsoup4`。用 `benchmarks/discover_ashare_news.py --help` 与 `benchmarks/collect_ashare_news_bodies.py --help` 查看路径参数。
- 用 `scripts/build_market_documents.py --help` 构建目录：指数名单、原语料、上轮增量语料、新选新闻，及成功正文的 `body_index.jsonl`。只使用该知识库真实文档的外部 ID 和版本。
- 用 `benchmarks/run_ashare_news_tuning.py prepare` 在前次扩展索引副本上添加新文档，`evaluate` 按题集运行基线（不传目录），仅元数据（在旧库传无正文目录），或补采＋新路由（在新库传含正文目录）。每个实验在新输出目录中运行，保存逐题结果和输入题集哈希。
- Recall@K 按冻结题目标签、去重后的文档计算。新补采的相关报道可能尚未在旧标签中；该实验衡量保留旧相关文档的能力，不给新文档追加分数。历史题是抽样；本地 mock embedding + RRF 测检索，不是生成答案正确率。
