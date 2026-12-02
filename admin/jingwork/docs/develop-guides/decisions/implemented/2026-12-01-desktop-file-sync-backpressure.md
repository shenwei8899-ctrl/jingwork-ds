# 桌面文件同步的事务占用与失败退避

状态：implemented
类型：bug-fix
Owner：backend/package/yuxi/services/desktop_conversation_file_service.py

## 问题

会话文件使用固定旧桶名，当前存储命名空间拒绝该桶。桌面端逐轮重传未确认文件；服务端在对象上传期间持有数据库事务和来源行锁，失败流占用正常查询需要的资源。IAM 请求逐次创建 HTTP 客户端，加重重复建连开销。

## 决策

文件上传和下载使用配置解析出的私有桶及会话文件前缀。服务端保留用户、设备、专家与来源的不可变归属：短事务检查归属并释放连接，对象上传完成后再用短事务锁定来源、核对元数据并提交，提交成功才返回确认。同一来源的冲突内容仍返回 409；对象名含来源标识和内容摘要，冲突内容不能覆盖已确认文件。上传后提交失败保留可重试的对象，不在请求失败时删除可能已被并发请求引用的对象。

桌面文件同步按失败次数指数退避并加入随机抖动，遵守服务端 Retry-After，不推进失败游标；已确认来源继续使用现有持久确认账本。文件重试不阻断正常文本同步，服务端限流时停止本轮文件补传。成功后重置退避，关闭时取消等待并加入后台任务。

API 的 IAM HTTP 客户端由应用生命周期取得、复用和释放，拒收上游 Cookie；独立 worker 调用保留单次客户端。设备鉴权在外部调用前提交本地只读事务，保存稳定身份字段，随后锁定读取强制刷新本地禁用状态。自省仍逐请求执行，请求超时保持原配置。

### 实现方案

文件 service 拥有对象存储和事务确认顺序，repository 继续拥有 PostgreSQL 唯一来源及锁定查询，HTTP 路由保持协议适配。对象存在且元数据已确认的来源直接返回原确认，上传等待期间会话被删除则拒绝发布元数据。MinIO 适配器将 S3 与 urllib3 传输异常归类为 StorageError，文件上传返回 503；编程错误继续传播。桌面认证模块保留可用于退避的 HTTP 状态与 Retry-After，现有同步 worker 拥有文件重试和取消。应用 lifespan 拥有 IAM 客户端；IAM service 保留既有错误分类及未知结果处理。

文件退避上限由桌面配置的 conversationFileRetryMaxMs 控制，默认取扫描间隔的 24 倍。共享 HTTP 连接与事务释放不改变身份自省、权限判断或凭据刷新结果未知时禁止重放的要求。

## 替代方案

为旧桶加入白名单会绕过存储隔离。把桶名替换成生产物理名会破坏环境配置。上传期间持锁可以串行化相同来源，却让对象存储延迟占用数据库连接。按内容摘要全局去重会混淆不同来源的交付记录。单纯延长客户端超时不能减少失败流。

## 后果

对象上传完成后数据库事务失败或来源冲突可能留下无引用对象；确定内容键支持安全重试，请求失败时不删除可能已被并发请求引用的对象。对象清理需要独立核对引用与保留期，本次没有自动清理任务。历史旧桶数据是否存在按环境核查，单一生产取证不用于删除其它环境数据。

本次只收敛文件同步与鉴权资源占用，吞吐提升及 50 并发达标仍需环境压测。完整 API、真实 MinIO 和生产发布结果分别验证，不从本地行为测试推断。

## 验证

| Acceptance claim | Failure mode | Semantic owner | Direct evidence / command | Negative case | Current result |
|---|---|---|---|---|---|
| 上传、重试与下载使用配置私有桶且内容一致 | 对象替身绕过命名空间守卫 | 文件 service、MinIO client | 真实 PostgreSQL、命名空间守卫及完整 HTTP/MinIO 字节回读 | 原实现被旧桶守卫拒绝 | Passed；完整 API/MinIO 联调 2 项通过 |
| 文件读取与对象等待期间没有数据库事务 | 上传成功掩盖连接占用 | 文件 service、repository | PostgreSQL 并发屏障、事务与行回读 | 原实现读取文件时仍持鉴权事务 | Passed |
| 重试仅确认原来源，冲突不覆盖已确认对象 | 早发确认、并发内容覆盖、部分失败丢游标 | repository、桌面账本 | 同来源并发、不同内容并发、事务失败后重试、账本回读 | 冲突返回 409；上传期间会话删除返回 404 且无元数据行 | Passed |
| 文件失败退避且文本继续，停止后任务退出 | 固定周期重传或丢待传项 | 桌面同步 worker | 可控时间的失败、恢复、取消测试 | 临时关闭退避后出现过早重传，测试失败 | Passed |
| IAM 连接复用并由本次生命周期关闭 | 重建、Cookie 污染、跨循环泄漏 | IAM service、lifespan | 客户端复用、Cookie、关闭、启动失败、worker 超时测试 | 恢复逐次客户端后实例数断言失败 | Passed |
| 外部身份调用释放事务且重新检查本地停用 | 只读事务滞留、ORM 旧状态放行 | IAM service | PostgreSQL 在 IAM 等待期间停用账号，随后必须拒绝 | 去掉 populate_existing 后未抛拒绝异常，测试失败 | Passed |
| MinIO 连接故障触发 503 且无确认记录 | SDK 传输异常漏成 500 | MinIO client、文件 service | 真实 MinIO 适配器的 bucket_exists/put_object 故障注入及 PostgreSQL 回读 | 修复前 MaxRetryError 漏出，新测试失败 | Passed |

后台在 backend 目录执行：`.venv/bin/python -m pytest test/unit/services/test_iam_service.py test/unit/services/test_iam_default_key.py test/unit/utils/test_lifespan.py -q`（66 项）、`.venv/bin/python -m pytest test/unit/storage/test_minio_upload_failures.py test/unit/storage/test_minio_public_images.py -q`（14 项）；隔离 PostgreSQL 下 `.venv/bin/python -m pytest test/integration/services/test_desktop_file_transactions.py -q`（9 项）。MinIO 对象存储与 IAM 网络边界使用替身或故障注入，PostgreSQL 使用本地独立实例与每测试独立 Schema。

桌面执行 `pnpm exec vitest run apps/desktop/tests/jingwork-conversation-sync.spec.ts apps/desktop/tests/jingwork-auth.spec.ts`（93 项），相邻捕获与启动测试 `pnpm exec vitest run apps/desktop/tests/conversation-log-source.spec.ts apps/desktop/tests/welcome-startup.spec.ts apps/desktop/tests/main-startup.spec.ts`（206 项）。`pnpm run build:artifacts`、随后执行的 `pnpm run build:check`、相关 Ruff、桌面源码 oxlint 与配对检查通过。

隔离测试主机使用当前工作区源码、完整 API/worker、独立 PostgreSQL/Redis/MinIO，真实 HTTP/MinIO 联调 2 项通过。50 个 JWT 测试账号在 168 个合成共享技能及 5 个内置技能的三接口混合读中，正式持续 905.68 秒、提交 4,318 次请求、超时失败 2,301 次，未达到 p95 ≤3 秒及错误率 <0.1% 的目标。技能目录失败 1,426/1,427，鉴权和模型目录也发生排队；数据库空闲事务峰值 30、连接池超时日志事件 63。清理积压后仅保留鉴权与模型目录的短时对照，50 VU 在 60.13 秒内完成 10,174 次请求，观测错误为零；该对照不替代三接口完整压测。

50 VU 同时上传全新来源文件，10 MiB 与 50 MiB 各 50 次均成功，管理员下载哈希全部一致，上传 p95 分别为 7.79 与 30.98 秒。50 MiB 中 44/50 次耗时超过桌面默认 15 秒；上传压测采用 HTTPX 120 秒读/写等待超时，不能据此承诺桌面零失败。停止独立 MinIO 后，完整 API 返回 503、无文件确认行、未观察到长空闲事务；恢复后同一来源重试与下载成功，独立查询确认数据库文件行及私有桶对象均为零残留。测试槽位已停止，原测试站保持运行。原始请求、数据库与资源样本保存在本地 tmp/load-tests/file-sync-20261201。

测试主机为共享 8 核、约 15.6 GiB 内存，API 单进程且资源上限为 4 核/8 GiB、业务连接池 10+20；结果不外推生产容量。IAM、模型生成与平台网关没有纳入本轮。全量 lint 存在工作区其它错误；doc-sync 的文档图与客户端目录生成物过期；后台文档构建存在其它页面的失效链接；工程信任检查存在既有记录格式与 workflow 引用问题。生产数据核查、安装包与发布未执行。
