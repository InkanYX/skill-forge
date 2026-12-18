# Windows 本机服务器：局域网部署执行手册

适用场景：在另一台 Windows 电脑上，全新部署本项目，供同一局域网的电脑访问。本手册按当前项目部署脚本编写，未在第二台全新电脑上实际安装验证。不会复制现有服务器的用户、数据库、文件或密钥。

## 1. 部署结构与约定

```text
其他电脑浏览器
  → 服务器局域网 IP:8080
  → Windows 防火墙
  → Caddy
      ├─ 网页 → frontend/dist
      └─ /api/* → 127.0.0.1:8000 → Python 后端 → Docker PostgreSQL
```

以下使用示例值；部署前按实际情况替换：

| 项目 | 本手册示例 |
|---|---|
| 项目目录 | D:\project\skill-forge-main |
| 服务器局域网 IP | 192.168.1.100，必须换成新电脑实际 IP |
| 网页端口 | 8080 |
| 后端端口 | 8000，仅监听本机 |
| PostgreSQL 宿主机端口 | 5432，仅绑定本机 |
| PostgreSQL 容器名 | skill-forge-postgres |
| 全新数据库名 | skill_forge，由初始化命令创建 |

请使用同一个 Windows 账号安装、初始化和注册服务。在开始前确认 8080、8000、5432 没有被其他程序占用；如有冲突，需要统一修改相关配置，不要强行停止不明程序。

## 2. 准备 Windows 和工具

准备支持 Docker Desktop 的 Windows 电脑，使用 SSD，并为数据库和上传文件预留磁盘空间。BIOS/UEFI 中需要启用硬件虚拟化。

安装以下工具：Git for Windows、Node.js 24.x（包含 npm）、uv、Docker Desktop、Caddy Windows 可执行程序。Python 3.12 由 uv 安装。Node.js 可以直接安装指定的 24.x 官方版本，nvm 是可选的版本管理工具，不是服务运行前提。

若尚未启用 WSL，以管理员身份打开 PowerShell：

```powershell
wsl --install --no-distribution
```

按系统提示重启电脑。若 Docker 仍明确提示缺少 Virtual Machine Platform，管理员 PowerShell 执行：

```powershell
Enable-WindowsOptionalFeature -Online -FeatureName VirtualMachinePlatform -All
```

按提示重启 Windows，再打开 Docker Desktop，使用 WSL 2 / Linux containers 后端，等待引擎就绪。只重启 Docker 无法代替 Windows 要求的重启。

安装完成后重新打开 PowerShell，检查：

```powershell
git --version
node --version
npm.cmd --version
uv --version
docker version
docker info
```

Node 应显示 v24.x；Docker 必须能返回 Server 信息。如果 `docker info` 失败，先解决 Docker 引擎问题，再继续。

## 3. 准备完整项目与运行依赖

将完整、确认过的发布代码放到：

```text
D:\project\skill-forge-main
```

如果通过 Git 获取，先向维护者确认发布分支和提交。不能假设远程 main 已包含本机尚未提交的修改。可使用以下模板，先替换“发布分支名”：

```powershell
New-Item -ItemType Directory -Path D:\project -Force | Out-Null
git clone --branch "发布分支名" https://github.com/InkanYX/skill-forge.git D:\project\skill-forge-main
```

私有仓库需要先取得读取权限。也可接收维护者提供的完整源码发布包。不要复制旧电脑的 `.venv`、`node_modules` 或 `.lan-runtime`，这些内容在新电脑上重新建立。

在项目根目录确认这些文件存在：

```powershell
cd D:\project\skill-forge-main
Test-Path .\backend\uv.lock
Test-Path .\frontend\package-lock.json
Test-Path .\deploy\lan\install.ps1
Test-Path .\deploy\lan\common.ps1
Test-Path .\deploy\lan\Caddyfile
```

均应返回 True。安装后端依赖并构建前端；每条命令成功后再执行下一条：

```powershell
cd D:\project\skill-forge-main\backend
uv python install 3.12
uv sync --locked --python 3.12
.\.venv\Scripts\python.exe --version

cd D:\project\skill-forge-main\frontend
npm.cmd ci
npm.cmd run build
Test-Path .\dist\index.html
```

Python 应为 3.12.x，最后检查应返回 True。`--locked` 失败时应由维护者核对发布包内的锁文件，不要通过删除锁文件绕过。

## 4. 创建全新 PostgreSQL

以下步骤仅适用于新部署，不用于覆盖旧容器或旧数据卷。

```powershell
cd D:\project\skill-forge-main
New-Item -ItemType Directory -Path .\.lan-runtime -Force | Out-Null
New-Item -ItemType Directory -Path .\.lan-runtime\shared-data -Force | Out-Null
New-Item -ItemType Directory -Path .\.lan-runtime\bin -Force | Out-Null
notepad.exe .\.lan-runtime\postgres.env
```

在记事本中填写并保存以下内容。密码替换为自行生成的至少 32 位随机字母数字组合，不要使用示例占位文字：

```dotenv
POSTGRES_USER=skillforge
POSTGRES_PASSWORD=替换为自己的随机密码
POSTGRES_DB=postgres
```

该文件包含凭据，只交给服务器管理员，不放入 Git 或公开分享。然后启动数据库：

```powershell
docker volume create skill-forge-postgres-data
docker run -d --name skill-forge-postgres --restart unless-stopped --env-file .\.lan-runtime\postgres.env -p 127.0.0.1:5432:5432 --mount type=volume,source=skill-forge-postgres-data,target=/var/lib/postgresql/data postgres:17-bookworm
docker exec skill-forge-postgres pg_isready -U skillforge -d postgres
```

最后一条命令应显示 `accepting connections`。若显示尚未就绪，等待数秒再检查。若容器已存在，先检查来源和状态，不要直接删除它或重建数据卷。数据库端口无需开放给其他电脑。

## 5. 初始化数据库和正式环境

在全新后端目录执行：

```powershell
cd D:\project\skill-forge-main\backend
uv run python -m app.database_setup bootstrap --container skill-forge-postgres
uv run python -m app.database_setup check
```

初始化命令创建 `skill_forge` 数据库、写入 `backend/.env` 并执行迁移，连接密码不显示在终端。若已经存在 `.env` 或 DATABASE_URL，应先核对它的用途；不要覆盖其他环境配置。

为计划任务建立正式环境配置：

```powershell
cd D:\project\skill-forge-main
if (Test-Path -LiteralPath .\.lan-runtime\deployment.env) { throw 'Deployment configuration already exists; inspect it before continuing.' }
Copy-Item -LiteralPath .\backend\.env -Destination .\.lan-runtime\deployment.env -ErrorAction Stop
notepad.exe .\.lan-runtime\deployment.env
```

此复制步骤仅执行一次，确认目标文件原先不存在。保留已有 DATABASE_URL，并追加以下一行：

```dotenv
SKILL_FORGE_DATA_DIR=D:/project/skill-forge-main/.lan-runtime/shared-data
```

如果使用不同安装目录，必须同步修改这个绝对路径。不要将密钥或完整数据库连接字符串发到群聊。

接下来在项目根目录使用管理员 PowerShell，加上仅当前会话有效的脚本策略，并加载正式环境：

```powershell
cd D:\project\skill-forge-main
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
. .\deploy\lan\common.ps1
Push-Location $BackendRoot
try {
    & $PythonExe -m app.database_setup check
    if ($LASTEXITCODE -ne 0) { throw 'Database check failed.' }
    & $PythonExe -m alembic current --check-heads
    if ($LASTEXITCODE -ne 0) { throw 'Database migrations are incomplete.' }
    & $PythonExe -m app.auth init-admin --username admin
    if ($LASTEXITCODE -ne 0) { throw 'Admin initialization failed.' }
} finally {
    Pop-Location
}
```

保存终端本次显示的一次性管理员密码，首次登录后修改。此处加载正式环境后再创建管理员，可以避免管理员被建到错误的数据库中。

新部署的正式数据库是独立的新库，不必与旧服务器同名。若还要在本机开发，需另外设置开发数据库和数据目录；不要继续把初始化生成的 `backend/.env` 当成开发隔离环境使用。

## 6. 配置 Caddy 与服务器 IP

从 Caddy 官方获取适合服务器架构的 Windows 可执行程序，将解压后的程序命名为 `caddy.exe`，放到：

```text
D:\project\skill-forge-main\.lan-runtime\bin\caddy.exe
```

检查服务器实际地址：

```powershell
ipconfig
```

选择连接公司局域网的以太网或 WLAN 的 IPv4 地址，不要选择 Docker、WSL 或 VPN 虚拟网卡地址。建议在路由器/DHCP 中为服务器设置地址保留，避免重启后地址变化。

打开项目中的 `deploy/lan/settings.psd1`，将 LanAddress 换成新电脑的实际地址，例如：

```powershell
@{
    LanAddress = '192.168.1.100'
    WebPort = 8080
    ApiPort = 8000
    InboundPort = 8443
}
```

8080 是网页入口；8443 是单独的 HTTPS 接收端口，普通网页访问无需开放它。现有 Caddyfile 会提供 HTTP 网页入口，并将 `/api/*` 转发到本机后端。

## 7. 注册并启动后台服务

仍在管理员 PowerShell 中执行：

```powershell
cd D:\project\skill-forge-main
Unblock-File -Path .\deploy\lan\*.ps1
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\deploy\lan\install.ps1
```

只对已经审核、可信的项目脚本执行解除下载标记。计划任务使用 RemoteSigned 策略；若电脑存在组织强制执行策略，需按组织要求处理，进程级 Bypass 不能覆盖组织策略。

安装脚本会检查虚拟环境、Caddy、前端产物、数据库和迁移状态，注册并启动以下两个 Windows 计划任务，同时添加限于本地子网、指定网卡和 Caddy 程序的网页防火墙规则：

- `SkillForge-API`：运行后端。
- `SkillForge-Web`：运行 Caddy。

任务配置开机、指定用户登录触发和异常重启。Docker Desktop 仍需该用户登录并启动后，数据库才可用。开启 Docker Desktop 登录自动启动，确认数据库容器正常运行。

当前交付代码还配置了一个独立后台 worker，基础安装器只注册 API/Web。要与现有部署一致，接着在同一管理员 PowerShell 注册它：

```powershell
cd D:\project\skill-forge-main
$deployAccount = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$workerScript = Join-Path (Get-Location) 'deploy\lan\run-monitor-worker.ps1'
$workerArguments = '-NoProfile -WindowStyle Hidden -ExecutionPolicy RemoteSigned -File "' + $workerScript + '"'
$workerAction = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument $workerArguments -WorkingDirectory (Get-Location).Path
$workerPrincipal = New-ScheduledTaskPrincipal -UserId $deployAccount -LogonType Interactive -RunLevel Limited
$workerTrigger = New-ScheduledTaskTrigger -AtLogOn -User $deployAccount
$workerSettings = New-ScheduledTaskSettingsSet -StartWhenAvailable -RestartCount 20 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName 'SkillForge-Monitor' -Action $workerAction -Principal $workerPrincipal -Trigger $workerTrigger -Settings $workerSettings
Start-ScheduledTask -TaskName 'SkillForge-Monitor'
```

该 worker 使用交互式登录账号运行，需要该账号保持登录；基础 API/Web 服务采用独立的计划任务配置。当前浏览器采集配置使用 Chrome channel，使用相关采集前必须安装 Google Chrome，不能假设 Windows 自带 Edge 可以代替它。检查开始菜单能否打开 Google Chrome。若交付版本中另有使用 Playwright 自带 Chromium 的采集路径，在 backend 目录执行以下命令安装该浏览器；它不能代替配置中指定的 Google Chrome：

```powershell
cd D:\project\skill-forge-main\backend
.\.venv\Scripts\python.exe -m playwright install chromium
```

## 8. 验收访问

先在服务器本机执行；将 IP 换成实际值：

```powershell
Invoke-RestMethod http://127.0.0.1:8000/api/health
Invoke-RestMethod http://192.168.1.100:8080/api/health
Get-ScheduledTask -TaskName SkillForge-API,SkillForge-Web | Select-Object TaskName,State
docker ps --filter name=skill-forge-postgres
```

两个健康接口应返回 `status: ok`，两个任务应为 Running，数据库容器应为 Up。健康接口只确认 API 存活，数据库还应通过第 5 步检查并实际完成管理员登录。

随后在同一局域网的另一台 Windows 电脑执行：

```powershell
Test-NetConnection 192.168.1.100 -Port 8080
```

应显示 `TcpTestSucceeded : True`，再在浏览器打开：

```text
http://192.168.1.100:8080
```

有线和 Wi-Fi 都可以作为访问方式，前提是两个网络之间允许通信。访客 Wi-Fi、AP 隔离、不同 VLAN、VPN 路由或访问控制都可能阻止连接。默认防火墙仅放行本地子网；跨网段需先确认路由可达，再按实际需要放行指定来源网段，不能只凭“连接了同一公司网络或 VPN”判断可达。

基础网页入口是 HTTP，适用于受信任局域网；不要直接将该入口映射到公网。若需整个网站使用 HTTPS，需要额外配置域名和受信任证书。现有 8443 接收端口不能替代全站 HTTPS。

## 9. 维护、更新与备份

服务器保持通电、联网、不睡眠，Docker Desktop 保持运行。正常使用不需要打开前端或后端终端。

查看部署状态：

```powershell
cd D:\project\skill-forge-main
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\deploy\lan\status.ps1
```

该状态脚本还会访问登录状态接口；未登录时出现 401 不等于服务宕机，结合健康接口、任务状态和日志判断。

更新前端：在维护窗口获取已确认的发布代码后执行：

```powershell
cd D:\project\skill-forge-main\frontend
npm.cmd ci
npm.cmd run build
```

更新后端：以下命令仅适用于 Python 依赖未变化的版本。先等待业务任务空闲，准备完整的新版本；如果已使用 releases 发布目录，需同步准备新发布目录并切换指针，单独修改工作区不会自动更新该目录。随后在管理员 PowerShell 执行：

```powershell
cd D:\project\skill-forge-main
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\deploy\lan\update-backend.ps1
```

更新器会备份数据库与相关配置、停止 API、执行迁移并重启。如果 `uv.lock` 或 Python 依赖发生变化，不要先运行更新器：它会立即执行迁移并重启，不能在中途同步依赖。此类版本应由维护者提供维护窗口流程，在备份并停止 API 和独立 worker 后先同步依赖，再迁移、启动各进程并验收；不属于上述简易更新命令的适用范围。更新失败先检查日志和数据库迁移情况，不要直接切回旧程序处理新结构。

备份至少包含：PostgreSQL 数据库 dump、整个 `.lan-runtime/shared-data`、`deployment.env`、必要的解密文件、发布版本标识。更新器的数据库和配置备份不能替代完整图片/上传文件备份。备份存放到另一块磁盘或受控网络存储，并定期验证恢复。

运行日志：`.lan-runtime/logs`。不要删除数据库数据卷；删除数据卷会使数据库丢失。

## 10. 常见故障检查顺序

| 现象 | 先检查 |
|---|---|
| Docker 报虚拟化/WSL 错误 | BIOS 虚拟化、Windows 功能、是否已重启、Docker Linux 引擎 |
| 数据库初始化失败 | docker info、容器状态、pg_isready、5432 端口与容器名 |
| install.ps1 提示缺文件 | backend/.venv、frontend/dist/index.html、.lan-runtime/bin/caddy.exe |
| PowerShell 禁止执行脚本 | 当前进程策略、脚本下载标记、组织强制策略 |
| 本机 8000 正常，8080 不通 | Caddy 配置、Web 计划任务、LanAddress 是否属于本机 |
| 本机能访问，其他电脑超时 | 防火墙来源范围、Wi-Fi 隔离、路由/VLAN/VPN、IP 是否变化 |
| 重启后无法访问 | 登录 Windows，启动 Docker，检查容器及 API/Web 任务 |
| 页面不是刚发布的版本 | frontend/dist 是否重建、后端发布指针、浏览器刷新 |

验收标准：数据库检查通过、两个服务持续运行、服务器与另一台电脑均能访问、管理员登录成功，并验证重启登录后能恢复服务。
