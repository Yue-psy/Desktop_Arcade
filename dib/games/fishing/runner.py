"""钓鱼的 60fps 动画线程：驱动分层窗口重绘、轮询鼠标、定期把帧耗时写进日志。

结构照抄 :mod:`dib.runner`（台球）：独立一个文件，不改原 ``runner.py``。

和 v2 的差别（也是这一版能 60fps 的原因）：

* v2 是 30fps 且每帧要把 48 个图标坐标交回主线程写 Shell，写坐标还有 0.4s 限速；
* v3 **一个坐标都不写** —— 图标层被藏起来、画面全由覆盖层合成，所以这里只负责
  「按时叫 ``overlay.draw``」和「把状态快照交给工具条」，没有任何跨线程的写操作。

帧耗时用 :meth:`FishingOverlay.perf` 取（最近 240 帧的 avg / p95 / max），
每 2 秒写一行 ``diag``，真机验收的「每帧耗时」就是从这里读的。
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
PERF_INTERVAL = 2.0


class FishingRunner:
    """拥有覆盖层重绘循环与状态快照的搬运。"""

    def __init__(self, overlay):
        self.overlay = overlay
        self.prepared = threading.Event()
        self.shown = threading.Event()
        self.stopping = threading.Event()
        self.error = None
        self.show_request = None
        self.lock = threading.Lock()
        self.latest = None
        self.events = deque()
        self.last_perf = 0.0
        self.thread = threading.Thread(target=self._run, name=f'{config.INTERNAL_NAME}Fishing',
                                       daemon=True)

    def start(self):
        self.thread.start()

    def stop(self):
        """尽力停掉动画线程；停不下来只记日志，绝不把退出流程卡死。

        本线程不动桌面图标（图标层被藏起来而已），所以「线程还在跑」不会让桌面变脏；
        为它抛异常反而会把 ``close()`` 顶回去，玩家就退不出去。
        """
        self.stopping.set()
        self.thread.join(5)
        if self.thread.is_alive():
            diag_log('fishing runner did not stop within 5s; continuing shutdown anyway')

    def request_show(self, snapshot, journal):
        self.show_request = (snapshot, journal)

    def publish_snapshot(self, view):
        """普通帧只留最新一份；状态切换 / 钓到 / 结束时额外留一份，避免工具条丢事件。"""
        with self.lock:
            previous = self.latest
            self.latest = view
            if (previous is None
                    or previous['state'] != view['state']
                    or previous['caught'] != view['caught']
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
                if self.show_request and not self.shown.is_set():
                    if self.overlay.show(*self.show_request) is not False:
                        self.shown.set()
                        last = now
                if self.shown.is_set():
                    self.overlay.draw(now, max(0.0, min(0.05, now - last)))
                    self.publish_snapshot(self.overlay.snapshot(now))
                    if now - self.last_perf >= PERF_INTERVAL:
                        self.last_perf = now
                        perf = self.overlay.perf()
                        if perf:
                            steps = ' '.join(f'{name}={value:.2f}'
                                             for name, value in sorted(perf.pop('steps').items()))
                            counters = ' '.join(f'{name}={value}'
                                                for name, value in sorted(perf.pop('counters').items()))
                            steps = f'{steps} | {counters}'
                            diag_log('fishing perf: frames={frames} avg={avg:.2f}ms '
                                     'p95={p95:.2f}ms max={max:.2f}ms slow={slow} state={state} '
                                     'first={first:.1f}ms steps[{steps}]'
                                     .format(steps=steps, **perf))
                last = now
                win32gui.PumpWaitingMessages()
                self.stopping.wait(max(0.001, FRAME_SECONDS - (time.perf_counter() - now)))
        except Exception as exc:      # 交给 Tk 线程统一处置（弹中文提示 + 还原）
            self.error = exc
            diag_log(f'fishing runner failed: {type(exc).__name__}: {exc}')
        finally:
            try:
                self.overlay.close()
            except Exception as exc:  # noqa: BLE001
                if self.error is None:
                    self.error = exc
