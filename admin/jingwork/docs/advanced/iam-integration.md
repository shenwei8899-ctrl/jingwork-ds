# 企业 IAM 接入

本参考面向部署和企业管理员。每个蓝鲸实例绑定一个 IAM 租户 UUID，用户、员工和组织由 IAM 维护。平台管理员和租户管理员分别使用蓝鲸 superadmin、admin 权限，普通员工使用 user 权限；受保护请求实时自省并检查子系统准入。

## 部署配置

在服务端环境文件启用 `IAM_ENABLED`，按仓库根 `.env.template` 填写全部 `IAM_*` 接入参数。OAuth 客户端密钥与目录服务密钥分别使用本子系统专用值。`IAM_BASE_URL` 使用平台网关的 `/iam/v1` API 根，`IAM_ISSUER_URL` 取发现端点返回的 issuer。应用和回调地址均使用 HTTPS；回调地址须由 IAM 预先登记。

平台网关使用仓库 `deploy/nginx/aim-work.locations.inc` 维护 JingWork 路由。API 和 Web 在平台 Docker 网络分别注册 `jingwork-api`、`jingwork-web` 别名。前端构建设置 `VITE_APP_BASE_PATH=/work/`，平台只在 `/work/` 下转发本应用。授权码回调关闭访问和错误日志，BFF 换码后跳转到不含授权码的会话完成页。

共享平台网络中的 API 代理目标使用 `jingwork-api:5050`，避免通用 `api` 别名与其它子系统冲突。重建 API 容器后，校验并重载平台网关和 Web 的 Nginx，使静态 upstream 重新解析容器地址，再从 `/work/api/system/ready` 验证外部链路。

SPA 入口 `index.html` 返回 `Cache-Control: no-cache`，深链接回退也使用同一入口，使浏览器在发布后重新校验 HTML。已有旧版缓存首次使用时需刷新页面。登录、回调和设备确认页面独立完成认证，工作区数据由实际使用它的页面初始化。

IAM 管理员先为目标租户开通子系统，再为参与使用的员工添加该子系统授权。管理员标记和子系统授权分别管理；缺少准入时返回权限不足。

## 登录与会话

设备授权页统一使用 JingWork 品牌，旧设备请求的 `DeepSeek Harness` 名称按 JingWork 展示。状态使用中文描述，有效期按浏览器本地时间显示。

Web、企业后台和桌面设备授权共用应用下 `/sso/callback` 这一已登记的 IAM 回调。登录后的应用内目标由服务端一次性 state 记录保存。登录入口自动跳转 IAM，state 同时保存在 Redis 和 HttpOnly Cookie，并双层传入 IAM 登录 URL。回调核对浏览器 state 后原子消费记录。IAM Access Token 和 Refresh Token 仅保存于实例 Redis；浏览器通过 Secure、HttpOnly、SameSite Cookie 使用本地会话，持久存储中的 `iam_cookie` 仅为界面登录标记。

Access Token 临近过期时，浏览器、桌面和 CLI 请求通过同一 Redis 会话续期。BFF 获锁后重读共享会话，原子写入提交标记，再向 IAM 提交 refresh；新凭据保存成功后才自省并放行业务。会话回写保留原到期时间，拒绝覆盖更新版本或恢复已删除会话。进程取消、锁超期、响应缺失或保存失败后，尚未清除的提交标记阻止旧 refresh 重放；遇到未决标记的请求要求重新 SSO。锁超期的原请求仍可按版本比较保存有效轮换结果，已保存新凭据的会话可继续使用。

明确的限流响应或 IAM `503 / server_error / code=50001` 保留会话供稍后重试；无法解析的 503 属于结果未知。`invalid_client`、`invalid_request` 和 `unauthorized_client` 返回接入配置异常，保留会话。`invalid_grant` 先重读会话，采纳已由其它请求保存的同身份新凭据，只删除仍属于本次提交的失效版本。锁等待和存储故障返回可观察的 503，业务停止执行。主动选择“退出全部平台会话”会按 IAM 规范全平台吊销该用户会话。Web 在页面恢复焦点、可见性变化及每 30 秒校验登录状态；身份服务故障显示可重试提示，权限不足显示 403。

IAM 用户以平台 UUID 派生独立蓝鲸 uid，与本地同名账号分别保存。人员和组织页面读取固定租户的分页目录。IAM 用户的本地部门为企业成员组；知识库等业务资源的授权配置继续由蓝鲸管理，组织目录展示不自动授予资源访问权限。

API 生命周期复用 IAM HTTP 连接池，并在启动失败或服务关闭时释放；连接池拒收上游 Cookie，认证字段逐请求提供。未进入 API 生命周期的 worker 调用使用单次客户端并关闭。设备凭据的本地查询事务在 Redis/IAM 调用前释放，身份验证后重新读取本地账号禁用状态；自省结果不缓存。

## 维护与失败处理

### refresh enforce 接入规则

接入依据为《IAM 对下游子系统 refresh 复用 enforce 档适配需求》v1.1、《IAM 刷新 Token 使用说明》v1.2 与《IAM 系统用户 SSO 使用说明》v2.93 的相关章节。OAuth 端点使用客户端 Basic 认证及表单请求，`client_id` 只放在认证头；目录 API 使用服务密钥。state 双层传递并一次性核对；每个受保护请求自省并使用 IAM 返回的身份、管理员标记和准入结果；用户 Token 保存在 BFF。

IAM 首方门户与子系统各自持有独立 grant 的 refresh。JingWork 仍需保证自己的 refresh 单飞，已消费或结果不明的 refresh 禁止再次发送。IAM enforce 的处置范围是该 grant；权限不足返回 403，只有用户主动登出才由 JingWork 发起全平台吊销。

管理员排查复用时在 IAM 审计中筛选 `oauth2.refresh_reuse_detected`，按 `detail.submitter`、`detail.submitter_kind` 和 `detail.token_client_id` 区分提交方与令牌归属，并核对真实 `status=400`、信封 `code=40101` 及 `path`。历史 `actor_id` 不足以归因。JingWork 本地日志只记录安全的失败类别、存储不可用和未知续期；本地测试不证明远端 IAM 审计为零，环境验收需由有权限的管理员核对。

升级时统一替换并重启所有持有 IAM 会话的 API 进程，避免与忽略 `refresh_pending` 的旧进程混跑。旧会话按默认未提交状态读取。Redis 数据丢失、回滚或恢复旧备份后须废弃受影响的 IAM 会话并重新登录；不要移除提交标记来重试旧 refresh。

### 认证与设备会话

IAM 模式关闭本地密码登录、注册、初始化管理员、账号创建修改删除、模拟登录及旧 OIDC 换码入口。管理员使用 IAM 管理员身份进入后台；`local=1` 参数与旧 JWT 均无法恢复本地登录。历史本地业务用户及其资源归属保留，迁移须依据管理员确认的 IAM UUID 映射执行。

IAM Cookie 的写请求须携带与应用地址相同的 Origin。桌面与 CLI 设备授权由用户在浏览器中确认，设备凭据在服务端关联原始 IAM 会话。每次请求检查数据库凭据有效性，再对该会话执行 IAM 自省与子系统准入校验。旧独立 API Key 在 IAM 模式拒绝使用。设备授权响应在原有短期窗口内可重放，原 IAM 会话失效后无法重新建立有效设备授权。设备主动退出同时检查凭据有效性和账号归属。其它租户、账号停用、会话撤销和未开通子系统均拒绝执行；上游暂不可用返回可观察错误。

## 验证

协议与失败分支位于 `backend/test/unit/services/test_iam_service.py`。`backend/test/integration/services/test_iam_refresh_enforce.py` 使用隔离的 `IAM_TEST_REDIS_URL` 和临时回环 IAM HTTP 服务，验证不同 Redis 客户端的并发续期、原子回写、原到期时间、锁超期和中断后禁止重放。HTTP Cookie、权限变化、维护账号混合凭据和并发首次创建使用 `backend/test/integration/services/test_iam_http_identity.py`，需要显式提供独立的 `IAM_TEST_POSTGRES_URL` 和 `IAM_TEST_REDIS_URL`。真实环境验收依次检查换码、自省、并发续期、登出，以及平台管理员、租户管理员和普通员工的管理页面权限，并核对 IAM 复用审计。

## 用户默认 Key 与知识库连接器

桌面端授权登录后通过 `POST /api/auth/iam/default-key` 读取本人的默认 Key。该入口仅接受已授权的设备凭据，拒绝浏览器 Cookie；认证依赖先执行设备会话自省及子系统准入，服务端从已认证账号映射出 IAM UUID，再携带 `X-Service-Key` 向 IAM `POST /user-keys/default/read` 发送 JSON。请求方不能指定其他用户。响应核对用户、租户、默认标记和 Key 格式，使用 `Cache-Control: no-store`，不缓存或持久化明文。轮换端点不接入。

后端部署设置 `IAM_KNOWLEDGE_AUTHORIZATION` 为管理员提供的固定 MCP Authorization key；IAM 控制台须开启对应子系统的“调用用户默认KEY”。缺失配置返回 503，IAM 拒绝供取返回 403，限流返回 429，其他上游失败返回 503，错误不包含上游正文或凭据。设置 → 企业账号可重试读取、主动查看和复制默认 Key，竞网知识库连接器自动将其作为 `X-Linker-Api-Key`。固定 Authorization 仅供桌面中继与 Host 使用。
