# Linux 无界面任务后端

后端没有网页界面，星光通过 `/v1` JSON API 显示状态并控制任务。
默认上限 30 个账号进程、一个 AI worker，不代表已经实测能够稳定运行 30 个真实账号。

## 数据盘迁移与移动端资源总览

`migrate_data_volume.py` 用于将三个现有服务的完整持久化目录复制到已有 ext4
数据盘。工具不分区、不格式化磁盘，拒绝系统盘、已挂载的卷、已有业务目标目录、
符号链接路径和冲突的挂载配置。必须显式提供实际数据盘的文件系统 UUID。

```bash
/opt/chaoxing/.venv/bin/python migrate_data_volume.py \
  --uuid <已经核对的数据盘UUID> \
  --backup /root/chaoxing-upgrades/<新的备份名称> \
  --release /root/<经过校验的insights升级包>.tar.gz
```

- 数据盘挂载到 `/data`；后端、控制台、AI 数据分别位于
  `/data/chaoxing/backend`、`/data/chaoxing/console`、`/data/chaoxing/webai`。
  题库与账号、任务共用后端 SQLite，连同加密密钥、WAL、AI 历史、媒体、
  浏览器登录目录和日志完整迁移，不单独拆分题库表。
- 使用 bind mount 保留原 `/var/lib` 路径，不修改服务访问地址或 AI 登录目录。
  `/etc/fstab` 使用 UUID 持久化挂载；三个服务增加 `60-data-volume.conf`，
  同时依赖数据盘和状态目录挂载，并以 `mountpoint` 启动前检查阻止回写系统盘。
- 仅临时暂停原本活动的任务，等待任务、查询及 AI 空闲后停止服务器三个服务。
  复制后逐文件核对内容、权限和属主，校验四个业务数据库完整性，核对密钥和配置。
  数据副本启用前失败会恢复原挂载配置；启用后数据盘保持权威，避免回退丢失新写入。
  已暂停或待检查的任务不自动启动，本机服务不受影响。
- 原始状态和配置保存在指定私有备份中，维护记录为 `migration.json`。
  可选升级包仍严格限定资源模块、题库只读模块、API 路由和控制台程序四个文件。
- `/v1/resources` 兼容原 `disk` 字段，新增 `disks`、`data_disk_shared` 和
  `data_directory`。根据 `/proc/self/mountinfo` 识别系统盘和数据盘的真实设备，
  将 bind mount 还原到 `/data`，同一文件系统不重复标成独立数据盘。
- 总览使用 CPU、内存、系统盘、数据盘四个环形指标，显示已用、总量、可用空间、
  设备与挂载点；网络仍显示实际速率，不制造百分比。无采样时显示未知状态。
- 手机端采用双列资源指标、可滚动侧栏、44px 触控目标、16px 表单输入及安全区留白。
  菜单支持焦点约束与 Escape 关闭；切换栏目回到顶部，数据刷新保留当前滚动和控件。
  进入任务页立即将缓存中的当前章节滚入列表，不必等待下一次轮询。

2026-10-18 已在现有服务器完成迁移：原来未挂载的 `/dev/vdb1`（50 GiB）
挂载到 `/data`，三个原 `/var/lib` 状态目录均已确认使用该数据盘，系统盘为
`/dev/vda1`（30 GiB）。文件系统可用容量扣除了元数据和预留空间，与设备标称容量不同。
后端、控制台和独立 AI 均已恢复，原活动的 3 个任务继续运行，原暂停任务未启动。
AI 迁移后用非课程健康检查题实测约 5.04 秒收到正确回答。

迁移备份和日志为 `/root/chaoxing-upgrades/20261018-data-volume-r1` 及其中的
`migration.json`；原系统盘目录也保留在 bind mount 下作为回滚来源，不再接收服务新写入。
后续手机触控尺寸补丁只替换并重启了控制台，后端和 AI 的进程 PID 保持不变；
补丁记录位于该备份下的 `mobile-controls-r2/result.json`。
已核对服务挂载依赖、启动前检查及多次服务重启后的数据持久化，未执行整机重启。

验证包括 Python 3.13 业务回归 248 项、前端 47 项、Go 全包测试与 `go vet`，
以及服务器 Linux 上 54 项迁移和资源测试。1440/768/390/320 宽度下完成隔离页面
31 张与公网只读页面 23 张截图检查，包含双盘环形指标、菜单、题库、任务和存储页；
无横向溢出、页面重载或脚本错误，并检查了手机控件的触控尺寸。

## 2026-10-18 资源总览与题库页面

已部署到现有公网控制台，工作台侧栏新增“共享题库”，总览新增服务器资源及题库占用。

- 服务器资源：CPU 使用率和逻辑核心数、内存、后端数据所在磁盘、网络速率及累计流量、
  运行时间、后端进程常驻内存、交换空间和 1/5/15 分钟负载。
- 统计目标是任务后端所在的 Linux 主机，不是打开网页的 Windows 电脑。
  后端只读取 `/proc` 和数据盘容量，不调用 shell、不递归扫描目录、不增加依赖。
  资源采样缓存 2 秒，题库统计缓存 5 秒；无法取得的指标显示 `--`，不伪装为零。
- 共享题库：课程、题型、关键词筛选，最近更新/命中次数排序，20/50/100 条分页，
  查看完整题干、选项、已存答案、命中次数、共享等待次数、入库时间及内容大小。
  详情中的“格式已校验”只代表通过答案格式与选项校验，不等于平台已判定答案正确。
- “题库内容占用”为题目 JSON 与答案 JSON 的 UTF-8 逻辑字节数；
  “后端数据库”是共用 SQLite 主文件加 WAL，包含账号、任务等全部后端数据，
  不将整个文件大小标成题库独占物理大小。
- 可见的总览或题库页面每 5 秒更新数据，隐藏页面降为 20 秒，不整页刷新。
  搜索有防抖，迟到请求不覆盖新筛选结果；刷新保留分页、搜索框、已打开详情和列表节点。
  读取失败保留上次结果并标记未更新。查看题库不调用 AI，也不会重新登录学习通。

新增只读接口均沿用现有 Bearer 鉴权，由控制台服务代理，不在浏览器保存后端令牌：

```text
GET /v1/resources
GET /v1/question-bank/stats
GET /v1/question-bank?search=&course_id=&type=&sort=updated&page=1&page_size=20
GET /v1/question-bank/{id}
```

部署使用 `upgrade_database.py pack --component insights` 和 `upgrade_insights.py`。
升级包严格限于两个只读模块、API 路由文件和星光程序，共 4 个文件。
先记录并暂停原先活动的任务，等待查询与 AI 空闲后备份、原子替换、重启验证；
失败回滚代码，只恢复本次暂停的任务，不恢复原来暂停或待检查的任务。
不改数据库结构、账号、学习引擎、独立 AI 配置或浏览器登录目录。
本次恢复 1 个原运行任务，独立 AI 未重启；备份与恢复记录为：

```text
/root/chaoxing-upgrades/20261018-insights-r2
/root/chaoxing-upgrades/20261018-insights-r2.resume.json
```

验证结果：Python 3.13 下 232 项回归通过；控制台前端 43 项、AI 原有 15 项测试通过；
Go 全包测试与 `go vet` 通过；维护工具本机 45 项检查中 41 项通过，4 项 Linux
流程检查在 Windows 跳过，目标服务器 21 项升级及恢复测试全部通过。
隔离页面 12 张和真实公网只读页面 9 张截图覆盖 1440/390/320 宽度，
验证搜索、分页、详情关闭、焦点保留与节点复用，无横向溢出、脚本错误或页面重载。

## 2026-10-18 AI 连接修复

后端原来仍连接 `127.0.0.1:13001/v1` 的本机反向隧道。隧道断开后，
题库命中仍可使用，但新题报 `WebAI request failed or timed out`；
工作线程存活并不代表 AI 上游可以回答。

现已切换为服务器独立 AI `http://127.0.0.1:3000/v1`，模型为 `deepseek-search`。
当前连接由以下文件覆盖原始 `backend.env`，不要只看旧文件判断实际连接：

- `/etc/chaoxing/server-ai.env`：直连地址、模型及服务器 AI 密钥，权限 `0600`。
- `/etc/systemd/system/chaoxing-backend.service.d/40-server-ai.conf`：追加上述环境文件。

切换脚本为 `switch_server_ai.py`，只允许空闲后端切换；先备份配置，
重启后核对实际进程环境并验证一道不涉及课程的测试题，失败回滚配置。
注意星光服务依赖后端，重启后端时 systemd 会连带重启星光；
独立 AI 和浏览器登录进程不重启，不修改账号、课程进度或题库数据库。
本次备份为 `/root/chaoxing-upgrades/20261018-server-ai-direct-r3`。

本次直连自测约 5.4 秒收到正确答案；恢复原先运行的任务后，
又在服务器 AI 历史和后端答案表中交叉确认了 4 条真实课程请求成功。
原本暂停的任务保持暂停。服务器答题不再依赖 Windows AI 或反向隧道；
单个 AI worker 仍会串行处理不同题目，登录失效和答案正确性仍需另行检查。

## 2026-10-17 服务器部署

已通过 `150.138.79.9:10042` 部署到 Ubuntu 24.04，使用独立的
Python 3.13 运行时和非 root 的 `chaoxing` 用户，没有替换系统 Python 或修改 SSH 设置。
本机后端、AI、星光界面和运行任务均保持原状；远程是独立空数据库，没有复制账号或自动启动学习。

服务与路径：

- `chaoxing-backend.service`：后端，源码 `/opt/chaoxing`，回环地址 `127.0.0.1:3100`。
- `xingguang-remote.service`：独立控制页，程序 `/opt/xingguang/xingguang`，回环地址 `127.0.0.1:3312`。
- `webai-bridge.service`：独立 AI，程序 `/opt/webai`，回环地址 `127.0.0.1:3000`。
- 上述服务均已启用开机启动，原始 API、控制页和 AI 端口均只监听回环地址。
- 后端状态 `/var/lib/chaoxing-backend`，控制页状态 `/var/lib/xingguang-remote`。
- 私有 AI 配置 `/etc/chaoxing/backend.env`；访问令牌和密钥文件权限为 `0600`。
- 独立运行时 `/opt/chaoxing-runtime/python`，实际依赖版本记录在 `/opt/chaoxing/installed-requirements.txt`。

### 数据库存储与界面升级

2026-10-17 已升级现有三个服务器服务，没有创建第二套任务后端。
服务器数据现在使用 SQLite：

| 服务 | 数据库 | 内容 |
| --- | --- | --- |
| 任务后端 | `/var/lib/chaoxing-backend/service.sqlite3` | 账号、任务、课程查询及答案等原有业务状态 |
| 星光控制台 | `/var/lib/xingguang-remote/console.sqlite3` | 后端连接设置、工作事项及旧文件导入标记 |
| 独立 AI | `/var/lib/webai-bridge/state.sqlite3` | 运行配置、每日统计及旧文件导入标记 |
| AI 请求历史 | `/var/lib/webai-bridge/history/history.db` | 请求与回答历史，沿用原数据库 |

数据库使用 WAL，文件权限为 `0600`，仅服务所属用户和管理员可读。
新增状态库使用事务、完整同步写入和忙等待；存储结构版本为 1，
遇到未来版本会拒绝启动，不自动降级。浏览器登录目录、日志和媒体仍以文件保存，
不能只备份数据库而遗漏这些目录、密钥和令牌。

控制台通过 systemd drop-in 设置 `XINGGUANG_STORAGE=sqlite`，
AI 通过 `WEBAI_STORAGE=sqlite` 启用数据库。首次启动以事务导入原 JSON/YAML
配置和统计并记录导入标记；旧文件保留，不重复覆盖数据库里的后续修改。
本机默认存储方式和运行中的程序没有变更。

### 控制台用户系统

`/opt/xingguang/xingguang` 现在自带应用登录，不再使用网关共享 Basic 口令。
首次启动需要私有环境文件 `/etc/chaoxing/console-users.env`（权限 `0600`）：

```text
XINGGUANG_OWNER_USERNAME=emo
XINGGUANG_OWNER_PASSWORD=<首次启动时使用的最管理员密码>
```

密码只在用户库为空时用于创建最高管理员，数据库中保存 PBKDF2-SHA256
加盐哈希，登录会话只保存令牌哈希。普通用户只能由最高管理员创建；
用户与学习账号的归属关系保存在 `/var/lib/xingguang-remote/users.sqlite3`。

- 普通用户只能看到分配给自己的账号、课程任务和归档记录，不能访问 AI 窗口、
  题库、图片题、工作事项、资源、存储或后端连接设置。
- 课程额度在创建任务成功时扣除；即使随后取消、删除或任务失败也不返还。
- 月度套餐在有效期内不扣课程额度，但单次任务最多选择套餐设置的门数。
- 网关不再配置 `auth_basic`，未登录访问首页会跳转到控制台登录页。

### 共享课程题库升级

2026-10-17 已将共享课程题库部署到现有服务器后端，使用升级包
`.remote-deploy/question-bank-20261017-r1.tar.gz`，SHA-256 为：

```text
de1b0e74264ca92ddc3ae7065e2c6db81d20315e2a0bf3952292e733754d997e
```

本次只更新后端题库代码和星光 Linux 程序，没有重启或修改独立 AI，
没有导入本机账号、Cookie、历史答案或任务。后端数据库新增题库索引和命中统计，
并在升级后的第二次服务重启后通过完整性检查。

题库规则如下：

- 使用课程 ID、题型、题干和完整有序选项建立题目身份，同一课程的不同账号共享；
- 已通过题型和选项校验的答案持久化到后端 SQLite，任务删除和服务重启不影响；
- 同题并发只保留一次 AI 生成，其余请求等待并复用结果；
- 缓存答案再次校验失败时不提交，清除该题库索引并重新请求 AI；
- 题库命中、共享等待和当前 AI 阶段会在星光控制台任务卡片中显示。

本次服务器题库统计为 0 条、0 次命中、0 次共享等待，原因是服务器仍为空数据库，
没有迁移本机数据；第一次真实课程答题后才会出现题库记录。该功能只减少重复 AI 请求，
不保证模型答案正确，也不绕过图片题、登录验证、平台限流或学校规则。

本次题库升级的私有冷备份为
`/root/chaoxing-upgrades/20261017-question-bank-r1`，独立 AI 进程号、
AI 配置、浏览器登录目录和受保护令牌均保持不变。备份包含私有数据，不要公开。

两套管理界面统一为顶部分类导航与左侧功能栏：

- 星光：顶部“工作台 / 服务管理”，侧栏为“课程任务 / 工作事项”或“连接设置 / 数据存储”。
- AI：顶部“工作台 / 配置中心 / 系统管理”，侧栏按分类显示概览、请求、配置、日志及显示器等页面。
- 手机端侧栏为抽屉，可点击遮罩或按 Escape 收起；任务状态继续增量更新，不整页刷新。
- 存储页可查看 SQLite、WAL、结构版本及数据库大小，后端额外显示记录数量。

升级工具为本目录 `upgrade_database.py`。它先确认服务器任务和 AI 队列空闲，
停止远程服务后完整冷备份三个状态目录、程序、私有配置及 systemd 设置，
再更新程序并启用数据库。失败时恢复原程序和服务设置，保留新建数据库，
不会自动用旧备份覆盖状态目录。

本次私有备份为 `/root/chaoxing-upgrades/20261017-database-navigation-r1`，
检查结果在其中的 `result.json`。四个数据库的完整性、权限、旧数据导入和
再次重启后的持久化检查均已通过；原令牌、配置和浏览器登录目录保持不变。
此备份含私有数据，不要放到网页目录或公开分享。

本次没有迁移本机数据；复核时服务器为 0 个账号、0 个任务、0 个活动课程查询。
本机服务和现有 SSH 隧道仍需保持在线，后续切换必须另行执行。

### 公网网页入口

已验证的 TCP 端口映射：

```text
150.138.79.9:10123 -> 172.16.0.8:443
150.138.79.9:10042 -> 172.16.0.8:22
```

浏览器访问 `https://150.138.79.9:10123/`，不是 HTTP，也不是直接访问 `3312`。
`nginx.service` 在 `443` 提供 HTTPS 和独立管理员登录，再代理服务器回环地址上的控制页。
不需要再开放 `3100`、`3312`、`3000`、`13001` 或 VNC 端口。

网页账号在项目根目录私有文件 `.remote-deploy/web-login.txt`，不要使用 SSH 密码登录网页。
服务端对应文件为 `/etc/xingguang-gateway/login.txt`，权限 `0600`。
当前没有域名，使用自签名证书，浏览器可能提示证书不受信任。
证书 SHA-256 指纹为：

```text
b116a590665490fbebab394af34f197b23cf2f0db4c95a4ef2dde504d9ab91ae
```

本机 `.remote-deploy/server.crt` 已通过 SSH 取得；不要忽略不一致的证书，
也不要全局关闭证书验证。后续使用域名和受信任证书时需要更新入口配置。
网关拒绝跨站请求、非预期 Host，以及公网关闭程序或修改内部后端连接的请求。
14 项公网检查已通过，没有使用真实账号启动任务。

### 独立 AI 与数据迁移

独立 Linux AI 已安装并启动，使用独立 Node.js 22.23.3 运行时和 Linux 浏览器。
工作池初始化正常，鉴权、模型列表和私有 VNC 检查通过。
数据库升级及服务重启后已实际调用 `deepseek-search`：要求只回复 `OK`，
收到 `OK`，耗时约 9.2 秒。这是独立 AI 的无课程请求测试，
不代表已验证真实课程答题、长期登录状态或多账号容量。
登录失效或需要验证时，仍需本人在服务器浏览器中处理；不能只用模型列表判断答题可用。

以下为独立 AI 初次安装时的历史状态：当时后端仍通过反向隧道使用本机 AI，
服务器尚为空账号和任务状态。2026-10-18 已切换到独立 AI，
当前连接与验证结果以本文开头的修复记录为准，不要同时在两端运行同一账号。

独立 AI 使用专用 `webai` 用户、Linux 浏览器和新建的私有登录目录。
不复制 Windows 浏览器程序或登录目录。安装脚本不会自动切换后端或复制账号数据。
AI 状态在 `/var/lib/webai-bridge`，目录权限 `0700`，配置和令牌权限 `0600`。
内存上限 4GB、CPU 上限两核，只启用一个浏览器 worker，未做真实账号容量压测。

登录服务器 AI：

1. 运行项目根目录 `start_server_ai_admin.bat`，按提示输入 SSH 密码，保持此窗口开启。
2. 访问 `http://127.0.0.1:13000/tools/display`，使用私有文件 `.remote-deploy/server-ai-token` 中的 AI 令牌登录管理页。
3. 在“虚拟显示器”中连接画面，查看 DeepSeek 网页并由本人完成登录或人机验证。
4. 后续登录失效时先测试无课程请求，再考虑恢复任务。关闭这个维护窗口不会关闭服务器 AI，也不会中断当前服务器的直连答题。

安装时已关闭可选的外网 IP 探测；服务器无法访问探测站点时，不应因此阻止浏览器启动。
本机仍保留原来的默认行为，只有显式设置 `browser.geoip: false` 才关闭探测。
没有关闭浏览器沙箱、修改 SSH 登录方式或绕过网站的访问验证。

部署副本的 npm 锁文件已重新生成并通过实际 `npm ci`；
没有引入新依赖版本，只整理原本不一致的依赖关系并去除三个未使用的版本。
最终锁文件在项目根目录 `.remote-deploy/webai-linux.package-lock.json`，
可复现源码包为 `.remote-deploy/webai-source-linux-final.tar.gz`。
这两个文件均不含浏览器登录数据或账号凭据。不要用原始源码包中的旧锁文件重新安装。

初次安装时只完成无课程请求测试，没有自动迁移账号或任务。
之后的数据导入与 AI 连接切换是独立步骤；当前已经有服务器任务，
2026-10-18 的连接修复没有再次导入数据，也没有停止本机服务。

### 原有私有连接

在这台 Windows 电脑连接：

1. 运行项目根目录 `start_remote_tunnel.bat`，输入 SSH 密码。密码只进入进程内存，不保存在脚本或命令行中。
2. 远程控制页为 `http://127.0.0.1:3313/`，原本机控制页仍为 `http://127.0.0.1:3312/`。
3. 外部软件访问远程 API 时使用 `http://127.0.0.1:13100`，令牌在项目根目录 `.remote-deploy/api-token`。
4. 仅远程控制页需要另行添加账号和明确创建任务。不要同时在两端启动同一个账号。

隧道在后台运行，正常断线会自动重连。Windows 重启后需再次启动隧道；
如果提示本地端口已占用，应先检查 `.remote-deploy/tunnel.log`，不要关闭原本机服务或重复启动连接。
SSH 工具会校验已有 `known_hosts`；密码错误或服务器指纹改变时停止重试，不会修改 SSH 登录方式。
本地部署目录已限制为当前用户、管理员和 SYSTEM 可访问。

旧方案使用远程 `127.0.0.1:13001` 反向转发到本机 `127.0.0.1:3001`。
**2026-10-18 起后端不再使用此反向隧道**，而是直连服务器 `127.0.0.1:3000`，
无需本机 AI 常驻。私有隧道仍可用于管理或 API 访问，但不是服务器答题的必要条件。
没有迁移 Windows 的浏览器登录目录；服务器保留自己的独立登录资料。

检查远程服务：

```bash
systemctl status chaoxing-backend.service xingguang-remote.service
journalctl -u chaoxing-backend.service -n 100 --no-pager
journalctl -u xingguang-remote.service -n 100 --no-pager
```

本次数据库和题库升级验证：Python 214 项、控制台前端 27 项、AI 15 项测试通过，
Go 全部包测试及 `go vet` 通过。部署工具 31 项测试在本机通过（Windows 跳过 2 项
Linux 专用检查），其中目标 Linux 主机的升级检查 14/14 通过；公网网关 14 项检查通过。
隔离界面测试覆盖桌面及 390/320 像素手机宽度，共 39 张截图，
没有运行时错误或页面水平溢出；升级后的服务器实际页面另有 36 个只读页面检查通过，
没有运行时或 HTTP 错误，也没有允许写入请求。390/320 像素下再次检查了
侧栏关闭位置、Escape 收起和过渡结束后的布局，均通过。
题库部署后又用真实公网入口完成 18 张只读界面截图，验证题库统计、命中题库、
等待同题共享结果和复用同题结果三种状态，桌面及手机宽度均无横向溢出。
另在服务器隔离临时状态中运行 91 项后端回归测试，未创建账号、课程或真实任务。
30 并发仅为配置上限，未做真实账号的容量压测。

星光支持选择账号后“拉取课程”，再按名称勾选课程，不需要手填课程 ID。
后端 `POST /v1/accounts/{id}/courses` 异步查询，`GET` 短轮询状态与缓存。
查询只登录和读取列表，不启动学习；最多两个隔离查询进程、单次 300 秒。
正在运行或排队的账号需先暂停任务后重新拉取，查询完成后方可继续任务。

## 账号管理与累计课程

工作台侧栏的“账号管理”独立展示账号卡片，课程任务页保留学习账号选择器。
卡片显示运行、排队、暂停或待检查状态、当前课程，以及累计完成的课程门数。
搜索、状态过滤和数据轮询不重载页面，不清空未保存的账号表单。

累计值存入后端 `course_completions` 表，按账号登录身份和课程 ID 去重。
仅记录普通学习任务中平台回读确认整门课程已完成的结果；
章节数、任务点数、仅复查视频和答案预览不计入完成门数。
删除任务不会清空累计值；更换登录身份不会继承另一个登录账号的成绩。
历史只回填保留下来的明确完成事件和可信的课程确认进度，
缺少身份快照的已编辑旧账号不猜测历史归属。

编辑账号时，登录账号和密码留空表示保留原凭据。
删除账号必须二次确认；运行、排队、暂停、待检查的任务、未退出的进程，
或课程/任务点查询都会阻止删除，需先取消或删除关联任务并等进程退出。
成功删除会移除该账号、其任务与课程缓存、累计课程记录，
但不会删除任何共享题库答案或其他账号。

本次账号功能使用独立升级组件，包内仅允许后端 `store.py`、`service.py`
和控制台二进制三个文件，不触碰学习执行代码、独立 AI、网关或数据盘挂载：

```bash
python3 upgrade_database.py pack --workspace /path/to/workspace \
  --component accounts --output /path/to/accounts-release.tar.gz
python3 upgrade_insights.py --release /root/accounts-release.tar.gz \
  --backup /root/chaoxing-upgrades/NEW-ACCOUNTS-BACKUP
```

维护过程备份原状态，仅临时暂停当时活动的任务，并在验证后恢复这些任务。
原本已暂停、待检查或被删除的任务不会被重新启动；AI 服务不重启。

## Docker Compose

需要 Linux、Docker Engine、Compose v2 和能够访问依赖源及目标网站的网络。
进入此目录后初始化私有配置：

```bash
python3 ../linux/setup.py --directory .
docker compose config --quiet
docker compose build
docker compose up -d
docker compose ps
```

初始化生成的 `runtime/course/config.ini` 是旧单账号工具配置，本服务不使用其中的账号。
不要将 Windows 的 `config.ini`、Cookie、`.venv` 或运行状态打进镜像。
桥接使用同级 `WebAI2API` 本地源码构建，以包含图片完整性和上传确认补丁。
须将两个源码目录一起放到 Linux；依赖和浏览器下载尚未全部锁定版本，更新后仍需验证。

资源默认分配：后端最多 4 CPU / 16GB，桥接最多 2 CPU / 4GB。
这是对 6 核、24GB 机器的预算起点，不是容量测量结果。
可在 `.env` 中调整 `CHAOXING_MAX_WORKERS`、`BACKEND_MEMORY`、
`BACKEND_CPUS`、`WEBAI_MEMORY`、`WEBAI_CPUS`。
不要仅增加 `CHAOXING_AI_WORKERS`：桥接侧也必须具备对应 worker 与合法可用会话。

后端以非 root 用户运行，只允许写入独立状态卷与临时目录。
宿主端口均只绑定回环地址：`3100` 为 API，`3000` 为独立 AI 桥接。
在本地电脑建立 SSH 隧道：

```bash
ssh -N -L 127.0.0.1:13100:127.0.0.1:3100 \
  -L 127.0.0.1:13000:127.0.0.1:3000 user@YOUR_SERVER
```

星光连接 `http://127.0.0.1:13100`。
操作员访问令牌在容器 `/state/api-token`，可由服务器管理员本人读取：

```bash
docker compose exec backend cat /state/api-token
```

此令牌不是 `.env` 中的 AI 桥接令牌。
AI 桥接仍需本人通过隧道打开 `http://127.0.0.1:13000` 并登录 DeepSeek。
登录过期、人机验证和网页结构变化不能靠增加服务器资源解决。
健康检查成功也不证明 AI 网页已登录。

```bash
docker compose logs --tail 100 backend
docker stats
docker compose stop backend
docker compose start backend
```

备份需要停止后端并完整备份 `state` 卷，包含数据库、密钥、Cookie 和日志。
不要执行 `docker compose down -v`，它会删除状态卷。
只升级镜像不应删除状态卷；相同卷禁止同时启动两个后端副本。

## 不使用 Docker

创建专用 `chaoxing` 系统用户，将源码放在 `/opt/chaoxing`：

```bash
python3.13 -m venv /opt/chaoxing/.venv
/opt/chaoxing/.venv/bin/pip install -r /opt/chaoxing/requirements-service.txt
```

`/etc/chaoxing/backend.env` 应为私有文件，示例：

```text
WEBAI_API_KEY=替换为已有桥接令牌
CHAOXING_AI_ENDPOINT=http://127.0.0.1:3000/v1
CHAOXING_MAX_WORKERS=30
CHAOXING_AI_WORKERS=1
```

将同目录的 `chaoxing-backend.service` 安装到 systemd 后启动。
服务文件中的路径、用户、内存预算和 AI 地址需要符合实际机器。
AI 桥接需另外部署；不要把 Windows 的浏览器目录或虚拟环境搬到 Linux。

### API 答题通道

后端可额外准备一个 OpenAI 兼容的 API 答题通道。配置以下私有环境变量后，
控制台“服务管理 → 连接设置 → AI 答题通道”会出现可用的 `API AI` 开关：

```text
CHAOXING_AI_API_ENDPOINT=https://YOUR_PROVIDER/v1
CHAOXING_AI_API_MODEL=YOUR_TEXT_MODEL
CHAOXING_AI_API_KEY=替换为API密钥
CHAOXING_AI_API_VISION_MODEL=YOUR_VISION_MODEL
```

- `CHAOXING_AI_API_ENDPOINT` 填到接口根路径即可，例如 `https://host/v1`、
  `https://openrouter.ai/api/v1`、`https://ark.cn-beijing.volces.com/api/v3`；
  不带路径时自动补 `/v1`。不能以 `/chat/completions`、`/responses` 等具体操作结尾，
  也不能包含查询参数、账号密码或 `..`。
- 可选的 `CHAOXING_AI_API_MODEL_FALLBACKS`、
  `CHAOXING_AI_API_VISION_MODEL_FALLBACKS` 使用 JSON 数组。
- 可选代理：控制台“API 上游配置”里的「代理地址」（如 `http://127.0.0.1:7890`）
  只作用于本答题通道的 HTTP 会话，刷课、下载、控制台流量仍直连。上游被网络阻断时
  （例如 openrouter.ai），在服务器本机跑一个 Clash 内核即可：

```bash
# 节点配置 /opt/mihomo/config.yaml（640 root:mihomo，仅 AI 域名走代理，其余 MATCH,DIRECT）
systemctl status mihomo-ai.service        # 只监听 127.0.0.1:7890
curl -x http://127.0.0.1:7890 -o /dev/null -w '%{http_code}\n' https://openrouter.ai/api/v1/models
```
- 可选的 `CHAOXING_AI_API_KEY_ENV` 可指定其他密钥变量名；
  密钥只由后端主进程读取，不会下发课程子进程或返回给网页。
- 未配置 API 时，开关保持禁用，网页 AI 继续正常工作。
- 通道选择保存在后端 SQLite，重启后保持；切换只影响之后领取的答题请求，
  已开始的请求不会中途换渠道。

#### 在控制台直接配置上游（含协议与模型）

环境变量仍然可用，但也可以完全在网页控制台完成，不需要改文件或重启：

1. 服务管理 → 连接设置 → **API 上游配置**；
2. 填写接口地址（必须以 `/v1` 结尾）、API 密钥、文字模型（识图模型可留空）；
3. 必要时点“拉取模型列表”从上游 `GET /v1/models` 读取并直接选择模型；
4. 保存后立即生效，`API AI` 开关同时变为可用；需要时点“单题测试”确认通道可用。

- 支持两种上游协议：`Chat Completions`（`POST /v1/chat/completions`）与
  `Responses API`（`POST /v1/responses`，含流式 `response.output_text.delta`）。
  协议随配置保存在数据库，切换只影响之后的请求。
- 每个请求都会带一个输出上限（Chat 用 `max_tokens`，Responses 用
  `max_output_tokens`，默认 4096）。**不要省略**：不写上限时 OpenRouter 按模型满上下文
  （例如 65536 tokens）预估花费，余额不足会直接返回
  `HTTP 402 ... you requested up to 65536 tokens, but can only afford ...`。
  需要改动时设 `CHAOXING_AI_MAX_TOKENS=4096`（0 = 不发送该字段，交给服务端默认；
  上限 32000）。答案是一小段 JSON，推理型模型也够用。
- 密钥使用状态目录中的 `credentials.key` 做 Fernet 认证加密后存入
  `service.sqlite3` 的 `ai_api_api_key` 设置项；接口只返回“是否已保存”，
  不回显密钥，日志也不打印密钥。**丢失 `credentials.key` 后必须重新填写密钥。**
- 未在数据库保存过配置时，仍回退到上面列出的 `CHAOXING_AI_API_*` 环境变量，
  状态里显示来源为“服务器环境变量”。
- 相关接口：`GET/PUT /v1/ai/provider`、`GET /v1/ai/models?route=text|vision`、
  `POST /v1/ai/test`、`GET /v1/ai/conversations?after=&limit=&job_id=`。
  全部需要操作员令牌，控制台只对最高管理员开放。

#### 连接超时与重试（免费模型常见）

免费模型经代理转发时，偶尔会出现“TCP 握手十几秒才成功”的情况。以前连接超时写死
10 秒，这种请求会直接失败（对话窗口里显示 `request failed or timed out`，
字数记为 0），题目就白丢一次。现在的行为：

- 连接超时默认 **25 秒**（`webai_connect_timeout`，或环境变量
  `CHAOXING_AI_CONNECT_TIMEOUT`），仍受整轮 `webai_timeout` 总期限约束；
- 连接超时（请求根本没发出去）会**再试一次**，默认共 2 次、间隔 3 秒
  （`webai_connect_attempts` / `CHAOXING_AI_CONNECT_ATTEMPTS`，
  `webai_connect_retry_delay` / `CHAOXING_AI_CONNECT_RETRY_DELAY`）；
- 读超时、连接被重置、4xx/5xx 状态码**不重试**：上游可能已经处理过，
  交给上层换模型或下一轮再做；
- 彻底失败时对话窗口的原因会写成“连接 AI 接口超时（每次 25 秒，已试 2 次）”，
  一眼能看出是不是网络问题。

#### AI 对话窗口
控制台“工作台 → AI 对话”显示后端最近发出的每一轮上游请求：时间、渠道（网页 AI /
API AI）、协议、模型、文字或识图、阶段、耗时、字数、成功或失败原因，并可展开查看
完整请求提示与模型原始回复。

- 每条记录只保存题干、选项和模型原始回复，图片只记录数量，不保存图片数据。
- 默认保留最近 500 条，超出后自动删除最旧记录；单条请求与回复各限 20000 字符，
  超长时标记“内容已截断”。
- 记录可能包含题目与答案原文，属于私有数据：不要导出到公开位置，数据库备份同样按私有对待。

Docker 镜像方案未在本次目标主机上构建；本次实际使用上面的 systemd 部署，
未做真实账号负载验证。

## 拟人节奏（随机等待、随机分组、午休/晚休/夜间暂停）

脚本最容易暴露的地方是"太准时"：视频一结束立刻答题、章节之间零间隔、一天到
晚不停。`api/pacing.py` 把这些停顿统一做成可配置的随机节奏，控制台创建任务时
的「拟人节奏」勾选框（默认勾选）会写进任务 `spec.human_pacing`。

默认区间（秒）：

| 场景 | 默认 | 说明 |
| --- | --- | --- |
| `answer` | 1–15 | 视频看完到答题、每道题之间、交卷前复核 |
| `job` | 2–18 | 同一章节内切换任务点 |
| `chapter` | 8–45 | 章节之间 |
| `micro` | 60–300 | 5% 概率"起来倒杯水" |
| `course` | 120–600 | 换下一门课 |
| `group` | 600–1800 | 每 2–3 门课一组，组间大休息 |
| `start` | 10–120 | 任务开始前的准备 |

休息时段（命中后整段暂停，每次启动同一时段只停一次）：

| 时段 | 时间 | 概率 | 上限 |
| --- | --- | --- | --- |
| `lunch` | 11:40–13:00 | 70% | 60 分钟 |
| `dinner` | 17:30–19:00 | 70% | 60 分钟 |
| `night` | 23:30–07:00 | 100% | 90 分钟 |

另外课程顺序会在每组内随机打乱，避免每次都是同样的课程顺序。

### 大休息时真的退出登录

只"挂在那里不动"和真人不一样：真人中午会关掉页面走开。所以停顿超过 5 分钟、
且属于大休息（组间 10–30 分钟、午休、晚休、夜间）时，worker 会先请求
`passport2.chaoxing.com/logout` 并丢弃本地 `cookies.txt`，休息期间一个请求都不发；
休息结束再重新登录（失败重试 3 次，并用一次真实请求确认会话可用）继续刷。事件流里
能看到「这会儿不在，先退出登录」和「人回来了，重新登录继续」。

实测超星注销接口不会让已经发出去的 SSO cookie 立即失效，真正起作用的是"本地丢弃
会话 + 休息期间零请求"，平台侧看到的是"人离开 → 过一阵重新登录"，而不是一条
连续不断的会话。

答题 1–15 秒、章节 8–45 秒这类短停顿不会退出登录——进程原地等待即可。

| 变量 | 默认 | 作用 |
| --- | --- | --- |
| `CHAOXING_PACING_EXIT=0` | 开 | 关掉"长休息退出登录"，改回只等待 |
| `CHAOXING_PACING_EXIT_AFTER=300` | 300 秒 | 超过这个时长才退出登录 |

注销和重新登录都会产生额外请求；如果账号有异地或频繁登录校验，建议把
`CHAOXING_PACING_EXIT_AFTER` 调大（例如 1800，只有午休/夜间才会退出）。

运行期开关与覆盖（改完 `systemctl restart chaoxing-backend.service` 生效）：

```text
CHAOXING_PACING=0             # 全局关闭节奏，按最快速度跑
CHAOXING_PACING_ANSWER=2,10   # 覆盖单项区间，写法 "最小,最大"
CHAOXING_PACING_SEED=20261022 # 固定随机种子，便于复现和排查
CHAOXING_PACING_WINDOWS=lunch,dinner      # 只保留这些休息时段（写 none 全关）
CHAOXING_PACING_WINDOW_NIGHT=0            # 单独关掉夜间休息（23:30–07:00）
```

`CHAOXING_PACING_WINDOWS` 是白名单：没列出来的时段概率归零，不再整段停，但控制台
的"拟人节奏"页面仍然显示这个时段（概率 0%），一眼能看出"夜间休息已关"。单项
开关 `CHAOXING_PACING_WINDOW_<NAME>` 优先级高于白名单，`<NAME>` 用
`LUNCH` / `DINNER` / `NIGHT`。两种写法都只影响休息时段，答题、章节、换课这些
随机间隔照旧。

命令行方式运行时默认开启，`--no-human-pacing` 可关闭；配置文件 `[common]`
里写 `human_pacing = false` 同效。暂停期间事件流会出现
`phase=pacing` 的记录（例如"午饭时间，模拟休息，约 50 分钟"），可以在任务
详情里看到当前为什么在等。

按默认值估算：一门 10 门课的任务会比之前多花约 1.5–2.5 小时，全部落在等待上，
不影响任务成功率。

### 控制台"拟人节奏"页面

控制台"工作台 → 拟人节奏"显示后端正在用的节奏：节奏时区的当前时间、现在是
否在休息时段、下一段什么时候开始、24 小时时间轴（午饭/晚饭/夜间，夜间跨零点
自动拆成两段）、每个时段的概率与上限、**正在休息的任务**（账号、课程、原因、
预计几点结束的实时倒计时），以及每类停顿的随机区间、分组大小和是否在大休息时
退出登录。

数据来自后端 `GET /v1/pacing`，返回 `{"pacing": 配置快照, "resting": [...]}`。
快照按同样的 `CHAOXING_PACING*` 环境变量生成，但不会替换后端进程里的节奏实例；
`resting` 直接读任务进度里的 `pacing_until`，所以页面只需要这一个接口。

## 图片题接入

完整说明见 `../../README_VISION_CN.md`。图片 AI 与文字 AI 自动分流，
共享题库按实际图片指纹去重。数据库原地新增 `answer_images` 表，
继续位于现有状态目录和数据盘，无需迁移账号、题库或修改挂载。

网页方案保留现有文字 worker，另加并登录 `doubao_text`、
`chatgpt_text` 或 `gemini_text` 视觉 worker，管理页将图片上限设为 10。
`CHAOXING_AI_VISION_MODEL=auto` 只选择模型列表中明确支持图片的文字模型。
适配器声明支持不代表网页已经登录；必须通过单题检查确认实际上传和回复。

独立 API 方案在私有 `/etc/chaoxing/backend.env` 配置：

```text
CHAOXING_AI_VISION_ENDPOINT=https://YOUR_VISION_PROVIDER/v1
CHAOXING_AI_VISION_MODEL=YOUR_VISION_MODEL
WEBAI_VISION_API_KEY=替换为独立视觉API密钥
```

模型名称和地址须来自实际供应商配置，不是上面两个占位值。
独立端点不会借用文字桥接密钥，密钥不会下发课程子进程或显示到网页。
若自定义密钥变量名，systemd 可设置 `CHAOXING_AI_VISION_KEY_ENV`；
Compose 默认只转发 `WEBAI_VISION_API_KEY`，自定义时须同步 environment。

部署更新前先等待任务与 AI 队列空闲并备份数据库、密钥和浏览器状态；
安装更新后的 Python 依赖、后端代码、桥接代码和控制台程序后再安排重启。
只修改后端而继续使用旧桥接，会保留旧版漏图/上传确认问题。
不得用旧的仅题库/总览升级包投递本次视觉改动，其文件白名单不包括这些模块。
本地测试不会替你完成网页登录、产生付费 API 调用或重启现有服务。

### 自有题库与模型切换

继续使用现有 SQLite 共享题库：命中已通过题型、选项校验的答案时不调用 AI，
同一课程的同一题并发请求只生成一次。图片身份以实际内容哈希为准，
临时链接、模型切换不会创建另一份课程题库，也不会迁移、清空已有数据。
格式校验不等于知识正确性验证，模型仍可能答错。

文字和图片分别配置主模型、最多三个备用模型，备用列表使用 JSON 数组：

```text
CHAOXING_AI_MODEL=deepseek_text/deepseek-search
CHAOXING_AI_MODEL_FALLBACKS=[]
CHAOXING_AI_VISION_MODEL=doubao_text/seed-pro
CHAOXING_AI_VISION_MODEL_FALLBACKS=["doubao_text/seed-thinking"]
```

上例模型须由当前桥接实际提供并已登录，不会自动安装或登录其他服务。
命令行 `config.ini` 对应 `webai_model_fallbacks`、
`webai_vision_model_fallbacks`，同样接受 JSON 数组，默认均为空。
不设置备用模型时保留单模型行为。

上游超时、限流、服务故障或网页生成错误才按顺序切换，所有候选共享一次
`webai_timeout` 总期限。令牌错误、重定向、图片损坏及不完整请求不会触发切换。
桥接图片候选必须明确声明支持图片且为文字生成模型，不会降为纯文字答题；
独立视觉 API 的模型能力由部署者配置并验证。

图片按题干、选项的实际顺序发送，并在每张图前注明图片 ID 和所属位置。
日志记录模型、路由、切换次数和耗时，拒绝的原始回复仅记录长度，不记录图片
Base64 或原始错误载荷。`/v1/health` 可查看当前主模型与备用模型。

桥接会清除已断开客户端的排队请求及临时图片；已经开始生成的请求等待适配器
退出后再释放槽位，避免前一请求仍在操作页面时启动下一题。同一浏览器 worker
的请求始终串行，独立 worker 仍可并行。维护升级确认课程 worker 已全部停止后，
可以重启 AI 桥接清理旧版遗留请求，保留原浏览器数据目录和登录。
