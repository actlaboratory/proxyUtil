"""
Tools for the Web Proxy Auto-Discovery Protocol.
"""
import ctypes
import re
import socket

from tld import get_tld
from tld.exceptions import TldDomainNotFound

from proxyUtil.os_settings import ON_WINDOWS, autodetect_enabled

# COMPUTER_NAME_FORMATのComputerNameDnsFullyQualified
_COMPUTER_NAME_DNS_FULLY_QUALIFIED = 3


def _fqdn_from_windows():
    """
    ネットワークに問い合わせずに、このPCの完全修飾ドメイン名を取得する。

    :return: 完全修飾ドメイン名。ドメインがなければホスト名のみ。取得できなければNone。
    :rtype: str|None
    """
    get_name = ctypes.WinDLL('kernel32').GetComputerNameExW
    get_name.argtypes = [ctypes.c_int, ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_ulong)]
    get_name.restype = ctypes.c_int
    size = ctypes.c_ulong(1024)
    buf = ctypes.create_unicode_buffer(size.value)
    if not get_name(_COMPUTER_NAME_DNS_FULLY_QUALIFIED, buf, ctypes.byref(size)):
        return None
    return buf.value or None


class _AdapterAddresses(ctypes.Structure):
    """IP_ADAPTER_ADDRESSES構造体のうち、OperStatusまでの部分"""


_AdapterAddresses._fields_ = [
    ('Length', ctypes.c_ulong),
    ('IfIndex', ctypes.c_ulong),
    ('Next', ctypes.POINTER(_AdapterAddresses)),
    ('AdapterName', ctypes.c_char_p),
    ('FirstUnicastAddress', ctypes.c_void_p),
    ('FirstAnycastAddress', ctypes.c_void_p),
    ('FirstMulticastAddress', ctypes.c_void_p),
    ('FirstDnsServerAddress', ctypes.c_void_p),
    ('DnsSuffix', ctypes.c_wchar_p),
    ('Description', ctypes.c_wchar_p),
    ('FriendlyName', ctypes.c_wchar_p),
    ('PhysicalAddress', ctypes.c_ubyte * 8),
    ('PhysicalAddressLength', ctypes.c_ulong),
    ('Flags', ctypes.c_ulong),
    ('Mtu', ctypes.c_ulong),
    ('IfType', ctypes.c_ulong),
    ('OperStatus', ctypes.c_int),
]

_ERROR_SUCCESS = 0
_ERROR_BUFFER_OVERFLOW = 111
_ERROR_NO_DATA = 232
_IF_OPER_STATUS_UP = 1
# ユニキャスト、エニーキャスト、マルチキャスト、DNSサーバー、表示名の取得を省く。
_GAA_SKIP_FLAGS = 0x1 | 0x2 | 0x4 | 0x8 | 0x20


def _dns_suffixes_from_windows():
    """
    接続中のネットワークアダプターに設定されている、接続ごとのDNSサフィックスを取得する。
    Windowsが保持している情報を読むだけで、ネットワークには問い合わせない。

    :return: DNSサフィックスのリスト。取得できなければNone。
    :rtype: list[str]|None
    """
    get_addresses = ctypes.WinDLL('iphlpapi').GetAdaptersAddresses
    get_addresses.argtypes = [ctypes.c_ulong, ctypes.c_ulong, ctypes.c_void_p, ctypes.c_void_p,
                              ctypes.POINTER(ctypes.c_ulong)]
    get_addresses.restype = ctypes.c_ulong
    size = ctypes.c_ulong(16 * 1024)
    # 必要なサイズは呼び出しの間に変わることがあるため、数回試す。
    for _ in range(3):
        buf = ctypes.create_string_buffer(size.value)
        result = get_addresses(0, _GAA_SKIP_FLAGS, None, buf, ctypes.byref(size))
        if result != _ERROR_BUFFER_OVERFLOW:
            break
    if result == _ERROR_NO_DATA:
        return []
    if result != _ERROR_SUCCESS:
        return None

    suffixes = []
    adapter = ctypes.cast(buf, ctypes.POINTER(_AdapterAddresses))
    while adapter:
        item = adapter.contents
        suffix = (item.DnsSuffix or '').strip('.')
        if item.OperStatus == _IF_OPER_STATUS_UP and suffix and suffix not in suffixes:
            suffixes.append(suffix)
        adapter = item.Next
    return suffixes


# 1～63文字の英数字、ハイフン、下線からなるラベルを点でつないだもの。国際化ドメイン名はPunycodeで表される。
_DOMAIN_PATTERN = re.compile(r'[a-z0-9_-]{1,63}(\.[a-z0-9_-]{1,63})*', re.IGNORECASE | re.ASCII)
_MAX_DOMAIN_LENGTH = 253


def _is_usable_suffix(host, suffix):
    """
    接続ごとのDNSサフィックスを、PACの探索に使ってよいかどうかを調べる。
    不正な名前はURLとして扱えないため使わない。

    :param str host: サフィックスを付けるホスト名。
    :param str suffix: 調べるDNSサフィックス。
    :rtype: bool
    """
    return len(host) + 1 + len(suffix) <= _MAX_DOMAIN_LENGTH and bool(_DOMAIN_PATTERN.fullmatch(suffix))


def _is_public_suffix(suffix):
    """
    「dev」や「co.jp」のように、第三者がその直下に名前を登録できるドメインかどうかを調べる。

    :param str suffix: 調べるDNSサフィックス。
    :rtype: bool
    """
    if not suffix:
        return False  # ドメインがなければ、時間のかかる公開サフィックスの一覧の読み込みを省く。
    try:
        # DNSサフィックス自体はドメインとして解析できないことがあるため、仮のホスト名を付ける。
        parsed = get_tld('http://x.' + suffix, as_object=True, search_private=True)
    except ValueError:  # 公開サフィックスを含まない、または名前が不正（tldの例外もValueErrorの派生）
        return False
    # 「*.kawasaki.jp」のようなワイルドカードの規則では、仮のホスト名を含む「x.kawasaki.jp」が返る。
    return parsed.tld.lower() in (suffix.lower(), 'x.' + suffix.lower())


def get_local_fqdns():
    """
    このPCの完全修飾ドメイン名の候補を取得する。
    socket.getfqdn()は名前解決で数秒かかることがあるため、Windowsでは先にAPIから取得する。
    APIが成功すれば、ドメインが見つからなくてもsocket.getfqdn()は使わない。
    ドメインが公開サフィックスの名前は、第三者のPACを取得するおそれがあるため除外する。
    接続ごとのDNSサフィックスは接続先のネットワークが決めるため、Windowsの自動検出が有効な場合だけ使う。

    :return: PC自体に登録された名前、接続ごとのDNSサフィックスを付けた名前の順に並べたリスト。
    :rtype: list[str]
    """
    return [name for name in _local_fqdn_candidates() if not _is_public_suffix(name.partition('.')[2])]


def _local_fqdn_candidates():
    """公開サフィックスかどうかを確認する前の、完全修飾ドメイン名の候補を取得する。"""
    if ON_WINDOWS:
        name = _fqdn_from_windows()
        suffixes = _dns_suffixes_from_windows() if autodetect_enabled() else []
        if name and suffixes is not None:
            host = name.split('.')[0]
            return [name] + [host + '.' + suffix for suffix in suffixes if _is_usable_suffix(host, suffix)]
    return [socket.getfqdn()]


def proxy_urls_from_dns(local_hostname=None):
    """
    Generate URLs from which to look for a PAC file, based on a hostname.
    Fully-qualified hostnames are checked against the Mozilla Public Suffix List to ensure that
    generated URLs don't go outside the scope of the organization.
    If the fully-qualified hostname doesn't have a recognized TLD,
    such as in the case of intranets with '.local' or '.internal',
    the TLD is assumed to be the part following the rightmost dot.

    :param str local_hostname: Hostname to use for generating the WPAD URLs.
        If not provided, the local hostname and connection-specific DNS suffixes are used.
    :return: PAC URLs to try in order, according to the WPAD protocol.
        If the hostname isn't qualified or is otherwise invalid, an empty list is returned.
    :rtype: list[str]
    """
    if not local_hostname:
        urls = []
        for name in get_local_fqdns():
            for url in _proxy_urls_from_hostname(name):
                if url not in urls:
                    urls.append(url)
        return urls
    return _proxy_urls_from_hostname(local_hostname)


def _proxy_urls_from_hostname(local_hostname):
    """1つのホスト名からPACのURLの候補を作る。ドメインがない場合や不正な場合は空のリストを返す。"""
    if '.' not in local_hostname or len(local_hostname) < 3 or \
            local_hostname.startswith('.') or local_hostname.endswith('.'):
        return []
    try:
        parsed = get_tld('http://' + local_hostname, as_object=True)
        subdomain, tld = parsed.subdomain, parsed.fld
    except TldDomainNotFound:
        final_dot_index = local_hostname.rfind('.')
        subdomain, tld = local_hostname[0:final_dot_index], local_hostname[final_dot_index+1:]
    except ValueError:  # ホスト名として不正
        return []
    return wpad_search_urls(subdomain, tld)


def wpad_search_urls(subdomain_or_host, fld):
    """
    Generate URLs from which to look for a PAC file, based on the subdomain and TLD parts of
    a fully-qualified host name.

    :param str subdomain_or_host: Subdomain portion of the fully-qualified host name.
        For foo.bar.example.com, this is foo.bar.
    :param str fld: FLD portion of the fully-qualified host name.
        For foo.bar.example.com, this is example.com. 
    :return: PAC URLs to try in order, according to the WPAD protocol.
    :rtype: list[str]
    """
    parts = subdomain_or_host.split('.')
    search_urls = []
    for i in range(1, len(parts)+1):
        # Chop off host and move up the subdomain hierarchy.
        url = 'http://wpad.{}/wpad.dat'.format('.'.join(parts[i:] + [fld]))
        search_urls.append(url)

    return search_urls
