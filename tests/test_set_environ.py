import os
import sys
import unittest
from unittest.mock import MagicMock, patch

if not sys.platform.startswith('win'):
    raise unittest.SkipTest('not on Windows')

from proxyUtil import os_settings, wpad
from proxyUtil.api import virtualProxyEnviron
from proxyUtil.parser import MalformedPacError, PACFile

PAC_JS = 'function FindProxyForURL(url, host) { return "PROXY pac.local:8080"; }'
PAC_PROXY = 'http://pac.local:8080'


class TestSetEnviron(unittest.TestCase):
    def setUp(self):
        self.registry = {}

        def query(key, name):
            if name not in self.registry:
                raise FileNotFoundError(name)
            return self.registry[name], None

        env = {k: v for k, v in os.environ.items() if k.upper() not in ('HTTP_PROXY', 'HTTPS_PROXY')}
        self._start(patch.dict(os.environ, env, clear=True))
        self.open_key = self._start(patch('proxyUtil.api.winreg.OpenKeyEx', return_value=MagicMock()))
        self._start(patch('proxyUtil.api.winreg.QueryValueEx', side_effect=query))
        self.autodetect = self._start(patch('proxyUtil.api.autodetect_enabled', return_value=True))
        self.get_pac = self._start(patch('proxyUtil.api.get_pac', return_value=None))

    def _start(self, patcher):
        mocked = patcher.start()
        self.addCleanup(patcher.stop)
        return mocked

    def assert_proxy(self, expected):
        self.assertEqual(os.environ.get('HTTP_PROXY'), expected)
        self.assertEqual(os.environ.get('HTTPS_PROXY'), expected)

    def test_manual_proxy_skips_pac(self):
        self.registry = {'ProxyEnable': 1, 'ProxyServer': 'manual.local:80'}
        virtualProxyEnviron().set_environ()
        self.assert_proxy('manual.local:80')
        self.get_pac.assert_not_called()

    def test_disabled_manual_proxy_is_ignored(self):
        self.registry = {'ProxyEnable': 0, 'ProxyServer': 'manual.local:80'}
        virtualProxyEnviron().set_environ()
        self.assert_proxy(None)

    def test_wpad_follows_autodetect(self):
        for enabled in (True, False):
            with self.subTest(enabled=enabled):
                self.autodetect.return_value = enabled
                virtualProxyEnviron().set_environ()
                self.get_pac.assert_called_with(from_dns=enabled)

    def test_pac_is_applied_without_proxy_server(self):
        self.get_pac.return_value = PACFile(PAC_JS)
        for registry in ({}, {'ProxyEnable': 0}, {'ProxyEnable': 1}, {'ProxyEnable': 1, 'ProxyServer': ''}):
            with self.subTest(registry=registry):
                self.registry = registry
                v = virtualProxyEnviron()
                v.set_environ()
                self.assert_proxy(PAC_PROXY)
                v.unset_environ()
                self.assert_proxy(None)

    def test_missing_registry_key(self):
        self.open_key.side_effect = FileNotFoundError()
        virtualProxyEnviron().set_environ()
        self.assert_proxy(None)

    def test_pac_errors_are_ignored(self):
        for error in (OSError(), UnicodeDecodeError('cp932', b'\x81', 0, 1, 'error')):
            with self.subTest(error=error):
                self.get_pac.side_effect = error
                with self.assertWarns(UserWarning):
                    virtualProxyEnviron().set_environ()
                self.assert_proxy(None)

    def test_malformed_pac_is_ignored(self):
        self.get_pac.side_effect = MalformedPacError()
        with self.assertWarns(UserWarning):
            virtualProxyEnviron().set_environ()
        self.assert_proxy(None)

    def test_unexpected_loading_error_is_ignored(self):
        # NUL文字を含むPACは、MalformedPacErrorではなくValueErrorになる
        self.get_pac.side_effect = lambda **kwargs: PACFile(PAC_JS + '\0')
        with self.assertWarns(UserWarning):
            virtualProxyEnviron().set_environ()
        self.assert_proxy(None)

    def test_unusable_pac_result_is_ignored(self):
        # 読み込み時の試験呼び出し（host == "0.0.0.0"）は成功し、実際の評価で問題が起きるPAC
        for result in ('return "";', 'return "FOO x:1";', 'return null;', 'throw new Error("x");'):
            with self.subTest(result=result):
                self.get_pac.return_value = PACFile(
                    'function FindProxyForURL(url, host) { if (host == "0.0.0.0") return "DIRECT"; %s }' % result)
                with self.assertWarns(UserWarning):
                    virtualProxyEnviron().set_environ()
                self.assert_proxy(None)

    def test_explicit_server(self):
        self.registry = {'ProxyEnable': 1, 'ProxyServer': 'manual.local:80'}
        virtualProxyEnviron().set_environ('explicit.local', 3128)
        self.assert_proxy('explicit.local:3128')
        self.get_pac.assert_not_called()


class TestLocalFqdn(unittest.TestCase):
    def test_getfqdn_is_not_used(self):
        with patch('proxyUtil.wpad.socket.getfqdn') as getfqdn:
            self.assertTrue(wpad.get_local_fqdns())
            getfqdn.assert_not_called()

    def test_fallback_when_api_fails(self):
        with patch('proxyUtil.wpad.ctypes.WinDLL') as dll, \
                patch('proxyUtil.wpad.socket.getfqdn', return_value='host.dns.local'):
            dll.return_value.GetComputerNameExW.return_value = 0
            self.assertEqual(wpad.proxy_urls_from_dns(),
                             ['http://wpad.dns.local/wpad.dat', 'http://wpad.local/wpad.dat'])


    def _urls(self, name, suffixes, autodetect=True):
        with patch('proxyUtil.wpad._fqdn_from_windows', return_value=name), \
                patch('proxyUtil.wpad._dns_suffixes_from_windows', return_value=suffixes), \
                patch('proxyUtil.wpad.autodetect_enabled', return_value=autodetect), \
                patch('proxyUtil.wpad.socket.getfqdn', return_value='pc.fallback.local'):
            return wpad.proxy_urls_from_dns()

    def test_connection_suffix_is_used(self):
        self.assertEqual(self._urls('pc', ['corp.example.com']),
                         ['http://wpad.corp.example.com/wpad.dat', 'http://wpad.example.com/wpad.dat'])

    def test_primary_name_comes_first_without_duplicates(self):
        self.assertEqual(self._urls('pc.a.example.com', ['b.example.com', 'a.example.com']),
                         ['http://wpad.a.example.com/wpad.dat', 'http://wpad.example.com/wpad.dat',
                          'http://wpad.b.example.com/wpad.dat'])

    def test_no_domain(self):
        # 遅いsocket.getfqdn()には頼らない
        self.assertEqual(self._urls('pc', []), [])

    def test_public_suffix_is_not_used(self):
        for suffix in ('network', 'DEV', 'com', 'co.jp', 'duckdns.org', 'kawasaki.jp', 'Kobe.jp', 'ck',
                       'compute.amazonaws.com'):
            with self.subTest(suffix=suffix):
                self.assertEqual(self._urls('pc', [suffix]), [])
                self.assertEqual(self._urls('pc.' + suffix, []), [])
                with patch('proxyUtil.wpad.socket.getfqdn', return_value='pc.' + suffix), \
                        patch('proxyUtil.wpad._fqdn_from_windows', return_value=None):
                    self.assertEqual(wpad.proxy_urls_from_dns(), [])

    def test_search_stops_below_public_suffix(self):
        for domain in ('home.duckdns.org', 'city.kawasaki.jp', 'example.co.jp'):
            with self.subTest(domain=domain):
                expected = ['http://wpad.%s/wpad.dat' % domain]
                self.assertEqual(self._urls('pc', [domain]), expected)
                self.assertEqual(self._urls('pc.' + domain, []), expected)

    def test_internal_suffix_is_used(self):
        for suffix in ('lan', 'local'):
            with self.subTest(suffix=suffix):
                self.assertEqual(self._urls('pc', [suffix]), ['http://wpad.%s/wpad.dat' % suffix])

    def test_invalid_suffix_is_ignored(self):
        for suffix in ('[bad', 'a..b', 'a b.local', 'x/y', 'user@example.com', 'example.com:80',
                       'a' * 64 + '.local', '.'.join(['a' * 60] * 5)):
            with self.subTest(suffix=suffix):
                self.assertEqual(self._urls('pc', [suffix, 'corp.example.co.jp']),
                                 ['http://wpad.corp.example.co.jp/wpad.dat', 'http://wpad.example.co.jp/wpad.dat'])

    def test_suffix_is_not_used_when_autodetect_is_disabled(self):
        self.assertEqual(self._urls('pc', ['corp.example.com'], autodetect=False), [])
        # PC自体に登録された名前は、これまでどおり使う
        self.assertEqual(self._urls('pc.a.example.com', ['b.example.com'], autodetect=False),
                         ['http://wpad.a.example.com/wpad.dat', 'http://wpad.example.com/wpad.dat'])

    def test_fallback_when_suffixes_are_unavailable(self):
        self.assertEqual(self._urls('pc', None),
                         ['http://wpad.fallback.local/wpad.dat', 'http://wpad.local/wpad.dat'])

    def test_real_suffix_api(self):
        self.assertIsInstance(wpad._dns_suffixes_from_windows(), list)


class TestAutodetectEnabled(unittest.TestCase):
    def test_real_api(self):
        self.assertIsInstance(os_settings.autodetect_enabled(), bool)

    def test_api_failure_keeps_discovery(self):
        with patch('proxyUtil.os_settings.ctypes.WinDLL') as dll:
            dll.return_value.WinHttpGetIEProxyConfigForCurrentUser.return_value = 0
            self.assertTrue(os_settings.autodetect_enabled())


if __name__ == '__main__':
    unittest.main()
