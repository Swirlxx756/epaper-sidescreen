"""Qt 后台任务的生命周期检查：代次（generation）+ C++ 对象存活。

线程池任务的结果回到界面线程时，页面可能已经被 ``deleteLater`` 释放。所有异步回调
都带一个从窗口取的代次；窗口销毁 / 关闭时 ``Lifecycle.invalidate()`` 递增代次，
回调先``stale(token)`` 再 ``is_alive(obj)``，两者都通过才碰 QWidget。
"""
from __future__ import annotations

import ctypes
import sys


def is_alive(obj) -> bool:
    """QObject 的 C++ 本体是否还在；普通 Python 对象返回 True。"""
    if obj is None:
        return False
    try:
        import shiboken6
    except Exception:  # noqa: BLE001 - 非 PySide6 环境
        return True
    try:
        return bool(shiboken6.isValid(obj))
    except TypeError:
        # 不是 shiboken 包装的对象
        return True
    except RuntimeError:
        # 已经被删掉的包装
        return False


def trim_working_set() -> bool:
    """让 Windows 把 Working Set 里已经没再使用的页换出去。

    关窗回托盘时，控件 / 图片 / 字体缓存释放后，堆里的空闲块仍算在本进程的 Working Set
    里（Windows 不会主动回收）。控件销毁、缓存清空、``gc.collect()`` 之后调用一次，
    WS 就能回落到接近托盘启动时的水平。只影响物理驻留，不改变提交量；失败静默。
    """
    if sys.platform != "win32":
        return False
    try:
        k32 = ctypes.windll.kernel32
        k32.SetProcessWorkingSetSize.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_size_t]
        k32.SetProcessWorkingSetSize.restype = ctypes.c_int
        if k32.SetProcessWorkingSetSize(ctypes.c_void_p(-1), ctypes.c_size_t(-1),
                                        ctypes.c_size_t(-1)):
            return True
    except Exception:  # noqa: BLE001 - 某些环境（沙箱 / 权限）不允许，退回 EmptyWorkingSet
        pass
    try:
        k32 = ctypes.windll.kernel32
        k32.GetCurrentProcess.restype = ctypes.c_void_p
        psapi = ctypes.windll.psapi
        psapi.EmptyWorkingSet.argtypes = [ctypes.c_void_p]
        psapi.EmptyWorkingSet.restype = ctypes.c_int
        return bool(psapi.EmptyWorkingSet(k32.GetCurrentProcess()))
    except Exception:  # noqa: BLE001
        return False


class Lifecycle:
    """一个窗口 / 页面一份：任务开始时取 token，销毁时 invalidate 作废全部在途结果。"""

    __slots__ = ("_generation", "_closed")

    def __init__(self) -> None:
        self._generation = 0
        self._closed = False

    @property
    def closed(self) -> bool:
        return self._closed

    def token(self) -> int:
        return self._generation

    def invalidate(self) -> None:
        self._closed = True
        self._generation += 1

    def stale(self, token: int) -> bool:
        return self._closed or token != self._generation
