"""Durable submit/query/render lifecycle. Never invent a new identity on resume."""
from __future__ import annotations

import hashlib
import time
import uuid
from pathlib import Path

from .catalog import ACTIONS, POI_SYNC_FIELDS, get_action, validate_arguments
from .client import Client, GatewayRefusal
from .config import MAP_AWAITING_CHOICE, MAP_CHOICE_STAGE, actual_map_mode, pending_map_delivery
from .common import (SkillError, contains_secret, operation_directory, operation_lock,
                     read_json, validate_request_id, write_json)

TASK_QUERIES = {"get_task_status", "get_task_result"}
SUBMISSION_UNCERTAIN_CODES = {"5076", "TRANSPORT_ERROR", "PROTOCOL_ERROR"}
MAX_EXPLICIT_REPLAYS = 1
PRE_SUBMISSION_STAGES = {"READY", "PRE_SUBMISSION_ERROR"}


def _submitted_task(action, data):
    """Return a task ID only for a real task receipt; [] and {} can be valid query results."""
    task_type = ACTIONS[action]["task_type"]
    if task_type is None:
        return None
    if action in POI_SYNC_FIELDS and isinstance(data, dict):
        field, kind = POI_SYNC_FIELDS[action]
        if field in data or "taskId" not in data:
            if "taskId" in data or "taskType" in data or not isinstance(data.get(field), kind):
                raise SkillError("PROTOCOL_ERROR", f"查询响应须含有效 {field} 或任务回执")
            if action == "poi_brand_stats" and type(data.get("recordCount")) is not int:
                raise SkillError("PROTOCOL_ERROR", "品牌统计响应缺少整数 recordCount")
            return None
        if data.get("taskType", task_type) != task_type:
            raise SkillError("PROTOCOL_ERROR", "提交响应的任务类型与调用不符")
    task_id = data.get("taskId") if isinstance(data, dict) else None
    if not isinstance(task_id, str) or not task_id.strip():
        raise SkillError("PROTOCOL_ERROR", "提交响应缺少有效 taskId")
    return task_id


class Runner:
    def __init__(self, config, root="qianyu-work", *, rerender=False):
        self.config, self.root = config, Path(root).expanduser().resolve()
        self.rerender = rerender
        self.client = Client(config)

    def operation_id(self, action, request_id):
        identity = "\0".join((self.config.base_url, self.config.credential_id, action, request_id))
        return hashlib.sha256(identity.encode()).hexdigest()[:32]

    def run(self, action, arguments, *, request_id=None, wait=60, poll_interval=2):
        spec = get_action(action)
        action = spec.get("name", action)
        self.config.require_key()
        if contains_secret(arguments, self.config.api_key) or contains_secret(request_id, self.config.api_key):
            raise SkillError("SENSITIVE_ARGUMENT", "业务参数或 requestId 不得包含业务 Key；请仅通过私有配置提供凭据")
        arguments = validate_arguments(action, arguments, base_url=self.config.base_url)
        request_id = validate_request_id(str(uuid.uuid4()) if request_id is None else request_id)
        operation_id = self.operation_id(action, request_id)
        directory = operation_directory(self.root, operation_id)
        with operation_lock(directory):
            path = directory / "work/receipt.json"
            if path.exists():
                record = read_json(path)
                if record["arguments"] != arguments:
                    raise SkillError("REQUEST_CONFLICT", "同一 requestId 的参数已改变；请恢复原操作")
                self._restore_query_record(directory, record)
                if self._remember_map_mode(record):
                    self._save(directory, record)
                return self._continue(directory, record, wait, poll_interval)
            record = {"version": 2, "operation_id": operation_id, "action": action,
                      "request_id": request_id, "arguments": arguments,
                      "base_url": self.config.base_url, "credential_id": self.config.credential_id,
                      "stage": "READY", "replay_attempts": 0}
            self._remember_map_mode(record)
            self._save(directory, record)
            return self._submit(directory, record, wait, poll_interval)

    def resume(self, operation_id, *, wait=60, poll_interval=2, replay=False, refresh_result=False, poll_once=False):
        directory = operation_directory(self.root, operation_id)
        if not (directory / "work/receipt.json").is_file():
            raise SkillError("OPERATION_NOT_FOUND", "未找到操作记录，请检查 work-dir 与 operation_id")
        with operation_lock(directory):
            record = read_json(directory / "work/receipt.json")
            self._restore_query_record(directory, record)
            if refresh_result:
                self._check_identity(record)
                if not record.get("task_id"):
                    raise SkillError("TASK_REQUIRED", "刷新结果引用需要已保存的 taskId")
                if self._remember_map_mode(record):
                    self._save(directory, record)
                return self._poll(directory, record, wait, poll_interval, initial_action="get_task_result")
            # A completed result is sufficient for local delivery, even with no current API key.
            if (directory / "work/result.raw.json").exists():
                return self._finish(directory, record)
            if poll_once:
                self._check_identity(record)
                if not record.get("task_id"):
                    raise SkillError("TASK_REQUIRED", "单次续查需要已有任务号",
                                     details=self._summary(directory, record))
                if self._remember_map_mode(record):
                    self._save(directory, record)
                return self._poll(directory, record, 0, poll_interval, initial_action="get_task_result")
            if not record.get("task_id") and record["action"] not in ACTIONS:
                raise SkillError("REPLAY_UNAVAILABLE", "原动作已停用，无法重新发起；请凭原 requestId 核对原操作",
                                 details=self._summary(directory, record, replay_available=False,
                                                       error=record.get("error")))
            self._check_identity(record)
            if self._remember_map_mode(record):
                self._save(directory, record)
            if record.get("task_id"):
                return self._poll(directory, record, wait, poll_interval)
            if record["stage"] in PRE_SUBMISSION_STAGES:
                return self._submit(directory, record, wait, poll_interval)
            self._restore_uncertain_receipt(directory, record)
            if replay and record["stage"] in ("SUBMITTING", "ACCEPTANCE_UNKNOWN"):
                if not self._replay_available(record):
                    self._raise_uncertain(directory, record)
                return self._submit(directory, record, wait, poll_interval, replay=True)
            return self._continue(directory, record, wait, poll_interval)

    def _remember_map_mode(self, record):
        # Preserve a CLI choice when polling pauses before delivery.
        mode = self.config.map_config.get("mode", "auto")
        if self.rerender and mode != record.get("map_mode"):
            record["map_mode"] = mode
            return True
        return False

    def _check_identity(self, record):
        self.config.require_key()
        if record["base_url"] != self.config.base_url or record["credential_id"] != self.config.credential_id:
            raise SkillError("IDENTITY_MISMATCH", "恢复须使用原服务地址与凭据；已保存结果可直接 render",
                             details={"operation_id": record["operation_id"]})

    def _save(self, directory, record):
        # Inputs containing the credential are rejected before any submission;
        # remote data is redacted by Client. Persist the resulting snapshot
        # unchanged, including when resuming a local result with a different key.
        write_json(directory / "work/receipt.json", record)

    def _restore_query_record(self, directory, record):
        """Repair v1 query operations which cached a status/result wrapper as data."""
        if record["action"] not in TASK_QUERIES or record.get("version", 1) >= 2:
            return
        arguments = record["arguments"]
        record.update(task_id=arguments["taskId"], task_type=arguments.get("taskType"),
                      version=2, stage="SUBMITTED")
        record.pop("outputs", None)
        path = directory / "work/result.raw.json"
        evidence = directory / "work/query-response.json"
        if evidence.exists() or path.exists():
            # A previous migration may have stopped after replacing the raw
            # wrapper but before saving the new receipt. The evidence file
            # keeps that migration restartable.
            response = read_json(evidence if evidence.exists() else path)
            state = self._task_state(record, response)
            # Keep the original query response as evidence, rather than letting
            # a pending/failed wrapper continue to act as a completed result.
            write_json(evidence, response)
            if state == 2 and response.get("result") is not None:
                write_json(path, response["result"])
                record.update(stage="SUCCEEDED", result_action=self._result_action(record, response["result"]))
            else:
                path.unlink(missing_ok=True)
                if state in (3, 4):
                    record.update(stage="TASK_FAILED" if state == 3 else "TASK_CANCELLED", error=response)
        self._save(directory, record)

    def _task_state(self, record, data):
        if not isinstance(data, dict) or data.get("taskId") != record["task_id"]:
            raise SkillError("PROTOCOL_ERROR", "任务状态与原回执不一致")
        state = data.get("status")
        if type(state) is not int or state not in (0, 1, 2, 3, 4):
            raise SkillError("PROTOCOL_ERROR", "任务状态无效")
        task_type = data.get("taskType") or data.get("type")
        if task_type:
            if not isinstance(task_type, str) or (record.get("task_type") and record["task_type"] != task_type):
                raise SkillError("PROTOCOL_ERROR", "任务类型与原回执不一致")
            record["task_type"] = task_type
        record["status"] = {name: value for name, value in data.items() if name != "result"}
        return state

    def _raise_if_terminal(self, directory, record, data, state):
        if state in (3, 4):
            record.update(stage="TASK_FAILED" if state == 3 else "TASK_CANCELLED", error=data)
            self._save(directory, record)
            raise SkillError(data.get("errorCode") or record["stage"],
                             data.get("errorMessage") or data.get("statusName") or "任务已终止")

    def _result_action(self, record, raw):
        if record["action"] not in TASK_QUERIES:
            return record["action"]
        for name, spec in ACTIONS.items():
            if spec.get("task_type") and spec["task_type"] == record.get("task_type"):
                return name
        if not record.get("task_type") and isinstance(raw, dict) and raw.get("polygon"):
            # Other analyses can also return polygons. Infer only from the
            # isochrone result's explicit public provenance fields.
            if (raw.get("polygonFormat") == "lnglat_semicolon" or
                    all(name in raw for name in ("location", "travelTimeMinutes", "transportModeCode"))):
                return "isochrone"
        return "task_result"

    def _summary(self, directory, record, **extra):
        return dict({"operation_id": record["operation_id"], "stage": record["stage"],
                     "requestId": record["request_id"], "taskId": record.get("task_id"),
                     "taskType": record.get("task_type"), "status": record.get("status"), "work_dir": str(self.root),
                     "receipt": str(directory / "work/receipt.json")}, **extra)

    def _restore_uncertain_receipt(self, directory, record):
        # Older clients stored Platform 5076 as a terminal business error,
        # from which they could not have sent a replay.
        error = record.get("error")
        if record["stage"] == "BUSINESS_ERROR" and isinstance(error, dict) and str(error.get("code")) == "5076":
            record.update(stage="ACCEPTANCE_UNKNOWN", replay_attempts=record.get("replay_attempts", 0))
            self._save(directory, record)

    @staticmethod
    def _replay_available(record):
        # Old uncertain receipts may already have been replayed any number of times.
        count = record.get("replay_attempts")
        return type(count) is int and 0 <= count < MAX_EXPLICIT_REPLAYS

    def _raise_uncertain(self, directory, record):
        available = self._replay_available(record)
        raise SkillError("ACCEPTANCE_UNKNOWN" if available else "REPLAY_UNAVAILABLE",
                         "尚未确认提交是否受理；核对原操作后可用 resume --replay 重放一次" if available else
                         "无法安全重放：已用完重放次数或旧回执缺少重放记录；请凭原 requestId 核对，不要重复提交",
                         details=self._summary(directory, record, replay_available=available, error=record.get("error"),
                                               replay_error=record.get("replay_error")))

    def _continue(self, directory, record, wait, poll_interval):
        if (directory / "work/result.raw.json").exists():
            return self._finish(directory, record)
        self._check_identity(record)
        if record.get("task_id"):
            initial = record["action"] if record["action"] in TASK_QUERIES else None
            return self._poll(directory, record, wait, poll_interval, initial_action=initial)
        if record["stage"] in PRE_SUBMISSION_STAGES:
            return self._submit(directory, record, wait, poll_interval)
        self._restore_uncertain_receipt(directory, record)
        if record["stage"] in ("SUBMITTING", "ACCEPTANCE_UNKNOWN"):
            self._raise_uncertain(directory, record)
        raise SkillError("OPERATION_STOPPED", "该操作已停止，请查看原错误；不自动重新提交",
                         details=self._summary(directory, record, error=record.get("error")))

    def _save_submission_error(self, directory, record, error, *, unknown, replay):
        record["stage"] = "ACCEPTANCE_UNKNOWN" if unknown else "BUSINESS_ERROR"
        # Record the later reply separately: it describes the replay, which
        # may have failed before reaching the service that owns the first attempt.
        record["replay_error" if replay else "error"] = error
        self._save(directory, record)

    def _submit(self, directory, record, wait, poll_interval, *, replay=False):
        if record["action"] in TASK_QUERIES:
            record.update(stage="SUBMITTED", task_id=record["arguments"]["taskId"],
                          task_type=record["arguments"].get("taskType"))
            self._save(directory, record)
            return self._poll(directory, record, wait, poll_interval, initial_action=record["action"])
        get_action(record["action"])
        try:
            self.client.prepare()
        except SkillError as exc:
            # No tools/call happened for this attempt. In a replay, keep the
            # earlier attempt's uncertain receipt and still-unused allowance.
            if not replay:
                record.update(stage="PRE_SUBMISSION_ERROR", error=exc.as_dict())
                self._save(directory, record)
            raise SkillError(exc.code, exc.message,
                             details=self._summary(directory, record, cause=exc.details, request_sent=False,
                                                   replay_available=replay and self._replay_available(record)),
                             retryable=exc.retryable and not replay) from exc
        if replay:
            # Persist the consumed replay before dispatch, even if the process dies.
            record["replay_attempts"] += 1
        else:
            record.pop("error", None)
        record["stage"] = "SUBMITTING"
        self._save(directory, record)
        try:
            data = self.client.call(record["action"], record["arguments"], record["request_id"])
            task_id = _submitted_task(record["action"], data)
        except SkillError as exc:
            # A failure on replay cannot settle the first attempt. For the
            # first call, an explicit gateway refusal is a definitive rejection.
            unknown = replay or (not isinstance(exc, GatewayRefusal) and
                                 (exc.code in SUBMISSION_UNCERTAIN_CODES or exc.retryable))
            self._save_submission_error(directory, record, exc.as_dict(), unknown=unknown, replay=replay)
            raise SkillError(exc.code, exc.message,
                             details=self._summary(directory, record, cause=exc.details,
                                                   replay_available=unknown and self._replay_available(record))) from exc
        if task_id:
            task_type = data.get("taskType") or ACTIONS[record["action"]]["task_type"]
            record.update(stage="SUBMITTED", task_id=task_id, task_type=task_type)
            self._save(directory, record)
            return self._poll(directory, record, wait, poll_interval)
        write_json(directory / "work/result.raw.json", data)
        record["stage"] = "SUCCEEDED"
        self._save(directory, record)
        return self._finish(directory, record)

    def _poll(self, directory, record, wait, poll_interval, *, initial_action=None):
        if record.get("stage") in ("TASK_FAILED", "TASK_CANCELLED"):
            raise SkillError(record["stage"], "原任务已终止，不自动新建任务",
                             details=self._summary(directory, record, error=record.get("error")))
        deadline = time.monotonic() + wait
        status_only = initial_action == "get_task_status"
        while initial_action or time.monotonic() < deadline:
            arguments = {"taskId": record["task_id"]}
            if record.get("task_type"):
                arguments["taskType"] = record["task_type"]
            remaining = self.config.timeout if initial_action else max(.05, deadline - time.monotonic())
            try:
                action = initial_action or "get_task_status"
                initial_action = None
                status = self.client.call(action, arguments, timeout=min(self.config.timeout, remaining))
                state = self._task_state(record, status)
                self._raise_if_terminal(directory, record, status, state)
                if status_only:
                    record["stage"] = "TASK_COMPLETED" if state == 2 else "WAIT_PAUSED"
                    self._save(directory, record)
                    return self._summary(directory, record, next="resume")
                if state == 2:
                    if record.get("task_type"):
                        arguments["taskType"] = record["task_type"]
                    data = status if action == "get_task_result" else self.client.call(
                        "get_task_result", arguments,
                        timeout=min(self.config.timeout, max(.05, deadline-time.monotonic())))
                    result_state = self._task_state(record, data)
                    self._raise_if_terminal(directory, record, data, result_state)
                    if result_state != 2:
                        raise SkillError("RESULT_NOT_READY", "结果尚不可交付，请保留原任务后续查", retryable=True)
                    if "result" not in data or data["result"] is None:
                        raise SkillError("RESULT_UNAVAILABLE", data.get("errorMessage") or "任务结果受限或为空")
                    write_json(directory / "work/result.raw.json", data["result"])
                    record.update(stage="SUCCEEDED", result_action=self._result_action(record, data["result"]))
                    self._save(directory, record)
                    return self._finish(directory, record)
            except SkillError as exc:
                if record["stage"] not in ("TASK_FAILED", "TASK_CANCELLED", "RENDER_FAILED"):
                    record.update(stage="QUERY_ERROR", error=exc.as_dict())
                    self._save(directory, record)
                raise SkillError(exc.code, exc.message, details=self._summary(directory, record, cause=exc.details),
                                 retryable=exc.retryable) from exc
            self._save(directory, record)
            if time.monotonic() >= deadline:
                break
            time.sleep(min(poll_interval, max(0, deadline-time.monotonic())))
        record["stage"] = "WAIT_PAUSED"
        self._save(directory, record)
        return self._summary(directory, record, next="resume")

    def _finish(self, directory, record):
        from .artifacts import build_bundle, local_only_report_details, verified_outputs
        from .results import MAP_FREE_ACTIONS, app_launch_url, normalize
        if record["stage"] == "DELIVERED" and not self.rerender and verified_outputs(directory):
            folder = directory / "deliverables"
            manifest = read_json(folder / "manifest.json")
            outputs = {"report": str(folder / "report.html"),
                       "files": [str(folder / item["path"]) for item in manifest["files"]]
                                + [str(folder / "manifest.json")]}
            if manifest.get("report_sharing") == "local_only":
                outputs.update(local_only_report_details())
            if record.get("outputs") != outputs:
                record["outputs"] = outputs
                self._save(directory, record)
            if record["action"] in ("schema_navi", "schema_take_taxi"):
                url = app_launch_url(record["action"], read_json(directory / "work/result.raw.json"))
                if url:
                    return self._summary(directory, record, summary={"schemaUrl": url}, **outputs)
            return self._summary(directory, record, **outputs)
        try:
            raw = read_json(directory / "work/result.raw.json")
            result = normalize(record.get("result_action", record["action"]), raw, record["arguments"])
            result.setdefault("metadata", {})["parameters"] = record["arguments"]
            result_path = directory / "work/result.json"
            write_json(result_path, result)
            map_config = dict(self.config.map_config)
            if not self.rerender and record["stage"] != MAP_CHOICE_STAGE and "map_mode" in record:
                map_config["mode"] = record["map_mode"]
            if result["action"] in MAP_FREE_ACTIONS:
                map_config = {"mode": "offline"}
            if actual_map_mode(map_config) == MAP_AWAITING_CHOICE:
                record.update(stage=MAP_CHOICE_STAGE)
                for name in ("map_mode", "outputs", "error"):
                    record.pop(name, None)
                self._save(directory, record)
                return self._summary(directory, record, summary=result.get("summary"), **pending_map_delivery(result_path))
            record["map_mode"] = map_config.get("mode", "auto")
            outputs = build_bundle(result, directory, map_config=map_config,
                                   source={"action": record["action"], "requestId": record["request_id"],
                                           "taskId": record.get("task_id"), "base_url": record["base_url"]})
            record.update(stage="DELIVERED", outputs=outputs)
            record.pop("error", None)
            self._save(directory, record)
            return self._summary(directory, record, summary=result.get("summary"), **outputs)
        except (SkillError, ValueError, OSError) as exc:
            code = exc.code if isinstance(exc, SkillError) else "RENDER_FAILED"
            record.update(stage="RENDER_FAILED", error={"code": code, "message": str(exc)})
            self._save(directory, record)
            raise SkillError(code, "数据已保存，展示或下载失败；可从原结果恢复",
                             details=self._summary(directory, record, cause=str(exc))) from exc
