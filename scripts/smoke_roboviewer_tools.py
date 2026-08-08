#!/usr/bin/env python3
"""Smoke-test RoboViewer skills without the LangGraph agent.

Watch the RoboViewer window while this runs. Each step prints PASS/FAIL and
pauses briefly so you can see the viewport update.

Prerequisites:
  1. RoboViewer running (``npm run tauri dev``) with a robot in the scene
  2. Fresh bridge token at ``~/.roboviewer/bridge-token``
  3. Env configured (``source setup.sh``)

Usage (from repo root):

  export PYTHONPATH="$(pwd)"
  source setup.sh
  export ROBOVIEWER_TOKEN_FILE="$HOME/.roboviewer/bridge-token"
  python3 scripts/smoke_roboviewer_tools.py
  python3 scripts/smoke_roboviewer_tools.py --skip-gripper
  python3 scripts/smoke_roboviewer_tools.py --only get_tcp,move_translate
"""

from __future__ import annotations

import argparse
import sys
import time
import traceback
from typing import Callable

from lerobot_agents.config import RobotConfig
from lerobot_agents.roboviewer_service import RoboViewerService


def _pause(seconds: float, label: str) -> None:
    print(f"    … watch RoboViewer ({label}), {seconds:.1f}s")
    time.sleep(seconds)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--pause",
        type=float,
        default=2.0,
        help="Seconds to wait after each motion so you can see it (default: 2)",
    )
    parser.add_argument(
        "--skip-gripper",
        action="store_true",
        help="Skip open/close gripper (needs scene object configured)",
    )
    parser.add_argument(
        "--only",
        default="",
        help="Comma-separated tool names to run (default: all)",
    )
    args = parser.parse_args()

    only = {name.strip() for name in args.only.split(",") if name.strip()}

    RoboViewerService.reset_instance()
    config = RobotConfig()
    service = RoboViewerService.instance(config)

    print("Connecting to RoboViewer…")
    print(f"  endpoint   : {config.roboviewer_endpoint}")
    print(f"  robot_name : {config.roboviewer_robot_name!r}")
    print(f"  token_file : {config.roboviewer_token_file or '(auto)'}")
    print(f"  gripper    : {config.roboviewer_gripper_name!r}")
    print(f"  object     : {config.roboviewer_gripper_object_name!r}")
    try:
        service.connect()
    except Exception as error:
        print(f"CONNECT FAIL: {error}")
        print(
            "Fix: start RoboViewer, ensure ~/.roboviewer/bridge-token is fresh, "
            "source setup.sh, export ROBOVIEWER_TOKEN_FILE."
        )
        return 1
    print("CONNECT PASS\n")

    results: list[tuple[str, bool, str]] = []

    def run(name: str, fn: Callable[[], object], *, pause_after: float | None = None) -> None:
        if only and name not in only:
            return
        print(f"[{name}]")
        try:
            out = fn()
            msg = repr(out) if out is not None else "ok"
            if len(msg) > 160:
                msg = msg[:157] + "..."
            print(f"  PASS  {msg}")
            results.append((name, True, msg))
            if pause_after is None:
                _pause(args.pause, name)
            elif pause_after > 0:
                _pause(pause_after, name)
        except Exception as error:
            print(f"  FAIL  {error}")
            traceback.print_exc(limit=2)
            results.append((name, False, str(error)))

    # --- state ---
    run("get_joint_positions", lambda: service.get_joints(), pause_after=0.5)
    run("get_end_effector_pose", lambda: service.get_tcp(), pause_after=0.5)

    # --- motion ---
    run("move_to_zero", lambda: service.move_to_zero(include_gripper=False))

    def move_joint1() -> object:
        return service.move_to_joints({"joint1": 15.0})

    run("move_arm_joints", move_joint1)
    run("move_to_zero_again", lambda: service.move_to_zero(include_gripper=False))

    def translate_up() -> object:
        return service.move_translate(dz=0.05)

    run("move_translate", translate_up)

    def absolute_pose() -> object:
        tcp = service.get_tcp()
        return service.move_to_pose(
            [tcp["x"], tcp["y"], tcp["z"] + 0.03, tcp["rx"], tcp["ry"], tcp["rz"]],
            wait=True,
        )

    run("move_to_pose", absolute_pose)

    # --- saved poses ---
    pose_name = "smoke_test_pose"

    def save_pose() -> object:
        service.save_pose(pose_name)
        return pose_name

    run("save_current_pose", save_pose, pause_after=0.5)

    run("list_saved_poses", lambda: service.list_poses(), pause_after=0.5)

    def move_saved() -> object:
        return service.move_to_saved_pose(pose_name)

    run("move_to_saved_pose", move_saved)

    # --- gripper ---
    if not args.skip_gripper:
        run("close_gripper", lambda: service.set_gripper(0.0), pause_after=args.pause)
        run("open_gripper", lambda: service.set_gripper(100.0), pause_after=args.pause)
    else:
        print("[close_gripper] SKIPPED")
        print("[open_gripper] SKIPPED")

    # --- expected unavailable ---
    def solve_ik() -> object:
        service.solve_ik([0.3, 0.0, 0.4, 0.0, 0.0, 0.0])
        return "unexpected success"

    if not only or "solve_ik" in only:
        print("[solve_ik] (expected NotImplementedError)")
        try:
            solve_ik()
            print("  FAIL  solve_ik should raise NotImplementedError")
            results.append(("solve_ik", False, "should be unimplemented"))
        except NotImplementedError as error:
            print(f"  PASS  {error}")
            results.append(("solve_ik", True, "unimplemented as expected"))

    service.disconnect()

    print("\n=== SUMMARY ===")
    passed = sum(1 for _, ok, _ in results if ok)
    failed = sum(1 for _, ok, _ in results if not ok)
    for name, ok, msg in results:
        print(f"  {'PASS' if ok else 'FAIL'}  {name}: {msg}")
    print(f"\n{passed} passed, {failed} failed, {len(results)} total")
    return 0 if failed == 0 else 2


if __name__ == "__main__":
    sys.exit(main())
