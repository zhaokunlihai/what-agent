"""模型接口异常测试：流式分片、重试、中断、错误翻译（假客户端，不联网）。

用法：python tests/test_llm_api.py
"""

from __future__ import annotations

import pathlib
import sys
from types import SimpleNamespace as NS

import httpx
import openai

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from what import llm as llm_mod  # noqa: E402
from what.config import Config  # noqa: E402
from what.llm import LLM, LLMStreamError, friendly_llm_error  # noqa: E402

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


def chunk(content=None, reasoning=None, tool_calls=None, finish=None, usage=None):
    delta = NS(content=content, reasoning_content=reasoning, tool_calls=tool_calls,
               model_extra=None)
    return NS(usage=usage, choices=[NS(delta=delta, finish_reason=finish)])


def tc(index, id=None, name=None, arguments=None):
    return NS(index=index, id=id, function=NS(name=name, arguments=arguments))


def make_error(cls, message="boom", status=500):
    request = httpx.Request("POST", "http://example/v1")
    if issubclass(cls, httpx.HTTPError):
        return cls(message, request=request)
    if cls is openai.APIConnectionError:
        return openai.APIConnectionError(message=message, request=request)
    response = httpx.Response(status, request=request)
    return cls(message, response=response, body=None)


class FakeCompletions:
    def __init__(self, steps, complete_response=None):
        self.steps = list(steps)
        self.complete_response = complete_response
        self.calls = 0
        self.kwargs: list[dict] = []

    def create(self, **kwargs):
        self.calls += 1
        self.kwargs.append(kwargs)
        if kwargs.get("stream") is False:
            return self.complete_response
        step = self.steps.pop(0)
        if isinstance(step, Exception):
            raise step
        return iter(step)


def make_llm(steps, complete_response=None):
    cfg = Config(api_key="test", base_url="http://example/v1", model="test-model")
    llm = LLM(cfg)
    llm.client = NS(chat=NS(completions=FakeCompletions(steps, complete_response)))
    return llm


def main() -> int:
    cfg = Config(api_key="test", base_url="http://example/v1", model="test-model")
    real_sleep = llm_mod.time.sleep
    llm_mod.time.sleep = lambda seconds: None  # 不让测试真的等

    print("\n== 1. 正常流：文本 + usage + finish_reason ==")
    usage = NS(prompt_tokens=12, completion_tokens=5, total_tokens=17)
    llm = make_llm([[
        chunk(content="你"),
        chunk(content="好"),
        chunk(finish="stop", usage=usage),
    ]])
    events = list(llm.stream([{"role": "user", "content": "hi"}], None))
    texts = [e["text"] for e in events if e["type"] == "text"]
    final = events[-1]
    check("文本分片重组", texts == ["你", "好"], str(texts))
    check("final 内容", final["content"] == "你好", final["content"])
    check("finish_reason", final["finish_reason"] == "stop")
    check("usage 记录", llm.last_usage.get("prompt_tokens") == 12, str(llm.last_usage))

    print("\n== 2. 工具调用分片重组 ==")
    llm = make_llm([[
        chunk(tool_calls=[tc(0, id="c1", name="read_", arguments='{"pa')]),
        chunk(tool_calls=[tc(0, name="file", arguments='th": "a.txt"}')]),
        chunk(tool_calls=[tc(1, id="c2", name="grep")]),
        chunk(tool_calls=[tc(1, arguments='{"pattern": "x"}')], finish="tool_calls"),
    ]])
    events = list(llm.stream([{"role": "user", "content": "hi"}], []))
    calls = events[-1]["tool_calls"]
    check("两个调用都在", len(calls) == 2, str(calls))
    check("name 分片拼回", calls[0]["name"] == "read_file" and calls[1]["name"] == "grep",
          str([c["name"] for c in calls]))
    check("arguments 分片拼回", calls[0]["arguments"] == '{"path": "a.txt"}', calls[0]["arguments"])

    print("\n== 3. thinking 内容 ==")
    llm = make_llm([[chunk(reasoning="想一下"), chunk(content="答案", finish="stop")]])
    events = list(llm.stream([{"role": "user", "content": "hi"}], None))
    check("thinking 事件", any(e["type"] == "thinking" and "想一下" in e["text"] for e in events))

    print("\n== 4. 异常形态不崩 ==")
    llm = make_llm([[chunk(content="完整"), chunk()]])
    final = list(llm.stream([{"role": "user", "content": "hi"}], None))[-1]
    check("缺 finish_reason 不崩", final["finish_reason"] == "", repr(final["finish_reason"]))

    llm = make_llm([[]])
    final = list(llm.stream([{"role": "user", "content": "hi"}], None))[-1]
    check("空流不崩", final["content"] == "")

    print("\n== 5. 429/5xx 自动重试 ==")
    llm = make_llm([
        make_error(openai.RateLimitError, status=429),
        [chunk(content="重试成功", finish="stop")],
    ])
    events = list(llm.stream([{"role": "user", "content": "hi"}], None))
    check("限流后重试", any(e["type"] == "retry" for e in events), str(events[0])[:80])
    check("重试后成功", events[-1]["content"] == "重试成功", events[-1]["content"])

    llm = make_llm([
        make_error(openai.InternalServerError, status=502),
        [chunk(content="ok", finish="stop")],
    ])
    final = list(llm.stream([{"role": "user", "content": "hi"}], None))[-1]
    check("5xx 后重试成功", final["content"] == "ok")

    print("\n== 6. 流式中断 ==")
    def gen_partial():
        yield chunk(content="半句")
        raise httpx.RemoteProtocolError("peer closed connection")

    llm = make_llm([gen_partial()])
    partial_error = None
    seen = []
    try:
        for event in llm.stream([{"role": "user", "content": "hi"}], None):
            seen.append(event)
    except LLMStreamError as exc:
        partial_error = exc
    check("已输出后中断 → LLMStreamError", partial_error is not None)
    check("标记为 partial", bool(partial_error and partial_error.partial))
    check("已输出内容没丢", any(e["type"] == "text" and "半句" in e["text"] for e in seen))

    llm = make_llm([
        make_error(httpx.RemoteProtocolError, status=500),
        [chunk(content="恢复", finish="stop")],
    ])
    final = list(llm.stream([{"role": "user", "content": "hi"}], None))[-1]
    check("未输出就中断 → 重试成功", final["content"] == "恢复", final["content"])

    llm = make_llm([make_error(httpx.ReadTimeout, status=500) for _ in range(5)])
    failed = None
    try:
        list(llm.stream([{"role": "user", "content": "hi"}], None))
    except LLMStreamError as exc:
        failed = exc
    check("连续中断 → 明确失败", failed is not None and not failed.partial,
          str(failed)[:60] if failed else "no error")

    print("\n== 7. stream_options 不支持时降级 ==")
    llm = make_llm([
        make_error(openai.BadRequestError, "stream_options is not supported", 400),
        [chunk(content="降级成功", finish="stop")],
    ])
    events = list(llm.stream([{"role": "user", "content": "hi"}], None))
    check("提示降级", any("stream_options" in e.get("message", "") for e in events if e["type"] == "retry"))
    check("降级后成功", events[-1]["content"] == "降级成功")
    check("第二次请求不带 stream_options",
          "stream_options" not in llm.client.chat.completions.kwargs[-1],
          str(sorted(llm.client.chat.completions.kwargs[-1].keys())))

    print("\n== 8. complete 空内容回退思考 ==")
    llm = make_llm(
        [],
        complete_response=NS(choices=[NS(message=NS(content="", reasoning_content="思考内容"))]),
    )
    result = llm.complete([{"role": "user", "content": "摘要"}])
    check("空 content 回退 reasoning", result == "思考内容", result)

    print("\n== 9. 错误翻译 ==")
    cases = [
        (make_error(openai.APIConnectionError, status=500, message="conn"), "连不上模型服务"),
        (openai.APITimeoutError(request=httpx.Request("POST", "http://x")), "超时"),
        (make_error(openai.AuthenticationError, status=401), "鉴权失败"),
        (make_error(openai.NotFoundError, status=404), "模型名不对"),
        (make_error(openai.RateLimitError, status=429), "限流"),
        (make_error(openai.InternalServerError, status=500), "内部错误"),
        (LLMStreamError("断流", partial=True), "网关提前关闭"),
        (make_error(openai.BadRequestError, "Invalid control character at line 1", 400),
         "工具参数不合法"),
        (make_error(openai.BadRequestError,
                    "must be followed by tool messages responding to each 'tool_call_id'", 400),
         "未完成的工具调用"),
    ]
    for exc, expected in cases:
        text = friendly_llm_error(exc, cfg)
        check(f"{type(exc).__name__} 翻译含「{expected}」", expected in text, text[:60])

    llm_mod.time.sleep = real_sleep
    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
