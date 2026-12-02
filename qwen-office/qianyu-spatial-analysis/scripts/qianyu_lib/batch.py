"""Submit an independent group without waiting, then query each saved task once."""
from __future__ import annotations

import hashlib
import json
from collections import Counter
from pathlib import Path

from .catalog import get_action, validate_arguments
from .common import SkillError, contains_secret, operation_directory, operation_lock, read_json, write_json


def _plan(runner, path):
    data = read_json(path)
    if not isinstance(data, dict) or set(data) != {"action", "requests"} or not isinstance(data["action"], str):
        raise ValueError("批量输入须包含 action 和 requests")
    spec = get_action(data["action"])
    if not spec["async"]:
        raise ValueError("批量提交仅用于异步分析动作")
    action = spec["name"]
    requests = data["requests"]
    if not isinstance(requests, list) or not requests:
        raise ValueError("requests 须为非空列表")
    if action == "isochrone" and len(requests) > 1:
        raise ValueError("多个等时圈须逐个提交。每笔用 run --wait 0 受理，再用 resume --poll-once 续查")
    if contains_secret(data, runner.config.api_key):
        raise SkillError("SENSITIVE_ARGUMENT", "批量输入不得包含业务 Key")
    labels = set()
    items = []
    for item in requests:
        if not isinstance(item, dict) or set(item) != {"label", "arguments"}:
            raise ValueError("每个请求须包含 label 和 arguments")
        label = item["label"].strip() if isinstance(item["label"], str) else ""
        if not label or label in labels:
            raise ValueError("每个请求须有不同的非空 label")
        labels.add(label)
        arguments = validate_arguments(action, item["arguments"], base_url=runner.config.base_url)
        items.append({"label": label, "arguments": arguments})
    fingerprint = json.dumps([str(path), action, requests], sort_keys=True, ensure_ascii=False)
    return action, items, hashlib.sha256(fingerprint.encode()).hexdigest()[:32]


def _summary(runner, operation_id, label):
    item = {"label": label, "operation_id": operation_id, "state": "not_submitted"}
    work = operation_directory(runner.root, operation_id) / "work"
    receipt = work / "receipt.json"
    if not receipt.is_file():
        return item
    record = read_json(receipt)
    stage = record["stage"]
    item.update(stage=stage, receipt=str(receipt), requestId=record.get("request_id"))
    error = record.get("error") or {}
    if error and stage not in ("WAIT_PAUSED", "DELIVERED", "AWAITING_MAP_CHOICE"):
        item["error"] = {name: error[name] for name in ("code", "message") if name in error}
    if task_id := record.get("task_id"):
        item.update(taskId=task_id, state="pending")
        status = record.get("status") or {}
        item["status"] = {name: status[name] for name in ("status", "statusName", "percent") if name in status}
    normalized = work / "result.json"
    if normalized.is_file():
        item.update(state="ready", result=str(normalized))
        if paths := (record.get("outputs") or {}).get("files"):
            item["files"] = paths
    elif stage in ("SUBMITTING", "ACCEPTANCE_UNKNOWN"):
        item["state"] = "uncertain"
    elif stage in ("TASK_FAILED", "TASK_CANCELLED", "BUSINESS_ERROR", "RENDER_FAILED") or (
            stage == "QUERY_ERROR" and (error or {}).get("code") == "RESULT_UNAVAILABLE"):
        item["state"] = "failed"
    return item


def run_batch(runner, input_path, *, poll=False):
    runner.config.require_key()
    plan_path = Path(input_path).expanduser().resolve()
    action, requests, batch_id = _plan(runner, plan_path)
    directory = operation_directory(runner.root / "batches", batch_id)
    path = directory / "batch.json"
    identity = {"base_url": runner.config.base_url, "credential_id": runner.config.credential_id}
    if poll and not path.is_file():
        raise SkillError("BATCH_NOT_FOUND", "未找到原批次，请核对任务清单和工作目录")
    with operation_lock(directory):
        if not path.is_file():
            write_json(path, identity)
        elif read_json(path) != identity:
            raise SkillError("IDENTITY_MISMATCH", "批量续查须使用原服务地址和凭据")
        items = []
        stop_submitting = False
        for index, request in enumerate(requests, 1):
            request_id = f"batch-{batch_id}-{index}"
            operation_id = runner.operation_id(action, request_id)
            item = _summary(runner, operation_id, request["label"])
            error = None
            try:
                if poll and item["state"] == "pending":
                    runner.resume(operation_id, poll_once=True)
                elif not poll and item["state"] == "not_submitted" and not stop_submitting:
                    runner.run(action, request["arguments"], request_id=request_id, wait=0)
            except SkillError as exc:
                error = {"code": exc.code, "message": exc.message}
                if not poll:
                    stop_submitting = True
            item = _summary(runner, operation_id, request["label"])
            if error:
                item["error"] = error
            items.append(item)
    counts = Counter(item["state"] for item in items)
    progress = {"total": len(items), "accepted": sum(bool(item.get("taskId")) for item in items)}
    progress.update({name: counts[name] for name in ("ready", "pending", "failed", "uncertain", "not_submitted")})
    stage = ("BATCH_COMPLETE" if progress["ready"] == progress["total"] else
             "BATCH_PENDING" if progress["pending"] else "BATCH_INCOMPLETE")
    return {"stage": stage, "batch_id": batch_id, "work_dir": str(runner.root),
            "progress": progress, "items": items}
