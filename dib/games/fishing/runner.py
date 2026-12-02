"""钓鱼玩法的 30fps 线程：驱动水带重绘、轮询鼠标、把「图标该在哪」交给主线程。

结构照抄 :mod:`dib.runner`（台球）—— 独立成一个新文件，**不改原 runner.py**，
因为台球那份与 ``BilliardsMotion`` 强耦合，硬抽接口只会弄坏已经能跑的台球。

C 方案带来的两处关键差异：

1. **帧率 30fps**（不是台球的 60）。每帧要把全部图标位置写回 Shell，
   30fps × 48 个图标 = 1440 次/秒，已经比台球（45 球 × 60fps = 2700 次/秒）轻；
   再往上加只会让 Explorer 和显卡一起白烧。
2. **写坐标不在本线程做**。``ShellDesktop`` / ``LayoutSession`` 的 COM 对象是在
   Tk 主线程里创建的（STA），跨线程调用同一个接口指针是未定义行为。所以本线程只算，
   把最新一帧坐标放进单槽缓冲（``take_positions``），由主线程每 16ms 取走并调
   ``LayoutSession.place``。单槽 = 天然合并中间帧，主线程慢一点也只是掉帧，不会积压。
"""
from __future__ import annotations

import threading
import time
from collections import deque

import win32gui

from ... import config
from ...diag import log as diag_log
from ...display import dpi_context

FRAME_SECONDS = 1 / 30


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
        # 单槽：只保留「最新一帧要写的位置」，主线程取走即清空。
        self.pending_positions = None
        self.thread = threading.Thread(target=self._run, name=f'{config.INTERNAL_NAME}Fishing', daemon=True)

    def start(self):
        self.thread.start()

    def stop(self):
        """尽力停掉动画线程；停不下来只记日志，**绝不把退出流程卡死**。

        C 方案下本线程只算坐标、不写坐标，真正落盘在主线程的 ``place`` 里，
        所以「线程还在跑」不会让桌面变脏。线程本身是 daemon，进程结束时会一起走。
        反过来，为它抛异常会把 ``close()`` 顶回去，玩家就退不出去（架构文档 7.6 的 P2）。
        """
        self.stopping.set()
        self.thread.join(5)
        if self.thread.is_alive():
            diag_log('fishing runner did not stop within 5s; continuing shutdown anyway')

    def request_show(self):
        self.show_requested = True

    def take_positions(self):
        """取走最新一帧坐标（取走即清空，主线程据此调 ``LayoutSession.place``）。"""
        with self.lock:
            positions = self.pending_positions
            self.pending_positions = None
            return positions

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
                    positions = self.overlay.draw(now, min(0.05, now - last))
                    with self.lock:
                        # 合并：主线程没来得及取的上一帧直接丢掉，宁可掉帧不积压。
                        self.pending_positions = positions or None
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
