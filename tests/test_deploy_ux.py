"""部署期用户体验测试：配置缺失时不能甩 traceback，要给中文友好提示。

用法：python tests/test_deploy_ux.py
"""

from __future__ import annotations

import contextlib
import io
import os
import pathlib
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import what.config as config_mod  # noqa: E402
import what.webapp as webapp  # noqa: E402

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


def test_missing_key_message() -> None:
    print("\n== 1. 没有 API Key 时的报错文案 ==")
    saved_env = {k: os.environ.get(k) for k in ("DEEPSEEK_API_KEY", "OPENAI_API_KEY")}
    saved_loader = config_mod.load_dotenv_file
    try:
        config_mod.load_dotenv_file = lambda path: None
        for key in saved_env:
            os.environ.pop(key, None)
        try:
            config_mod.load_config(api_key="")
            check("缺 key 时抛出 SystemExit", False)
        except SystemExit as e:
            text = str(e)
            check("抛出 SystemExit", True)
            check("提示先跑 model 向导", "start-cli.cmd model" in text, text[:60])
            check("提示 EMPTY 用法", "EMPTY" in text)
            check("没有裸 traceback 文案", "Traceback" not in text)
    finally:
        config_mod.load_dotenv_file = saved_loader
        for key, value in saved_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def test_bom_env_file() -> None:
    print("\n== 2. 记事本保存的 .env（带 UTF-8 BOM）也能读 ==")
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="dsagent_bom_"))
    env_file = tmp / ".env"
    env_file.write_bytes(
        b"\xef\xbb\xbfDEEPSEEK_API_KEY=EMPTY\r\nDEEPSEEK_MODEL=Qwen3-27B\r\n"
    )
    saved = {k: os.environ.get(k) for k in ("DEEPSEEK_API_KEY", "DEEPSEEK_MODEL")}
    try:
        for key in saved:
            os.environ.pop(key, None)
        config_mod.load_dotenv_file(env_file)
        check("BOM 不影响第一个键", os.environ.get("DEEPSEEK_API_KEY") == "EMPTY",
              repr(os.environ.get("DEEPSEEK_API_KEY")))
        check("后续键正常", os.environ.get("DEEPSEEK_MODEL") == "Qwen3-27B")
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def test_webapp_graceful_exit() -> None:
    print("\n== 3. 网页控制台缺配置时返回 1 + 友好提示（不抛异常） ==")
    saved_loader = webapp.load_config
    saved_state = webapp.STATE
    try:
        def boom(*args, **kwargs):
            raise SystemExit("没有找到模型配置（API Key）。最快方式：运行 start-cli.cmd model")

        webapp.load_config = boom
        webapp.STATE = None
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = webapp.main()
        out = buf.getvalue()
        check("返回码为 1", code == 1, str(code))
        check("有中文友好标题", "网页控制台无法启动" in out, out[:80])
        check("给出下一步命令", "start-cli.cmd model" in out)
        check("没打印 Traceback", "Traceback" not in out)
    finally:
        webapp.load_config = saved_loader
        webapp.STATE = saved_state


def test_webapp_unexpected_error() -> None:
    print("\n== 4. 其他初始化异常也要友好处理 ==")
    saved_loader = webapp.load_config
    saved_state = webapp.STATE
    try:
        def boom(*args, **kwargs):
            raise RuntimeError("数据库连接失败")

        webapp.load_config = boom
        webapp.STATE = None
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = webapp.main()
        out = buf.getvalue()
        check("返回码为 1", code == 1, str(code))
        check("显示异常类型和消息", "RuntimeError" in out and "数据库连接失败" in out, out[:80])
        check("没打印 Traceback", "Traceback" not in out)
    finally:
        webapp.load_config = saved_loader
        webapp.STATE = saved_state


def main() -> int:
    test_missing_key_message()
    test_bom_env_file()
    test_webapp_graceful_exit()
    test_webapp_unexpected_error()
    print(f"\n结果: PASS={PASS}  FAIL={FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
