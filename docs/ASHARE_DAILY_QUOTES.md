# A 股日线查表与财报、新闻混合检索

DeltaRAG 默认使用原检索链。设定 `daily_quotes` 后，服务仅在绑定的租户和知识库内识别**单只证券 + 明确交易日**的问题，按 SQLite 复合主键精确查人民币未复权日线。财报、新闻仍走知识库 RAG；混合问题用「以及」「另请给出」等连接词时，行情和资料分别检索，返回各自的引用。

## 准备和启用

1. 整理证券 JSONL（`code` 为六位字符串，另含 `name`、`exchange=sh/sz/bj`）与日线 JSONL（`code`、`exchange`、`date`、`open/close/high/low`、`adjustment=none`、`source`、HTTPS `source_url`）。如上游有成交量、成交额、涨跌幅，分别填入相应字段；缺失值保持空。
2. 将对应日线引用文档导入目标知识库，文档外部 ID 使用 `price:<code>:<周一日期>`（默认）或 `price:<code>:<YYYYQn>`（`--bucket quarter`）。文本中每个交易日独占一行，列顺序：`YYYY-MM-DD | 开盘价 | 收盘价 | 最高价 | 最低价`，其后可加其他列。查表命中还要核对活跃引用片段中的 OHLC；表与文档错位、文档被删除时不会伪造引用。
3. 创建只读查询使用的快照。增量用 `--seed` 把旧快照复制到新文件后添加新键；重复键报错，旧文件不变。按周建的基线可与按季度分桶的新增记录共存。

```sh
python scripts/build_daily_quotes.py \
  --companies ./companies.jsonl --quotes ./prices.jsonl \
  --as-of 2026-12-07 --out ./daily-quotes.sqlite
```

在 DeltaRAG 服务配置加入（容器中使用容器可读的挂载路径），然后重启服务：

```yaml
daily_quotes:
  database: "/data/daily-quotes.sqlite"
  tenant_id: "default"
  collection: "ashare"
```

例如：`603986 在 2026-12-04 的收盘价是多少？`；也可问「兆易创新的三季报累计营业收入是多少？另请给出 2026-12-04 的收盘价。」结果的 `daily_quote` 是实际行情行，不是向量分数。没有对应行情（休市、停牌或未采集）时不顺延到最近一天；未写年份的中文月日按快照年份解释。多只证券、多交易日、图像、指定文件或双时态检索继续按普通检索处理。日线交易日与 DeltaRAG 的文档版本查询时间是不同概念。

**关闭**：移除设置中的 `daily_quotes` 后重启，检索恢复原链路，不需要删除文档或重建索引。

## 本地复测

- 基线：沿用原 114 题、相关文档标签和 3,098 文档，并验证 SHA-256；同一索引分别关闭与开启查表。
- 增量：保留原文档 ID、谱系与版本。导入新增财务指标卡片、新闻标题索引和日线引用文档，并启用新增日线快照；分别复测原题和独立的历史抽样题。历史报告全文链接如有则随数据导出，不等于已将 PDF 全文索引。新闻样本不是全量报道。
- 指标：按文档去重后算 Recall@K／nDCG@K；「来源齐全」要求至少命中每一类有标注的来源。结构化数值单独和冻结答案逐项比对；未跑生成模型。
- 使用仓库的本地 mock embedding、RRF、SQLite；绝对数值不代表换用生产嵌入与重排后的指标。实验使用固定名单，不回溯每一年的指数成份变动。

```sh
# BASE 是原数据快照目录；HISTORY、OUT 由本地实验指定。
python benchmarks/collect_ashare_history.py prices --base "$BASE" --out "$HISTORY"
python benchmarks/collect_ashare_history.py reports --base "$BASE" --out "$HISTORY"
python benchmarks/collect_ashare_archive_news.py --base "$BASE" --out "$HISTORY"
python benchmarks/collect_ashare_sina_supplement.py --base "$BASE" --out "$HISTORY"
python benchmarks/collect_ashare_filing_links.py --history "$HISTORY"  # 可选，补财报来源
mkdir -p "$OUT"
python scripts/build_daily_quotes.py --companies "$BASE/companies.jsonl" \
  --quotes "$BASE/prices.jsonl" --as-of 2026-12-07 --out "$OUT/quotes-baseline.sqlite"
python scripts/build_daily_quotes.py --companies "$BASE/companies.jsonl" \
  --quotes "$HISTORY/prices_increment.jsonl" --as-of 2026-12-07 --bucket quarter \
  --seed "$OUT/quotes-baseline.sqlite" --out "$OUT/quotes-increment.sqlite"
python benchmarks/run_ashare_quote_increment.py baseline --base "$BASE" --history "$HISTORY" --out "$OUT"
python benchmarks/run_ashare_quote_increment.py increment --base "$BASE" --history "$HISTORY" --out "$OUT"
```
