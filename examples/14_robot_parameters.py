#!/usr/bin/env python3
"""
示例 14 — 机器人设置参数（当前 API：Robot/getTools / setTools 等）

【目的】
  演示当前 Python SDK 的工具 / 用户坐标系设置接口：
  - ``GetTools`` / ``GetCoordinates``：读取工具表、坐标系列表与默认编号
  - 单槽位修改：先 ``GetTools`` 再 patch，最后 ``SetTools`` 整表下发（仅 1~15）
  - ``SetDefaultTool`` 仅改默认工具编号（0~15，无需先 Get）
  - 校验 id=0 为保留项，不可通过工具表写入

【前置条件】
  - TCP 已连控制器（端口 9001）
  - 固件支持 ``Robot/getTools`` 等接口
  - 确认现场无其它程序占用 Tool[2] 等演示槽位

【涉及协议】
  - ``Robot/getTools`` → ``db.defaultToolId`` + 16 项 ``Tool``
  - ``Robot/setTools``（整表 + ``defaultToolId``）
  - ``Robot/setDefaultTool``、``Robot/getCoordinates``
  - 本示例**不**调用 ``SetCollisionSensitivity`` / ``SetPayload``，避免改变碰撞灵敏度与当前负载编号

【运行】
  均在项目根目录 CodroidPython/ 执行。

  临时启动（未安装 SDK，直接使用 src 源码）：
    Linux / macOS:   PYTHONPATH=src python examples/14_robot_parameters.py [参数...]
    Windows PS:      $env:PYTHONPATH="src"; python examples/14_robot_parameters.py [参数...]
    Windows cmd:     set PYTHONPATH=src && python examples\14_robot_parameters.py [参数...]

  本地安装启动（pip install -e . 后）：
    python examples/14_robot_parameters.py --robot 192.168.8.136
    python examples/14_robot_parameters.py --robot 192.168.8.136 --no-restore

【注意】
  - ``SetPayload``（``Robot/setPayload``）与负载表不同，勿混淆
  - Tool[0] / Coordinate[0] 为只读项，示例在 ``SetTools`` 前拒绝 id=0；
    当前 API 未提供负载表读取接口，因此只读取工具 / 坐标系列表
"""
from __future__ import annotations

import argparse
import sys
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from codroid import (
    CodroidControlInterface,
    InitConsoleUtf8,
    PrintBanner,
    RobotFrame,
)
from codroid.exceptions import CodroidError
from codroid.robot_settings import validate_frame_id_matches, validate_writable_frame_id

FrameTable = Tuple[int, List[Dict[str, Any]]]


def _read_tools(robot: CodroidControlInterface) -> FrameTable:
    """GetTools → (defaultToolId, Tool 表)。"""
    db = robot.GetTools().db or {}
    return int(db.get("defaultToolId", 0)), [dict(f) for f in db.get("Tool") or []]


def _read_coordinates(robot: CodroidControlInterface) -> FrameTable:
    """GetCoordinates → (defaultCoordinateId, Coordinate 表)。"""
    db = robot.GetCoordinates().db or {}
    frames = [dict(f) for f in db.get("Coordinate") or []]
    return int(db.get("defaultCoordinateId", 0)), frames


def _find_frame(
    frames: Sequence[Mapping[str, Any]], frame_id: int
) -> Optional[Mapping[str, Any]]:
    for f in frames:
        if int(f.get("id", -1)) == frame_id:
            return f
    return None


def _set_tool_frame(
    robot: CodroidControlInterface, frame_id: int, frame: RobotFrame
) -> None:
    """对应旧 ``SetToolFrame``：GetTools → patch 单槽 → SetTools 整表下发。"""
    validate_writable_frame_id(frame_id)
    validate_frame_id_matches(frame_id, frame)

    default_tool_id, tools = _read_tools(robot)
    index = next(
        (i for i, f in enumerate(tools) if int(f.get("id", -1)) == frame_id), -1
    )
    if index < 0:
        raise CodroidError(f"控制器 Tool 表中未找到 id={frame_id}。")

    # 保留控制器返回的其它字段（name / xOffset 等），只覆盖位姿六项
    merged = dict(tools[index])
    merged.update(frame.to_dict())
    tools[index] = merged
    tools.sort(key=lambda f: int(f.get("id", -1)))
    robot.SetTools(default_tool_id, tools)


def _print_summary(
    label: str,
    default_tool_id: int,
    tools: Sequence[Mapping[str, Any]],
    default_coord_id: int,
    coordinates: Sequence[Mapping[str, Any]],
) -> None:
    """打印默认编号与表长度；若有 Tool[0] / Tool[2] 则打印其位姿。"""
    print(f"--- {label} ---")
    print(f"  defaultToolId={default_tool_id}, defaultCoordinateId={default_coord_id}")
    print(f"  Tool={len(tools)}, Coordinate={len(coordinates)}")

    t0 = _find_frame(tools, 0)
    if t0 is not None:
        print(
            f"  Tool[0]（只读基准）: x={t0.get('x', 0)}, "
            f"y={t0.get('y', 0)}, z={t0.get('z', 0)}"
        )
    t2 = _find_frame(tools, 2)
    if t2 is not None:
        print(
            f"  Tool[2]: x={t2.get('x', 0)}, y={t2.get('y', 0)}, z={t2.get('z', 0)}, "
            f"a={t2.get('a', 0)}, b={t2.get('b', 0)}, c={t2.get('c', 0)}"
        )


def run_robot_parameters_demo(
    robot: CodroidControlInterface,
    *,
    demo_tool_id: int = 2,
    restore: bool = True,
) -> None:
    """
    与 C# ``RunRobotParameterTest`` 相同步骤；``restore=True`` 时恢复 Tool 槽位原值。
    """
    # --- 步骤 1：读取工具 / 坐标系列表 ---
    print("\n[1] GetTools / GetCoordinates")
    default_tool_id, tools = _read_tools(robot)
    default_coord_id, coordinates = _read_coordinates(robot)
    _print_summary("初始参数", default_tool_id, tools, default_coord_id, coordinates)
    print("  注: 当前 API 无负载表读取接口；未调用 SetPayload，负载状态不变。")

    orig_tool = _find_frame(tools, demo_tool_id)
    if orig_tool is None:
        raise CodroidError(f"控制器 Tool 表中未找到 id={demo_tool_id}。")

    # --- 步骤 2：id=0 不可写 ---
    print("\n[2] SetToolFrame(0) 应被 SDK 拒绝")
    try:
        _set_tool_frame(robot, 0, RobotFrame(id=0, x=1, y=0, z=0, a=0, b=0, c=0))
        print("  错误：SetToolFrame(0) 未抛异常。", file=sys.stderr)
        raise SystemExit(1)
    except CodroidError as ex:
        print(f"  已拒绝（符合预期）: {ex}")

    # --- 步骤 3：修改单个工具坐标系（协议文档示例 x=15, y=20）---
    print(f"\n[3] SetToolFrame({demo_tool_id}) — 与 C# CodroidTest 一致")
    demo_frame = RobotFrame(
        id=demo_tool_id, x=15.0, y=20.0,
        z=float(orig_tool.get("z", 0)), a=float(orig_tool.get("a", 0)),
        b=float(orig_tool.get("b", 0)), c=float(orig_tool.get("c", 0)),
    )
    _set_tool_frame(robot, demo_tool_id, demo_frame)
    print(f"  已下发 Tool[{demo_tool_id}] x=15 y=20")

    _, tools_after = _read_tools(robot)
    t2 = _find_frame(tools_after, demo_tool_id)
    if t2:
        print(
            f"  读回 Tool[{demo_tool_id}]: x={t2.get('x', 0)}, "
            f"y={t2.get('y', 0)}, z={t2.get('z', 0)}"
        )
    t0 = _find_frame(tools_after, 0)
    if t0:
        print(
            f"  Tool[0] 仍为: x={t0.get('x', 0)}, "
            f"y={t0.get('y', 0)}（须保持全零）"
        )

    # --- 步骤 4：仅改默认工具编号（0~15）---
    print(f"\n[4] SetDefaultTool({demo_tool_id})")
    robot.SetDefaultTool(demo_tool_id)
    default_after, _ = _read_tools(robot)
    print(f"  读回 defaultToolId={default_after}")

    if restore:
        print(f"\n[恢复] SetTools({demo_tool_id}) 写回原值")
        _set_tool_frame(robot, demo_tool_id, RobotFrame.from_mapping(orig_tool))
        # 默认编号是否恢复由现场决定；此处仅恢复 Tool 数值
        print("  Tool 槽位已恢复；defaultToolId 未自动改回，请按需手动设置。")

    print("\n提示: 未调用 SetCollisionSensitivity / SetPayload，避免影响现场运行。")


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(description="Robot settings demo (getTools / setTools)")
    p.add_argument("--robot", default="192.168.1.136", help="控制器 IP")
    p.add_argument(
        "--demo-tool-id",
        type=int,
        default=2,
        help="演示修改的工具坐标系编号（1~15）",
    )
    p.add_argument(
        "--no-restore",
        action="store_true",
        help="演示结束后不恢复 Tool 槽位原值",
    )
    p.add_argument("--debug", action="store_true", help="打印 JSON 请求/响应")
    args = p.parse_args(argv)

    if not (1 <= args.demo_tool_id <= 15):
        print("--demo-tool-id 须在 1~15", file=sys.stderr)
        return 2

    PrintBanner("14 — Robot parameters (19.x)", subtitle=args.robot)
    print(
        "  将修改 Tool[{}] 并 SetDefaultTool({})；"
        "确认无冲突后再跑。".format(args.demo_tool_id, args.demo_tool_id)
    )

    try:
        with CodroidControlInterface(host=args.robot) as robot:
            robot.debug = args.debug
            # 机器人设置接口不强制远程/使能，但多数现场习惯先切远程
            robot.EnterRemoteModeViaAuto()
            run_robot_parameters_demo(
                robot,
                demo_tool_id=args.demo_tool_id,
                restore=not args.no_restore,
            )
    except KeyboardInterrupt:
        return 130
    except CodroidError as ex:
        print(f"失败: {ex}", file=sys.stderr)
        return 1
    except Exception as ex:
        print(f"异常: {ex}", file=sys.stderr)
        return 1

    PrintBanner("14 — 完成", subtitle="robot parameters demo")
    return 0


if __name__ == "__main__":
    InitConsoleUtf8()
    raise SystemExit(main(sys.argv[1:]))
