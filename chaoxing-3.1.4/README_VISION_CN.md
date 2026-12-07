# 图片题支持

本次覆盖 WebAI 链路中的单选、多选、判断、填空和简答，
包含题干图片、图片选项、公式、图表及同题多张图片。
它不是验证码处理器，也不承诺 AI 答案正确。

## 处理流程

1. 解析题目时保留图片的原始位置，用 `[image_1]` 等标记对应题干或选项。
2. 使用学习通会话读取必要图片，校验解码结果、大小、像素和内容指纹。
3. 先查询课程共享题库，同一题目并发查询合并，只让一个请求生成答案。
4. 题库未命中时，先由视觉模型逐图转写公式、文字和图示关系，不在识图阶段选答案。
5. 文字模型只接收题干、选项和带 ID 的转写，独立计算并映射选项。
6. 再由视觉模型核对所有原图和转写，独立解题；不向它提供文字模型的答案。
7. 只有格式合法、图片可读、转写一致且两路答案一致，才标记为 `vision_cross_checked` 并缓存。
   原有预览、保存和提交开关不变，不因升级开启提交或恢复暂停任务。

当前部署使用豆包识图及复核，DeepSeek 解题。未命中的图片题通常需要三次生成，
比原来单次识图更慢、占用更多队列时间。阶段格式异常最多重试两次；
识图不清、转写不符或答案分歧不会靠反复重试猜答案，也不会保存或提交该答案。
整条图片流水线默认最长 600 秒，每次生成仍受 `webai_timeout` 限制；
单账号配置可用 `webai_vision_pipeline_timeout` 调整总上限（1 至 1800 秒）。

网页任务状态显示识图、解题和原图复核阶段。诊断记录保存阶段、模型、耗时、
转写和一致性结果，普通日志不打印图片内容、转写全文或原始回复。
旧图片答案保留在历史中，但未经复核的不再作为可复用题库命中；
本地图片缓存也使用新版本键，不复用旧的单次生成结果。

共享数据库仅保存小型图片清单，实际内容存入按 SHA-256 去重的 BLOB 表。
临时图片链接、Base64 和课程 Cookie 不会混入题目 JSON。
同一张图片不会因多账号或不同临时链接重复存储；
题干、选项、课程或实际图片发生变化时会区分为不同记录。
题库详情按原位置预览图片，统计页显示图片数及图片占用。

## 网页视觉模型

保留现有文字 worker，额外添加视觉 worker，不要把文字适配器强行改成支持图片。
现有 `doubao_text`、`chatgpt_text`、`gemini_text` 适配器有上传确认逻辑。
需在 AI 管理页为选择的 worker 手动登录，并用独立练习题实测。
网页改版、风控、验证码、账号限制或登录过期仍可能导致失败。
没有可靠上传确认逻辑的适配器会拒绝严格图片题，不会偷偷忽略图片继续回答。

桥接管理页将图片上限设为 10。单账号配置：

```ini
[tiku]
provider=WebAI
webai_vision_model=auto
webai_vision_endpoint=
webai_vision_key_env=
```

服务端配置对应 `CHAOXING_AI_VISION_MODEL=auto`，留空视觉端点以复用桥接。
自动选择只根据 `/v1/models` 明确声明的图片输入能力和文字输出类型，
不根据模型名字猜测，不保证账号已经登录。
需要固定 worker 时可使用模型列表返回的限定模型 ID，
例如实际存在时的 `doubao_text/seed`。

## 独立视觉 API

文字仍使用原来的桥接，图片单独请求兼容 OpenAI Chat Completions 的视觉接口：

```ini
[tiku]
webai_vision_endpoint=https://YOUR_VISION_PROVIDER/v1
webai_vision_model=YOUR_VISION_MODEL
webai_vision_key_env=WEBAI_VISION_API_KEY
```

密钥只设置在环境变量中，不放进网页。独立端点不会继承文字端点的令牌。
`YOUR_VISION_PROVIDER` 和 `YOUR_VISION_MODEL` 必须替换为供应商提供的实际值。
也支持供应商的其他 API 基路径，但不要填完整的 `/chat/completions` 地址。
独立端点显式指定模型时不要求供应商提供模型列表接口。

无界面服务器使用：

```text
CHAOXING_AI_VISION_ENDPOINT=https://YOUR_VISION_PROVIDER/v1
CHAOXING_AI_VISION_MODEL=YOUR_VISION_MODEL
WEBAI_VISION_API_KEY=实际的独立视觉密钥
```

只做单题练习检查：

```bash
python webai_check.py -c config.ini --vision-models
python webai_check.py -c config.ini --question "求图中结果 [image_1]" \
  --type shortanswer --image practice.png
python webai_check.py -c config.ini --question "选择正确图形" \
  --option "A. [image_1]" --option "B. [image_2]" \
  --image first.png --image second.png
```

`--image` 可重复，顺序对应标记；未在题干或选项出现的图片标记会追加到题干。
这些命令不会登录学习通、创建课程任务或提交测验。
独立视觉 API 可能计费，执行前确认供应商和账号额度。

## 限制与失败行为

- 单题最多 10 张，每张原始及规范化图片最多 2 MiB，合计最多 6 MiB，像素最多 1600 万。
- 支持静态 PNG、JPEG、WebP、GIF；BMP/TIFF 转 PNG，透明图片白底化保护公式可读性。
- SVG、动态或多页图片、缺图、损坏、超限及无法访问的图片明确失败，不随机填答。
- 默认只从 `chaoxing.com`、`chaoxing.com.cn` 及其子域读取课程图片。
  额外可信域名可用 `webai_image_hosts` 或服务端 `CHAOXING_IMAGE_HOSTS`，
  英文逗号分隔；私网地址、URL 凭据和 HTTPS 降级跳转始终禁止。
- 图片浏览 API 需要原有操作员认证，只能读取所属已入库题目的图片。
- 未配置视觉模型时显示“识图 AI 未就绪”，不把缺图的文字回答记为成功，
  也不会因这一配置缺失暂停整个文字 AI 队列。
- “格式已校验”仅代表返回结构和选项映射合法，不代表经过教师或官方验证。
- “原图复核 · 两路一致”也不是官方正确性认证。两次识图使用同一视觉模型，
  仍可能有相同的识图偏差；两路一致也可能同时答错，复杂图形仍需人工核对。

## 升级范围

需要一起更新后端 Python 代码及 Pillow 依赖、WebAI 桥接代码和 Go 控制台。
Docker Compose 使用同级已更新的 `WebAI2API` 源码，不再构建未含补丁的上游旧版本。
原有 SQLite 中增量创建 `answer_images` 表，不改变现有状态路径或数据盘挂载。
升级与重启前必须安排维护窗口并备份，运行中任务不能靠覆盖源码完成热升级。
本地离线测试不等于服务器已启用视觉模型，更不等于网页上传已通过真实账号验证。
