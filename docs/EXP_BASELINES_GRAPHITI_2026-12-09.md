# Graphiti OSS 在 SEC 财务重述摘录上的基线

在独立 Python 3.12.16 环境中实跑官方 `graphiti-core 0.29.2` 与嵌入式 Kuzu `0.11.3`，通过 DashScope 调用 `deepseek-v4.1-flash-1017` 和 1024 维 `qwen3-vl-embedding`。五对 SEC 原案与修正案共完成十次 `add_episode`，产生 22 条持久化事实边。五个目标原值与五个修正值均未提取成可匹配的事实边，时态目标覆盖率因此未达到验收条件。

## 实测

| 阶段 | 请求 | 生成输入 / 输出 token | 嵌入输入 token | 忙时牌价估算 |
| --- | ---: | ---: | ---: | ---: |
| JOINT 短样本 | 14 | 6,662 / 355 | 346 | ¥0.0164062 |
| 冻结五对复跑 | 196 | 56,512 / 5,348 | 5,738 | ¥0.1598246 |

短样本原案写入 **4.490 s**，修正写入 **3.104 s**。五对原案写入 **3.374–8.577 s**，修正写入 **2.830–41.402 s**。各对与各次请求见 [execute.json](../benchmarks/evidence/exp-baselines-graphiti-2026-12-09/execute.json)。墙钟计入 `add_episode` 和其内部调用，Kuzu 全文索引重建时间单列在实验边界之外。本轮所有尝试累计可计量估算 **¥0.320418**，含未确认请求的账本占用 **¥1.844074**。共用持久化账本在发请求前预留，预算上限 **¥25**。计算采用公开忙时牌价，生成输入与输出每百万 token 分别 ¥2 与 ¥8，纯文本嵌入每百万 token ¥0.7。`account_invoice_verified: false`。[生成模型定价](https://help.aliyun.cn/zh/model-studio/deepseek-v4-1-flash) · [嵌入定价](https://help.aliyun.com/zh/model-studio/qwen3-vl-embedding)

冻结输入来自 SEC v2 五对原始 HTML，按冻结锚点提取相邻段落，保留来源 SHA-256、摘录与段落位置。每对新建一个图，先原案后修正案。两次 episode 的 reference time 均为财报日，事务截点为本次两次写入完成时的 UTC 实时时钟。原始 EDGAR 接受时点保留在输入证据。历史视图与当前视图用原生边的 `valid_at`、`invalid_at`、`created_at`、`expired_at` 做半开区间筛选，并从边文本匹配目标金额。图查询没有生成答案。

| 探针 | Graphiti 摘录 | DeltaRAG SEC v2 全正文 |
| --- | ---: | ---: |
| 原案写入后目标原值可见 | 0/5 | 5/5 |
| 修正后回查历史截点，目标原值可见 | 0/5 | 5/5 |
| 修正后回查历史截点，目标修正值提前出现 | 0/5 | 0/5 |
| 当前截点，目标修正值可见 | 0/5 | 5/5 |
| 当前截点，失效旧内容 | 0 条可识别的原值旧事实边，存在目标缺失 | 0 个仅属于 v1 的旧块 |
| 入库生成 token | 61,860 | 0 |

DeltaRAG 参考是 [SEC v2 三臂](LIVINGDOCBENCH_V2_SEC_2026-12-09.md)，采用财报日与冻结的 EDGAR 接受时钟，使用 mock 嵌入。Graphiti 使用摘录、实际重放时钟和真实嵌入，测量单位是事实边。三个图无持久化边，另外两个图提取了其他财务或业务关系。目标事实缺失使零泄漏与零旧边的观察失去通过条件。

## 复现与证据

默认读取本地设置数据库中的加密凭据。工作目录需位于独立基线环境一侧，连续运行共用该目录中的预算账本，报告只保存用量元数据。较新的 Graphiti 0.32.1 已移除 Kuzu。0.29.2 的 Kuzu 初始化未建立 Graphiti 查询所需的 FTS 索引，补用 SDK 提供的建索引语句并在修正案前刷新。追加了带预算的有限 API 连接与 JSON 结构校验重试。早先的 binder 异常及 `EdgeDuplicate` 校验失败一并归档。[Graphiti 发布记录](https://github.com/getzep/graphiti/releases)

```bash
BASELINE=/Users/cary/Desktop/Fun/deltarag-baselines
uv pip install --python "$BASELINE/.venv/bin/python" 'graphiti-core[kuzu]==0.29.2' 'kuzu==0.11.3' 'openai==3.66.0' 'httpx==0.29.0' 'lightrag-hku==1.5.8' cryptography
"$BASELINE/.venv/bin/python" benchmarks/run_graphiti_baseline.py --probe --work "$BASELINE/workspaces/graphiti"
"$BASELINE/.venv/bin/python" benchmarks/run_graphiti_baseline.py --dry-run --work "$BASELINE/workspaces/graphiti"
"$BASELINE/.venv/bin/python" benchmarks/run_graphiti_baseline.py --execute --work "$BASELINE/workspaces/graphiti"
```

归档含成功探针、短样本、五对实测、失败路径，以及 [SHA-256 清单](../benchmarks/evidence/exp-baselines-graphiti-2026-12-09/manifest.json)。

## 可以写进论文的句子

> 在这五对带锚点的 SEC 摘录上，Graphiti OSS 0.29.2 + Kuzu 完成原案和修正案入库，五对均未在持久化事实边中覆盖目标修正金额。该配置的时态探针首先受事实抽取覆盖率限制。

## 不要写进论文的句子

> Graphiti 在 SEC 重述上达到了零未来泄漏和零幽灵，或 Graphiti 不支持双时态。Graphiti 摘录事实与 DeltaRAG 全文块使用了相同的时间轴、输出单位和成本口径。估算费用已经与账单核对。
