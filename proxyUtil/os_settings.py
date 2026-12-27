"""
Tools for getting the configured PAC file URL out of the OS settings.
"""
import ctypes
import platform
from sys import version_info


if version_info[0] == 2:
    from urlparse import urlparse  # noqa
    from urllib import unquote  # noqa
else:
    from urllib.parse import urlparse, unquote  # noqa


#: True if running on Windows.
ON_WINDOWS = platform.system() == 'Windows'

#: True if running on macOS/OSX.
ON_DARWIN = platform.system() == 'Darwin'

if ON_WINDOWS:
    try:
        import winreg
    except ImportError:
        import _winreg as winreg  # PY2.

if ON_DARWIN:
    import SystemConfiguration


def autoconfig_url_from_registry():
    """
    Get the PAC ``AutoConfigURL`` value from the Windows Registry.
    This setting is visible as the "use automatic configuration script" field in
    Internet Options > Connection > LAN Settings.

    :return: The value from the registry, or None if the value isn't configured or available.
        Note that it may be local filesystem path instead of a URL.
    :rtype: str|None
    :raises NotWindowsError: If called on a non-Windows platform.
    """
    if not ON_WINDOWS:
        raise NotWindowsError()

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            'Software\\Microsoft\\Windows\\CurrentVersion\\Internet Settings') as key:
            return winreg.QueryValueEx(key, 'AutoConfigURL')[0]
    except WindowsError:
        return  # Key or value not found.


class _IEProxyConfig(ctypes.Structure):
    """WINHTTP_CURRENT_USER_IE_PROXY_CONFIG構造体"""
    # 文字列は後でGlobalFreeに渡すため、ポインターのまま受け取る。
    _fields_ = [
        ('fAutoDetect', ctypes.c_int),
        ('lpszAutoConfigUrl', ctypes.c_void_p),
        ('lpszProxy', ctypes.c_void_p),
        ('lpszProxyBypass', ctypes.c_void_p),
    ]


def autodetect_enabled():
    """
    Windowsの「設定を自動的に検出する」が有効かどうかを取得する。
    レジストリーのAutoDetectは、有効でも値が存在しないことがあるため使わない。

    :return: 有効ならTrue。状態を取得できない場合も、探索の機会を失わないようにTrueを返す。
    :rtype: bool
    :raises NotWindowsError: Windows以外で呼び出した場合。
    """
    if not ON_WINDOWS:
        raise NotWindowsError()

    get_config = ctypes.WinDLL('winhttp').WinHttpGetIEProxyConfigForCurrentUser
    get_config.argtypes = [ctypes.POINTER(_IEProxyConfig)]
    get_config.restype = ctypes.c_int
    config = _IEProxyConfig()
    if not get_config(ctypes.byref(config)):
        return True

    global_free = ctypes.WinDLL('kernel32').GlobalFree
    global_free.argtypes = [ctypes.c_void_p]
    global_free.restype = ctypes.c_void_p
    for pointer in (config.lpszAutoConfigUrl, config.lpszProxy, config.lpszProxyBypass):
        if pointer:
            global_free(pointer)
    return bool(config.fAutoDetect)


def autoconfig_url_from_preferences():
    """
    Get the PAC ``AutoConfigURL`` value from the macOS System Preferences.
    This setting is visible as the "URL" field in
    System Preferences > Network > Advanced... > Proxies > Automatic Proxy Configuration.

    :return: The value from the registry, or None if the value isn't configured or available.
        Note that it may be local filesystem path instead of a URL.
    :rtype: str|None
    :raises NotDarwinError: If called on a non-macOS/OSX platform.
    """
    if not ON_DARWIN:
        raise NotDarwinError()

    try:
        config = SystemConfiguration.SCDynamicStoreCopyProxies(None)
    except AttributeError:
        return  # Key or value not found.

    if all(('ProxyAutoConfigEnable' in config,
            'ProxyAutoConfigURLString' in config,
            not config.get('ProxyAutoDiscoveryEnable', 0))):
        # Only return a value if it is enabled, not empty, and auto discovery is disabled.
        return str(config['ProxyAutoConfigURLString'])


def file_url_to_local_path(file_url):
    """
    Parse a ``AutoConfigURL`` value with ``file://`` scheme into a usable local filesystem path.

    :param file_url: Must start with ``file://``.
    :return: A local filesystem path. It might not exist.
    """
    parts = urlparse(file_url)
    path = unquote(parts.path)
    if path.startswith('/') and not path.startswith('//'):
        if ON_DARWIN:
            return path
        if len(parts.netloc) == 2 and parts.netloc[1] == ':':  # Drive letter and colon.
            return parts.netloc + path
        return 'C:' + path  # Assume C drive if it's just a path starting with /.
    if len(path) > 2 and path[1] == ':':
        return path


class NotWindowsError(Exception):
    def __init__(self):
        super(NotWindowsError, self).__init__("Platform is not Windows.")


class NotDarwinError(Exception):
    def __init__(self):
        super(NotDarwinError, self).__init__("Platform is not macOS/OSX.")
