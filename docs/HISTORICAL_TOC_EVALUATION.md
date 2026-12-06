# 历史目录加权对照

REST 检索请求和 MCP 的 `time_travel_search` 可显式传入 `historical_tree_boost: true`。实验使用既有的目录向量评分，只给已通过有效时间、事务时间与文档范围筛选的召回候选加分。读取目录向量时同时匹配知识库、文档谱系、修订版本和章节。加权与基线共用查询向量，无需为查询再调用一次嵌入模型。

## 评测口径

将 FIPS 203 的公开草案和终稿以两次修订写入同一文档。固定有效时间为终稿发布日期，分别以草案写入和终稿写入时刻作为事务时间。以两版 PDF 书签标注章节及页范围。每个问题在同一快照上各运行一次开启与关闭，轮换执行顺序，均使用 SQLite、PyMuPDF、MiniLM 和前五返回预算。排序阶段使用 fast 模式。 [NIST 草案](https://csrc.nist.gov/pubs/fips/203/ipd) · [NIST 终稿](https://csrc.nist.gov/pubs/fips/203/final)

对照记录章节命中、页位置命中、MRR 与本机检索延迟。页位置以书签区间近似，章节命中不等同于答案正确。目录排名读取与快照中可见内容匹配的修订向量，当前存储没有目录向量回填完成时间的历史记录。因此这项实验测量的是历史内容上的排序，无法复原当时尚未完成索引的服务状态。

## 结果

| 40 个问题与快照组合 | 关闭 | 开启 |
| --- | ---: | ---: |
| 章节 Hit@1 | 14/40 | 16/40 |
| 章节 Hit@5 | 26/40 | 27/40 |
| 章节及页位置 Hit@5 | 26/40 | 27/40 |
| 章节 MRR@5 | 0.480 | 0.514 |
| 错误修订版文本命中 | 0 | 0 |
| 本机 P95 | 92.54 ms | 89.51 ms |

前五命中在草案上补齐 1 个，丢失 0 个，终稿逐题持平。单轮 P95 的约 3 ms 差异不足以判断速度提升。评测只覆盖同一标准的两版 PDF，历史目录加权保留为显式选项。

## 复跑

```sh
uv run python benchmarks/run_historical_toc.py benchmarks/datasets/stage0 \
  --model /path/to/minilm.onnx --tokenizer /path/to/tokenizer.json \
  --output /tmp/historical-toc.json
```
