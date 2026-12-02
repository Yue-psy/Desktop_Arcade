"""持久化的每用户 JSON 设置，纯本地、零网络。

与 :mod:`dib.paths` 的分工：

* ``paths.runtime_directory()``：临时目录下的运行时文件（布局日志 journal、诊断日志），
  随系统临时目录清理，不保证留存；
* ``settings.data_directory()``：``%APPDATA%`` 下的用户配置（工具条位置、开关状态），
  跨重启保留。

这里只放一个极小的 JSON 读写类，不引入任何配置框架。历史上这份实现叫
``RankSettings``（随全球排名一起存在），排名摘除后迁移到此模块并改名为
:class:`JSONSettings`：读写语义完全不变（读失败回落空字典、写失败静默降级为仅内存生效），
所以调用方不感知差异。
"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path

# 目录名是产品的本地身份。与 paths.RUNTIME_DIRECTORY_NAME 保持一致，
# 便于用户在一个地方清理残留。
DATA_DIRECTORY_NAME = 'DesktopIconGames'


def data_directory() -> Path:
    """返回用户级配置目录（不存在则创建）。"""
    root = os.environ.get('APPDATA') or str(Path.home())
    directory = Path(root) / DATA_DIRECTORY_NAME
    directory.mkdir(parents=True, exist_ok=True)
    return directory


class JSONSettings:
    """一个 JSON 文件承载的小型键值设置，线程安全。

    设计取舍：不做 schema 校验、不做深合并。设置项很少，缺省值交给调用方
    （``get(key, default)``），这样一个新版程序读旧文件、旧版程序读新文件都不会崩。
    """

    def __init__(self, path):
        self.path = Path(path)
        self.lock = threading.Lock()
        try:
            data = json.loads(self.path.read_text(encoding='utf-8'))
            self.data = data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            self.data = {}

    def get(self, key, default=None):
        with self.lock:
            return self.data.get(key, default)

    def update(self, **values):
        with self.lock:
            self.data.update(values)
            snapshot = json.dumps(self.data, ensure_ascii=False, indent=1)
        try:
            temporary = self.path.with_name(self.path.name + '.tmp')
            temporary.write_text(snapshot, encoding='utf-8')
            os.replace(temporary, self.path)
        except OSError:
            pass  # 落盘失败不影响本次会话的内存值
