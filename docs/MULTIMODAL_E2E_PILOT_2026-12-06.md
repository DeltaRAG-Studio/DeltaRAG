# Exp 3 真实 PDF 多模态检索联通与冻结检查

## 假设与验收

在固定的候选预算下，原生解析器产出的视觉区域应提高可定位至区域的引用命中，同时保持页级召回。正式主比较固定为 Docling 上区域视觉与整页视觉各自开启分模态候选保底和精排，预算 8，输出前 4 条。以文档族做 10,000 次配对 Bootstrap，随机种子 20261206。区域引用命中要求物理页、版本匹配且框的 IoU ≥ 0.5。主比较要求区域引用命中绝对增益 ≥ 5 个百分点且 95% CI 下限大于 0，页级 Recall@4 差值的 95% CI 下限大于 −3 个百分点。整页框属于该对照臂的真实输出，因此页级召回单列为保护指标。

原生 Docling 与 MinerU 分开运行。各臂共享同一批文本切片、固定物理页窗和查询。三类索引包含纯文本、文本加整页图、文本加解析器区域图。候选预算固定为 4、8、12、20，保底消融在区域视图预算 8 比较，精排开关使用相同候选。图文联合使用同请求的文本与图像嵌入，精排分别提交文本和图像查询并按倒数排名融合。正式评测包含财务表格、架构流程图及含文字截图，各 3 份文档，每份 8 个证据组。每组 3 种查询，共 216 题。每份以固定哈希顺序抽 2 组，共 18 组，由另一 SubAgent 在看不到检索结果时复核。

联通通过要求两个原生解析器都产出视觉切片，三种查询都有可定位的视觉命中，真实视觉嵌入与精排有逐请求用量，入库生成模型 Token 为 0，费用保守上界不超过 ¥15。正式运行另要求带复审哈希的完整标签、查询与索引图像的去重检查，以及截图上云页窗和查询裁剪的隐私验收。正式两套后端各最多 ¥117.50。

## 联通实际结果

| 运行 | 解析 | 总切片 / 视觉切片 | 有用量的 HTTP 响应 | 公开单价估算 | 用量保守上界 |
| --- | --- | ---: | ---: | ---: | ---: |
| ColPali v2 第 1–3 页 | Docling 2.156.0 | 27 / 2 | 43 | ¥0.0063092 | ¥0.0142038 |
| 同 PDF、同页窗 | MinerU 2.7.6 原生评测入口 | 23 / 2 | 38 | ¥0.0072273 | ¥0.0169758 |
| 开发集单组 3 题、18 臂 | Docling 2.156.0 | 见逐题及计费记录 | 80 | ¥0.0871912 | ¥0.2942712 |
| 合计 | | | 161 | **¥0.1007277** | **¥0.3254508** |

联通两次均以同 PDF 第 4 页作查询图输入，仅索引第 1–3 页。公开原件 SHA-256 为 `8c645bfe56ebb1d74f535841633000dbc7c117007a27a324906a1c0bbc3e1827`。三个查询模式在两次运行均返回视觉引文，同步入库的生成模型 Token 均为 0。开发集另运行全部 18 臂并归档 54 行，纯文本臂的纯图查询按预期报告不支持。该样本用于连通性和用量核查。

计费依据为服务返回的逐请求 `usage`。北京站公开单价按每百万 Token 计，嵌入图像 ¥1.80、文本 ¥0.70，精排 ¥0.50。保守上界对全部已报告 Token 按 ¥1.80 计算，并给在途请求预留费用。本轮没有剩余的未确认预留。账户账单尚未核验。 [嵌入计费](https://help.aliyun.com/zh/model-studio/multimodal-embedding-api-reference) · [视觉精排计费](https://help.aliyun.com/zh/model-studio/qwen3-vl-rerank)

独立故障注入通过 8/8。图像嵌入超时返回 `degraded_empty` 和 `query_embedding_failed`，无视觉能力另报 `query_image_unsupported`。精排超时保留融合排序并返回 `ok` 与 `rerank_failed`。纯图向量处于 `PENDING` 或 `FAILED` 时返回 `not_ready`，降级码分别为 `visual_vectors_pending` 和 `visual_vectors_failed`。三个时态探针共返回 3 条命中，均为当前 v2，观察到过期和预约版本泄漏各 0 条。

## 归档和复跑

[逐请求联通归档](../benchmarks/evidence/multimodal-e2e-2026-12-06/pilot.json) · [MinerU 联通归档](../benchmarks/evidence/multimodal-e2e-2026-12-06/pilot-mineru.json) · [费用核对](../benchmarks/evidence/multimodal-e2e-2026-12-06/pilot-meter-reconciliation.json) · [开发集逐题秩次](../benchmarks/evidence/multimodal-e2e-2026-12-06/development-smoke/per_query.jsonl.gz) · [开发集失败样例](../benchmarks/evidence/multimodal-e2e-2026-12-06/development-smoke/failure_samples.json) · [故障与时态探针](../benchmarks/evidence/multimodal-e2e-2026-12-06/health-probes.json)

以下命令从仓库根目录运行。`/tmp/deltarag-docling-eval/bin/python` 和 `/tmp/deltarag-mineru-eval/bin/python` 分别指向已安装项目及固定 SDK 版本的 Python 3.12 环境。Docling 本地用 CPU、MinerU 本地用 MPS。脚本以只读方式读取已配置的 DashScope 凭据，入库使用临时 SQLite 与 CAS。
解析器环境的安装和模型缓存步骤见[原生 PDF 解析复跑说明](LIVINGDOCBENCH_REAL_PDF_PARSERS_2026-12-06.md)。

```bash
pdf=benchmarks/datasets/multimodal-e2e/colpali-v2.pdf
evidence=benchmarks/evidence/multimodal-e2e-2026-12-06
mkdir -p "${pdf%/*}"
curl -fL https://arxiv.org/pdf/2407.01449v2 -o "$pdf"
shasum -a 256 "$pdf"
DOCLING_DEVICE=cpu DOCLING_NUM_THREADS=3 HF_HUB_OFFLINE=1 \
  /tmp/deltarag-docling-eval/bin/python benchmarks/run_multimodal_e2e.py \
  --mode pilot --backend docling --pdf "$pdf" --budget-cny 2 \
  --output /tmp/deltarag-exp3-docling-pilot.json
MINERU_DEVICE_MODE=mps MINERU_MODEL_SOURCE=huggingface PYTORCH_ENABLE_MPS_FALLBACK=1 \
  HF_HUB_OFFLINE=1 YOLO_CONFIG_DIR=/tmp/deltarag-mineru-yolo \
  /tmp/deltarag-mineru-eval/bin/python benchmarks/run_multimodal_e2e.py \
  --mode pilot --backend mineru --pdf "$pdf" --budget-cny 2 \
  --output /tmp/deltarag-exp3-mineru-pilot.json
DOCLING_DEVICE=cpu DOCLING_NUM_THREADS=3 HF_HUB_OFFLINE=1 \
  /tmp/deltarag-docling-eval/bin/python benchmarks/run_multimodal_e2e.py \
  --mode development --backend docling \
  --manifest "$evidence/development-smoke/manifest.json" --budget-cny 2 \
  --concurrency 1 --output /tmp/deltarag-exp3-development-repro
uv run --no-sync python benchmarks/summarize_multimodal_e2e.py \
  /tmp/deltarag-exp3-development-repro
uv run --no-sync python benchmarks/multimodal_e2e_health.py \
  "$pdf" /tmp/deltarag-exp3-health-repro.json
uv run --no-sync python benchmarks/multimodal_e2e_freeze.py \
  --output /tmp/deltarag-exp3-corpus-preflight.json
```

正式执行以下命令，冻结检查须返回 0。`multimodal_e2e_fetch.py` 可根据归档清单从官方来源下载和校验 PDF，每个下载文件均检查 SHA-256。

```bash
evidence=benchmarks/evidence/multimodal-e2e-2026-12-06
manifest=benchmarks/fixtures/multimodal-e2e-frozen.json
cache=benchmarks/runs/multimodal-e2e-2026-12-06/native-cache
uv run --no-sync python benchmarks/multimodal_e2e_freeze.py --output "$manifest" &&
DOCLING_DEVICE=cpu DOCLING_NUM_THREADS=3 HF_HUB_OFFLINE=1 \
  /tmp/deltarag-docling-eval/bin/python benchmarks/run_multimodal_e2e.py \
  --mode formal --backend docling --manifest "$manifest" --cache "$cache" \
  --budget-cny 117.5 --concurrency 8 --output "$evidence/formal-docling" &&
MINERU_DEVICE_MODE=mps MINERU_MODEL_SOURCE=huggingface PYTORCH_ENABLE_MPS_FALLBACK=1 \
  HF_HUB_OFFLINE=1 YOLO_CONFIG_DIR=/tmp/deltarag-mineru-yolo \
  /tmp/deltarag-mineru-eval/bin/python benchmarks/run_multimodal_e2e.py \
  --mode formal --backend mineru --manifest "$manifest" --cache "$cache" \
  --budget-cny 117.5 --concurrency 8 --output "$evidence/formal-mineru"
for parser in docling mineru; do
  uv run --no-sync python benchmarks/summarize_multimodal_e2e.py "$evidence/formal-$parser" &&
  uv run --with matplotlib==3.11.2 python benchmarks/plot_multimodal_e2e_pareto.py \
    "$evidence/formal-$parser/summary.json" "$evidence/formal-$parser/pareto.pdf"
done
```
