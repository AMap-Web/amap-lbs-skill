"""Key-authenticated, bounded MCP-over-HTTP calls; tool submissions are never retried."""
from __future__ import annotations

import json
import socket
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from . import __version__
from .catalog import POI_SYNC_FIELDS, get_action
from .common import SkillError, redact

MAX_RESPONSE_BYTES = 32 * 1024 * 1024
PROTOCOL_VERSION = "2025-06-18"
SUPPORTED_PROTOCOL_VERSIONS = frozenset(("2025-03-26", "2025-06-18", "2025-11-25"))


def _json(raw):
    def unique(pairs):
        value = {}
        for key, item in pairs:
            if key in value:
                raise ValueError("duplicate JSON field")
            value[key] = item
        return value
    return json.loads(raw, object_pairs_hook=unique,
                      parse_constant=lambda _: (_ for _ in ()).throw(ValueError("non-finite JSON number")))


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class GatewayRefusal(SkillError):
    """The access layer rejected this request before forwarding it to MCP."""


class Client:
    def __init__(self, config):
        self.config = config
        self.opener = build_opener(NoRedirect())
        self._initialized = False
        self._protocol_version = None
        self._session_id = None
        self._next_id = 0

    def prepare(self, timeout=None):
        """Complete handshake before the runner marks a paid tool as dispatching."""
        self.config.require_key()
        self._initialize(timeout)

    def call(self, action, arguments, request_id=None, timeout=None):
        spec = get_action(action)
        self.prepare(timeout)
        container = spec.get("argument_container")
        params = {container: arguments} if container else dict(arguments)
        if request_id is not None:
            params["requestId"] = request_id
        if timeout is None and spec["name"] in POI_SYNC_FIELDS:
            timeout = self.config.poi_query_timeout
        result = self._rpc("tools/call", {"name": spec["tool_name"], "arguments": params}, timeout)
        return self._tool_result(result)

    def _initialize(self, timeout):
        if self._initialized:
            return
        # A retry after an incomplete handshake must start without a stale session.
        self._protocol_version = self._session_id = None
        result = self._rpc("initialize", {
            "protocolVersion": PROTOCOL_VERSION, "capabilities": {},
            "clientInfo": {"name": "qianyu-skill", "version": __version__},
        }, timeout)
        version = result.get("protocolVersion")
        capabilities = result.get("capabilities")
        if version not in SUPPORTED_PROTOCOL_VERSIONS:
            raise SkillError("PROTOCOL_ERROR", "MCP 服务返回不支持的协议版本")
        if not isinstance(capabilities, dict) or not isinstance(capabilities.get("tools"), dict):
            raise SkillError("PROTOCOL_ERROR", "MCP 服务未声明工具调用能力")
        self._protocol_version = version
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized"}, timeout)
        self._initialized = True

    def _rpc(self, method, params, timeout):
        self._next_id += 1
        request_id = self._next_id
        envelope = self._post({"jsonrpc": "2.0", "id": request_id,
                               "method": method, "params": params}, timeout)
        if (not isinstance(envelope, dict) or envelope.get("jsonrpc") != "2.0"
                or type(envelope.get("id")) is not int or envelope["id"] != request_id
                or ("result" in envelope) == ("error" in envelope)):
            raise SkillError("PROTOCOL_ERROR", "MCP 响应编号或包络不匹配")
        if "error" in envelope:
            error = envelope["error"]
            if not isinstance(error, dict):
                raise SkillError("PROTOCOL_ERROR", "MCP 错误包络不是对象")
            self._raise_service_error(error, "MCP_RPC_ERROR")
        result = envelope["result"]
        if not isinstance(result, dict):
            raise SkillError("PROTOCOL_ERROR", "MCP 响应结果不是对象")
        return result

    def _post(self, payload, timeout):
        headers = {"key": self.config.api_key, "Accept": "application/json, text/event-stream",
                   "Content-Type": "application/json", "User-Agent": "qianyu-skill/" + __version__}
        if self._protocol_version:
            headers["MCP-Protocol-Version"] = self._protocol_version
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id
        request = Request(self.config.base_url, data=json.dumps(
            payload, ensure_ascii=False, allow_nan=False).encode("utf-8"), headers=headers, method="POST")
        try:
            try:
                response = self.opener.open(request, timeout=timeout or self.config.timeout)
                http_status = response.status
            except HTTPError as exc:
                response, http_status = exc, exc.code
            with response:
                media_type = response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
                if http_status == 200 and media_type == "text/event-stream":
                    envelope = self._read_sse(response)
                else:
                    raw = response.read(MAX_RESPONSE_BYTES + 1)
                    if len(raw) > MAX_RESPONSE_BYTES:
                        raise SkillError("PROTOCOL_ERROR", "响应过大，保留原操作后排查",
                                         details={"http_status": http_status})
                    if http_status != 200:
                        if http_status == 202 and "id" not in payload and not raw.strip():
                            return None
                        self._http_error(raw, http_status)
                    if media_type != "application/json":
                        raise SkillError("PROTOCOL_ERROR", "MCP 服务未返回 JSON 或事件流响应")
                    try:
                        envelope = _json(raw)
                    except (ValueError, UnicodeError) as exc:
                        raise SkillError("PROTOCOL_ERROR", "服务返回非 JSON 响应",
                                         details={"http_status": http_status}) from exc
                self._check_gateway_refusal(envelope, http_status)
                if payload.get("method") == "initialize":
                    session = response.headers.get("Mcp-Session-Id")
                    if session:
                        if len(session) > 1024 or any(ord(c) < 33 or ord(c) > 126 for c in session):
                            raise SkillError("PROTOCOL_ERROR", "MCP 会话标识无效")
                        self._session_id = session
                if "id" not in payload:
                    raise SkillError("PROTOCOL_ERROR", "MCP 通知未返回空的 HTTP 202 响应")
                return envelope
        except (URLError, OSError, socket.timeout, HTTPException) as exc:
            message = ("连接中断或超时；提交可能已受理，请保留原操作编号"
                       if payload.get("method") == "tools/call" else "MCP 握手连接中断或超时，工具请求未发送")
            raise SkillError("TRANSPORT_ERROR", message,
                             details={"exception": type(exc).__name__}, retryable=True) from exc

    def _read_sse(self, response):
        """Read only through the response event, without waiting for an open stream to close."""
        total, data = 0, []
        while True:
            raw = response.readline(MAX_RESPONSE_BYTES - total + 1)
            total += len(raw)
            if total > MAX_RESPONSE_BYTES:
                raise SkillError("PROTOCOL_ERROR", "响应过大，保留原操作后排查")
            try:
                line = raw.decode("utf-8").rstrip("\r\n")
            except UnicodeError as exc:
                raise SkillError("PROTOCOL_ERROR", "MCP 事件流编码无效") from exc
            if not raw or not line:
                if data:
                    try:
                        message = _json("\n".join(data))
                    except (ValueError, UnicodeError) as exc:
                        raise SkillError("PROTOCOL_ERROR", "MCP 事件流包含无效 JSON") from exc
                    data = []
                    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
                        raise SkillError("PROTOCOL_ERROR", "MCP 事件流消息无效")
                    if "id" in message:
                        return message
                    # Progress and logging notifications do not contain the business result.
                    if not isinstance(message.get("method"), str):
                        raise SkillError("PROTOCOL_ERROR", "MCP 事件流通知无效")
                if not raw:
                    raise SkillError("PROTOCOL_ERROR", "MCP 事件流结束但未返回结果")
            elif line.startswith("data:"):
                value = line[5:]
                data.append(value[1:] if value.startswith(" ") else value)

    def _check_gateway_refusal(self, envelope, http_status):
        # els-mcp failures are deliberately returned as HTTP 200, outside JSON-RPC.
        if not isinstance(envelope, dict) or {"jsonrpc", "id", "result", "error"} & envelope.keys():
            return
        status, info, code = (envelope.get(field) for field in ("status", "info", "infocode"))
        if (status != "0" and not (type(status) is int and status == 0)
                or not isinstance(info, str) or not info.strip()
                or type(code) not in (str, int)):
            return
        code = str(code)
        if len(code) != 5 or not code.isascii() or not code.isdecimal() or code == "10000":
            return
        error = {"infocode": code, "info": info}
        if isinstance(envelope.get("detailed_info"), str) and envelope["detailed_info"]:
            error["data"] = {"detailed_info": envelope["detailed_info"]}
        self._raise_service_error(error, "GATEWAY_REFUSAL", http_status=http_status,
                                  error_type=GatewayRefusal)

    def _http_error(self, raw, status):
        try:
            error = _json(raw)
        except (ValueError, UnicodeError):
            error = {}
        self._check_gateway_refusal(error, status)
        if not isinstance(error, dict):
            error = {}
        if isinstance(error.get("error"), dict):
            error = error["error"]
        self._raise_service_error(error, "HTTP_" + str(status), http_status=status)

    def _raise_service_error(self, error, fallback, http_status=None, error_type=SkillError):
        code = error.get("code", error.get("infocode", fallback))
        message = error.get("message") or error.get("info") or "MCP 服务请求失败"
        details = {"http_status": http_status} if http_status is not None else {}
        if error.get("traceId"):
            details["traceId"] = error["traceId"]
        # Include structured upstream reasons, never the successful tool payload.
        if error.get("data") is not None:
            details["upstream"] = error["data"]
        raise error_type(redact(str(code), self.config.api_key), redact(str(message), self.config.api_key),
                         details=redact(details, self.config.api_key) or None,
                         retryable=http_status is not None and http_status >= 500 and error_type is not GatewayRefusal)

    def _tool_result(self, result):
        is_error = result.get("isError", False)
        if type(is_error) is not bool:
            raise SkillError("PROTOCOL_ERROR", "MCP 工具结果 isError 无效")
        value = result.get("structuredContent")
        if value is None:
            content = result.get("content")
            text = [block.get("text") for block in content
                    if isinstance(block, dict) and block.get("type") == "text"
                    and isinstance(block.get("text"), str)] if isinstance(content, list) else []
            if len(text) != 1:
                raise SkillError("PROTOCOL_ERROR", "MCP 工具结果缺少唯一 JSON 内容")
            try:
                value = _json(text[0])
            except (ValueError, UnicodeError) as exc:
                if is_error:
                    self._raise_service_error({"message": text[0]}, "MCP_TOOL_ERROR")
                raise SkillError("PROTOCOL_ERROR", "MCP 工具结果不是有效 JSON") from exc
        if not isinstance(value, dict):
            raise SkillError("PROTOCOL_ERROR", "MCP 工具结果不是对象")
        if is_error:
            self._raise_service_error(value, "MCP_TOOL_ERROR")
        return redact(value, self.config.api_key)
