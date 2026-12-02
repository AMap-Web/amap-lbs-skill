"""Service location and user credentials; no chargeable configuration probes."""
from __future__ import annotations

import getpass
import hashlib
import ipaddress
import os
import re
import sys
import warnings
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote, urlsplit, urlunsplit

from .common import SkillError, read_json, write_json

DEFAULT_BASE_URL = "https://aicloud.amap.com/rest/api/qianyu/mcp"
MAP_MODES = ("auto", "jsapi", "leaflet", "offline")
MAP_AWAITING_CHOICE = "awaiting_choice"
MAP_CHOICE_STAGE = "AWAITING_MAP_CHOICE"
MAP_DEFAULTS = {
    "mode": "auto", "js_api_key": "", "security_js_code": "", "security_proxy": "",
    "tile_url": "https://webrd01.is.autonavi.com/appmaptile?lang=zh_cn&size=1&scale=1&style=8&x={x}&y={y}&z={z}",
    "tile_attribution": "© 高德地图", "tile_coordinate_system": "gcj02",
}
MAP_ENVIRONMENT = {
    "mode": "QIANYU_MAP_MODE", "js_api_key": "QIANYU_MAP_JS_KEY",
    "security_js_code": "QIANYU_MAP_SECURITY_JS_CODE", "security_proxy": "QIANYU_MAP_SECURITY_PROXY",
    "tile_url": "QIANYU_MAP_TILE_URL",
    "tile_attribution": "QIANYU_MAP_TILE_ATTRIBUTION",
    "tile_coordinate_system": "QIANYU_MAP_TILE_COORDINATE_SYSTEM",
}
AUTH_GUIDE = {
    "setup": "在自己的终端运行随包脚本的 configure --key-only，按提示输入 Key。完成后在原任务运行 doctor。",
    "key": "https://lbs.amap.com/",
    "steps": "控制台 → 应用管理 → 我的应用 → 创建应用 → 添加 Web 服务 Key",
    "credits": "https://lbsai.amap.com/",
    "note": "使用 Key 所属账号充值积分；请勿在聊天中发送 Key。",
}


def normalize_base_url(value):
    try:
        if not isinstance(value, str) or any(c.isspace() or ord(c) < 32 for c in value):
            raise ValueError()
        parts = urlsplit(value)
        parts.port  # Validate a supplied port before saving an unusable address.
        if (parts.scheme not in ("http", "https") or not parts.hostname or parts.username
                or parts.password or parts.query or parts.fragment):
            raise ValueError()
    except ValueError:
        raise SkillError("INVALID_CONFIG", "服务地址须为不含凭据、查询参数的 HTTP(S) 地址")
    path = parts.path.rstrip("/")
    if not path:
        path = "/rest/api/qianyu/mcp"
    elif path == "/rest/api/qianyu":
        # Accept the previous Skill prefix as configuration only. Old receipts
        # retain their original URL and cannot be silently resubmitted via MCP.
        path += "/mcp"
    elif not path.endswith("/mcp"):
        raise SkillError("INVALID_CONFIG", "请配置完整 MCP 地址，例如 /rest/api/qianyu/mcp")
    return urlunsplit((parts.scheme, parts.netloc, path, "", ""))


def config_path():
    return Path(os.environ.get("QIANYU_CONFIG", str(Path.home() / ".config/qianyu/config.json"))).expanduser()


def auth_guide():
    return dict(AUTH_GUIDE, config_file=str(config_path().absolute()))


@dataclass
class Config:
    base_url: str
    api_key: str = field(repr=False)
    timeout: float = 30.0
    map_config: dict = field(default_factory=dict, repr=False)
    poi_query_timeout: float = 105.0

    @property
    def credential_id(self):
        return hashlib.sha256(self.api_key.encode()).hexdigest()

    def require_key(self):
        if not self.api_key:
            raise SkillError("AUTH_REQUIRED", "缺少高德 Web 服务 Key，请在自己的终端运行配置命令", details=auth_guide())


def _read_config(path=None):
    path = config_path() if path is None else path
    data = read_json(path) if path.exists() else {}
    if not isinstance(data, dict):
        raise SkillError("INVALID_CONFIG", "配置文件须为 JSON 对象")
    return data


def _business_key(key):
    if not isinstance(key, str) or any(c.isspace() or ord(c) < 32 for c in key):
        raise SkillError("INVALID_CONFIG", "业务 Key 格式无效，请重新配置")
    return key


def _timeout(value):
    try:
        timeout = float(value)
        if not 0 < timeout <= 300:
            raise ValueError()
    except (ValueError, TypeError, OverflowError):
        raise SkillError("INVALID_CONFIG", "timeout 须大于0且不超过300秒") from None
    return timeout


def _map_security(value, business_keys, *, root=True):
    if isinstance(value, dict):
        for name, child in value.items():
            if (re.sub(r"[^a-z]", "", str(name).lower()) == "securityjscode"
                    and not (root and name == "security_js_code")):
                raise SkillError("INVALID_CONFIG", "地图安全密钥只能通过 map.security_js_code 配置")
            _map_security(child, business_keys, root=False)
    elif isinstance(value, list):
        for child in value:
            _map_security(child, business_keys, root=False)
    elif isinstance(value, str):
        decoded = value
        for _ in range(3):
            if any(isinstance(private, str) and private and private in decoded for private in business_keys):
                raise SkillError("INVALID_CONFIG", "地图交付配置不能包含业务 Key，请使用独立浏览器凭据")
            for query in decoded.split("?", 1)[1:]:
                if any(re.sub(r"[^a-z]", "", pair.split("=", 1)[0].lower()) == "securityjscode"
                       for pair in query.split("&")):
                    raise SkillError("INVALID_CONFIG", "地图 URL 不得包含安全密钥，请使用 map.security_js_code")
            decoded = unquote(decoded)


def _validate_jsapi_credential(field, value, *, required=False):
    label = {"js_api_key": "JSAPI 浏览器 Key", "security_js_code": "JSAPI 安全密钥"}[field]
    if required and value == "":
        raise SkillError("INVALID_CONFIG", f"未输入{label}", details={"field": field})
    if not isinstance(value, str) or value and not re.fullmatch(r"[A-Za-z0-9_-]{8,128}", value):
        raise SkillError("INVALID_CONFIG", f"{label}格式无效：请只粘贴值本身，不带引号或其他符号",
                         details={"field": field})


def jsapi_auth_mode(map_config, *, strict=False):
    """Resolve configured JSAPI auth: prefer direct security code over legacy proxy."""
    key = map_config.get("js_api_key", "")
    code = map_config.get("security_js_code", "")
    proxy = map_config.get("security_proxy", "")
    try:
        _validate_jsapi_credential("js_api_key", key)
        _validate_jsapi_credential("security_js_code", code)
    except SkillError:
        if strict:
            raise
        return None
    if code:
        return "direct" if key else None
    try:
        if not isinstance(proxy, str):
            raise ValueError()
        if proxy:
            parsed = urlsplit(proxy)
            parsed.port
            if (parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password
                    or parsed.query or parsed.fragment or any(c.isspace() or ord(c) < 32 for c in proxy)):
                raise ValueError()
    except ValueError:
        if strict:
            raise SkillError("INVALID_CONFIG", "旧版 JSAPI 代理地址格式无效", details={"field": "security_proxy"}) from None
        return None
    return "proxy" if key and proxy else None


def _validate_tiles(settings):
    value = settings["tile_url"]
    try:
        if (not isinstance(value, str) or not 1 <= len(value) <= 8192
                or any(c.isspace() or ord(c) < 32 for c in value)
                or any(value.count("{" + name + "}") != 1 for name in ("z", "x", "y"))):
            raise ValueError()
        remainder = re.sub(r"\{[zxy]\}", "", value)
        if "{" in remainder or "}" in remainder:
            raise ValueError()
        parsed = urlsplit(value)
        parsed.port
        host = parsed.hostname
        if not host or parsed.username or parsed.password or parsed.fragment:
            raise ValueError()
        try:
            loopback = host == "localhost" or ipaddress.ip_address(host).is_loopback
        except ValueError:
            loopback = host == "localhost"
        if parsed.scheme != "https" and not (parsed.scheme == "http" and loopback):
            raise ValueError()
        for query_name in parsed.query.split("&"):
            if re.sub(r"[^a-z]", "", unquote(query_name.split("=", 1)[0]).lower()) == "securityjscode":
                raise ValueError()
    except ValueError:
        raise SkillError("INVALID_CONFIG", "tile_url 须为 HTTPS（本机可用 HTTP）瓦片模板，仅含各一次 {z}/{x}/{y}，不得含凭据或安全码") from None
    attribution = settings["tile_attribution"]
    if (not isinstance(attribution, str) or not 1 <= len(attribution) <= 2048
            or any(ord(c) < 32 or ord(c) == 127 for c in attribution)):
        raise SkillError("INVALID_CONFIG", "tile_attribution 须为1到2048字符的纯文本")
    if settings["tile_coordinate_system"] not in ("wgs84", "gcj02"):
        raise SkillError("INVALID_CONFIG", "tile_coordinate_system 仅支持 wgs84 或 gcj02")


def actual_map_mode(map_config):
    """Resolve a local presentation choice; availability is configuration-only."""
    settings = dict(MAP_DEFAULTS, **map_config)
    mode = settings["mode"]
    if mode == "auto":
        return "jsapi" if jsapi_auth_mode(settings) else MAP_AWAITING_CHOICE
    if mode == "jsapi" and not jsapi_auth_mode(settings):
        return "unavailable"
    return mode


def pending_map_delivery(result_path):
    return {"stage": MAP_CHOICE_STAGE, "result": str(result_path), "jsapi_available": False,
            "message": "结果已保存，待选择底图：推荐先配置高德 JSAPI，也可明确选择 Leaflet 瓦片。"}


def resolve_map_config(map_config, business_keys=(), map_mode=None, *, require_jsapi=True):
    """Validate the selected renderer without I/O or requiring a business Key."""
    _map_security(map_config, business_keys)
    if not isinstance(map_config, dict):
        if map_mode != "offline":
            raise SkillError("INVALID_CONFIG", "map 配置须为对象")
        map_config = {}
    settings = {name: map_config.get(name, default) for name, default in MAP_DEFAULTS.items()}
    if map_mode is not None:
        settings["mode"] = map_mode
    mode = settings["mode"]
    if mode not in MAP_MODES:
        raise SkillError("INVALID_CONFIG", "地图 mode 仅支持 auto/jsapi/leaflet/offline")
    if mode == "offline":
        return settings
    if mode in ("auto", "jsapi"):
        available = jsapi_auth_mode(settings, strict=True)
        if mode == "jsapi" and not available and require_jsapi:
            raise SkillError("INVALID_CONFIG", "已选择 jsapi，请配置独立的浏览器 Key 和安全密钥，或选择 leaflet/offline")
    if actual_map_mode(settings) == "leaflet":
        _validate_tiles(settings)
    return settings


def _map_settings(data, business_keys, use_environment=True, map_mode=None, *, require_jsapi=True):
    map_data = data.get("map", {})
    # Check the file too: environment overrides must not conceal private values.
    _map_security(map_data, business_keys)
    if not isinstance(map_data, dict):
        requested_mode = map_mode
        if requested_mode is None and use_environment:
            requested_mode = os.environ.get("QIANYU_MAP_MODE")
        if requested_mode != "offline":
            raise SkillError("INVALID_CONFIG", "map 配置须为对象")
        map_data = {}
    settings = dict(map_data)
    if use_environment:
        for field_name, variable in MAP_ENVIRONMENT.items():
            if variable in os.environ:
                settings[field_name] = os.environ[variable]
    return resolve_map_config(settings, business_keys, map_mode, require_jsapi=require_jsapi)


def _known_business_keys(data):
    return (data.get("api_key", ""), os.environ.get("QIANYU_API_KEY", ""))


def load_config(base_url=None, map_mode=None, *, require_jsapi=True):
    data = _read_config()
    key = _business_key(os.environ.get("QIANYU_API_KEY", data.get("api_key", "")))
    address = (base_url if base_url is not None else
               os.environ.get("QIANYU_BASE_URL") or data.get("base_url", DEFAULT_BASE_URL))
    return Config(normalize_base_url(address), key, _timeout(data.get("timeout", 30)),
                  _map_settings(data, _known_business_keys(data), map_mode=map_mode, require_jsapi=require_jsapi),
                  poi_query_timeout=_timeout(data.get("timeout", 105)))


def doctor(base_url=None):
    config = load_config(base_url, require_jsapi=False)
    auth_mode = jsapi_auth_mode(config.map_config)
    return {"python": sys.version.split()[0], "base_url": config.base_url, "transport": "mcp",
            "credentials": "configured_unverified" if config.api_key else "missing",
            "config_file": str(config_path().absolute()),
            "map": actual_map_mode(config.map_config), "map_mode": config.map_config["mode"],
            "jsapi_available": auth_mode is not None, "jsapi_auth": auth_mode,
            "network_checked": False, "guide": None if config.api_key else auth_guide()}


def load_map_config(map_mode=None):
    """Check browser-key separation without requiring valid business settings."""
    data = _read_config()
    return _map_settings(data, _known_business_keys(data), map_mode=map_mode)


def _check_environment(base_url):
    """A file edit cannot repair a malformed value that still wins in the environment."""
    try:
        if "QIANYU_API_KEY" in os.environ:
            _business_key(os.environ["QIANYU_API_KEY"])
    except SkillError:
        raise SkillError("INVALID_CONFIG", "请先修正或移除 QIANYU_API_KEY 环境变量") from None
    try:
        if base_url is None and os.environ.get("QIANYU_BASE_URL"):
            normalize_base_url(os.environ["QIANYU_BASE_URL"])
    except SkillError:
        raise SkillError("INVALID_CONFIG", "请先修正或移除 QIANYU_BASE_URL 环境变量，或显式传 --base-url") from None
    try:
        _map_settings({}, (), use_environment=True, require_jsapi=False)
    except SkillError:
        raise SkillError("INVALID_CONFIG", "请先修正或移除 QIANYU_MAP_MODE / QIANYU_MAP_JS_KEY / QIANYU_MAP_SECURITY_JS_CODE / QIANYU_MAP_SECURITY_PROXY / QIANYU_MAP_TILE_* 环境变量") from None


def _repair_map(data, business_keys):
    try:
        _map_settings(data, business_keys, use_environment=False)
        return dict(data.get("map", {}))
    except SkillError:
        choice = input("文件中的 map 配置无效；输入 offline、leaflet，或 replace 设置 JSAPI: ").strip().lower()
        if choice in ("offline", "leaflet"):
            return {"mode": choice}
        if choice not in ("replace", "jsapi"):
            raise SkillError("INVALID_CONFIG", "未替换无效 map 配置，文件未保存") from None
        settings = dict(_prompt_jsapi_credentials(), mode="jsapi")
        return _map_settings({"map": settings}, business_keys, use_environment=False)


def configure_key(config_file=None):
    """Prompt for the Web service Key and update only its private JSON field."""
    path = (Path(config_file).expanduser() if config_file is not None else config_path()).absolute()
    if not sys.stdin.isatty():
        raise SkillError("INTERACTIVE_REQUIRED", "请在自己的终端运行该命令并输入 Key",
                         details=dict(auth_guide(), config_file=str(path)))
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise SkillError("INVALID_CONFIG", "配置路径须指向普通文件；文件未保存")
    current = _read_config(path)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            key = _business_key(getpass.getpass("高德 Web 服务 Key（输入不显示）: "))
    except (getpass.GetPassWarning, EOFError, KeyboardInterrupt):
        raise SkillError("INTERACTIVE_REQUIRED", "未读取 Key，请在自己的终端重试；文件未保存") from None
    if not key:
        raise SkillError("INVALID_CONFIG", "Key 不能为空；文件未保存")
    map_config = current.get("map")
    browser_fields = ("js_api_key", "security_js_code")
    browser_credentials = [os.environ.get(MAP_ENVIRONMENT[name]) for name in browser_fields]
    if isinstance(map_config, dict):
        browser_credentials.extend(map_config.get(name) for name in browser_fields)
    if any(isinstance(value, str) and key in value for value in browser_credentials):
        raise SkillError("INVALID_CONFIG", "Web 服务 Key 不能与 JSAPI 浏览器凭据混用；文件未保存")
    current["api_key"] = key
    write_json(path, current)
    return {"configured": True, "config_file": str(path), "network_checked": False}


def _prompt_jsapi_credentials():
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            key = getpass.getpass("高德 Web 端（JS API）Key（输入不显示）: ").strip()
            _validate_jsapi_credential("js_api_key", key, required=True)
            code = getpass.getpass("高德 JSAPI 安全密钥（输入不显示；生成的 HTML 请勿外发）: ").strip()
            _validate_jsapi_credential("security_js_code", code, required=True)
    except (getpass.GetPassWarning, EOFError, KeyboardInterrupt):
        raise SkillError("INTERACTIVE_REQUIRED", "未读取完整 JSAPI 配置，请在自己的终端重试；文件未保存") from None
    return {"js_api_key": key, "security_js_code": code}


def configure_jsapi(config_file=None):
    """Update browser credentials only; keep the user's existing map choice."""
    path = (Path(config_file).expanduser() if config_file is not None else config_path()).absolute()
    if not sys.stdin.isatty():
        raise SkillError("INTERACTIVE_REQUIRED", "请在自己的终端运行该命令并输入 JSAPI 配置",
                         details={"config_file": str(path)})
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise SkillError("INVALID_CONFIG", "配置路径须指向普通文件；文件未保存")
    current = _read_config(path)
    map_config = current.get("map", {})
    if not isinstance(map_config, dict):
        raise SkillError("INVALID_CONFIG", "现有 map 配置须为对象；文件未保存")
    updated_map = dict(map_config, **_prompt_jsapi_credentials())
    business_keys = _known_business_keys(current)
    _map_security(updated_map, business_keys)
    if jsapi_auth_mode(updated_map, strict=True) != "direct":
        raise SkillError("INVALID_CONFIG", "请输入独立的 JSAPI 浏览器 Key 和安全密钥；文件未保存")
    current["map"] = updated_map
    write_json(path, current)
    overrides = [MAP_ENVIRONMENT[name] for name in ("js_api_key", "security_js_code")
                 if MAP_ENVIRONMENT[name] in os.environ]
    return {"configured": True, "config_file": str(path), "environment_overrides": overrides,
            "network_checked": False, "note": "在原任务运行 doctor 确认读取到 JSAPI 配置。直连报告含安全密钥，仅供本地使用，请勿外发或公开发布。"}


def configure(base_url=None):
    if not sys.stdin.isatty():
        raise SkillError("INTERACTIVE_REQUIRED", "configure 需在本地交互终端运行；也可自行设置 QIANYU_API_KEY 或编辑配置文件",
                         details=auth_guide())
    current = _read_config()
    _check_environment(base_url)
    try:
        stored_key = _business_key(current.get("api_key", ""))
    except SkillError:
        stored_key = ""
    value = getpass.getpass("Web 服务 Key（输入隐藏，留空保留文件中的有效 Key；环境变量仍优先）: ")
    key = _business_key(value or stored_key)
    if not os.environ.get("QIANYU_API_KEY", key):
        raise SkillError("INVALID_CONFIG", "未提供有效 Key", details=auth_guide())
    address = base_url if base_url is not None else current.get("base_url", DEFAULT_BASE_URL)
    try:
        address = normalize_base_url(address)
    except SkillError:
        if base_url is not None:
            raise
        address = normalize_base_url(input("文件中的 base_url 无效；请输入完整 MCP 地址（必填，不自动换地址）: ").strip())
    try:
        timeout = _timeout(current.get("timeout", 30))
    except SkillError:
        timeout = _timeout(input("文件中的 timeout 无效；输入大于0且不超过300秒（留空恢复30秒）: ").strip() or 30)
    business_keys = (key,) + _known_business_keys(current)
    map_config = _repair_map(current, business_keys)
    data = {"base_url": address, "api_key": key, "map": map_config}
    if "timeout" in current:
        data["timeout"] = timeout
    try:
        _map_settings(data, business_keys)
    except SkillError:
        raise SkillError("INVALID_CONFIG", "地图配置无效或与业务 Key 冲突，请检查文件及 QIANYU_MAP_* 环境变量；文件未保存") from None
    path = config_path()
    write_json(path, data)
    overrides = [name for name in ("QIANYU_API_KEY", "QIANYU_BASE_URL", *MAP_ENVIRONMENT.values()) if name in os.environ]
    return {"configured": True, "config": str(path), "base_url": address,
            "environment_overrides": overrides,
            "note": "已保存文件配置；列出的环境变量在后续运行时仍优先，不会被 configure 修改"}
