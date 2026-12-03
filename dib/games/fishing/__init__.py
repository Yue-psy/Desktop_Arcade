"""钓鱼玩法 —— C 方案：把桌面图标搬进底部水带当鱼。

对外只有一个入口 ``main()``（注册表 ``entry='dib.games.fishing:main'``），
由启动器以 ``--game fishing`` 子进程方式拉起。

**红线在 C 方案换了，先读这条再读代码**：以前是「一个坐标都不写」，
现在是「**写了必须百分之百还原**」。具体：

* 图标真的会被搬进底部水带（``layout.plan_band`` 算格子，``stage`` 算动画），
  但**写坐标只有一条通道**：``LayoutSession.place()``，而且只在主线程
  （:meth:`FishingApp.flush_positions`）调用；
* ``restore()`` 只依据 journal 里的 ``snapshot['items']`` 逐字还原，不看 ``last``，
  所以无论这一局搬了多少次，退出时都能回到原位；
* 因此退出路径的顺序是硬约束：**先停写坐标的循环 → 再停动画线程 → 最后 restore**，
  且 ``restore()`` 必须在 ``root.destroy()`` 之前成功；``owned`` 为 True 时失败就
  拒绝退出（宁可退不出去，也不能把桌面留在水里）；
* 看门狗（``--watchdog``）从「可选的保险」升级成了**生命线**：进程被 ``taskkill /F``
  杀掉时，只有它能把图标搬回去；
* 自动排列 / 网格对齐开着时，**先交给 ``LayoutSession.begin()`` 去临时关掉**
  （`set_flags(ARRANGE_MASK, 0)` + 复查，退出时 `restore()` 原样写回，台球已验证）；
  **只有关不掉**（`ArrangeLocked`，被第三方桌面工具锁了视图标志）才降级成影子模式：
  这一局一个坐标都不写，鱼就是原地不动的那些图标。

生命周期严格照抄架构文档 7.2 节。
"""
from __future__ import annotations

import ctypes
import json
import os
import queue
import subprocess
import sys
import time
import traceback

import tkinter as tk
from tkinter import messagebox

import win32api
import win32con
import win32gui

from ... import config, diag
from ...display import dpi_context
from ...hotkeys import Hotkeys
from ...instance import acquire_instance, claim_instance_mutex
from ...panel import BG, CARD, FONT, MUTED, TEXT
from ...paths import runtime_directory
from ...shell import ArrangeLocked, LayoutSession, PendingRecovery, ShellDesktop
from .overlay import FishingOverlay, plan_water
from .runner import FishingRunner

# 与注册表里 fishing 卡片的 accent 一致（``dib/games/__init__.py`` 的 '#7cc6ff'），
# 让「卡片颜色 → 工具条颜色 → 水带高光」是同一个蓝，玩家一眼认出是同一款玩法。
ACCENT = '#7cc6ff'
POLL_MS = 50
# 主线程取坐标的节拍。16ms ≈ 62Hz：动画线程 30fps 产出，主线程按最新一帧落盘，
# 不会把 Tk 事件循环挤住。**注意它不等于写 Shell 的节拍** —— 真正落盘还要过
# ``IconWriteGate`` 那一道限速（见 ``ICON_WRITE_INTERVAL``），这里取快点是为了
# 状态一变（咬钩、钓中、按 Tab）能在 16ms 内就取到新坐标。
FLUSH_MS = 16
# 写坐标的**最短间隔**（秒）。为什么不能每帧都写，见 :class:`IconWriteGate`：
# Explorer 的桌面图标层会对连续的 ``SelectAndPositionItems`` 做重绘节流，写得太勤
# 屏幕就永远停在上一帧。实测「跟得上」的边界在 250~280ms 之间（随机器负载浮动），
# 0.4s 在边界上留了 40% 余量；再快的节拍换来的只是肉眼看不出的动画帧。
ICON_WRITE_INTERVAL = 0.4
TAB_HOTKEY_ID = 23091
# 面板最小宽度：收起引导后内容变窄，窗口跟着缩，标题会被 Windows 截成
# 「桌面游乐场…」。给个下限，让标题栏始终完整显示产品名 + 玩法名。
MIN_WIDTH = 300
START_TIMEOUT = 30.0
# 「怎么玩」的 5 条是用户定稿文案，**照抄不要改写**（改动要让产品确认）。
GUIDE_TITLE = '怎么玩'
GUIDE_LINES = (
    '1. 按住左键往后拖蓄力，松手抛竿。',
    '2. 钩子碰到图标影子，就会咬钩。',
    '3. 咬钩后按节奏点三下收线，漏一段即脱钩。',
    '4. 影子越稀有越难拉，得分也越高。',
    '5. 限时内钓满鱼篓，本局结束。',
)
# 收起状态下只留一句指针，不复述规则（复述就成了第二份会过期的文案）。
HINT_TIP = '点右上角「？」看怎么玩'


class IconWriteGate:
    """写桌面图标坐标的限速闸门：**写完一次，静默 ``interval`` 秒**。

    为什么非有这道闸门不可（2026-12 真机实测，本机 1920×1080 / 100% DPI）：

    ``IFolderView2.SelectAndPositionItems`` 每调用一次，Explorer 就会把桌面图标层的
    重绘往后推；**只要下一次调用来得够快，那次重绘就永远不会发生**。实测（一次性
    把 50 个图标搬进水带、不跑游戏、不建任何窗口，原位区采样像素变化 0 = 屏幕没动）：

    =========  ==========================
    写坐标节拍   洪泛期间屏幕是否跟着变
    =========  ==========================
    30 Hz      否（原位区变化 0）
    20 Hz      否
    15 Hz      否
    10 Hz      否
    5 Hz       否
    4~3.6 Hz   否（250ms）
    3.3 Hz     是（300ms）
    2 Hz       是
    =========  ==========================

    边界并不锐利：同一台机器上重复测量，250ms 稳定「冻」、280ms 开始「活」，
    所以真正的分界在 250~280ms 之间，且会随机器负载浮动。``ICON_WRITE_INTERVAL``
    取 0.4s（约 2.5Hz），比边界慢 40%，留够余量。

    这就是「图标搬了但屏幕上没动」那个发布阻断缺陷的根因 —— **与覆盖层无关**：
    不建任何覆盖窗口、只按 30fps 连写坐标同样会冻；一次性 ``move()`` 从来没坏过。
    代价是图标动画的视觉帧率被 Explorer 自己的重绘节流限制在每秒约 2.5 次；
    水面、浮标、挣扎圈走独立的分层窗口（``UpdateLayeredWindow`` 是即时的，
    不受这里影响），所以手感反馈依然在 30fps。
    """

    def __init__(self, interval=ICON_WRITE_INTERVAL):
        self.interval = float(interval)
        self.due = 0.0

    def ready(self, now):
        """现在允许写坐标吗？第一帧必须放行（开局落位要立刻发生）。"""
        return now >= self.due

    def wrote(self, now, count):
        """登记一次落盘：``count`` 是真正写下去的条目数，0 表示什么都没写。

        **只有真的写了才落闸**：这一条不能省 —— 局末图标全部归位时每一帧都「没有
        变化」，若照样落闸，下一次真正的移动会被白白推迟一个节拍。
        """
        if count:
            self.due = now + self.interval
            return True
        return False


def _write_log(name, text):
    """错误日志写到运行时目录；只保留最近一份，失败也不抛。"""
    try:
        text = text.encode('utf-8')[:diag.MAX_BYTES].decode('utf-8', errors='ignore')
        (runtime_directory() / name).write_text(text, encoding='utf-8')
    except OSError:
        pass


def describe_error(error):
    """把异常翻成玩家能看懂的中文，并补上「沙箱/远程会话」这类常见原因的说明。"""
    message = str(error).strip() or error.__class__.__name__
    if '暂时无法连接' in message or '拒绝访问' in message or '找不到 Windows 桌面' in message:
        message += ('\n\n这通常表示当前会话里没有可用的 Explorer 桌面：'
                    '远程桌面/服务会话/沙箱环境读不到桌面图标，请在正常的桌面会话里打开。')
    frames = traceback.extract_tb(error.__traceback__)
    frame = frames[-1] if frames else None
    if frame is not None:
        message += f'\n\n出错位置：{os.path.basename(frame.filename)}:{frame.lineno} in {frame.name}'
    return message


class TabKey:
    """全局 Tab 键 —— 「把桌面一秒还给你」。

    为什么不用 Tk 的 ``bind('<Tab>')``：玩的时候鼠标在水带上，焦点随时可能被别的
    窗口拿走，Tk 绑定会静默失效；而这条功能是 C 方案能被日常使用的前提，
    失效一次玩家就得退出重进。所以注册一个**无修饰键的全局热键**，
    它只在游戏进程活着的时候劫持 Tab，进程一退立刻恢复系统行为。
    """

    CLASS_NAME = f'{config.INTERNAL_NAME}FishingTabKey'

    def __init__(self):
        self.pending = queue.SimpleQueue()
        self.registered = False
        self.instance = win32api.GetModuleHandle(None)
        window_class = win32gui.WNDCLASS()
        window_class.hInstance = self.instance
        window_class.lpszClassName = self.CLASS_NAME
        window_class.lpfnWndProc = self._message
        try:
            win32gui.RegisterClass(window_class)
        except win32gui.error as error:
            if error.winerror != 1410:      # 1410 = 类已注册
                raise
        self.hwnd = win32gui.CreateWindow(self.CLASS_NAME, '', 0, 0, 0, 0, 0,
                                          -3, 0, self.instance, None)
        user32 = ctypes.windll.user32
        user32.RegisterHotKey.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_uint, ctypes.c_uint]
        user32.UnregisterHotKey.argtypes = [ctypes.c_void_p, ctypes.c_int]
        self.registered = bool(user32.RegisterHotKey(self.hwnd, TAB_HOTKEY_ID, 0, win32con.VK_TAB))
        diag.log(f'fishing tab hotkey registered={self.registered}')

    def _message(self, hwnd, message, wparam, lparam):
        if message == win32con.WM_HOTKEY and wparam == TAB_HOTKEY_ID:
            self.pending.put(wparam)
            return 0
        return win32gui.DefWindowProc(hwnd, message, wparam, lparam)

    def close(self):
        if not self.hwnd:
            return
        try:
            if self.registered:
                ctypes.windll.user32.UnregisterHotKey(self.hwnd, TAB_HOTKEY_ID)
            win32gui.DestroyWindow(self.hwnd)
        except Exception:  # noqa: BLE001 - 退出路径尽力而为
            pass
        self.hwnd = None
        self.registered = False


class FishingApp:
    """Tk 宿主：工具条窗口、布局会话、看门狗与轮询。"""

    def __init__(self, root, instance_handle):
        self.root = root
        self.instance_handle = instance_handle
        self.runner = None
        self.session = None
        # 「本进程是否真的持有过一份快照」。只有它为 True，``restore()`` 失败才值得
        # 拒绝退出 —— 见 ``close()`` 里那段说明（架构文档 7.6 的 P1）。
        self.owned = False
        self.degraded = False      # 影子模式：自动排列开着，一个坐标都不写
        self.flushing = False      # 主线程写坐标的循环是否在跑
        # 写 Shell 的限速闸门：见 IconWriteGate 的说明（写太勤屏幕就不刷新）。
        self.icon_gate = IconWriteGate()
        self.tab = None
        self.watchdog = None
        self.hotkeys = None
        self.closing = False
        self.deadline = 0.0
        self.finished_shown = False
        self.journal = runtime_directory() / 'layout.json'
        root.title(f'{config.PRODUCT_NAME} · 钓鱼')
        root.configure(bg=BG)
        root.resizable(False, False)
        try:
            root.iconbitmap(str(config.ICON_PATH))
        except tk.TclError:
            pass
        ctypes.windll.user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-2))
        self.build_ui()
        root.protocol('WM_DELETE_WINDOW', self.close)
        root.bind('<Escape>', lambda event: self.close())
        self.place_window()
        self.hotkeys = Hotkeys()
        root.after(20, self.start)

    # -- 界面 --------------------------------------------------------------
    def build_ui(self):
        body = tk.Frame(self.root, bg=BG, padx=18, pady=14)
        body.pack(fill='both', expand=True)
        header = tk.Frame(body, bg=BG)
        header.pack(fill='x')
        tk.Label(header, text='钓鱼', font=(FONT, 16, 'bold'), fg=TEXT, bg=BG).pack(side='left')
        tk.Label(header, text='图标进水里 · 退出即还原', font=(FONT, 9), fg=MUTED, bg=BG).pack(
            side='left', padx=(10, 0), pady=(4, 0))
        # 「？」是引导的唯一入口：点开就在面板里展开 5 条规则。
        # 不弹窗、不遮水面、不占用水带那块操作区，玩家玩到一半也能随时收起来。
        self.guide_open = False
        tk.Button(header, text='？', command=self.toggle_guide, font=(FONT, 10, 'bold'),
                  fg=ACCENT, bg=CARD, activebackground='#2b4a44', activeforeground=ACCENT,
                  relief='flat', bd=0, padx=6, pady=0, highlightthickness=0,
                  cursor='hand2').pack(side='right')

        stats = tk.Frame(body, bg=CARD, padx=12, pady=10)
        stats.pack(fill='x', pady=(10, 0))
        self.clock = tk.StringVar(master=self.root, value='03:00')
        self.basket = tk.StringVar(master=self.root, value='0/8')
        self.score = tk.StringVar(master=self.root, value='0')
        for column, (title, variable, color) in enumerate((
                ('本局剩余', self.clock, TEXT),
                ('鱼篓', self.basket, ACCENT),
                ('得分', self.score, TEXT))):
            cell = tk.Frame(stats, bg=CARD)
            cell.grid(row=0, column=column, sticky='nsew', padx=(0, 18))
            tk.Label(cell, text=title, font=(FONT, 8), fg=MUTED, bg=CARD, anchor='w').pack(fill='x')
            tk.Label(cell, textvariable=variable, font=(FONT, 15, 'bold'),
                     fg=color, bg=CARD, anchor='w').pack(fill='x')

        self.status = tk.StringVar(master=self.root, value='正在准备桌面钓场…')
        tk.Label(body, textvariable=self.status, font=(FONT, 10), fg=TEXT, bg=BG,
                 anchor='w', wraplength=330, justify='left').pack(fill='x', pady=(10, 0))

        self.hint = tk.StringVar(master=self.root, value=HINT_TIP)
        tk.Label(body, textvariable=self.hint, font=(FONT, 8), fg=MUTED, bg=BG,
                 anchor='w', justify='left', wraplength=290).pack(fill='x', pady=(8, 0))

        # 引导面板先建好不 pack：展开时插到按钮上方，收起时 pack_forget。
        # 这样它永远不会顶到窗口标题栏，也不会让「结束」按钮的位置跳动。
        self.guide = tk.Frame(body, bg=CARD, padx=12, pady=9)
        tk.Label(self.guide, text=GUIDE_TITLE, font=(FONT, 9, 'bold'), fg=ACCENT, bg=CARD,
                 anchor='w').pack(fill='x')
        for line in GUIDE_LINES:
            tk.Label(self.guide, text=line, font=(FONT, 8), fg=TEXT, bg=CARD, anchor='w',
                     justify='left', wraplength=290).pack(fill='x', pady=(3, 0))

        self.button = tk.Button(body, text='结束（Esc）', command=self.close, font=(FONT, 10),
                                fg=TEXT, bg=CARD, activebackground='#2b4a44',
                                activeforeground=TEXT, relief='flat', bd=0, padx=14, pady=6,
                                highlightthickness=0)
        self.button.pack(anchor='e', pady=(12, 0))

    def toggle_guide(self):
        """展开/收起「怎么玩」：只改面板自身高度，不开新窗口、不挡水带。"""
        self.guide_open = not self.guide_open
        if self.guide_open:
            self.guide.pack(fill='x', pady=(10, 0), before=self.button)
        else:
            self.guide.pack_forget()
        self.apply_size()

    def apply_size(self):
        """按当前内容重算窗口尺寸；位置不动（只重设 width×height）。"""
        self.root.update_idletasks()
        width = max(self.root.winfo_reqwidth(), MIN_WIDTH)
        self.root.geometry(f'{width}x{self.root.winfo_reqheight()}')

    def place_window(self):
        """放在主屏上方居中：不压住底边水带，也不挡住任务栏。"""
        self.apply_size()
        width = max(self.root.winfo_reqwidth(), MIN_WIDTH)
        import win32api
        import win32con

        monitor = win32api.MonitorFromPoint((0, 0), win32con.MONITOR_DEFAULTTOPRIMARY)
        left, top, right, _bottom = win32api.GetMonitorInfo(monitor)['Work']
        x = left + max(0, (right - left - width) // 2)
        self.root.geometry(f'+{x}+{top + 8}')

    # -- 生命周期 ----------------------------------------------------------
    def start(self):
        if self.closing:
            return
        diag.start_session(config.VERSION)
        try:
            desktop = ShellDesktop()
            # 先清掉上次遗留下来的 active journal。这一步处理的是**别人**的会话
            # （崩溃的台球局、上一次钓鱼），因此它的失败不能算「本局失败」：
            # 清不掉就直接报错退出，并且保持 self.session 为 None，
            # 否则 fail()/close() 会对同一次注定失败的 restore() 反复重试，
            # 玩家会连 Esc 都退不出去（详见架构文档 7.6 的 P1）。
            cleaner = LayoutSession(desktop, self.journal)
            try:
                cleaner.restore()
            except Exception as exc:  # noqa: BLE001 - PendingRecovery 之类
                # 这份残留不是本进程产生的，所以提示玩家「先去主程序恢复」，
                # 然后放行退出（self.owned 仍是 False，close() 不会拦）。
                raise RuntimeError(
                    '检测到上一次未完成恢复（可能是其他玩法异常退出），'
                    f'请先运行主程序完成恢复。\n\n原始原因：{exc}') from exc
            self.session = LayoutSession(desktop, self.journal)
            # 这一局到底要不要「拥有图标处置权」，只在两件事都成立时才放弃：
            #   1）主屏工作区装不下一行图标（远程会话/极大缩放）→ 没地方摆，降级；
            #   2）`begin(overlay_only=False)` **关不掉**自动排列/网格对齐（被第三方
            #      桌面工具锁了视图标志）→ 才降级。
            # 注意顺序：**先乐观地关排列，关不掉才降级**。`begin()` 内部就是
            # `set_flags(ARRANGE_MASK, 0)` + 复查，退出时 `restore()` 把
            # `snapshot['flags']` 原样写回 —— 台球一直这么干且实测有效，
            # 钓鱼没有理由放弃这个已经验证过的能力。
            # 早先的写法是「读到 arrange 就绕开」，结果 Windows 默认设置（开着
            # 「将图标与网格对齐」）下这个玩法对绝大多数用户压根不会出现。
            reason = ''
            try:
                probe = desktop.items()
                _band, reason = plan_water(desktop, probe)
            except Exception as exc:  # noqa: BLE001 - 探测失败就交给 begin() 报真错
                diag.log(f'fishing: 水带可行性探测失败，按不降级继续：{exc}')
            self.degraded = bool(reason)
            if self.degraded:
                items = self.session.begin(overlay_only=True)
            else:
                try:
                    items = self.session.begin(overlay_only=False)
                except ArrangeLocked as exc:
                    # 只有「关不掉」才降级：这一局一个坐标都不写，鱼就是原地不动的图标。
                    # begin() 失败时内部已经 restore() 过（journal 不会留在 active），
                    # 所以可以就地重开一次 overlay_only 会话。
                    diag.log(f'fishing: 关不掉自动排列，降级成影子模式：{exc}')
                    self.degraded = True
                    reason = 'arrange'
                    items = self.session.begin(overlay_only=True)
            # begin() 成功之后才算「本进程持有了快照」。
            self.owned = True
            for item in items:
                # 名字在这里一次性拍进快照。之后整局都不再读桌面：
                # 用户正在改名时实时读到的可能是空串，会让稀有度和窗口时长抖动。
                item['name'] = desktop.display_name(item['id'])
            with dpi_context(-4):
                overlay = FishingOverlay(desktop, items, degraded=self.degraded)
            self.runner = FishingRunner(overlay)
            self.runner.start()
            # 写坐标的循环跑在主线程（COM 对象属于主线程的 STA）。
            self.flushing = True
            self.root.after(FLUSH_MS, self.flush_positions)
            self.tab = TabKey()
            # 线程先起来再拉看门狗：spawn_watchdog() 抛异常时，runner 的 finally
            # 会把 overlay 的 4 个分层窗口关掉，不留窗口泄漏（架构文档 7.6 的 P5）。
            self.watchdog = self.spawn_watchdog()
            self.deadline = time.monotonic() + START_TIMEOUT
            if self.degraded:
                # 降级模式下不去碰图标，只把桌面当水面，鱼是原地不动的图标。
                if reason == 'arrange':
                    # 别只写「自动排列」：Windows 默认开的是「将图标与网格对齐」（0x4），
                    # 「自动排列图标」（0x1）默认是关的。写全两个，玩家才知道去关哪一个。
                    hint = '桌面锁着「自动排列 / 对齐到网格」，本次不动你的图标'
                else:
                    hint = '桌面可用空间太小，这次不动你的图标'
                diag.log(f'fishing degraded to shadow mode: reason={reason or "-"}')
            else:
                hint = '按 Tab 随时把桌面还给你'
            if not self.tab.registered:
                # Tab 注册失败必须**让玩家看见**，不能只写 diag（没人会去看日志）。
                # 这里刻意不用 elif：降级和 Tab 失败是两件互不排斥的事，用 elif 的话
                # 「桌面锁着排列 + Tab 又被占」就只会显示降级原因，玩家按 Tab 没反应
                # 却没有任何解释。另外不要 write 到 self.status —— 那个字段每 50ms
                # 被 show_view() 用游戏状态覆盖，写了也留不住。
                hint = (f'{hint}（Tab 键被其它程序占用，退出请按 Esc）'
                        if not self.degraded else
                        f'{hint}；另外 Tab 键被其它程序占用，退出请按 Esc')
                diag.log('fishing: Tab 热键注册失败，已在界面上告知玩家')
            self.hint.set(f'{hint} · 点「？」看怎么玩')
            self.poll()
        except Exception as exc:
            self.fail(exc)

    def spawn_watchdog(self):
        """与 ``dib/ui.py`` 完全同款的看门狗拉起方式（同一份 journal、同一个 exe）。"""
        frozen = bool(getattr(sys, 'frozen', False))
        command = [sys.executable]
        if not frozen:
            command.append(str(config.BASE / 'app.pyw'))
        command.extend(['--watchdog', str(self.journal),
                        self.session.snapshot['session_id'], str(os.getpid())])
        environment = {**os.environ, 'PYINSTALLER_RESET_ENVIRONMENT': '1'}
        return subprocess.Popen(command, env=environment,
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL,
                                creationflags=subprocess.CREATE_NO_WINDOW,
                                cwd=str(runtime_directory()))

    # -- 写坐标（只在主线程） ----------------------------------------------
    def flush_positions(self):
        """把动画线程算好的坐标落盘。

        为什么必须在主线程：``ShellDesktop`` / ``LayoutSession`` 的 COM 接口指针是在
        这里创建的（STA），跨线程直接调用是未定义行为。动画线程只算不写，
        每帧把结果放单槽，本方法取走即清空 —— 主线程慢了就掉帧，不会积压坐标。

        **落盘还要过 :class:`IconWriteGate` 的限速**：不是每帧都写。写得太勤
        Explorer 会把桌面图标层的重绘一直往后推，屏幕就停在上一帧 —— 那正是
        「图标在水带里、屏幕上却不动」这个缺陷的根因。动画线程的 30fps 产出继续跑
        （水面、浮标、HUD 都是它画的，即时生效），只是写图标坐标降到约 3Hz。
        """
        if self.closing or not self.flushing:
            return
        try:
            if self.runner is not None:
                if self.runner.error:
                    raise self.runner.error
                stamp = time.monotonic()          # 只用于闸门，和动画的 perf_counter 无关
                if self.icon_gate.ready(stamp):
                    positions = self.runner.take_positions()
                    if positions and self.session is not None:
                        self.icon_gate.wrote(stamp, self.session.place(positions))
        except Exception as exc:  # PendingRecovery / COM 失败都走统一的失败处置
            self.fail(exc)
            return
        self.root.after(FLUSH_MS, self.flush_positions)

    def toggle_restore(self):
        """Tab：全部图标**瞬间**回原位、计时暂停；再按一次回到水里继续。

        这条比任何视觉效果都重要：同事走过来让你发个文件，玩家要能一秒切回正常桌面，
        而不是先退出游戏。所以这里不做动画，直接把原位坐标写下去。
        """
        if self.runner is None or self.session is None:
            return
        stage = self.runner.overlay.stage
        now = time.perf_counter()
        stage.suspended = not stage.suspended
        if stage.suspended:
            self.runner.overlay.round.pause(now)
            self.status.set('桌面已还给你（计时暂停）· 再按 Tab 回到水里')
        else:
            self.runner.overlay.round.resume(now)
            self.status.set('继续钓 · 随时按 Tab 把桌面还给你')
        try:
            # 不等下一帧：玩家按 Tab 的期待是「马上」。
            # 注意 ``stage.update`` 用的是 perf_counter 那一套时钟（和 ``now`` 一致），
            # 闸门用 monotonic —— 两个时钟原点不同，**绝不能混用**，所以分开命名。
            self.icon_gate.wrote(time.monotonic(),
                                 self.session.place(stage.update(now, None)))
        except Exception as exc:  # noqa: BLE001
            self.fail(exc)

    def poll(self):
        if self.closing:
            return
        try:
            while True:
                try:
                    identifier = self.hotkeys.pending.get_nowait()
                except queue.Empty:
                    break
                if identifier == config.HOTKEY_ID:
                    self.close()
                    return
            if self.tab is not None:
                while True:
                    try:
                        self.tab.pending.get_nowait()
                    except queue.Empty:
                        break
                    self.toggle_restore()
            if self.runner.error:
                raise self.runner.error
            if not self.runner.shown.is_set():
                if time.monotonic() > self.deadline:
                    raise RuntimeError('等待桌面恢复守护就绪超时。')
                ready = self.journal.with_name(self.journal.stem + '.watchdog.json')
                if ready.exists() and self.runner.prepared.is_set():
                    data = json.loads(ready.read_text(encoding='utf-8'))
                    if data.get('session_id') == self.session.snapshot['session_id']:
                        if not data.get('ready'):
                            raise RuntimeError('无法启动桌面恢复守护。')
                        self.runner.request_show()
            else:
                self.show_view(self.runner.take_snapshots()[-1:] or [])
            self.root.after(POLL_MS, self.poll)
        except Exception as exc:
            self.fail(exc)

    def show_view(self, snapshots):
        if not snapshots:
            return
        view = snapshots[-1]
        self.clock.set(view['clock'])
        self.basket.set(f'{view["basket"]}/{view["limit"]}')
        self.score.set(str(view['score']))
        status = view['label']
        if view['message']:
            status = f'{status} · {view["message"]}'
        if view.get('suspended'):
            status = '桌面已还给你（计时暂停）· 再按 Tab 回到水里'
        elif view.get('remaining') is not None and not view['finished']:
            status = f'{status} · 水里还有 {view["remaining"]} 个图标'
        self.status.set(status)
        if view['finished'] and not self.finished_shown:
            self.finished_shown = True
            self.hint.set(view.get('settlement') or '本局结束，按 Esc 退出。')
            self.button.configure(text='退出（Esc）')
            diag.log(f'fishing finished: basket={view["basket"]} score={view["score"]} '
                     f'casts={view["casts"]} misses={view["misses"]}')

    def fail(self, error):
        """出错了：先把桌面还回去，再给中文提示；还回去失败就**不退出**。"""
        # 完整栈同时进 diag：冻结包里「ModuleNotFoundError」这类问题，
        # 只有栈能指出是谁在导入，光有一句异常消息查不出来。
        diag.log(f'fishing failed: {type(error).__name__}: {error}', traceback.format_exc())
        try:
            self.restore()
        except Exception as exc:  # noqa: BLE001
            _report(f'{describe_error(error)}\n\n而且桌面恢复也没有完成：{exc}', parent=self.root)
            return
        _write_log('fishing-error.log', traceback.format_exc())
        _report(describe_error(error), parent=self.root)
        self.close()

    def restore(self):
        # 顺序很重要：先停「写坐标」的循环，再停动画线程，最后才让 session 还原。
        # 反过来的话，还原完成后循环还可能把图标重新推进水里（那就是真的弄丢桌面）。
        self.flushing = False
        if self.tab is not None:
            self.tab.close()
            self.tab = None
        if self.runner is not None:
            self.runner.stop()
            self.runner = None
        if self.session is not None:
            self.session.restore()
            self.session = None
            self.owned = False

    def close(self):
        if self.closing:
            return
        try:
            self.restore()
        except PendingRecovery as exc:
            # C 方案下这条是**真红线**：本进程确实把图标搬进过水带，restore() 失败
            # 就等于桌面还泡在水里。所以只要 ``owned``（本进程持有快照），一律拒绝退出，
            # 让玩家重试 —— 退不出去比丢桌面好。降级模式（overlay_only）下 restore()
            # 不会抛这个异常；真抛出来只可能是拿到了别人残留的快照，
            # 为它卡住退出毫无保护价值（架构文档 7.6 的 P1）。
            if self.owned:
                messagebox.showwarning(config.PRODUCT_NAME,
                                       f'桌面恢复未完成：{exc}\n\n请重试退出。', parent=self.root)
                return
            diag.log(f'fishing close: 放行退出，残留快照不由本进程持有：{exc}')
        except Exception as exc:  # noqa: BLE001 - 退出路径尽力而为
            diag.log(f'fishing close: 恢复时出现意外错误，继续退出：{exc}')
        self.closing = True
        if self.hotkeys is not None:
            try:
                self.hotkeys.close()
            except Exception:  # noqa: BLE001 - 退出路径尽力而为
                pass
        if self.instance_handle:
            ctypes.windll.kernel32.CloseHandle(self.instance_handle)
            self.instance_handle = None
        self.root.destroy()


def _report(message, parent=None):
    """弹窗提示；没有可用窗口（沙箱里 Tk 也可能起不来）就退化为 stderr + 日志。

    ``parent`` 有值时复用已有的 Tk 主窗口：**不要**再 ``tk.Tk()`` 建第二个根窗口，
    那会替换 ``tk._default_root``，之后任何 ``tk.StringVar()`` 都会抛
    （架构文档 7.6 的 P3）。
    """
    # 写另一个文件名：``fishing-error.log`` 里要留完整栈，不能被这句提示覆盖。
    _write_log('fishing-dialog.log', message)
    try:
        if parent is not None and parent.winfo_exists():
            messagebox.showerror(config.PRODUCT_NAME, message, parent=parent)
            return
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror(config.PRODUCT_NAME, message, parent=root)
        root.destroy()
    except Exception:  # noqa: BLE001
        sys.stderr.write(message + '\n')


def main():
    ctypes.windll.shcore.SetProcessDpiAwareness(1)
    app = None
    desktop_guard = None
    handle = None
    try:
        handle = acquire_instance(config.VERSION)
        desktop_guard = claim_instance_mutex(config.DESKTOP_GUARD)
        if desktop_guard is None:
            ctypes.windll.kernel32.CloseHandle(handle)
            handle = None
            _report('检测到「桌面蹦迪」正在运行。\n请先退出它，再打开钓鱼。')
            return
        root = tk.Tk()

        def callback_error(kind, error, trace):
            text = ''.join(traceback.format_exception(kind, error, trace))
            _write_log('fishing-callback.log', text)
            diag.log('fishing Tk callback failed:', text)

        root.report_callback_exception = callback_error
        app = FishingApp(root, handle)
        root.mainloop()
    except SystemExit:
        raise
    except Exception as error:
        _write_log('fishing-error.log', traceback.format_exc())
        if app is not None:
            try:
                app.close()
            except Exception:  # noqa: BLE001
                pass
        else:
            _report(f'钓鱼启动失败：{describe_error(error)}')
    finally:
        if desktop_guard:
            ctypes.windll.kernel32.CloseHandle(desktop_guard)
