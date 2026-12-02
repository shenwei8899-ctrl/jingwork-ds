# IAM refresh 单飞与一次性提交

状态：implemented
类型：bug-fix
Owner：backend/package/yuxi/services/iam_service.py

## 问题

IAM refresh 在 enforce 档重复提交会吊销整个 grant。JingWork 已有 Redis 互斥与获锁后重读，但锁超期、请求取消、轮换响应校验失败和存储失败仍可能让已消费的 refresh 留在可重试会话中。新凭据写入未检查结果，OAuth 错误也没有区分 invalid_grant 与客户端配置故障。

## 决策

### 实现方案

浏览器与桌面设备请求共用 IAM 服务。Redis 会话增加默认 false 的 refresh_pending；持锁后重读，使用原子比较替换并保留原有 TTL，先标记提交，再调用 IAM。确认新凭据写入后才自省和放行业务。未完成的提交禁止再次发送，只能重新 SSO。明确未消费的限流、server_error 或客户端拒绝可恢复原状态；网络未知结果保留提交标记。invalid_grant 先重读，只删除本次仍持有的会话版本。相同 refresh 的成功响应视为无效响应并保留标记。

## 替代方案

只加长锁不能处理进程退出和响应丢失；进程内 singleflight 无法覆盖多个 API 实例。每次错误直接删除会话会把配置故障变成用户登出，也无法在删除失败时阻止重放。

## 后果

所有 API 实例须同时升级并重启，旧进程忽略 pending 字段。Redis 会话存储必须保持可靠；丢失或恢复旧 Redis 数据后应废弃受影响 IAM 会话并重新 SSO。真实 IAM 审计与远端环境验收单独记录，不能由本地模拟协议替代。

## 验证

专项 unit 与真实隔离 Redis、回环 IAM HTTP integration 共 53 项通过。测试回读会话、原到期时间和后继锁，确认并发单次消费、响应丢失、取消、无效响应、存储失败及租约过期均不重放，晚到写入不覆盖新会话或恢复已删除会话。将旧实现加载到相同回归测试后，取消、并发失败采纳、OAuth 分类和锁争用等行为断言失败。

执行入口为 `backend` 下 `python -m pytest test/unit/services/test_iam_service.py test/integration/services/test_iam_refresh_enforce.py -q`，集成测试通过 `IAM_TEST_REDIS_URL` 选择隔离 Redis。Ruff 检查、根构建产物与随后聚合编译检查、快速文档和完整文档同步检查通过。独立审查未发现功能阻塞。未执行完整 Compose HTTP/PostgreSQL 套件。工程信任检查存在原有记录格式及缺失 workflow 错误，后台文档构建存在原有 design-qa 死链接。

测试站 API 与 worker 使用 `0.7.3-iam-refresh-enforce.20261122` 镜像，源码摘要与已审查文件一致；镜像内使用实际依赖与临时 Redis 重跑 53 项专项测试通过。停机前没有运行任务或 IAM 会话，两个服务统一替换后健康检查正常。平台网关重载后，公开就绪接口全部正常、网页 200、登录入口 302 且 state 双层绑定、匿名会话 401。Web upstream 使用专用 `jingwork-api` 别名避免共享网络解析冲突，旧镜像与 Compose、Nginx 配置保留。观察窗未出现复用审计，但无有效登录会话，真实 IAM 并发续期与 grant 审计验收仍未完成。
