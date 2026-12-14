"""v68 工具子进程治理（借鉴 desktop-cc-gui / dsh-ccgui 的进程治理思路）。

问题：`run_shell` 已经会 kill_tree（超时/停止），但如果 **agent 进程本身被强杀**
（关控制台、任务管理器结束、崩溃），工具起的子进程（npm/pytest/长命令）会变孤儿，
占端口、占 CPU、下次启动还抢文件锁。

做法（参考项目同款）：
1. **登记表**：所有工具启动的子进程登记到本模块；退出时统一收尾；
2. **Windows Job Object**：`KILL_ON_JOB_CLOSE` —— agent 进程即使被强杀，句柄关闭时
   系统会连带结束 Job 里的子进程（不依赖 atexit 是否执行）；
3. `kill_all()`：正常退出/测试/自检时主动清理。

环境变量：``DSAGENT_NO_PROCESS_GUARD=1`` 关闭登记与 Job（默认开）。
"""

from __future__ import annotations

import atexit
import os
import subprocess
import threading
from typing import Any

_LOCK = threading.RLock()
_PROCS: dict[int, subprocess.Popen] = {}
_JOB_HANDLE = 0
_JOB_TRIED = False

_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
_JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9


def enabled() -> bool:
    return (os.getenv("DSAGENT_NO_PROCESS_GUARD") or "").strip().lower() not in (
        "1", "true", "yes", "on",
    )


def _create_job() -> int:
    """创建 kill-on-close 的 Job Object；失败返回 0（不影响主流程）。"""
    if os.name != "nt":
        return 0
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

        class IO_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("ReadOperationCount", ctypes.c_uint64),
                ("WriteOperationCount", ctypes.c_uint64),
                ("OtherOperationCount", ctypes.c_uint64),
                ("ReadTransferCount", ctypes.c_uint64),
                ("WriteTransferCount", ctypes.c_uint64),
                ("OtherTransferCount", ctypes.c_uint64),
            ]

        class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", wintypes.LARGE_INTEGER),
                ("PerJobUserTimeLimit", wintypes.LARGE_INTEGER),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
                ("IoInfo", IO_COUNTERS),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
        kernel32.CreateJobObjectW.restype = ctypes.c_void_p
        kernel32.SetInformationJobObject.argtypes = [
            ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32,
        ]
        kernel32.SetInformationJobObject.restype = ctypes.c_bool
        kernel32.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        kernel32.AssignProcessToJobObject.restype = ctypes.c_bool

        job = kernel32.CreateJobObjectW(None, None)
        if not job:
            return 0
        info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        info.BasicLimitInformation.LimitFlags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not kernel32.SetInformationJobObject(
            job, _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION, ctypes.byref(info),
            ctypes.sizeof(info),
        ):
            kernel32.CloseHandle(job)
            return 0
        return int(job)
    except Exception:  # noqa: BLE001 - 尽力而为的保险丝
        return 0


def _job() -> int:
    global _JOB_HANDLE, _JOB_TRIED
    with _LOCK:
        if _JOB_HANDLE or _JOB_TRIED:
            return _JOB_HANDLE
        _JOB_TRIED = True
        _JOB_HANDLE = _create_job()
        return _JOB_HANDLE


def _assign_job(proc: subprocess.Popen) -> bool:
    if os.name != "nt" or proc is None:
        return False
    job = _job()
    if not job:
        return False
    try:
        import ctypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        kernel32.AssignProcessToJobObject.restype = ctypes.c_bool
        return bool(kernel32.AssignProcessToJobObject(job, ctypes.c_void_p(int(proc._handle))))  # noqa: SLF001
    except Exception:  # noqa: BLE001
        return False


def register(proc: subprocess.Popen | None) -> None:
    """登记一个工具子进程（并尽量放进 kill-on-close Job）。"""
    if proc is None or not enabled():
        return
    with _LOCK:
        pid = int(getattr(proc, "pid", 0) or 0)
        if not pid:
            return
        _PROCS[pid] = proc
    _assign_job(proc)


def unregister(proc: subprocess.Popen | None) -> None:
    if proc is None:
        return
    pid = int(getattr(proc, "pid", 0) or 0)
    with _LOCK:
        _PROCS.pop(pid, None)


def active_count() -> int:
    with _LOCK:
        return len(_PROCS)


def active_pids() -> list[int]:
    with _LOCK:
        return sorted(_PROCS)


def kill_all(timeout: float = 3.0) -> int:
    """终止全部已登记子进程，返回处理个数（幂等）。"""
    with _LOCK:
        procs = list(_PROCS.values())
        _PROCS.clear()
    killed = 0
    for proc in procs:
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=timeout)
                except subprocess.TimeoutExpired:
                    proc.kill()
        except Exception:  # noqa: BLE001
            pass
        killed += 1
    return killed


#: 进程退出（含异常）时兜底；Windows Job Object 已覆盖"被强杀"的场景。
atexit.register(kill_all)


def job_handle() -> int:
    """测试/自检用：当前 Job Object 句柄（0=未创建/非 Windows/已关闭）。"""
    return _job()


def reset_for_tests() -> None:
    """测试用：清空登记表与 Job 尝试标记（不关闭已创建句柄）。"""
    global _JOB_TRIED
    with _LOCK:
        _PROCS.clear()
        _JOB_TRIED = False
