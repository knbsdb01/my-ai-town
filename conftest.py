"""pytest 适配层（DSH Windows 沙箱）。

DSH 文件沙箱把 os.mkdir 的 POSIX mode=0o700 翻译成「仅创建者可枚举」的 ACL：
pytest / tempfile 默认用 0o700 建临时目录（tmp_path 的 basetemp、pytest-N 子目录、
TemporaryDirectory 等），建完后 listdir/rm_rf 一律 PermissionError(WinError 5)，
测试大量 ERROR。

对策：仅在 DSH 会话（存在 DSH_SESSION_ID 环境变量）下，把 os.mkdir 的 mode
统一改写为 0o777——沙箱内没有多用户权限语义，0o777 只是避免被映射成私有 ACL。
os.makedirs / pathlib.Path.mkdir / tempfile.mkdtemp 最终都走 os.mkdir，一处覆盖全部。

注意：
- 已被 0o700「污染」的旧目录无法删除（Windows ACL 拒绝），请使用新的 --basetemp；
- 非 DSH 环境完全不改行为。
"""
from __future__ import annotations

import os


def _patch_mkdir_mode() -> None:
    if not os.environ.get("DSH_SESSION_ID"):
        return
    _orig_mkdir = os.mkdir

    def _mkdir(path, mode=0o777, *args, **kwargs):
        return _orig_mkdir(path, 0o777, *args, **kwargs)

    os.mkdir = _mkdir


_patch_mkdir_mode()
