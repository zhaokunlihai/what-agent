"""v67.1 回答排版测试：默认「总结放最后」，可用 DSAGENT_ANSWER_STYLE 切回「结论先行」。

背景（用户反馈）：v67 提速项默认"结论先行"，模型回答开头就是一句总结；
用户希望**先展开细节、最后给总结**，且这个行为要能配置。

用法：python tests/test_answer_style.py
"""

from __future__ import annotations

import importlib
import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from what.config import Config  # noqa: E402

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


def fresh_prompt(env_value: str | None):
    """按环境变量重新加载 prompt 模块（避免静态缓存/环境残留）。"""
    if env_value is None:
        os.environ.pop("DSAGENT_ANSWER_STYLE", None)
    else:
        os.environ["DSAGENT_ANSWER_STYLE"] = env_value
    import what.speed as speed_mod

    speed_mod.reset_caches()
    import what.prompt as prompt_mod

    importlib.reload(prompt_mod)
    return prompt_mod


def main() -> int:
    print("=" * 60)
    print("回答排版：默认总结放最后 + 可配置")
    print("=" * 60)
    cfg = Config(workspace=ROOT, api_key="x")

    print("\n== 1. 默认行为（不设环境变量）==")
    prompt = fresh_prompt(None)
    check("默认风格 = summary_last", prompt.answer_style() == "summary_last",
          prompt.answer_style())
    prefix = prompt.static_prefix()
    check("静态前缀含「总结放最后」规则", "最后单独用「总结」段落收尾" in prefix)
    check("静态前缀明确禁止开头写总结",
          "不要一上来就写" in prefix and "一律放在回答" in prefix and "末尾" in prefix)
    check("默认不含「结论先行」规则", "先给结论 / 一句话总结" not in prefix)

    full = prompt.build_system_prompt(cfg, env_snapshot="X", memory="", skill_catalog="",
                                      todos=[])
    check("整串 prompt 也带排版规则", "回答排版（默认：总结放最后）" in full)
    check("prompt 里不再要求「对话里只给结论」", "对话里只给结论" not in full)

    print("\n== 2. 切回结论先行（DSAGENT_ANSWER_STYLE=conclusion_first）==")
    prompt2 = fresh_prompt("conclusion_first")
    check("风格=conclusion_first", prompt2.answer_style() == "conclusion_first",
          prompt2.answer_style())
    prefix2 = prompt2.static_prefix()
    check("静态前缀含「先给结论」规则", "先给结论 / 一句话总结" in prefix2)
    check("结论先行模式不含「总结放最后」规则", "最后单独用「总结」段落收尾" not in prefix2)

    print("\n== 3. 非法值/大小写/空格容错 ==")
    for raw in ("conclusion_first ", " CONCLUSION_FIRST", "summary_last"):
        prompt3 = fresh_prompt(raw)
        check(f"「{raw}」被正确解析", prompt3.answer_style() == raw.strip().lower().replace(" ", ""),
              prompt3.answer_style())
    prompt4 = fresh_prompt("乱写的值")
    check("非法值回退默认 summary_last", prompt4.answer_style() == "summary_last",
          prompt4.answer_style())
    check("非法值仍是总结放最后", "最后单独用「总结」段落收尾" in prompt4.static_prefix())

    print("\n== 4. 前缀稳定性 / 缓存按风格隔离 ==")
    prompt5 = fresh_prompt(None)
    a1 = prompt5.static_prefix()
    b1 = prompt5.static_prefix(style="conclusion_first")
    check("显式 style 参数生效", "先给结论 / 一句话总结" in b1)
    check("默认 style 与显式 conclusion_first 前缀不同", a1 != b1)
    check("同风格重复构建字节一致", prompt5.static_prefix() == a1)

    import what.speed as speed_mod

    speed_mod.reset_caches()
    p_sl, _ = prompt5.build_prompt_parts(cfg, env_snapshot="snap1")
    os.environ["DSAGENT_ANSWER_STYLE"] = "conclusion_first"
    p_cf, _ = prompt5.build_prompt_parts(cfg, env_snapshot="snap1")
    check("切换风格不会被旧缓存串味", p_sl != p_cf and "先给结论 / 一句话总结" in p_cf)
    stats = speed_mod.prompt_cache_stats()
    check("prompt 缓存 miss 计数 ≥2（不同风格各算一次）", stats["misses"] >= 2, str(stats))

    print("\n== 5. 静态前缀仍可被 vLLM 复用（与快照无关）==")
    os.environ.pop("DSAGENT_ANSWER_STYLE", None)
    prompt6 = fresh_prompt(None)
    speed_mod.reset_caches()
    s1, d1 = prompt6.build_prompt_parts(cfg, env_snapshot="快照A")
    s2, d2 = prompt6.build_prompt_parts(cfg, env_snapshot="快照B")
    check("不同快照静态前缀一致", s1 == s2)
    check("不同快照动态尾部不同", d1 != d2)

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
