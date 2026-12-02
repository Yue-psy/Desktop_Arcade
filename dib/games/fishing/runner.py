"""钓鱼玩法的 60fps 线程：驱动水带重绘、轮询鼠标、把状态搬给 Tk 工具条。

结构照抄 :mod:`dib.runner`（台球）—— 独立成一个新文件，**不改原 runner.py**，
因为台球那份与 ``BilliardsMotion`` 强耦合，硬抽接口只会弄坏已经能跑的台球。

与台球的差异只有两点：

* 没有 ``show_request`` 的 journal 参数：钓鱼不隐藏图标列表，所以不需要往 journal 里
  写 ``hidden_listview``；
* 发布给 Tk 的是字典快照（``view``），不是台球的不可变 ``Table.snapshot``。
"""
from __future__ import annotations

import threading
import time
from collections import deque

import win32gui

from ... import config
from ...diag import log as diag_log
from ...display import dpi_context

FRAME_SECONDS = 1 / 60


class FishingRunner:
    """拥有水带窗口的重绘循环与输入轮询。"""

    def __init__(self, overlay):
        self.overlay = overlay
        self.prepared = threading.Event()
        self.shown = threading.Event()
        self.stopping = threading.Event()
        self.error = None
        self.show_requested = False
        self.lock = threading.Lock()
        self.latest = None
        self.events = deque()
        self.thread = threading.Thread(target=self._run, name=f'{config.INTERNAL_NAME}Fishing', daemon=True)

    def start(self):
        self.thread.start()

    def stop(self):
        """尽力停掉动画线程；停不下来只记日志，**绝不把退出流程卡死**。

        钓鱼是 ``overlay_only`` 会话：整局一个坐标都没写过，所以「线程还在跑」
        不会让桌面变脏。反过来，为它抛异常会把 ``close()`` 顶回去，玩家就退不出去
        （架构文档 7.6 的 P2）。线程本身是 daemon，进程结束时会一起走。
        """
        self.stopping.set()
        self.thread.join(5)
        if self.thread.is_alive():
            diag_log('fishing runner did not stop within 5s; continuing shutdown anyway')

    def request_show(self):
        self.show_requested = True

    def publish_snapshot(self, view):
        """普通帧只保留最新一份，状态切换 / 钓到 / 结束时额外留一份，避免工具条丢事件。"""
        with self.lock:
            previous = self.latest
            self.latest = view
            if (previous is None
                    or previous['state'] != view['state']
                    or previous['basket'] != view['basket']
                    or previous['finished'] != view['finished']):
                self.events.append(view)

    def take_snapshots(self):
        with self.lock:
            batch = list(self.events)
            self.events.clear()
            if self.latest is not None and (not batch or batch[-1] is not self.latest):
                batch.append(self.latest)
            return batch

    def _run(self):
        with dpi_context(-4):
            self._run_with_dpi()

    def _run_with_dpi(self):
        try:
            self.overlay.prepare()
            self.publish_snapshot(self.overlay.snapshot(time.perf_counter()))
            self.prepared.set()
            last = time.perf_counter()
            while not self.stopping.is_set():
                now = time.perf_counter()
                if self.show_requested and not self.shown.is_set():
                    if self.overlay.show() is not False:
                        self.shown.set()
                        last = now
                if self.shown.is_set():
                    self.overlay.draw(now, min(0.05, now - last))
                    self.publish_snapshot(self.overlay.snapshot(now))
                last = now
                win32gui.PumpWaitingMessages()
                self.stopping.wait(max(0.001, FRAME_SECONDS - (time.perf_counter() - now)))
        except Exception as exc:  # 交给 Tk 线程统一处置（弹中文提示 + 还原）
            self.error = exc
            diag_log(f'fishing runner failed: {type(exc).__name__}: {exc}')
        finally:
            try:
                self.overlay.close()
            except Exception as exc:  # noqa: BLE001
                if self.error is None:
                    self.error = exc
