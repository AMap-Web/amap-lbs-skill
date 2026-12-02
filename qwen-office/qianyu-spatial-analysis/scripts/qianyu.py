#!/usr/bin/env python3
"""Qianyu skill command line. Prints summaries; complete data stays on disk."""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

from qianyu_lib import __version__
from qianyu_lib.common import SkillError, read_json
from qianyu_lib.config import (MAP_AWAITING_CHOICE, MAP_MODES, actual_map_mode, configure, configure_jsapi,
                               configure_key, doctor, load_config, load_map_config, pending_map_delivery)


def nonnegative(value):
    number = float(value)
    if not math.isfinite(number) or number < 0:
        raise argparse.ArgumentTypeError("须为有限非负秒数")
    return number


def positive(value):
    number = nonnegative(value)
    if number == 0:
        raise argparse.ArgumentTypeError("须大于零")
    return number


def parser():
    root = argparse.ArgumentParser(description="千舆分析与 HTML 交付")
    root.add_argument("--version", action="version", version=__version__)
    commands = root.add_subparsers(dest="command", required=True)
    commands.add_parser("doctor").add_argument("--base-url")
    setup = commands.add_parser("configure")
    mode = setup.add_mutually_exclusive_group()
    mode.add_argument("--base-url")
    mode.add_argument("--key-only", action="store_true", help="仅更新私有配置中的 Web 服务 Key")
    mode.add_argument("--jsapi-only", action="store_true", help="仅更新私有配置中的 JSAPI 浏览器 Key 和安全密钥")
    setup.add_argument("--config-file", help="配合 --key-only 或 --jsapi-only 使用，指定 doctor 返回的配置文件")
    commands.add_parser("actions")
    commands.add_parser("describe").add_argument("action")
    run = commands.add_parser("run")
    run.add_argument("action")
    run.add_argument("--input", required=True, help="JSON 业务参数文件，不含 Key 或 request 包络")
    run.add_argument("--request-id", help="可选；省略时脚本自动生成")
    resume = commands.add_parser("resume")
    resume.add_argument("operation_id")
    resume_mode = resume.add_mutually_exclusive_group()
    resume_mode.add_argument("--replay", action="store_true", help="尚无 taskId 时沿用原编号重放一次")
    resume_mode.add_argument("--refresh-result", action="store_true", help="仅查询原任务刷新过期结果引用")
    resume_mode.add_argument("--poll-once", action="store_true", help="按已受理任务号查询一次，已完成则保存结果")
    batch = commands.add_parser("batch", help="批量异步任务先提交，另起一轮按原编号查询")
    batch.add_argument("--input", required=True, help="同一异步动作的一组参数")
    batch.add_argument("--poll", action="store_true", help="只对原批次已受理的任务续查一轮")
    for command in (run, resume, batch):
        command.add_argument("--map-mode", choices=MAP_MODES,
                             help="本次底图：auto 在 JSAPI 配齐时直接出图，否则等待选择；也可选 jsapi/leaflet/offline")
        command.add_argument("--base-url")
        command.add_argument("--work-dir", default="qianyu-work")
    for command in (run, resume):
        command.add_argument("--wait", type=nonnegative, default=60)
        command.add_argument("--poll-interval", type=positive, default=2)
    render = commands.add_parser("render")
    render.add_argument("--input", required=True, help="work/result.json，或带 --action 的原始结果")
    render.add_argument("--output", default="report.html", help="新报告路径；不会覆盖已有文件")
    render.add_argument("--action")
    render.add_argument("--attachment", action="append", default=[], help="已下载的本地结果附件；可重复使用，不重新请求业务")
    render.add_argument("--map-mode", choices=MAP_MODES, help="仅重绘本地结果：auto/jsapi/leaflet/offline，不重新计算")
    return root


def execute(args):
    if args.command == "doctor":
        return doctor(args.base_url)
    if args.command == "configure":
        if args.key_only:
            return configure_key(args.config_file)
        if args.jsapi_only:
            return configure_jsapi(args.config_file)
        if args.config_file is not None:
            raise SkillError("INVALID_ARGUMENT", "--config-file 需配合 --key-only 或 --jsapi-only 使用")
        return configure(args.base_url)
    if args.command in ("actions", "describe"):
        from qianyu_lib.catalog import ACTIONS, get_action
        if args.command == "describe":
            return get_action(args.action)
        return [{"name": spec["name"], "async": spec["async"]} for spec in ACTIONS.values()]
    if args.command == "render":
        from qianyu_lib.artifacts import report_sharing_details
        from qianyu_lib.results import MAP_FREE_ACTIONS, normalize
        from qianyu_lib.render import render_report
        result_path = Path(args.input).expanduser().absolute()
        data = read_json(result_path)
        if not isinstance(data, dict) or "geometry" not in data or "action" not in data:
            if not args.action:
                raise SkillError("ACTION_REQUIRED", "渲染原始结果须指定 --action；标准结果文件可直接渲染")
            data = normalize(args.action, data)
        target = Path(args.output).expanduser().absolute()
        map_mode = "offline" if data.get("action") in MAP_FREE_ACTIONS else args.map_mode
        maps = {"mode": "offline"} if map_mode == "offline" else load_map_config(map_mode=map_mode)
        if actual_map_mode(maps) == MAP_AWAITING_CHOICE:
            return {**pending_map_delivery(result_path), "business_requests": 0}
        output = render_report(data, target, map_config=maps, map_mode=map_mode or "auto",
                               attachment_paths=[Path(p).expanduser().absolute() for p in args.attachment])
        return {"stage": "DELIVERED", "report": str(output), "business_requests": 0,
                **report_sharing_details(maps)}
    from qianyu_lib.jobs import Runner
    runner = Runner(load_config(args.base_url, map_mode=args.map_mode), args.work_dir,
                    rerender=args.map_mode is not None)
    if args.command == "batch":
        from qianyu_lib.batch import run_batch
        return run_batch(runner, args.input, poll=args.poll)
    options = {"wait": args.wait, "poll_interval": args.poll_interval}
    if args.command == "run":
        return runner.run(args.action, read_json(args.input), request_id=args.request_id, **options)
    return runner.resume(args.operation_id, replay=args.replay, refresh_result=args.refresh_result,
                         poll_once=args.poll_once, **options)


def main():
    try:
        result = execute(parser().parse_args())
        print(json.dumps({"ok": True, "data": result}, ensure_ascii=False, allow_nan=False))
        return 0
    except SkillError as exc:
        print(json.dumps({"ok": False, "error": exc.as_dict()}, ensure_ascii=False, allow_nan=False))
        return 1
    except (ValueError, TypeError, KeyError) as exc:
        # Do not echo input documents: they may contain mistakenly supplied credentials.
        print(json.dumps({"ok": False, "error": {"code": "INVALID_ARGUMENT",
                         "message": str(exc)}}, ensure_ascii=False))
        return 2
    except OSError as exc:
        print(json.dumps({"ok": False, "error": {"code": "LOCAL_IO_ERROR",
                         "message": "本地文件或网络操作失败", "exception": type(exc).__name__}}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    sys.exit(main())
