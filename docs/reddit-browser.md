# Reddit 品类需求采集

Reddit 恢复 2026-12-08 成功采集版本的独立 Playwright 持久会话读取方式，
不再复用沃尔玛的 DrissionPage 页面适配器。恢复浏览器原生网络，移除 Reddit
专用转发代理、Cloudflare HTTPS DNS 和固定 IP 连接。保留 HTTPS 资源域名白名单；
产品监控的沃尔玛和亚马逊导航策略不变。采集读取官网搜索、帖子正文及已加载评论，
不把搜索摘要当作评论，不自动操作验证码，不自动重发被拒绝的请求。

搜索先打开 `https://www.reddit.com/`，确认首页没有拒绝或未完成验证，然后在同一个
持久会话内访问历史成功版本使用的官网搜索页 `/search/?q=...&type=posts`。
不再把动态首页输入框作为前置条件。首页拒绝访问时不继续搜索；后续查询同样先
检查当前页面，遇到拒绝停止，不通过换入口重复请求。搜索结果必须实际加载帖子
链接后才读取；不会将首页或搜索摘要作为帖子正文。
结果保存 `access_check`：触发阶段、匹配短语及 `page_text_match` 分类，便于区分
首页与搜索结果问题；不保存 Cookie、令牌或整页个人内容。

专用浏览器资料仍保存在 `reddit-browser/<owner>`，不会使用个人 Chrome 默认资料，
也不与其他账号、沃尔玛或亚马逊会话混用。

保留历史版本的 1400×1000 视口、官网搜索、正文和评论读取方式，以及 Reddit
静态资源域名白名单。持久会话不会在失败后自动清空，也不会自动切换浏览器重试。
不再强制禁用 Service Worker。可通过
`SKILL_FORGE_REDDIT_CHANNEL=chrome|msedge|chromium` 指定浏览器，未配置时与历史
代码相同，使用 Playwright 配套 Chromium，不再继承沃尔玛的 Chrome 配置。
部署前须安装当前 Playwright 对应的 Chromium。

本次恢复历史代码的启动参数及原生网络方式；历史浏览器二进制版本、系统网络状态
及原始 Cookie 未完整留存，不能宣称逐项还原。当前专用会话先备份再原地保留。
历史成功不能保证当前 Reddit 授权访问。离线测试通过也不等于
真实官网采集恢复，遇到明确拒绝访问仍立即停止，不通过更换出口或会话反复请求。

## 原生网络与诊断

Reddit 不再创建 `BrowserNetwork`，因此 `SKILL_FORGE_REDDIT_DNS_RESOLVER` 对 Reddit
不再生效。DNS、系统代理和 TLS 使用浏览器及操作系统已有配置，不修改 Windows
全局设置。结果记录 `policy=reddit-native-browser-v1`、`forward_proxy=false` 和
`launch_config=2026-12-08`。缺少原生网络的底层诊断时不会推断 DNS 或 IP 封禁。
沃尔玛和亚马逊仍使用原有受保护网络传输，不受此恢复影响。

`publish-reddit-dns.ps1 -DesktopWorkerOnly -ReaderOnly -BackupRedditSessions` 从当前
线上版本复制独立版本，仅替换 Reddit 采集模块；备份专用会话后，在任务空闲时
重启桌面采集进程。需要管理员权限，API、前端及数据库不变。

此前 DrissionPage 的 `Fetch.requestPaused` 独立事件队列修复仍保留在通用适配器，
Reddit 当前改用 Playwright 的原生路由和页面等待，不再依赖该适配器。
最终结果保存实际浏览器驱动、HTTP 状态码和浏览器异常阶段/类型，不保存原始异常参数。
若返回 `403` 且正文为网络安全拒绝，立即报告拒绝访问，不将其归为等待人工验证，
也不通过新建会话反复请求。连接恢复与取得帖子/评论证据是不同的验收结果。

## 局域网运行

部署脚本创建 `.lan-runtime/category-desktop-worker.enabled` 后，`common.ps1` 设置
`SKILL_FORGE_CATEGORY_EXTERNAL_WORKER=1`，API 只处理品类调研
接口，不再启动品类任务线程。已有的 `SkillForge-Monitor` 桌面交互任务同时运行监控线程
和独立的品类调研线程；个人文字模型仍按任务 owner 解析。两个工作线程独立执行。
`run-monitor-worker.ps1` 启用 `SKILL_FORGE_REDDIT_HEADED=1`，Reddit 窗口在服务器登录
用户的桌面打开，不会出现在访问局域网网页的其他电脑上。服务器须保持该用户登录。

更换版本时必须在任务空闲后同时重启 API 和桌面工作进程，确保没有旧版工作进程仍在
消费任务。部署脚本应核对桌面工作进程的 SessionId 非零及启动日志。需要回滚时，
停止这两个进程，恢复旧发布目录，再启动 API 和桌面工作进程。

使用 `stage-reddit-browser.ps1` 准备基于当前线上版本的隔离发布包，执行阶段构建及
`verify-reddit-browser.py` 后，再由管理员运行 `publish-reddit-browser.ps1`。
发布器只在任务空闲时切换，保留数据库、配置和前端备份；失败恢复原发布目录及
桌面采集开关，不会自动重跑用户失败的采集。

## 人工验证状态

可见模式遇到验证时将窗口置前，并保存 `phase=verification_required`；最多等待
3 分钟。只由用户在该窗口完成验证，完成后继续当前页面的采集。超时或关闭窗口后
结束本轮，保留此前证据，需手动重新采集。无窗口模式直接明确提示“没有打开验证
窗口”，不再要求用户寻找一个不存在的窗口。

## 验证

`backend/tests/test_reddit_drission.py` 使用真实 Playwright 加载离线搜索、帖子和
评论页面，检查正文读取及跨平台导航拦截；模拟验证完成、超时和无窗口状态，
并保留通用 DrissionPage 事件调度的离线回归测试。
不会连接 Reddit、调用付费数据源或自动处理真实验证码。
