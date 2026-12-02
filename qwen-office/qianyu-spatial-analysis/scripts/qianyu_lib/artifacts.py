"""Persist complete results and download data without business credentials."""
from __future__ import annotations

import hashlib
import os
import tempfile
from http.client import HTTPException
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from . import __version__
from .catalog import POI_SYNC_FIELDS
from .common import SkillError, private_dir, read_json, write_json

MAX_DOWNLOAD_BYTES = 128 * 1024 * 1024
DATA_SUFFIXES = {".csv", ".json", ".geojson", ".xlsx", ".zip", ".gz", ".parquet"}
DOWNLOAD_INTEGRITY_VERSION = 1


class DataRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        validate_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def validate_url(url):
    parsed = urlsplit(url)
    if parsed.scheme not in ("https", "http") or not parsed.hostname or parsed.username or parsed.password:
        raise SkillError("INVALID_DOWNLOAD", "结果下载仅接受不含身份信息的 HTTP(S) URL")


def result_urls(value):
    urls = []
    def visit(item, key=""):
        if isinstance(item, dict):
            for k, v in item.items():
                visit(v, str(k).lower())
        elif isinstance(item, list):
            for v in item:
                visit(v, key)
        elif isinstance(item, str) and item.startswith(("http://", "https://")):
            suffix = Path(urlsplit(item).path).suffix.lower()
            if suffix in DATA_SUFFIXES or any(word in key for word in ("fileurl", "downloadurl", "csvurl", "ossurl")):
                if item not in urls:
                    urls.append(item)
    visit(value)
    return urls


def _content_length(response):
    """Chunked framing is checked by http.client; fixed lengths need an EOF check."""
    transfer = response.headers.get("Transfer-Encoding", "").strip().lower()
    if transfer:
        if transfer != "chunked":
            raise SkillError("DOWNLOAD_FAILED", "数据文件使用了不支持的传输编码", retryable=True)
        return None
    values = response.headers.get_all("Content-Length", [])
    if not values:
        # A close-delimited HTTP response has no independently declared size.
        return None
    pieces = [part.strip() for value in values for part in value.split(",")]
    if any(not part.isascii() or not part.isdigit() for part in pieces):
        raise SkillError("DOWNLOAD_FAILED", "数据文件长度声明无效", retryable=True)
    lengths = {int(part) for part in pieces}
    if len(lengths) != 1:
        raise SkillError("DOWNLOAD_FAILED", "数据文件长度声明不一致", retryable=True)
    return lengths.pop()


def download_file(url, output, *, timeout=30, limit=MAX_DOWNLOAD_BYTES):
    validate_url(url)
    output = Path(output)
    private_dir(output.parent)
    fd, temporary = tempfile.mkstemp(prefix=".download-", dir=str(output.parent))
    try:
        with os.fdopen(fd, "wb") as stream:
            # Never reuse the API client or its credential-bearing headers.
            with build_opener(DataRedirect()).open(Request(url, headers={"User-Agent": "qianyu-skill/1.0"}), timeout=timeout) as response:
                expected = _content_length(response)
                if expected is not None and expected > limit:
                    raise SkillError("DOWNLOAD_LIMIT", "数据文件超过下载上限，原结果引用保留在工作文件中")
                total = 0
                while True:
                    chunk = response.read(64 * 1024)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > limit:
                        raise SkillError("DOWNLOAD_LIMIT", "数据文件超过下载上限，原结果引用保留在工作文件中")
                    stream.write(chunk)
                if expected is not None and total != expected:
                    raise SkillError("DOWNLOAD_FAILED", "数据文件传输不完整，可从已保存结果重试",
                                     details={"expected_bytes": expected, "received_bytes": total}, retryable=True)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, output)
    except SkillError:
        raise
    except (OSError, HTTPException) as exc:
        raise SkillError("DOWNLOAD_FAILED", "数据文件下载失败，可从已保存结果重试",
                         details={"exception": type(exc).__name__}, retryable=True) from exc
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return output


def local_only_report_details():
    from .maps import DIRECT_JSAPI_NOTICE
    return {"report_sharing": "local_only", "warning": DIRECT_JSAPI_NOTICE}


def report_sharing_details(map_config):
    from .maps import is_direct_jsapi
    if is_direct_jsapi(map_config):
        return local_only_report_details()
    return {}


def build_bundle(result, directory, *, map_config=None, source=None):
    from .render import render_report
    deliverables = private_dir(Path(directory) / "deliverables")
    files = []
    geometry = result.get("geometry", {})
    if geometry.get("features"):
        boundary = deliverables / "boundary.json"
        metadata = result.get("metadata", {})
        coordinate_system = metadata.get("coordinateSystem") if isinstance(metadata, dict) else None
        payload = dict(geometry)
        if coordinate_system:
            payload["coordinateSystem"] = coordinate_system
        write_json(boundary, payload)
        files.append(boundary)
    cache_path = Path(directory) / "work/downloads.json"
    cache = read_json(cache_path) if cache_path.exists() else {}
    references = {}
    # Poi contact/website/photo fields are public metadata, not downloadable task artifacts.
    inline = {"around_search", "search_detail", "text_search", "direction", "distance", "weather",
              "schema_navi", "schema_take_taxi"}
    action = result["action"]
    sync_poi = action in POI_SYNC_FIELDS and source is not None and source.get("taskId") is None
    urls = [] if action in inline or sync_poi else result_urls(result.get("data", {}))
    if sync_poi and action.startswith("grid_"):
        from .poi_report import write_grid_csv
        csv_file = deliverables / "data-01.csv"
        write_grid_csv(csv_file, action, result["data"]["grids"], result["metadata"]["parameters"])
        files.append(csv_file)
    for index, url in enumerate(urls, 1):
        suffix = Path(urlsplit(url).path).suffix.lower()
        if suffix not in DATA_SUFFIXES:
            suffix = ".data"
        output = deliverables / ("data-%02d" % index + suffix)
        identity = hashlib.sha256(url.encode()).hexdigest()
        previous = cache.get(output.name, {})
        valid = (isinstance(previous, dict) and output.is_file()
                 and previous.get("integrity_version") == DOWNLOAD_INTEGRITY_VERSION
                 and previous.get("bytes") == output.stat().st_size and previous.get("url_hash") == identity
                 and previous.get("sha256") == hashlib.sha256(output.read_bytes()).hexdigest())
        if not valid:
            download_file(url, output)
            cache[output.name] = {"url_hash": identity, "sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
                                  "bytes": output.stat().st_size, "integrity_version": DOWNLOAD_INTEGRITY_VERSION}
            write_json(cache_path, cache)
        files.append(output)
        references[url] = output.name
    def exported(value):
        if isinstance(value, dict):
            return {k: exported(v) for k, v in value.items()}
        if isinstance(value, list):
            return [exported(v) for v in value]
        if isinstance(value, str):
            if value in references:
                return references[value]
            if value.startswith(("https://", "http://")):
                sensitive = {"signature", "x-oss-signature", "x-oss-credential",
                             "security-token", "x-amz-signature", "access_token", "key", "token"}
                if any(key.lower() in sensitive for key, _ in parse_qsl(urlsplit(value).query)):
                    return "[临时链接保留在私有工作结果中]"
        return value
    data_file = deliverables / "data.json"
    write_json(data_file, {"action": result["action"], "metadata": exported(result.get("metadata", {})),
                           "result": exported(result.get("data"))})
    files.append(data_file)
    report = render_report(result, deliverables / "report.html", map_config=map_config, replace=True,
                           attachments=[file.name for file in files] + ["manifest.json"],
                           attachment_paths=[deliverables / name for name in references.values()])
    files.insert(0, Path(report))
    sharing = report_sharing_details(map_config)
    manifest = {"skill_version": __version__, "source": source or {}, "files": [],
                "download_integrity_version": DOWNLOAD_INTEGRITY_VERSION, **sharing}
    for file in files:
        manifest["files"].append({"path": file.name, "bytes": file.stat().st_size,
                                  "sha256": hashlib.sha256(file.read_bytes()).hexdigest()})
    write_json(deliverables / "manifest.json", manifest)
    return {"report": str(report), "files": [str(p) for p in files] + [str(deliverables / "manifest.json")],
            **sharing}


def verified_outputs(directory):
    folder = Path(directory) / "deliverables"
    path = folder / "manifest.json"
    if not path.is_file():
        return False
    try:
        manifest = read_json(path)
        # Old hashes can prove only that a file is unchanged, not that its first
        # transfer was complete. Rebuild once from saved results before trusting it.
        if not isinstance(manifest, dict) or manifest.get("download_integrity_version") != DOWNLOAD_INTEGRITY_VERSION:
            return False
        for item in manifest["files"]:
            name = item["path"]
            if Path(name).name != name:
                return False
            file = folder / name
            if (not file.is_file() or file.stat().st_size != item["bytes"]
                    or hashlib.sha256(file.read_bytes()).hexdigest() != item["sha256"]):
                return False
        return bool(manifest["files"])
    except (OSError, KeyError, TypeError, SkillError):
        return False
