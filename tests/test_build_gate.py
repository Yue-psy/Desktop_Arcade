"""打包冒烟闸门的判定逻辑单测。

为什么这些断言值得进 CI
------------------------
2026-12 的事故：``spec`` 的 ``excludes`` 排掉了 ``email``，``--selftest`` 54 个模块
全绿，用户一进玩法就 ``ModuleNotFoundError: No module named 'email'``（comtypes 的
包装模块是运行时现场生成的，静态 import 图看不见）。连着两版坏包都出在
**「没有任何东西强制验证这包能不能玩」**。

修法不是多列几个 ``excludes``，而是在 ``build.py`` 末尾加一道真跑一遍的闸门。
闸门本身最怕两件事，也正是这里锁住的：

1. **把「包坏了」误判成「这台机器没有桌面」** —— 那就又变成假绿灯了；
2. **把「代码写错了」也当环境问题放过** —— 只有明确的三句「连不上桌面」
   文案、COM 错误、HRESULT 失败才算环境，其余异常一律按包坏了处理。

判定被有意抽成纯函数 ``classify_smoke``，不依赖 exe、不依赖桌面，才能在 CI 里跑。
"""
from __future__ import annotations

import importlib.machinery
import importlib.util
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load(module_name: str, filename: str):
    """按路径加载单个文件（``build.py`` 与 ``app.pyw`` 都不是包）。"""
    path = ROOT / filename
    loader = importlib.machinery.SourceFileLoader(module_name, str(path))
    spec = importlib.util.spec_from_loader(module_name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


BUILD = load('build_gate_under_test', 'build.py')
APP = load('app_entry_under_test', 'app.pyw')
VERSION_INFO = load('version_info_under_test', 'tools/gen_version_info.py')


def payload(**fields):
    data = {'mode': 'smoketest', 'ok': False, 'reason': '', 'detail': ''}
    data.update(fields)
    return data


class ClassifySmokeTests(unittest.TestCase):
    """冒烟结果三分类：ok / no-desktop / broken。"""

    def test_clean_run_is_ok(self):
        self.assertEqual(
            BUILD.classify_smoke(0, payload(ok=True, reason='ok', detail='items=12 flags=0x00000005')),
            BUILD.SMOKE_OK,
        )

    def test_zero_exit_without_report_still_counts_as_ok(self):
        # 报告文件写不出来时只有退出码可用；探针只有通过才返回 0，这是可接受的证据。
        self.assertEqual(BUILD.classify_smoke(0, {}, ''), BUILD.SMOKE_OK)

    def test_missing_module_is_broken(self):
        verdict = BUILD.classify_smoke(1, payload(reason='missing_module',
                                                 detail="ModuleNotFoundError: No module named 'email'"))
        self.assertEqual(verdict, BUILD.SMOKE_BROKEN)

    def test_no_desktop_is_not_a_failure(self):
        verdict = BUILD.classify_smoke(2, payload(reason='no_desktop',
                                                  detail='RuntimeError: 暂时无法连接 Windows 桌面'))
        self.assertEqual(verdict, BUILD.SMOKE_NO_DESKTOP)

    def test_missing_module_wins_even_when_exit_code_looks_environmental(self):
        """本次事故的回归测试：退出码像环境问题，但输出里有缺模块证据 → 必须判包坏了。"""
        verdict = BUILD.classify_smoke(
            2, payload(reason='no_desktop'),
            output="ModuleNotFoundError: No module named 'email'",
        )
        self.assertEqual(verdict, BUILD.SMOKE_BROKEN)

    def test_zero_exit_with_missing_module_evidence_is_broken(self):
        # 退出码自证清白不作数：报告说缺模块就是缺模块。
        verdict = BUILD.classify_smoke(0, payload(reason='missing_module'))
        self.assertEqual(verdict, BUILD.SMOKE_BROKEN)

    def test_unexpected_exception_is_broken(self):
        # 代码写错了（不是环境问题）必须让构建失败，否则闸门形同虚设。
        self.assertEqual(
            BUILD.classify_smoke(1, payload(reason='error', detail='AttributeError: ...')),
            BUILD.SMOKE_BROKEN,
        )

    def test_exit_2_with_unexpected_reason_is_broken(self):
        self.assertEqual(
            BUILD.classify_smoke(2, payload(reason='error', detail='TypeError: ...')),
            BUILD.SMOKE_BROKEN,
        )

    def test_timeout_kill_without_report_is_broken(self):
        self.assertEqual(BUILD.classify_smoke(124, {}, ''), BUILD.SMOKE_BROKEN)

    def test_verdict_values_are_distinct(self):
        self.assertEqual(
            len({BUILD.SMOKE_OK, BUILD.SMOKE_NO_DESKTOP, BUILD.SMOKE_BROKEN}), 3
        )


class AppProbeTests(unittest.TestCase):
    """``app.pyw`` 里探针的分类辅助函数。"""

    def test_missing_module_found_through_cause_chain(self):
        try:
            try:
                raise ModuleNotFoundError("No module named 'email'")
            except ImportError as inner:
                raise RuntimeError('comtypes 生成包装失败') from inner
        except RuntimeError as outer:
            found = APP._missing_modules(outer)
        self.assertTrue(found)
        self.assertIn('email', found[0])

    def test_missing_module_found_through_context_chain(self):
        try:
            try:
                raise ModuleNotFoundError("No module named 'email'")
            except ImportError:
                raise RuntimeError('包了一层')  # 隐式 __context__
        except RuntimeError as outer:
            found = APP._missing_modules(outer)
        self.assertTrue(found, '隐式异常链上的 ImportError 也必须被抓到')

    def test_plain_error_has_no_module_evidence(self):
        self.assertEqual(APP._missing_modules(ValueError('nothing to do with imports')), [])

    def test_environment_markers_are_recognised(self):
        for text in ("暂时无法连接 Windows 桌面。请等待桌面加载完成后重试；",
                     'Windows 未返回可用的桌面视图，请等待桌面加载完成后重试。',
                     'Windows 桌面在连接过程中发生变化，请重新启动游戏。'):
            self.assertTrue(APP._looks_like_no_desktop(RuntimeError(text)), text)

    def test_com_error_is_environmental(self):
        class COMError(Exception):
            pass

        self.assertTrue(APP._looks_like_no_desktop(COMError('没有 shell 的会话')))

    def test_hresult_failure_is_environmental(self):
        self.assertTrue(APP._looks_like_no_desktop(OSError('Shell COM HRESULT 80004005')))

    def test_unrelated_error_is_not_environmental(self):
        # 这条是「宁可误杀不能放过」的另一半：意外错误不能被当成环境问题吞掉。
        self.assertFalse(APP._looks_like_no_desktop(ValueError('bug')))
        self.assertFalse(APP._looks_like_no_desktop(OSError('磁盘满了')))

    def test_exit_codes_are_distinct_and_nonzero_for_failures(self):
        self.assertEqual(APP.SMOKE_OK, 0)
        self.assertNotEqual(APP.SMOKE_BROKEN, 0)
        self.assertNotEqual(APP.SMOKE_NO_DESKTOP, 0)
        self.assertNotEqual(APP.SMOKE_BROKEN, APP.SMOKE_NO_DESKTOP)

    def test_smoke_emit_survives_missing_stderr(self):
        """窗口程序没有控制台，``sys.stderr`` 可能是 ``None``；探针不能因此抛异常。"""
        original = sys.stderr
        sys.stderr = None
        try:
            APP._smoke_emit('should not raise')
        finally:
            sys.stderr = original


class DispatchTests(unittest.TestCase):
    """``--smoketest`` 必须在 import Tk / 进启动器**之前**分发掉。"""

    def _run_with_args(self, argv, probe):
        original_argv = sys.argv
        original_probe = APP._smoketest
        APP._smoketest = probe
        sys.argv = argv
        try:
            return APP.main()
        finally:
            sys.argv = original_argv
            APP._smoketest = original_probe

    def test_smoketest_dispatch_passes_report_path_and_exit_code(self):
        seen = []

        def probe(path):
            seen.append(path)
            return 1

        with self.assertRaises(SystemExit) as caught:
            self._run_with_args(['DeskArcade.exe', '--smoketest', 'report.json'], probe)
        self.assertEqual(caught.exception.code, 1)
        self.assertEqual(seen, ['report.json'])

    def test_smoketest_without_path_passes_none(self):
        seen = []

        def probe(path):
            seen.append(path)
            return 0

        with self.assertRaises(SystemExit) as caught:
            self._run_with_args(['DeskArcade.exe', '--smoketest'], probe)
        self.assertEqual(caught.exception.code, 0)
        self.assertEqual(seen, [None])

    def test_smoketest_is_dispatched_before_launcher(self):
        """顺序写反了就会「打包时弹出启动器窗口」——那种卡死比失败更难查。"""
        source = (ROOT / 'app.pyw').read_text(encoding='utf-8')
        probe_at = source.index("== '--smoketest'")
        launcher_at = source.index('from dib.launcher import main')
        self.assertLess(probe_at, launcher_at)


class BuildWiringTests(unittest.TestCase):
    """``build.py`` 的流程接线：冒烟必须在报数之前、且在完整性标签之后。"""

    def test_smoke_runs_before_report(self):
        source = (ROOT / 'build.py').read_text(encoding='utf-8')
        call_at = source.index('smoke = smoke_test(')
        report_at = source.index('    report(exe, version)')
        self.assertLess(call_at, report_at)

    def test_smoke_runs_after_integrity_tag(self):
        source = (ROOT / 'build.py').read_text(encoding='utf-8')
        tag_at = source.index('normalize_integrity(exe, strict=')
        call_at = source.index('smoke = smoke_test(')
        self.assertLess(tag_at, call_at)

    def test_report_file_lives_under_build_dir(self):
        self.assertEqual(BUILD.SMOKE_REPORT.parent, BUILD.BUILD_DIR)
        self.assertEqual(BUILD.SMOKE_REPORT.name, 'smoketest.json')

    def test_failure_does_not_delete_the_artifact(self):
        """team-lead 的要求：失败时保留产物（留着排查），只以非 0 退出。"""
        source = (ROOT / 'build.py').read_text(encoding='utf-8')
        start = source.index('def _smoke_fail(')
        end = source.index('def smoke_test(')
        body = source[start:end]
        for destructive in ('unlink', 'remove(', 'rmtree', 'rmdir'):
            self.assertNotIn(destructive, body, f'冒烟失败路径不允许 {destructive}')


class VersionResourceIdentityTests(unittest.TestCase):
    """exe「属性 → 详细信息」里的作者位必须是产品作者。

    这一页是用户右键就能看到的作者入口，随包发布后改不动。产品所有者要求这一页
    **只出现产品作者**：上游名字与项目名一个都不留（``upstream`` / ``LXG`` 都不许出现）。

    MIT 义务并没有被违反：许可证要求的版权声明载体是 ``LICENSE``（与 README 的署名段），
    那两处逐字保留。属性页是产品门面，不是许可证文本。所以断言是双向的 ——
    产品作者必须在，上游字样必须不在，同时 LICENSE 里的上游声明必须还在。
    """

    # 静态验收逐字比对的四项：这一轮只换作者位，不碰产品名与文件名。
    PINNED = {
        'FileDescription': '桌面游乐场',
        'ProductName': '桌面游乐场',
        'InternalName': 'DeskArcade',
    }

    @classmethod
    def setUpClass(cls):
        cls.text = VERSION_INFO.build_version_info('0.2.0')
        # 允许字段折行（长字符串会跨两行），所以 key/value 之间的空白用 \s* 吃掉。
        cls.fields = dict(re.findall(r"StringStruct\(\s*'(\w+)',\s*'((?:[^'\\]|\\.)*)'\s*\)", cls.text))

    def test_the_generated_file_carries_every_expected_field(self):
        for key in ('CompanyName', 'LegalCopyright', 'Comments', 'FileDescription',
                    'ProductName', 'InternalName', 'OriginalFilename',
                    'FileVersion', 'ProductVersion'):
            self.assertIn(key, self.fields)

    def test_the_product_author_owns_company_name(self):
        self.assertEqual(self.fields['CompanyName'], 'Soul_Yield')

    def test_the_free_text_fields_only_credit_the_product_author(self):
        for key in ('LegalCopyright', 'Comments'):
            value = self.fields[key]
            self.assertIn('Soul_Yield', value, key)
            # 属性页是产品门面：上游作者与「upstream」字样都不许出现在这里。
            self.assertNotIn('LXG', value, key)
            self.assertNotIn('upstream', value.lower(), key)

    def test_the_upstream_mit_notice_survives_in_the_license_and_readme(self):
        """删掉属性页里的上游字样**不等于**免除 MIT 义务：LICENSE 与 README 必须留着。"""
        for name in ('LICENSE', 'README.md'):
            text = (ROOT / name).read_text(encoding='utf-8')
            self.assertIn('LXG', text, name)
            self.assertIn('MIT', text, name)

    def test_the_changed_fields_are_pure_ascii(self):
        """VERSIONINFO 走编译器代码页：非 ASCII 会让属性页乱码或直接构不出来。"""
        for key in ('CompanyName', 'LegalCopyright', 'Comments'):
            self.assertTrue(self.fields[key].isascii(), f'{key} 含非 ASCII: {self.fields[key]!r}')

    def test_the_fields_pinned_by_static_review_are_untouched(self):
        for key, expected in self.PINNED.items():
            self.assertEqual(self.fields[key], expected)
        self.assertEqual(self.fields['FileVersion'], '0.2.0')
        self.assertEqual(self.fields['ProductVersion'], '0.2.0')
        self.assertEqual(self.fields['OriginalFilename'], 'DeskArcade-0.2.0-win-x64.exe')


class ProductArtifactNameTests(unittest.TestCase):
    """``EXE_PATTERN`` 的版本段是可选的 —— 所以产物名必须由别处硬校验。"""

    def test_product_pattern_allows_missing_version(self):
        import re

        import dib.config as config

        self.assertTrue(re.fullmatch(config.EXE_PATTERN, 'DeskArcade.exe'),
                        '版本段本就是可选的：发布时可能不带版本')
        self.assertTrue(re.fullmatch(config.EXE_PATTERN, 'DeskArcade-0.1.0-win-x64.exe'))

    def test_build_script_hard_checks_the_version_segment(self):
        source = (ROOT / 'build.py').read_text(encoding='utf-8')
        self.assertIn("f'DeskArcade-{version}-win-x64.exe'", source)
        self.assertIn('产物名缺少版本段', source)


if __name__ == '__main__':
    unittest.main()
