# Exp 2 进程强杀与持久化嵌入作业恢复

完成 **SQLite 3.53.1** 与 **PostgreSQL 18.7（ParadeDB 镜像）** 各 9 轮实测，从向隔离写入进程发送 `SIGKILL` 到目标切片进入 `READY`、旧版和当前版本的相关切片队列出清，SQLite P50 **2.076 s** / P95 **2.282 s**，PostgreSQL P50 **2.103 s** / P95 **2.300 s**（最近秩）。两者都在受控 2 s 实验租约下测量，因此 P50/P95 主要由租约到期驱动，而不是由后端存储性能驱动。

| 持久化检查点 | 轮次 | SQLite 恢复至 READY | PostgreSQL 恢复至 READY |
| --- | ---: | ---: | ---: |
| 作业未认领 | 3 | 0.122–0.310 s | 0.111–0.169 s |
| 已认领，CAS 前强杀 | 3 | 2.085–2.161 s | 2.040–2.279 s |
| 已认领，强杀后提交新世代 | 3 | 2.048–2.282 s | 2.103–2.300 s |
| **P50 / P95** | 9 | **2.076 / 2.282 s** | **2.103 / 2.300 s** |
| 恢复期间背景负载 | — | 暂停后恢复 | **保持在线** |
| 已确认背景版本 | — | 759，丢失 0 | 623，丢失 0 |

八个客户端任务在强杀前提供混合负载。SQLite 轮累计完成 **265 次检索、379 次同步写入、380 次异步嵌入写入**；PostgreSQL 轮在**负载不停机**的前提下完成 **204 次检索、311 次同步写入、312 次异步嵌入写入**。三种检查点各 3/3 恢复正确。十八轮均以进程退出码 `-9` 确认强杀。两个后端的主负载已确认版本全部可读（SQLite 759、PostgreSQL 623，丢失 0）；故障目标版本也全部可读。核对当前目标谱系、最新检索，以及双时态回溯版本，观察到 **0 重复谱系、0 幽灵召回、0 未来泄漏、0 已确认版本缺失、0 迟到写覆盖当前版本**。六次迟到 CAS 调用（每后端 3 次）都按契约返回成功，当前 chunk ID、版本和向量均保持一致。CAS 还允许写入匹配旧世代的时态残片，因此返回值和“覆盖当前版本”采用不同字段记录。

SQLite 在独立连接持续写入时出现 `database is locked`，确认降级路径在发送 SIGKILL 后暂停负载，等待在途调用完成并重开连接，再由新服务回填。计时包含这段恢复开销，这也是 SQLite 侧唯一不能与 PostgreSQL 直接对齐的口径差异。PostgreSQL 侧不需要该降级：`paradedb` 服务保持运行，八个客户端在恢复窗口内持续读写，新服务启动后直接在同一数据库上回填，因此该列测的是真实竞争条件下的恢复。故障目标为 DeltaRAG 写入进程，数据库服务保持运行。本轮使用 384 维 mock 嵌入和 2 s 的实验租约，生成 LLM token 为 0。

PostgreSQL 证据中的 `database_version` 记录 `server_version_num`（`180007` 对应 18.7），SQLite 证据中的同名字段是库版本字符串，两者单位不同，比较时请以本页表格为准。容器核查记录在 [docker-check.json](../benchmarks/evidence/exp2-pg-fault-recovery-2026-12-09/docker-check.json)。

## 复现与证据

```bash
.venv/bin/python benchmarks/run_exp2_pg_recovery.py --backend sqlite --rounds 9 --clients 8 --lease-seconds 2
/Users/cary/Desktop/Fun/deltarag-baselines/.venv/bin/python benchmarks/plot_research_closeout.py recovery benchmarks/evidence/exp2-pg-fault-recovery-2026-12-09
.venv/bin/python -m pytest -q tests/test_exp2_pg_recovery_benchmark.py
```

PostgreSQL 运行命令。先按仓库锁定镜像启动 `paradedb` 服务，再把 DSN 指向可创建隔离数据库的实例；DSN 不进入证据。

```bash
docker compose up -d --wait --wait-timeout 120 paradedb
export DELTARAG_TEST_POSTGRES_DSN='postgresql://deltarag:deltarag@127.0.0.1:15432/postgres'
.venv/bin/python benchmarks/run_exp2_pg_recovery.py --backend postgres --rounds 9 --clients 8 --lease-seconds 2
```

脚本每轮 `CREATE DATABASE exp2_<uuid>` 建库、套用 `sql/001_init.sql`、结束后 `DROP DATABASE`，不复用业务库；报告只保留用量与计时元数据。

[SQLite 逐轮结果](../benchmarks/evidence/exp2-pg-fault-recovery-2026-12-09/sqlite.json) · [PostgreSQL 逐轮结果](../benchmarks/evidence/exp2-pg-fault-recovery-2026-12-09/postgres.json) · [双后端矢量图](../benchmarks/evidence/exp2-pg-fault-recovery-2026-12-09/recovery.pdf) · [Docker 核查](../benchmarks/evidence/exp2-pg-fault-recovery-2026-12-09/docker-check.json) · [SQLite 争用记录](../benchmarks/evidence/exp2-pg-fault-recovery-2026-12-09/sqlite-contention.json) · [SHA-256 清单](../benchmarks/evidence/exp2-pg-fault-recovery-2026-12-09/manifest.json)

## 可以写进论文的句子

> 采用 2 s 测试租约，在 SQLite 与 PostgreSQL 18.7 的三类持久化队列检查点各做 9 轮写进程强杀。SQLite 在暂停背景负载后恢复 P50 为 2.076 s、P95 为 2.282 s；PostgreSQL 在 8 路客户端持续读写不中断的条件下恢复 P50 为 2.103 s、P95 为 2.300 s。两后端合计 1,382 个已确认版本全部可读，指定回溯与最新检索探针均通过，无重复谱系、无幽灵召回、无未来泄漏。

## 不要写进论文的句子

> PostgreSQL 高并发恢复显著慢于 SQLite，或 2.1 s 代表生产默认租约下的恢复能力。数据库进程崩溃、主机掉电、底层卷故障与网络分区已覆盖。迟到 CAS 一律被拒绝。两后端的恢复时延差异来自存储引擎本身。

租约是被测量系统的一部分：P50/P95 落在 2.0–2.3 s 区间内，主要反映租约到期加一次回填，后端差异（约 0.03 s）小于轮间波动，不足以支持任何后端优劣结论。
