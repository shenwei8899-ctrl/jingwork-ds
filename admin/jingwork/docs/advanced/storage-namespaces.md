# 共享存储隔离与迁移

本页面向部署和存储维护人员，说明 JingWork 在共享 MinIO、Milvus、Neo4j 实例上的命名配置和存量迁移操作。执行者需要具备备份、恢复与停写窗口，并能核对 PostgreSQL 知识库归属。配置的容器生效方式见[配置系统](./configuration.md)。

## 启动配置

JingWork 使用 `.env/Compose` 注入配置，不读取 OpenKnow 的 `external.*` YAML。以下四项全部必填，只由进程环境读取；缺失、非法或使用 Milvus 的共享 `default` 库时，API、Worker 在获取数据库资源前失败。Web 启动同样校验桶前缀。修改后重新创建相应容器。

| 环境变量 | 示例 | 约束 |
|---|---|---|
| `MINIO_BUCKET_PREFIX` | `jingwork` | 小写字母、数字、连字符；首尾为字母或数字；1–40 字符 |
| `MILVUS_DB` | `jingwork` | 系统专属库；小写字母开头，仅小写字母、数字、下划线；最多 32 字符；不能为 `default` |
| `MILVUS_COLLECTION_PREFIX` | `jingwork` | 小写字母开头，仅小写字母、数字、下划线；最多 32 字符 |
| `NEO4J_LABEL_PREFIX` | `jingwork` | 同集合前缀 |

使用与其他系统不同的值；本机和开发环境共用实例时，也需要各自独立的名称。配置示例由仓库根 `.env.template` 维护。

MinIO 文档和解析结果进入 `{prefix}-knowledgebases`，知识库图片进入私有的 `{prefix}-kb-images`，头像等公开资源进入 `{prefix}-public`。图片通过知识库 API 校验权限读取。业务客户端和 URL 解析均拒绝旧桶及其他系统桶，包含 `minio://` 引用；升级前须完成引用改写。Nginx 仅代理旧 `public` 和配置指定的新公开桶，其他 `/minio/` 路径返回 404；自定义宿主机网关也须采用同样的桶白名单。

已分配的物理桶可分别用 `MINIO_DOCUMENT_BUCKET`、`MINIO_IMAGE_BUCKET`、`MINIO_PUBLIC_BUCKET` 覆盖默认名称。文档与图片允许共用一个私有桶，公开桶必须独立；不能把单个同时包含知识库文件的桶配置为公开桶。生产交付同时按实际公开桶生成匿名代理白名单。

Milvus 文档、图实体、图三元组分别使用 `{prefix}_{kb_id}`、`{prefix}_{kb_id}_entity`、`{prefix}_{kb_id}_triple`，均位于 `MILVUS_DB`。Neo4j 使用 `{prefix}_{kb_id}` 标签，固定标签和关系类型保持不变。当前 JingWork 没有 OpenKnow 的租户集合配置，迁移按本系统实际知识库 ID 推导名称。

## 迁移准备

全新环境只需配置四项并部署。已有数据的环境必须先构建新镜像、备份 PostgreSQL 与三类存储，再安排停写迁移；应用启动和 Schema migrator 均不自动执行存储前缀迁移。

扫描只从当前 `POSTGRES_URL` 获取知识库归属，包含停用知识库。源库里不属于当前 PG 清单的集合和标签只报告；这些对象可以属于其他系统，不能据此删除。MinIO 只复制当前知识库对象前缀和 PG 中明确引用的对象，不复制整个共享公开桶。

跨库改名前须确认服务端支持目标库参数；不支持时先演练复制模式。共享数据导入导致知识库 ID 重叠时，先由双方核对扫描清单。Milvus 使用 `apply --copy` 保留源集合；Neo4j 不支持复制模式，重叠节点须先确认归属或重建图谱。源对象已被另一系统迁走时，需从备份恢复或重建，不通过接管目标对象推定迁移成功。

状态目录必须是单独挂载的私有持久目录，不放在临时容器文件层或 Web 下载目录。记录包含对象键与 PG 字段的回滚值，目录仅供迁移执行用户访问。`*-latest.json` 是扫描报告，`*-applied.json` 是执行及回滚依据；重扫不覆盖后者。保留状态目录和迁移前备份。

## 停写迁移与验收

以下命令使用仓库标准 `api`、`worker` 服务名。按实际部署替换 Compose 文件、环境文件和服务名；生产环境的每条 Compose 命令都应带 `--env-file .env.prod -f docker-compose.prod.yml`。不要借用其他环境的配置。

1. 写入四个命名配置，构建 API、Worker、Web 新镜像，旧服务继续运行直到停写窗口。
2. 创建私有持久状态目录，并确认镜像运行用户有写权限。默认镜像用户为 UID/GID 1000。

   ```sh
   JINGWORK_MIGRATION_DIR=/srv/jingwork/migration-state
   sudo install -d -m 700 -o 1000 -g 1000 "$JINGWORK_MIGRATION_DIR"
   ```

3. 停止所有会写旧存储的本系统进程。标准拓扑使用 `docker compose stop api worker`。迁移期间不开放新版本写入。
4. 用新镜像运行独立迁移进程。示例函数为每个命令挂载同一个状态目录：

   ```sh
   migration() {
     docker compose run --rm --no-deps \
       --volume "$JINGWORK_MIGRATION_DIR:/migration-state" api \
       python -m yuxi.storage.namespace_migration "$@" --state-dir /migration-state
   }
   ```

5. Milvus 先 `scan`，核对源库、目标库、集合和基线。确认没有重叠才使用默认改名；需要保留共享源集合时，把 `apply` 改为 `apply --copy`。源库不是 `default` 时，每条 Milvus 命令都使用实际 `--source-db`。

   ```sh
   migration milvus scan --source-db default
   migration milvus apply --source-db default
   migration milvus verify --source-db default
   migration neo4j scan
   migration neo4j apply
   migration neo4j verify
   ```

6. 完成 MinIO 复制和 PG 引用改写。`scan` 报告缺失对象、无主键表或无法确定对象键的 `bucket=` 查询引用时，先处理报告。支持普通与 URL 编码的桶路径、终止在 URL 末尾的桶查询参数，以及文本、JSON、JSONB 中的引用；二进制序列化字段需另行核查。

   ```sh
   migration minio scan
   migration minio copy
   migration minio rewrite
   migration minio verify
   ```

7. 全部对账通过后启动新版本，完成建库、上传、入库、检索、立即删文件、删库，以及存量预览和头像显示抽查。确认新对象位于配置的命名空间，文件向量和删库资源无残留。

`scan` 报告 `absent` 中不存在的向量集合或图标签；空知识库和未构图知识库允许无资源，运维须与预期入库状态核对。扫描后新出现的归属集合或标签会阻止执行和验收，需重新扫描；共享实例上其他使用方也必须遵循约定的写入窗口。

`verify` 以执行记录和真实存储为准；未执行、尚未完成、目标冲突、源/目标基线变化均不能通过。对象复制逐对象计算 SHA-256，向量行数使用强一致有效记录查询；向量复制保留业务主键、动态字段、索引及分区，由目标重建 BM25 输出；自动主键或分区键集合的复制模式被明确拒绝。迁移前已有缺失索引或图谱的数据需要另行修复，不能用迁移结果代替检索验收。大规模复制和引用记录的吞吐需在目标数据量上先行演练。

## 中断与回滚

每个外部变更前先持久化意图，成功后记录完成。出现未确认结果时停止后续迁移，核对记录和现场；不要删除记录后重试或覆盖已有目标。部分 Neo4j 批次可以按记录反向改标签，未确认的 Milvus 复制结果需要人工核对。

回滚时保持停写，用新镜像、原配置和相同状态目录运行下列命令，再恢复原镜像。Milvus 同样传入迁移时的 `--source-db`。

```sh
migration minio rollback
migration neo4j rollback
migration milvus rollback --source-db default
```

PG 回滚只恢复本工具改写且当前值仍匹配的字段，遇到其他写入则拒绝覆盖。Milvus 改名模式反向改名，复制模式只删除经执行记录和内容摘要核对的目标集合；源集合保留。MinIO 回滚保留复制目标和源桶。新版本已经接收新写入时，需要先核对差异与备份，不能直接按迁移前基线回滚。

迁移工具不清理旧共享桶或其他系统资源。观察至少一周并与所有使用方确认后，再由存储管理员制定清理策略；不能因 JingWork 完成迁移就全局禁写或清空共享旧桶。
