# Linux 网页 AI 对接

本目录把本项目的 `WebAI` Provider 与 `foxhui/WebAI2API` 对接：

```text
课程程序的 WebAI Provider
    -> http://webai:3000/v1/chat/completions
    -> Linux 容器中的 DeepSeek 网页
    -> JSON 答案校验
    -> 本地缓存 / 预览
```

不需要 Windows、付费题库 Token 或把学习通密码交给题库服务。
AI 网页账号仍然需要你手动登录，登录过期、短信验证、人机验证也需要本人处理。
网页 AI 不等于这门课的官方题库，格式校验通过不代表答案正确。
请遵守所在学校、课程及 AI 服务的使用要求。

## 环境

- Linux 主机，Docker Engine 和 Docker Compose v2。
- 宿主机 Python 3.9+ 仅用于生成配置；课程容器自带 Python 3.13。
- 单个浏览器建议至少 2 核、4 GB 内存和 10 GB 可用磁盘。
- 主机能够访问 GitHub、软件包源以及 DeepSeek。
- Docker 按主机架构构建；ARM64 的浏览器和 Python 依赖能否安装仍需在目标主机验证。

## 1. 初始化并构建

进入解压后的项目目录：

```bash
cd deploy/linux
python3 setup.py
docker compose --profile tools build
docker compose up -d webai
docker compose ps
```

初始化会生成三个私有配置文件，不会覆盖已经存在的配置：

- `.env`：随机本地访问令牌、宿主端口、时区。
- `runtime/webai/config.yaml`：桥接设置和唯一一个 `deepseek_text` Worker。
- `runtime/course/config.ini`：课程设置，账号密码留空，题库选择 `WebAI`。

生成的 `config.yaml` 使用 JSON 排版；JSON 是有效的 YAML，桥接服务可以直接读取。
这些文件和运行数据已加入忽略规则。不要提交、公开或发送 `.env`、浏览器资料或 Cookie。
配置权限默认是文件 `0600`、新建私有目录 `0700`。Docker 写入的数据可能归 root 所有。

如果宿主机 3000 端口已占用，在首次初始化时改用：

```bash
python3 setup.py --port 3001
```

不要重复初始化来重置账号；日后直接编辑已有配置即可。改端口后 SSH 隧道也要对应修改。
不要同时运行多个 `course` 容器；单进程内会串行查询，但多个进程不共享缓存锁。

## 2. 访问管理页并手动登录

服务只绑定服务器 `127.0.0.1`，没有开放公网管理端口或 VNC 端口。
从自己的电脑建立 SSH 隧道：

```bash
ssh -N -L 127.0.0.1:13000:127.0.0.1:3000 user@YOUR_SERVER
```

电脑浏览器打开 `http://127.0.0.1:13000`。
管理页要求的令牌是服务器 `.env` 中的 `WEBAI_API_KEY`，不是学习通密码。
在管理页的浏览器/VNC 视图中登录 DeepSeek；短信或其他验证请手动完成。
登录数据保存在 `runtime/webai`，容器重建后仍然保留。

健康检查只验证接口和本地令牌，不会证明 AI 网页已经登录；下一步的单题测试才会实际调用网页。

## 3. 验证模型及单题回答

下面的命令均在服务器 `deploy/linux` 目录执行。
读取模型列表，不发送题目，也不访问学习通：

```bash
docker compose run --rm course /opt/chaoxing/webai_check.py -c /state/config.ini --models
```

默认 `deepseek-search` 表示联网搜索；`deepseek-thinking-search` 表示思考加联网搜索。
这些开关由模型名称选择，不是请求体中的 `provider` 或 `enableSearch` 字段。
实际可用名称以模型列表为准。修改 `runtime/course/config.ini` 的 `webai_model` 可切换。

发送一条练习题给 AI 网页，检验完整回答链路：

```bash
docker compose run --rm course /opt/chaoxing/webai_check.py \
  -c /state/config.ini \
  --question "1 + 1 = ?" \
  --option "A. 1" \
  --option "B. 2"
```

成功时输出模型和 `Answer`，以及 `"course_changed": false`。
单题工具完全不调用学习通，也不改变课程记录；失败时返回非零退出码。

## 4. 课程程序使用

```bash
docker compose run --rm course
```

账号、密码和课程 ID 会在终端询问；也可以自行编辑 `runtime/course/config.ini`。
不要把当前 Windows 的 `.venv`、Cookie 或账号配置打进容器。
想处理的课程 ID 应当明确填写；留空会询问选择，原程序在 ID 不匹配时可能选择全部课程。

默认配置：

```ini
[tiku]
provider = WebAI
webai_endpoint = http://webai:3000/v1
webai_key_env = WEBAI_API_KEY
webai_model = deepseek-search
webai_preview = true
submit = false
cover_rate = 1.0
```

注意：`webai_preview` 只控制章节测验，不改变原有视频、文档、阅读等任务的行为。
仅测试 AI 接口时使用上一节的 `webai_check.py`，不要运行整个课程程序。

两项开关的行为：

| 设置 | 测验行为 |
| --- | --- |
| `webai_preview=true` | 只显示和本地缓存答案，不向学习通保存、不提交 |
| `webai_preview=false`、`submit=false` | 向学习通保存答案，但不提交 |
| `webai_preview=false`、`submit=true` | 全部答案通过校验后提交，不保证答案正确 |

任何题目查询失败、模型输出不合法或选项不能精确对应时，整个测验不保存、不提交、不随机填答。
图片题通过视觉模型处理；未知题型、缺图或视觉模型不可用时保留未完成并提示人工处理。
缓存按端点、模型、完整题目、题型、选项及图片内容指纹区分。
模型收到题型、题干、选项和必要图片，不收到学习通账号、Cookie 或课程请求的鉴权字段。
桥接程序本身可能记录题目和回答，其 `runtime/webai` 也应作为私有数据保护。
缓存中的 AI 答案并没有经过教师或官方题库验证。

预览不完成测验，也不能解锁依赖测验的后续章节。原程序的“任务处理完毕”日志不代表这些测验已提交。

## 维护与排错

```bash
docker compose logs --tail 100 webai
docker compose restart webai
docker compose stop webai
```

- `401/403`：本地 `.env` 和桥接配置的 Token 是否一致。修改 Token 后需要同步更新两个文件并重建容器。
- 模型不存在：管理页确认 Worker 类型为 `deepseek_text`，再查询模型列表。
- 超时或提示登录：在管理页检查 AI 登录状态、验证弹窗与服务器网络，人工处理后重试。
- JSON 或选项校验失败：AI 没有返回可靠的指定格式，程序不会猜测答案。
- 修改桥接设置可通过管理页完成；手动修改配置后重启 `webai`。
- 容器之间访问地址是 `http://webai:3000/v1`；在宿主机直接运行 Python 才使用 `http://127.0.0.1:3000/v1`。
- 宿主机直接运行时还需安装 Python 3.13 环境、依赖，并自行设置 `WEBAI_API_KEY` 环境变量和可写缓存路径。

数据位于 `runtime`。不要用删除数据卷/目录的办法处理登录异常；先备份再进行明确的维护操作。
不要把管理端口直接暴露到公网。访问令牌拥有管理和浏览器访问能力。

## 版本与验证范围

桥接现在从同级 `WebAI2API` 本地源码构建，包含图片请求完整性与上传确认补丁。
Linux 部署时必须同时携带两个源码目录，不能用未含本次补丁的上游旧镜像替代。
基础镜像、系统包和浏览器下载未全部锁定；更新后仍需重跑测试和单题检查。

源码参考：`foxhui/WebAI2API` 的 `config.example.yaml`、
`src/server/api/openai/{routes,parse}.js`、
`src/backend/adapter/deepseek_text.js`、`src/server/respond.js`。

本地离线验证：

```bash
python -m unittest discover -s tests -v
```

测试使用本地 HTTP 模拟桥接，覆盖流式/非流式、心跳、断流、登录错误、
缓存隔离、严格答案映射、预览禁止写平台及配置生成。
这些测试不连接真实 AI 或学习通，也不证明目标 Linux 主机已部署或网页账号已登录。

## 图片题检查

见 `../../README_VISION_CN.md`。默认 DeepSeek 网页 worker 在当前适配器中
不支持图片上传；这与其他 DeepSeek 产品或 API 的视觉能力不是同一回事。
在桥接管理页额外添加并登录视觉 worker，或配置独立视觉 API，才能实际识图。
初始化的新配置将 `queue.imageLimit` 设为 10；已有实例须在管理页自行更新该值。

```bash
docker compose run --rm course /opt/chaoxing/webai_check.py \
  -c /state/config.ini --vision-models
docker compose run --rm course /opt/chaoxing/webai_check.py \
  -c /state/config.ini --question "求图中表达式的值 [image_1]" \
  --type shortanswer --image /state/practice.png
```

只请求这一道练习题，不读取账号或修改课程。独立 API 可能计费，网页模型也有调用限制。
`WEBAI_VISION_API_KEY` 须在 `.env` 配置，并在 `runtime/course/config.ini` 设置
`webai_vision_endpoint`、明确的 `webai_vision_model` 与
`webai_vision_key_env=WEBAI_VISION_API_KEY`。
