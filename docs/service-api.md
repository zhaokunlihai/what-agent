# dsagent 对外服务 API（v69）

> 目标：让**千问 PAW 等外部智能体直接调用 dsagent**。默认**不需要鉴权**。
> 服务地址：`http://<本机IP>:8777`（当前 Web 控制台端口，见 `.env` 的 `DSAGENT_WEB_PORT`）。

## 一、最简接入（推荐 PAW 用 HTTP 工具 / 自定义 API）

### 1) 同步问答：问题 → 最终答案

```http
POST /api/service/chat
Content-Type: application/json

{"message": "读一下工作区的 README.md，用 3 条要点总结"}
```

响应：

```json
{"ok": true, "answer": "……", "session_id": "20261214-...", "stats": {...}, "elapsed": 3.2}
```

- `session_id` 可选：请求里带上它可继续同一会话；
- `timeout` 可选（秒，默认 `DSAGENT_SERVICE_TIMEOUT=300`）；
- 每次调用独立 Agent，不占 Web 聊天上下文。

### 2) 能力发现（PAW 先问“你会什么”）

```http
GET /api/service/capabilities
```

返回：`service/version/model/features/tools[]/limits/endpoints/auth`（不含密钥）。

### 3) 异步长任务（不阻塞 PAW）

```http
POST /api/service/run
{"message": "把 output 下所有 csv 合并成一张表并生成报告"}
→ {"ok": true, "id": "task-xxxxxxxxxx", "status": "/api/service/task/task-xxxxxxxxxx"}

GET /api/service/task/task-xxxxxxxxxx
→ {"ok": true, "task": {"status": "running|completed|failed", "result": "...", "steps": ..., "session_id": "..."}}
```

## 二、OpenAI 兼容接入（把 dsagent 当“模型”用）

任何 OpenAI SDK / 支持 OpenAI 协议的 agent 都可直接接：

```
base_url = http://<本机IP>:8777/v1
api_key  = 任意字符串（默认不校验；开启加固后填 DSAGENT_SERVICE_KEY）
model    = deepseek-flash（或 .env 里当前模型名）
```

- `POST /v1/chat/completions`：`stream=false` 返回标准 `chat.completion`；`stream=true` 返回 SSE 增量；
- `GET /v1/models`：返回当前模型列表；
- 注意：工具调用/多步 agent 过程在 dsagent 内部完成，返回给外部的是**最终回答**（不是逐 token 暴露内部工具协议）。

curl 示例：

```bash
curl -s http://127.0.0.1:8777/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{"model":"deepseek-flash","stream":false,
       "messages":[{"role":"user","content":"只回复两个字：你好"}]}'
```

## 三、断点续跑 & 并行任务（供编排方使用）

| 用途 | 接口 |
|---|---|
| 列出未完成任务断点 | `GET /api/checkpoints` |
| 从断点继续（走正常聊天流） | `POST /api/tab/chat` `{"mode":"resume","id":"<session_id>"}` |
| 删除断点 | `POST /api/checkpoint/delete` `{"id":"<session_id>"}` |
| 启动并行任务 | `POST /api/task/start` `{"instruction":"...","title":"..."}` |
| 并行任务列表 | `GET /api/task/list` |
| 取消并行任务 | `POST /api/task/cancel` `{"id":"task-..."}` |

## 四、鉴权（可选，默认关闭）

- 默认：**不需要鉴权**，内网谁都能调；
- 加固：`.env` 里设 `DSAGENT_SERVICE_REQUIRE_KEY=1` + `DSAGENT_SERVICE_KEY=xxx`，
  远程请求带 `Authorization: Bearer xxx`；
- 彻底关闭：`DSAGENT_SERVICE_DISABLED=1`。

## 五、PAW 侧配置建议

1. **工具型接法**：把 `POST /api/service/chat` 注册成一个 HTTP 工具，参数 `message`；
2. **长任务接法**：先 `POST /api/service/run` 拿 id，再轮询 `/api/service/task/<id>`（建议 2~5 秒）；
3. **模型型接法**：如果 PAW 支持自定义 OpenAI 兼容端点，直接填 `base_url=http://<IP>:8777/v1`；
4. 单机内网部署时把 `DSAGENT_WEB_HOST=0.0.0.0`（已经是），保证 PAW 所在机器能访问 8777 端口。

## 六、限制说明

- 同步接口默认 300s 超时（可调 `DSAGENT_SERVICE_TIMEOUT`），长任务请用异步接口；
- 每个服务请求默认新会话（可传 `session_id` 复用），不会干扰 Web 控制台里正在聊的会话；
- 不暴露内部工具协议/密钥；`capabilities` 只给工具名与能力。
