# PostgreSQL 行级租户隔离

DeltaRAG 的 REST 和 MCP 在校验会话或工作区 API Key 后绑定租户，绑定持续到请求或工具调用结束。PostgreSQL 从每次借出的连接读取租户上下文，使用 `USING` 过滤读、更新和删除目标，并用 `WITH CHECK` 校验写入后的归属。未绑定租户且未启用显式系统旁路时，受保护表返回零行并拒绝插入。

## 覆盖范围

| 归属来源 | 受保护表 |
| --- | --- |
| 行上的 `tenant_id` | `collections`、`chat_conversations`、`api_keys`、`usage_events`、`blob_acl` |
| 集合 | `doc_lineages`、`ingest_jobs` |
| 集合与谱系一致性 | `chunks_active`、`chunks_staged`、`chunks_history`、`chunk_lineage_edges`、`cross_ref_edges`、`toc_node_vectors`、`embedding_jobs` |
| 谱系所属集合 | `doc_versions`、`doc_version_chunks` |
| 对话所属工作区 | `chat_messages`、`conversation_shares` |
| 设置键 | `system_settings` 中的工作区设置、工作区技能、按工作区保存的个人默认项 |

19 张表均启用并强制 RLS。工作区设置使用键内的租户标识。平台配置、身份状态和用户级个人资源通过应用已授权的精确键访问，普通租户 SQL 无法枚举这些条目。全局 CAS 引用计数 `blob_refs`、内容寻址嵌入缓存 `embedding_cache` 和可选 Qdrant 投影世代计数 `qdrant_active_generation` 为共享内部设施。附件访问由 `blob_acl` 管控，Qdrant 投影通过 PostgreSQL 检查集合可见性并回表读取命中。

认证摘要查找、分享令牌解析、启动迁移、管理员全局维护和 Worker 取队使用带原因的显式旁路。Worker 拿到作业后按集合所属租户处理，公开分享在校验受众后按来源对话的租户读取，克隆写入仍使用访问者的目标工作区。

## 配置与升级

应用在 `PostgresStorage.init()` 完成结构迁移后安装策略，现有 `sql/001_init.sql` 仍负责首次建表。策略可以重复安装。需要手动部署 SQL 时，在应用结构迁移完成后由表所有者使用 `psql -v ON_ERROR_STOP=1 -1 -f sql/002_rls.sql`。运行 REST、MCP 和 Worker 的所有进程需同时采用启用 RLS 的版本和配置。Lite 迁移应在开启 RLS 前完成。

在一个已有 DeltaRAG 架构的 PostgreSQL 数据库中，以 DBA 或对象所有者身份配置应用角色。下例的 `deltarag` 是连接 DSN 中的登录角色，也是结构迁移使用的角色。使用其他登录角色时替换 SQL 中的两处 `deltarag`。

```sql
CREATE ROLE deltarag_app NOLOGIN NOSUPERUSER NOBYPASSRLS NOCREATEROLE NOCREATEDB;
GRANT deltarag_app TO deltarag;
GRANT USAGE ON SCHEMA public TO deltarag_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO deltarag_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO deltarag_app;
ALTER DEFAULT PRIVILEGES FOR ROLE deltarag IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO deltarag_app;
ALTER DEFAULT PRIVILEGES FOR ROLE deltarag IN SCHEMA public
    GRANT USAGE, SELECT ON SEQUENCES TO deltarag_app;
```

```bash
export DELTARAG_STORAGE_BACKEND=postgres
export DELTARAG_POSTGRES_RLS_ENABLED=true
export DELTARAG_POSTGRES_RLS_ROLE=deltarag_app
```

开关默认关闭，角色名默认留空。角色名仅接受由 ASCII 字母、数字和下划线组成的 PostgreSQL 普通标识符，首字符不能为数字，最长 63 字节。配置角色时，连接先降权，再用参数化会话变量绑定租户和旁路标志。归还前按事务状态提交或回滚，清除两个会话变量并恢复登录角色。清理失败会关闭该连接。连接池依赖会话语义，外部 PgBouncer 应使用 session pooling。

启用后检查 `/api/v1/system/health` 的 `extra.rls_enforced` 和 `extra.rls_warning`。无降权角色且登录角色具有 `SUPERUSER` 或 `BYPASSRLS` 时，应用记录警告并报告 `degraded`。显式配置的降权角色带有任一属性时，初始化失败。应用角色只授予行级 DML 所需权限，避免授予 `TRUNCATE`。数据库凭据和会话参数由受信任的应用管理，直接持有 SQL 执行能力的客户端可改变自定义会话变量。

## 验证

```bash
uv sync --extra dev --extra postgres
uv run pytest -q tests/test_postgres_rls.py
docker compose --profile enterprise up -d --wait paradedb
DELTARAG_RUN_DOCKER_TESTS=1 \
  DELTARAG_TEST_POSTGRES_DSN='postgresql://deltarag:deltarag@127.0.0.1:5432/deltarag' \
  uv run pytest -q tests/test_postgres_rls.py
```

真实用例需要可创建临时数据库和测试角色的测试 DSN。它在两套工作区写入记录，使用未带租户过滤的 SQL 验证全部受保护表，检查跨租户写入被拒绝，并在同一物理连接上验证租户切换、角色复位及无绑定查询。企业栈 CI 启用该用例。
