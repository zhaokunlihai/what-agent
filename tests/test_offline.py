"""内网离线模式测试：模型地址白名单校验。

用法：python tests/test_offline.py
"""

from __future__ import annotations

import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from what.config import check_offline_endpoint, load_config  # noqa: E402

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


def allowed(url: str) -> bool:
    try:
        check_offline_endpoint(url)
        return True
    except SystemExit:
        return False


def main() -> int:
    print("\n== 1. 内网地址应放行 ==")
    for url in (
        "http://127.0.0.1:8000/v1",
        "http://localhost:11434/v1",
        "http://10.0.0.5:8000/v1",
        "http://172.16.3.4:8000/v1",
        "http://192.168.1.10:11434/v1",
        "http://gpu01:8000/v1",
        "http://model-server.local/v1",
        "http://llm.corp/v1",
    ):
        check(f"放行 {url}", allowed(url))

    print("\n== 2. 公网地址应拒绝 ==")
    for url in (
        "https://api.deepseek.com/v1",
        "https://api.openai.com/v1",
        "http://8.8.8.8/v1",
        "http://example.com/v1",
        "https://some-cloud.example.org/api",
    ):
        check(f"拒绝 {url}", not allowed(url))

    print("\n== 3. load_config 集成 ==")
    os.environ.pop("DSAGENT_OFFLINE", None)
    cfg_local = load_config(base_url="http://127.0.0.1:8000/v1", offline=True)
    check("离线模式下本机地址通过", cfg_local.offline is True and "127.0.0.1" in cfg_local.base_url)

    try:
        load_config(base_url="https://api.deepseek.com/v1", offline=True)
        check("离线模式下公网地址应报错", False)
    except SystemExit as e:
        check("离线模式下公网地址应报错", "公网" in str(e) or "内网" in str(e), str(e)[:50])

    os.environ["DSAGENT_OFFLINE"] = "1"
    try:
        cfg_env = load_config(base_url="http://192.168.0.9:8000/v1")
        check("环境变量 DSAGENT_OFFLINE 生效", cfg_env.offline is True)
        try:
            load_config(base_url="http://example.com/v1")
            check("环境变量离线模式下公网被拒", False)
        except SystemExit:
            check("环境变量离线模式下公网被拒", True)
    finally:
        os.environ.pop("DSAGENT_OFFLINE", None)

    print("\n== 4. 默认（非离线）不受影响 ==")
    cfg_online = load_config(base_url="https://api.deepseek.com/v1")
    check("默认模式允许公网地址", cfg_online.offline is False)

    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
