"""思考模式开关测试（假客户端，不联网）。

用法：python tests/test_thinking.py
"""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import tempfile
from types import SimpleNamespace as NS

import httpx
import openai

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from what import llm as llm_mod  # noqa: E402
from what.config import Config, load_config  # noqa: E402
from what.llm import LLM  # noqa: E402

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


def chunk(content=None, finish=None, reasoning=None):
    delta = NS(content=content, reasoning_content=reasoning, tool_calls=None, model_extra=None)
    return NS(usage=None, choices=[NS(delta=delta, finish_reason=finish)])


class FakeCompletions:
    def __init__(self, steps=None, response=None):
        self.steps = list(steps or [])
        self.response = response
        self.kwargs: list[dict] = []

    def create(self, **kwargs):
        self.kwargs.append(kwargs)
        if kwargs.get("stream") is False:
            return self.response
        step = self.steps.pop(0)
        if isinstance(step, Exception):
            raise step
        return iter(step)


def make_llm(cfg, steps=None, response=None):
    llm = LLM(cfg)
    llm.client = NS(chat=NS(completions=FakeCompletions(steps, response)))
    return llm


def env_config(env: dict) -> Config:
    full = dict(os.environ)
    full.update(env)
    full["DEEPSEEK_API_KEY"] = "test-key"
    # 测试隔离：项目根 .env 可能被用户按预设写入 DSAGENT_ENABLE_THINKING=0/1；
    # load_dotenv_file 只补"环境里没有的 key"，所以这里显式占位，避免被 .env 污染。
    if "DSAGENT_ENABLE_THINKING" not in env:
        full["DSAGENT_ENABLE_THINKING"] = ""
    code = (
        "import sys, json; sys.path.insert(0, r'%s');"
        "from what.config import load_config;"
        "c=load_config(workspace=r'%s');"
        "print(json.dumps({'thinking': c.enable_thinking, 'extra': c.extra_body}))"
        % (ROOT, tempfile.gettempdir())
    )
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                          encoding="utf-8", errors="replace",
                          env=full, timeout=60)
    if proc.returncode != 0:
        return None
    data = json.loads(proc.stdout.strip().splitlines()[-1])
    return data


def main() -> int:
    real_sleep = llm_mod.time.sleep
    llm_mod.time.sleep = lambda seconds: None

    print("\n== 1. 配置解析 ==")
    off = env_config({"DSAGENT_ENABLE_THINKING": "0"})
    check("DSAGENT_ENABLE_THINKING=0 → 关闭", off and off["thinking"] is False, str(off))
    on = env_config({"DSAGENT_ENABLE_THINKING": "1"})
    check("DSAGENT_ENABLE_THINKING=1 → 开启", on and on["thinking"] is True, str(on))
    default = env_config({})
    check("不填 → 服务端默认（None）", default and default["thinking"] is None, str(default))

    extra = env_config({
        "DSAGENT_EXTRA_BODY": '{"chat_template_kwargs": {"enable_thinking": false}, "top_k": 5}'
    })
    check("EXTRA_BODY 解析", extra and extra["extra"].get("top_k") == 5
          and extra["extra"]["chat_template_kwargs"]["enable_thinking"] is False, str(extra))

    bad = env_config({"DSAGENT_EXTRA_BODY": "{坏 JSON"})
    check("EXTRA_BODY 写坏不崩溃", bad is not None, str(bad))

    print("\n== 2. 请求参数注入 ==")
    cfg = Config(api_key="x", base_url="http://example/v1", model="qwen-test",
                 enable_thinking=False)
    llm = make_llm(cfg, [[chunk(content="hi", finish="stop")]])
    list(llm.stream([{"role": "user", "content": "hi"}], None))
    sent = llm.client.chat.completions.kwargs[-1]
    check("推理关闭时带 chat_template_kwargs",
          sent.get("extra_body", {}).get("chat_template_kwargs", {}).get("enable_thinking") is False,
          str(sent.get("extra_body")))
    check("其他参数不受影响", sent["model"] == "qwen-test" and sent["stream"] is True)

    cfg2 = Config(api_key="x", base_url="http://example/v1", model="qwen-test",
                  enable_thinking=None)
    llm2 = make_llm(cfg2, [[chunk(content="hi", finish="stop")]])
    list(llm2.stream([{"role": "user", "content": "hi"}], None))
    check("不干预时不发思考参数",
          "chat_template_kwargs" not in llm2.client.chat.completions.kwargs[-1],
          str(sorted(llm2.client.chat.completions.kwargs[-1].keys())))

    cfg3 = Config(api_key="x", base_url="http://example/v1", model="qwen-test",
                  enable_thinking=False, extra_body={"top_k": 7})
    llm3 = make_llm(cfg3, [[chunk(content="hi", finish="stop")]])
    list(llm3.stream([{"role": "user", "content": "hi"}], None))
    sent3 = llm3.client.chat.completions.kwargs[-1]
    extra3 = sent3.get("extra_body", {})
    check("额外请求体合并",
          extra3.get("top_k") == 7
          and extra3.get("chat_template_kwargs", {}).get("enable_thinking") is False,
          str(extra3))

    print("\n== 3. complete 摘要调用也带参数 ==")
    response = NS(choices=[NS(message=NS(content="摘要", reasoning_content=None))])
    llm4 = make_llm(cfg, response=response)
    llm4.complete([{"role": "user", "content": "摘要"}])
    sent4 = llm4.client.chat.completions.kwargs[-1]
    check("complete 带 extra_body",
          sent4.get("extra_body", {}).get("chat_template_kwargs", {}).get("enable_thinking") is False,
          str(sent4.get("extra_body")))

    print("\n== 4. 服务端不支持时自动降级 ==")
    request = httpx.Request("POST", "http://example/v1")
    error = openai.BadRequestError(
        "Unrecognized request argument supplied: chat_template_kwargs",
        response=httpx.Response(400, request=request), body=None,
    )
    llm5 = make_llm(cfg, [error, [chunk(content="降级成功", finish="stop")]])
    events = list(llm5.stream([{"role": "user", "content": "hi"}], None))
    check("提示已去掉参数", any("已去掉该参数" in e.get("message", "")
                              for e in events if e["type"] == "retry"),
          str([e for e in events if e["type"] == "retry"]))
    check("降级后成功", events[-1]["content"] == "降级成功")
    check("第二次不再带思考参数",
          "chat_template_kwargs" not in llm5.client.chat.completions.kwargs[-1],
          str(sorted(llm5.client.chat.completions.kwargs[-1].keys())))

    print("\n== 5. CLI 参数与显示 ==")
    from what.__main__ import build_parser

    args = build_parser().parse_args(["--no-thinking"])
    check("--no-thinking 可解析", args.no_thinking is True and args.thinking is False)
    args2 = build_parser().parse_args(["--thinking"])
    check("--thinking 可解析", args2.thinking is True)

    llm_mod.time.sleep = real_sleep
    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
