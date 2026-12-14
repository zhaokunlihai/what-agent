"""v69 测试：对外服务接口（给千问 PAW 等外部 agent 直接调用）。

覆盖：
- Bearer 鉴权（有 key 必须带、无 key 仅本机、错误 key 401）；
- /api/service/health、capabilities（能力/工具清单）；
- /api/service/chat 同步问答（打桩 run_agent_sync，不花模型 token）；
- /api/service/run + /api/service/task/<id> 异步任务（假 runner）；
- OpenAI 兼容 /v1/models、/v1/chat/completions（普通 + 流式）；
- 断点续跑/并行任务 API 路由存在。

用法：python tests/test_service_api_v69.py
"""

from __future__ import annotations

import json
import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from starlette.testclient import TestClient  # noqa: E402

from what import service_api, webapp  # noqa: E402

PASS = 0
FAIL = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {name} {detail}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name} {detail}")


FAKE_ANSWER = "这是 dsagent 的答案：已读取 3 个文件并汇总。"


def fake_run_agent_sync(cfg, message, **kwargs):
    return {
        "answer": FAKE_ANSWER,
        "session_id": "svc-session-001",
        "stats": {"steps": 2, "tool_calls": 1, "end_reason": "completed"},
        "elapsed": 0.1,
    }


class FakeRunner:
    def __init__(self) -> None:
        self.started: list[str] = []

    def start(self, cfg, instruction, *, title="", llm_factory=None):
        self.started.append(instruction)
        return "task-abc123"

    def get(self, task_id):
        if task_id != "task-abc123":
            return None
        return {"id": task_id, "status": "completed", "result": "异步任务完成",
                "title": self.started[0] if self.started else ""}


def main() -> int:
    env_backup = {key: os.environ.get(key) for key in
                  ("DSAGENT_SERVICE_KEY", "DSAGENT_SERVICE_DISABLED",
                   "DSAGENT_SERVICE_REQUIRE_KEY", "DSAGENT_TASK_MODE")}
    for key in ("DSAGENT_SERVICE_KEY", "DSAGENT_SERVICE_REQUIRE_KEY",
                "DSAGENT_SERVICE_DISABLED"):
        os.environ.pop(key, None)
    client = TestClient(webapp.app)
    try:
        print("\n== 1. 鉴权（默认不需要） ==")
        headers = {}
        r = client.get("/api/service/capabilities")
        check("默认无需鉴权即可调用", r.status_code == 200, str(r.status_code))
        r = client.get("/api/service/health")
        check("health 200", r.status_code == 200 and r.json()["ok"] is True)
        os.environ["DSAGENT_SERVICE_KEY"] = "svc-key-123"
        os.environ["DSAGENT_SERVICE_REQUIRE_KEY"] = "1"
        r = client.get("/api/service/capabilities")
        check("显式开启 REQUIRE_KEY 后无 Bearer → 401", r.status_code == 401)
        r = client.get("/api/service/capabilities",
                       headers={"Authorization": "Bearer wrong"})
        check("错误 Bearer → 401", r.status_code == 401)
        auth_headers = {"Authorization": "Bearer svc-key-123"}
        r = client.get("/api/service/capabilities", headers=auth_headers)
        check("正确 Bearer → 200", r.status_code == 200)
        os.environ["DSAGENT_SERVICE_DISABLED"] = "1"
        r = client.get("/api/service/capabilities", headers=auth_headers)
        check("关闭总开关 → 401", r.status_code == 401)
        os.environ.pop("DSAGENT_SERVICE_DISABLED", None)
        os.environ.pop("DSAGENT_SERVICE_KEY", None)
        os.environ.pop("DSAGENT_SERVICE_REQUIRE_KEY", None)

        print("\n== 2. capabilities ==")
        r = client.get("/api/service/capabilities", headers=headers)
        caps = r.json()
        check("capabilities 返回能力清单",
              r.status_code == 200 and caps["service"] == "dsagent"
              and "chat" in caps["features"] and len(caps["tools"]) > 10,
              str(len(caps.get("tools", []))))
        check("capabilities 不泄露密钥",
              "api_key" not in json.dumps(caps).lower() and "sk-" not in json.dumps(caps))

        print("\n== 3. /api/service/chat 同步问答（打桩） ==")
        original = service_api.run_agent_sync
        service_api.run_agent_sync = fake_run_agent_sync
        try:
            r = client.post("/api/service/chat", headers=headers,
                            json={"message": "读一下 a.txt 总结"})
            data = r.json()
            check("同步问答返回答案", r.status_code == 200 and data["ok"]
                  and data["answer"] == FAKE_ANSWER, str(data)[:100])
            check("带会话与统计", data["session_id"] == "svc-session-001"
                  and data["stats"]["steps"] == 2)
            r = client.post("/api/service/chat", headers=headers, json={})
            check("空消息 → 400", r.status_code == 400)
        finally:
            service_api.run_agent_sync = original

        print("\n== 4. 异步任务 run/task ==")
        real_get_runner = webapp.get_runner
        fake_runner = FakeRunner()
        webapp.get_runner = lambda: fake_runner
        try:
            r = client.post("/api/service/run", headers=headers,
                            json={"message": "后台慢慢跑", "title": "长任务"})
            data = r.json()
            check("异步任务返回 id", r.status_code == 200 and data["id"] == "task-abc123",
                  str(data)[:100])
            check("任务已派发", fake_runner.started == ["后台慢慢跑"])
            r = client.get("/api/service/task/task-abc123", headers=headers)
            check("可查任务状态", r.status_code == 200
                  and r.json()["task"]["status"] == "completed")
            r = client.get("/api/service/task/nope", headers=headers)
            check("不存在任务 → 404", r.status_code == 404)
        finally:
            webapp.get_runner = real_get_runner

        print("\n== 5. OpenAI 兼容接口 ==")
        original = service_api.run_agent_sync
        service_api.run_agent_sync = fake_run_agent_sync
        try:
            r = client.get("/v1/models", headers=headers)
            check("/v1/models 返回模型列表", r.status_code == 200
                  and r.json()["data"][0]["id"])
            r = client.post("/v1/chat/completions", headers=headers, json={
                "model": "dsagent", "stream": False,
                "messages": [{"role": "user", "content": "你好"}],
            })
            data = r.json()
            check("OpenAI 普通响应格式",
                  r.status_code == 200 and data["object"] == "chat.completion"
                  and data["choices"][0]["message"]["content"] == FAKE_ANSWER)
            r = client.post("/v1/chat/completions", headers=headers, json={
                "model": "dsagent", "stream": True,
                "messages": [{"role": "user", "content": "你好"}],
            })
            text = r.text
            check("OpenAI 流式响应（SSE）", r.status_code == 200
                  and "data: [DONE]" in text and "chat.completion.chunk" in text)
            r = client.post("/v1/chat/completions", headers=headers, json={
                "model": "m", "messages": []})
            check("OpenAI 空 messages → 400", r.status_code == 400)
        finally:
            service_api.run_agent_sync = original

        print("\n== 6. 新增路由函数存在 ==")
        for name in ("api_checkpoints", "api_checkpoint_delete", "api_task_cancel",
                     "api_service_health", "api_service_capabilities",
                     "api_service_chat", "api_service_run", "api_service_task",
                     "api_openai_models", "api_openai_chat"):
            check(f"路由函数 {name}", hasattr(webapp, name))
    finally:
        for key, value in env_backup.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
