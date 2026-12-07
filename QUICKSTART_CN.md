# 本地准备说明

当前目录已经准备好公开仓库 `Samueli924/chaoxing` 的 `v3.1.4` 源码，并创建了独立的 Python 3.13 虚拟环境。

## 启动

双击根目录的 `start_chaoxing.bat`。首次启动时，程序会在窗口中要求输入手机号和密码；账号信息不会预先写入本目录。

## 当前默认配置

- 视频速度：1x。
- 并行章节数：1，降低请求和账号异常风险。
- 题库：关闭。
- 外部通知：关闭。
- 课程列表：留空，由程序读取登录账号下的课程。
- 不会自动替你登录、答题、提交或处理验证码。

## 本地文件

- 程序源码：`chaoxing-3.1.4/`
- 启动器：`start_chaoxing.bat`
- 配置：`chaoxing-3.1.4/config.ini`
- 运行日志：`chaoxing-3.1.4/chaoxing.log`
- 登录 Cookie：程序成功登录后可能生成 `chaoxing-3.1.4/cookies.txt`
- 题目缓存：程序运行题库后可能生成 `chaoxing-3.1.4/cache.json`

`cookies.txt`、`config.ini`、`cache.json` 和日志都可能包含账号会话、题目或运行信息，不要上传到网盘、代码仓库或发给他人。

## 修改课程和运行参数

编辑 `chaoxing-3.1.4/config.ini`：

- `course_list` 留空表示读取全部课程；填写课程 ID 时用英文逗号分隔。
- `speed` 建议保持 `1`。
- `jobs` 建议保持 `1`。
- `use_cookies=true` 只适合你确认本机 Cookie 文件有效的情况。

题库和 AI 接口需要单独审查服务商、隐私范围、收费方式和项目协议；当前配置没有启用它们，也没有放入任何 Token 或 API Key。

## 验证结果

- Python 3.13.15 已安装。
- 项目依赖已安装到 `.venv313`。
- `ddddocr` 已成功导入。
- 全部 Python 文件已通过 `compileall` 语法检查。
- `main.py --help` 已正常运行。

不要直接运行不明来源的 EXE、APK 或外部“增强版”安装包。自动化学习、自动答题和自动提交可能违反学校或平台规则，使用前请确认你有权在对应课程中使用自动化工具。
