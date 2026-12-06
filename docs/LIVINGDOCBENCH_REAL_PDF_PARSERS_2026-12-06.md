# LivingDocBench · Docling 和 MinerU 真实解析对照

## 实验条件

沿用上一轮的 PDF。ColPali 使用固定的 arXiv v1（20 页）与 v2（20 页），受控对照使用同一份 50 页数字 PDF 的初版及第二版，只修改一处数字与一张矢量图。对两种解析器分别先正常入库旧版并预热模型，再测修订版的直接全量解析和增量解析。如果正常增量没有触发回退，则在同一更新上强制一次回退并单独标注。报告中的耗时是解析调用墙钟时间，涵盖页指纹、原生解析、输出转换与目录重放，不含后续检索和新版本数据库提交。 [前轮实验](LIVINGDOCBENCH_PDF_FALLBACK_COST_2026-12-06.md) · [ColPali 版本记录](https://arxiv.org/abs/2407.01449#submission-history)

Docling 使用项目原生 SDK 入口。MinerU 2.7.6 使用本地原生 `pipeline` 与数字 PDF 的 `txt` 模式，表格和公式处理按原生默认启用。实验适配器读取 MinerU 原生结构化结果、页码及区域，并复用 DeltaRAG 的指纹、目录重放与回退路径。项目当前的 MinerU 入口仍委托给 Docling。两组都关闭 DeltaRAG 的附加区域 OCR。 [Docling DocumentConverter](https://docling-project.github.io/docling/reference/document_converter/) · [MinerU 原生入口](https://github.com/opendatalab/MinerU/blob/master/docs/en/usage/quick_usage.md)

每个增量与回退结果均与**同一解析器**的全量结果比较。切片按模态、指纹和正文 SHA-256 比较，引用另外包含 PDF 物理页码、章节路径和坐标，目录比较章节路径、页码、层级及节点哈希。逐项记录缺失、多出和顺序变化。受控修订另查预标文本页码和旧数字是否消失。跨解析器的坐标与结构语义不同，原始精度不直接横比。

## 结果

| 后端与语料 | 全量 | 增量 | 实际跳过页 | 回退总耗时 | 回退中再次执行的全文解析 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Docling · ColPali | 12.49 s | 7.59 s | 12 / 20 | 24.09 s（强制） | 14.60 s |
| Docling · 50 页修订 | 21.18 s | 1.95 s | 48 / 50 | 18.52 s（强制） | 17.40 s |
| MinerU · ColPali | 77.13 s | 31.67 s | 12 / 20 | 75.15 s（强制） | 49.98 s |
| MinerU · 50 页修订 | 31.26 s | 4.69 s | 48 / 50 | 34.36 s（强制） | 30.03 s |

Docling 2.156.0 在 ColPali 上保留了全部 205 个切片和 48 个目录节点；首轮增量有 2 条严格引用差异，强制回退仍有 1 条。追加定位复跑中，两条路径的 205 个切片、48 个目录节点和全部引用均与同次全量对照一致，第 12 页的原文锚点也命中。严格引用差异在追加试验中没有复现，无法将首轮差异独立归因为页码、章节或坐标。50 页修订中，61 个切片、45 个目录节点及 4 个原文断言均通过；增量和强制回退各有 1 条严格引用差异。

MinerU 2.7.6 在 ColPali 上生成 181 个切片和 48 个目录节点。增量的切片、引用及含哈希的目录三个快照各缺 1 项、多 1 项，目录位置列表一致。当前章节守卫未识别出这次漂移。强制完整解析后，所有比较恢复一致。50 页修订中，增量与强制回退均保留全部 55 个切片、50 个目录节点及完整引用，4 个原文断言也全部通过。

四个主试验的正常增量均未触发章节回退。强制回退行是实际运行了稀疏和全量两次原生解析的探针；最后一列直接记录第二次原生调用。各行是 Apple M3 Pro 上的单次墙钟观测，两种后端存在运行重叠。Docling 使用 CPU（3 线程），MinerU 使用 MPS 并允许 CPU 回退。总耗时受运行状态影响，单次全量与回退总耗时的差值不足以估计稳定的额外成本或给两个解析器排名。

两种后端的全部输出引用页码均在范围内。MinerU 在公开大改版上的切片漂移说明仅检查标题上下文无法验证所有原生布局模型输出；目录位置一致也不足以保证切片和引用等价。当前对照覆盖这两对 PDF 和指定模型配置，跨页逻辑表格、扫描件和生产延迟需单独实测。

## 复现

在两个独立的 Python 3.12 环境分别安装项目和实测后端。模型会从 Hugging Face 下载，已有模型缓存可减少首次初始化时间。

```bash
uv venv --python 3.12 /tmp/deltarag-docling-eval
uv pip install --python /tmp/deltarag-docling-eval/bin/python -e '.[docling]' 'docling==2.156.0'
DOCLING_DEVICE=cpu DOCLING_NUM_THREADS=3 OMP_NUM_THREADS=3 HF_HUB_DISABLE_XET=1 \
  /tmp/deltarag-docling-eval/bin/python benchmarks/run_real_pdf_parsers.py \
  --backend docling --output benchmarks/runs/real-docling-2026-12-06.json

uv venv --python 3.12 /tmp/deltarag-mineru-eval
uv pip install --python /tmp/deltarag-mineru-eval/bin/python -e . 'mineru[pipeline]==2.7.6'
MINERU_DEVICE_MODE=mps MINERU_MODEL_SOURCE=huggingface PYTORCH_ENABLE_MPS_FALLBACK=1 \
  HF_HUB_DISABLE_XET=1 OMP_NUM_THREADS=3 YOLO_CONFIG_DIR=/tmp/deltarag-mineru-yolo \
  /tmp/deltarag-mineru-eval/bin/python benchmarks/run_real_pdf_parsers.py \
  --backend mineru --output benchmarks/runs/real-mineru-2026-12-06.json
```

追加的 Docling 引用定位复跑仅选 `--workloads colpali`，使用 CPU 2 线程和离线模型缓存。[逐次结果与模型仓库修订号](../benchmarks/evidence/real-pdf-parsers-2026-12-06.json)
