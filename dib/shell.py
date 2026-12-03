"""Documented Shell IFolderView position API, with a persistent recovery journal.

All icon movement goes through the documented Shell COM interfaces; there is no
Explorer injection, ListView message patching, screenshot replica or image
scaling.
"""
from __future__ import annotations

import ctypes
import json
import os
import time
import uuid
import warnings
from pathlib import Path

# FWF_AUTOARRANGE | FWF_SNAPTOGRID: the two view flags that snap icons to a grid.
ARRANGE_MASK = 0x1 | 0x4

# LVM_GETITEMSPACING: 返回打包在 DWORD 里的格子间距（LOWORD=cx, HIWORD=cy）。
# wParam=0 取「大图标」视图 —— 桌面用的就是这一档。
LVM_GETITEMSPACING = 0x1033
LVSIL_LARGE = 0
# 桌面图标 ListView 的两种宿主容器：Windows 10/11 上它挂在 WorkerW 里，
# 老系统/某些主题下则直接挂 Progman。
DESKTOP_CONTAINERS = ('Progman', 'WorkerW')


def _find_desktop(lookup):
    """Explorer may not have registered its desktop view yet during startup."""
    import win32gui

    for attempt in range(5):
        hwnd, dispatch = lookup()
        if hwnd and dispatch is not None and win32gui.IsWindow(hwnd):
            return hwnd, dispatch
        if attempt < 4:
            time.sleep(.15)
    raise RuntimeError('暂时无法连接 Windows 桌面。请等待桌面加载完成后重试；'
                       '如果使用了桌面替代软件，请先恢复 Windows 桌面。')


class PendingRecovery(RuntimeError):
    """A desktop layout snapshot is still active and must be recovered first."""


class ArrangeLocked(RuntimeError):
    """视图标志关不掉：自动排列 / 网格对齐被别的东西锁住了。

    单独一个类型是为了让调用方能**区分**「关不掉排列」和「其它启动失败」：
    前者可以降级成影子模式继续玩（一个坐标都不写），后者必须报错退出。
    继承 ``RuntimeError`` 是刻意的 —— 台球（``dib/ui.py``）那边只捕 ``RuntimeError``，
    加这个子类不会改变它的行为。
    """


def atomic_json(path, data):
    """Write JSON atomically so a crash never leaves a partial journal."""
    path = Path(path)
    tmp = path.with_name(path.name + '.tmp-' + uuid.uuid4().hex)
    with tmp.open('w', encoding='utf-8') as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2)
        stream.flush()
        os.fsync(stream.fileno())
    tmp.replace(path)


class LayoutSession:
    """Journal an icon layout, apply bounded offsets and restore exact positions."""

    def __init__(self, backend, journal):
        self.backend = backend
        self.journal = Path(journal)
        self.snapshot = None
        self.baseline = {}
        self.last = {}
        # 本会话是否真的写过坐标。``abandon()`` 靠它拦「写过了还想放弃」。
        self.wrote = False

    def begin(self, overlay_only=False):
        """Persist the layout, then disable snapping unless this is an overlay run."""
        if self.journal.exists():
            if json.loads(self.journal.read_text(encoding='utf-8')).get('active'):
                raise PendingRecovery('有未完成的桌面布局恢复记录，请先点“恢复原位置”。')
        items = self.backend.items()
        if not items:
            raise RuntimeError('没有找到真实桌面图标；请确认Explorer桌面已启用。')
        self.snapshot = {
            'overlay_only': overlay_only,
            'version': 2,
            'active': True,
            'owner_pid': os.getpid(),
            'session_id': uuid.uuid4().hex,
            'created': time.time(),
            'flags': self.backend.get_flags(),
            'geometry': list(self.backend.get_geometry()),
            'items': items,
        }
        self.baseline = {item['id']: (int(item['x']), int(item['y'])) for item in items}
        self.last = dict(self.baseline)
        self.wrote = False
        atomic_json(self.journal, self.snapshot)
        if overlay_only:
            return items
        try:
            self.backend.set_flags(ARRANGE_MASK, 0)
            if self.backend.get_flags() & ARRANGE_MASK:
                raise ArrangeLocked('无法暂时关闭图标自动排列/网格对齐。')
        except Exception:
            # 半途失败时**不能** restore()：那时坐标一个都还没动，而 restore() 会
            # 真的全量 move() 一次；在「排列被锁住」的机器上这些写入会被 Shell 吸回，
            # 于是 restore() 里的复核失败、抛 PendingRecovery —— 真正的失败原因
            # （关不掉排列）就被一个更吓人的「桌面未恢复」盖掉了。
            self.abandon()
            raise
        return items

    def abandon(self):
        """放弃一份**还没写过坐标**的会话：把 journal 收尾，不 move 任何图标。

        只有 ``begin()`` 半途失败才该用它。已经写过坐标还调用会被拒 —— 那种情况
        必须走 :meth:`restore`，因为桌面确实被改动过。
        """
        if self.snapshot is None:
            return
        if self.wrote:
            raise RuntimeError('已经写过坐标的会话不许放弃，必须 restore()')
        try:
            self.backend.set_flags(ARRANGE_MASK, int(self.snapshot['flags']) & ARRANGE_MASK)
        except Exception as exc:  # noqa: BLE001 - 收尾尽力而为，别掩盖真原因
            warnings.warn(f'放弃会话时写回视图标志失败：{exc}')
        self.snapshot.update(active=False, abandoned_at=time.time())
        atomic_json(self.journal, self.snapshot)

    def apply(self, offsets):
        """Move icons by small offsets relative to the journaled baseline."""
        if not self.snapshot or not self.snapshot.get('active'):
            raise RuntimeError('No active layout session')
        if list(self.backend.get_geometry()) != self.snapshot['geometry']:
            raise PendingRecovery('显示器布局或分辨率已变化；已暂停，布局快照保留。')
        positions = {}
        for identity, (dx, dy) in offsets.items():
            if identity not in self.baseline:
                continue
            # Stay inside the displacement range validated during development.
            if not (-4 <= dx <= 4 and -4 <= dy <= 18):
                raise ValueError('Icon displacement outside safe test bounds')
            x, y = self.baseline[identity]
            point = (x + round(dx), y + round(dy))
            if y >= 0:
                point = (point[0], max(0, point[1]))
            if self.last.get(identity) != point:
                positions[identity] = point
        if positions:
            self.backend.move(positions)
            self.last.update(positions)
            self.wrote = True
        return len(positions)

    def place(self, positions):
        """Move icons to **absolute** positions (screen coordinates).

        Why this exists next to :meth:`apply`:

        * ``apply`` 把位移限制在台球验证过的安全区间（``-4 ≤ dx ≤ 4``、``-4 ≤ dy ≤ 18``），
          因为台球只需要把图标轻微推开一点点；
        * 钓鱼 C 方案要把整桌面图标搬进底部水带，位移是几百像素，硬套 ``apply`` 会
          ``ValueError``。

        两者**共用同一份 journal 与同一条 restore 路径**：位置先写进 ``last``，
        退出时 ``restore()`` 依据 ``snapshot['items']`` 逐字还原（不看 ``last``），
        所以多开这个入口不会削弱「一定还原得回去」这个保证。

        只写「与上次不同」的条目：30fps 下大部分图标每帧确实在动，但静止的图标
        （已回原位、容量溢出留在地上的）不会被反复推一遍，减少 Shell 调用。
        """
        if not self.snapshot or not self.snapshot.get('active'):
            raise RuntimeError('No active layout session')
        if list(self.backend.get_geometry()) != self.snapshot['geometry']:
            raise PendingRecovery('显示器布局或分辨率已变化；已暂停，布局快照保留。')
        changed = {}
        for identity, (x, y) in positions.items():
            if identity not in self.baseline:
                continue
            point = (int(round(x)), max(0, int(round(y))))
            if self.last.get(identity) != point:
                changed[identity] = point
        if changed:
            self.backend.move(changed)
            self.last.update(changed)
            self.wrote = True
        return len(changed)

    def restore(self):
        """Restore the journaled layout and view flags, then close the session."""
        if self.snapshot is None:
            if not self.journal.exists():
                return {'success': True, 'restored': 0, 'missing': 0}
            self.snapshot = json.loads(self.journal.read_text(encoding='utf-8'))
        if not self.snapshot.get('active'):
            return {'success': True, 'restored': 0, 'missing': 0}
        hidden = self.snapshot.get('hidden_listview')
        if hidden:
            # Journals written by earlier releases may have hidden the list view.
            import win32con
            import win32gui
            if win32gui.IsWindow(hidden) and win32gui.GetClassName(hidden) == 'SysListView32':
                win32gui.ShowWindow(hidden, win32con.SW_SHOWNA)
        if self.snapshot.get('overlay_only'):
            self.snapshot.update(active=False, restored_at=time.time())
            atomic_json(self.journal, self.snapshot)
            return {'success': True, 'restored': 0, 'missing': 0}
        if list(self.backend.get_geometry()) != self.snapshot['geometry']:
            raise PendingRecovery('显示器布局已变化，保留原快照；请恢复显示器配置后再恢复图标。')
        current = {item['id']: item for item in self.backend.items()}
        target = {
            item['id']: (item['x'], item['y'])
            for item in self.snapshot['items']
            if item['id'] in current
        }
        self.backend.set_flags(ARRANGE_MASK, 0)
        try:
            self.backend.move(target)
        finally:
            self.backend.set_flags(ARRANGE_MASK, int(self.snapshot['flags']))
        actual = {item['id']: (item['x'], item['y']) for item in self.backend.items()}
        if any(actual.get(identity) != tuple(point) for identity, point in target.items()):
            raise PendingRecovery('桌面位置未完全恢复；快照仍保留，请重试恢复。')
        restored_flags = self.backend.get_flags() & ARRANGE_MASK
        if restored_flags != (int(self.snapshot['flags']) & ARRANGE_MASK):
            raise PendingRecovery('排列设置未完全恢复；快照仍保留。')
        self.snapshot.update(active=False, restored_at=time.time())
        atomic_json(self.journal, self.snapshot)
        self.last = dict(target)
        self.wrote = False
        return {
            'success': True,
            'restored': len(target),
            'missing': len(self.snapshot['items']) - len(target),
        }


class ShellDesktop:
    """Live desktop icon layout exposed through documented Shell COM interfaces."""

    def __init__(self):
        # Match the GUI and the independent recovery worker's coordinate/DPI context.
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
        import comtypes
        import comtypes.client
        import pythoncom
        import pywintypes
        import win32com.client
        from win32com.shell import shell, shellcon

        self.shell = shell
        self.shellcon = shellcon
        self.cache = {}
        def lookup():
            self.windows = win32com.client.Dispatch('Shell.Application').Windows()
            hwnd = win32com.client.VARIANT(pythoncom.VT_I4 | pythoncom.VT_BYREF, 0)
            dispatch = self.windows.FindWindowSW(
                0, 0, shellcon.SWC_DESKTOP, hwnd, shellcon.SWFO_NEEDDISPATCH)
            return int(hwnd.value), dispatch

        self.hwnd, dispatch = _find_desktop(lookup)
        provider = dispatch._oleobj_.QueryInterface(pythoncom.IID_IServiceProvider)
        browser = provider.QueryService(
            pywintypes.IID('{4C96BE40-915C-11CF-99D3-00AA004AE837}'),
            shell.IID_IShellBrowser,
        )
        self.shellview = browser.QueryActiveShellView()
        self.view = self.shellview.QueryInterface(shell.IID_IFolderView)
        self.folder = self.view.GetFolder(shell.IID_IShellFolder)
        # comtypes provides a real COM pointer for the documented IFolderView2
        # flag methods. Slot indices are verified against ShObjIdl_core.h.

        class IShellBrowser(comtypes.IUnknown):
            _iid_ = comtypes.GUID('{000214E2-0000-0000-C000-000000000046}')
            _methods_ = []

        class IFolderView2(comtypes.IUnknown):
            _iid_ = comtypes.GUID('{1AF3A467-214F-4298-908E-06B03E0B39F9}')
            _methods_ = []

        def ct_lookup():
            self.ct_windows = comtypes.client.CreateObject('Shell.Application').Windows()
            hwnd, dispatch = self.ct_windows.FindWindowSW(0, 0, 8, 1)
            return int(hwnd), dispatch if dispatch else None

        ct_hwnd, ct_dispatch = _find_desktop(ct_lookup)
        if ct_hwnd != self.hwnd:
            raise RuntimeError('Windows 桌面在连接过程中发生变化，请重新启动游戏。')
        ct_browser = ct_dispatch.QueryInterface(comtypes.IServiceProvider).QueryService(
            comtypes.GUID('{4C96BE40-915C-11CF-99D3-00AA004AE837}'), IShellBrowser
        )
        out = ctypes.c_void_p()
        self._invoke(ct_browser, 15, [ctypes.POINTER(ctypes.c_void_p)], ctypes.byref(out))
        if not out.value:
            raise RuntimeError('Windows 未返回可用的桌面视图，请等待桌面加载完成后重试。')
        self.ct_shellview = ctypes.cast(out, ctypes.POINTER(comtypes.IUnknown))
        self.ct_view = self.ct_shellview.QueryInterface(IFolderView2)
        self.items()

    @staticmethod
    def _invoke(obj, index, argtypes, *args):
        """Call a raw COM vtable slot, raising when the HRESULT reports failure."""
        address = ctypes.cast(obj, ctypes.c_void_p)
        vtable = ctypes.cast(address, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        function = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *argtypes)(vtable[index])
        hresult = function(address, *args)
        if hresult < 0:
            raise OSError(f'Shell COM HRESULT {hresult & 0xffffffff:08x}')
        return hresult

    def get_flags(self):
        """Return the current IFolderView2 view flags."""
        value = ctypes.c_uint32()
        self._invoke(self.ct_view, 25, [ctypes.POINTER(ctypes.c_uint32)], ctypes.byref(value))
        return value.value

    def set_flags(self, mask, value):
        """Set *mask* bits of the IFolderView2 view flags to *value*."""
        self._invoke(
            self.ct_view, 24, [ctypes.c_uint32, ctypes.c_uint32], mask, value
        )

    def _listview_handle(self):
        """桌面图标 ListView 的窗口句柄；找不到返回 ``0``。

        桌面图标**不在** ``Progman`` 的直接子窗口里：Win10/11 上它是
        ``WorkerW`` → ``SHELLDLL_DefView`` → ``SysListView32`` 这条链，
        挂在哪一层取决于系统版本、有没有开壁纸幻灯片。所以两种容器都扫，
        并且只认 Shell 进程自己的窗口（Explorer 的文件夹视图也有
        ``SHELLDLL_DefView``，不能拿它当桌面）。
        """
        import win32gui
        import win32process
        from . import diag

        try:
            shell_pid = win32process.GetWindowThreadProcessId(self.hwnd)[1]
        except win32gui.error:
            return 0
        found = []

        def visit(hwnd, _):
            if win32gui.GetClassName(hwnd) == 'SHELLDLL_DefView':
                child = 0
                while True:
                    child = win32gui.FindWindowEx(hwnd, child, 'SysListView32', None)
                    if not child:
                        break
                    found.append(child)
            return True

        def top(hwnd, _):
            if (win32gui.GetClassName(hwnd) in DESKTOP_CONTAINERS
                    and win32process.GetWindowThreadProcessId(hwnd)[1] == shell_pid):
                win32gui.EnumChildWindows(hwnd, visit, None)
            return True

        try:
            win32gui.EnumWindows(top, None)
        except win32gui.error as error:
            diag.log(f'icon_spacing: 枚举桌面窗口失败：{error}')
            return 0
        return found[0] if found else 0

    def icon_spacing(self):
        """Explorer 当前「大图标」视图的整格间距 ``(cx, cy)``；读不到返回 ``None``。

        为什么需要它：快照里的图标坐标只有在**至少 3 个不同取值**时才能反推出
        间距（见 ``games/fishing/layout._pitch``）。桌面只有一列图标、或只有 1-2 个
        图标时反推不出来，而写死的 ``76 × 100`` 在 150% 缩放的桌面上（约 ``114 × 150``）
        会让 100px 的行距装不下「图标 + 两行名字」（89px）而叠字。
        ``LVM_GETITEMSPACING`` 与那些坐标同源（同一个 ListView、同一套 DPI），
        是那个回退值最可靠的来源。

        只用文档化的 ListView 消息读取数值：不注入 Explorer、不改任何状态，
        读失败时调用方继续用它自己的默认值。
        """
        import win32gui

        from . import diag

        listview = self._listview_handle()
        if not listview:
            return None
        try:
            packed = int(win32gui.SendMessage(listview, LVM_GETITEMSPACING, LVSIL_LARGE, 0))
        except Exception as error:  # noqa: BLE001 - 读不到就是读不到，不影响游戏
            diag.log(f'icon_spacing: LVM_GETITEMSPACING 失败：{error}')
            return None
        cell_x, cell_y = packed & 0xFFFF, (packed >> 16) & 0xFFFF
        if cell_x <= 0 or cell_y <= 0:
            return None
        return (cell_x, cell_y)

    def get_geometry(self):
        """Return the virtual screen rectangle plus monitor count."""
        user32 = ctypes.windll.user32
        user32.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
        previous = user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-2))
        try:
            # SM_XVIRTUALSCREEN .. SM_CMONITORS: bounds, size and monitor count.
            return tuple(user32.GetSystemMetrics(index) for index in (76, 77, 78, 79, 80))
        finally:
            if previous:
                user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(previous))

    def items(self):
        """Return every desktop item as ``{'id', 'x', 'y'}`` dictionaries."""
        items = []
        cache = {}
        for index in range(self.view.ItemCount(self.shellcon.SVGIO_ALLVIEW)):
            child = self.view.Item(index)
            identity = self.folder.GetDisplayNameOf([child], self.shellcon.SHGDN_FORPARSING)
            x, y = self.view.GetItemPosition(child)
            if identity in cache:
                raise RuntimeError('Duplicate Shell item identity; refuse animating ambiguous items')
            cache[identity] = child
            items.append({'id': identity, 'x': int(x), 'y': int(y)})
        self.cache = cache
        return items

    def display_name(self, identity):
        """A missing display label must not prevent an otherwise valid desktop from starting."""
        import pywintypes
        from . import diag

        try:
            name = self.folder.GetDisplayNameOf([self.cache[identity]], self.shellcon.SHGDN_NORMAL)
        except pywintypes.com_error as error:
            # Record the failed operation, not the user's private file path or name.
            diag.log(f'GetDisplayNameOf(SHGDN_NORMAL) failed: HRESULT={error.hresult & 0xffffffff:08X}; '
                     'omitting label')
        else:
            if isinstance(name, str) and name.strip():
                return name
            diag.log('GetDisplayNameOf(SHGDN_NORMAL) returned an empty label; omitting label')
        return ''

    def move(self, positions):
        """Move all requested identities in one documented SelectAndPositionItems call."""
        if not positions:
            return
        if set(positions) - set(self.cache):
            self.items()
        identities = [identity for identity in positions if identity in self.cache]
        if not identities:
            return
        from ctypes import wintypes

        # PyWin32's plural SelectAndPositionItems wrapper is intentionally
        # unimplemented, so call that documented COM method directly and batch
        # every icon into a single Shell call.
        buffers = [
            ctypes.create_string_buffer(self.shell.PIDLAsString([self.cache[identity]]))
            for identity in identities
        ]
        pointers = (ctypes.c_void_p * len(buffers))(
            *[ctypes.addressof(buffer) for buffer in buffers]
        )
        points = (wintypes.POINT * len(identities))(
            *[wintypes.POINT(*map(int, positions[identity])) for identity in identities]
        )
        self._invoke(
            self.ct_view,
            16,
            [
                ctypes.c_uint32,
                ctypes.POINTER(ctypes.c_void_p),
                ctypes.POINTER(wintypes.POINT),
                ctypes.c_uint32,
            ],
            len(identities),
            pointers,
            points,
            self.shellcon.SVSI_POSITIONITEM,
        )
