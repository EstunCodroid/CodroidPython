#!/usr/bin/env python3
"""
示例 16 — 力控工艺包演示（导纳柔顺 + 恒力跟踪）

【目的】
  按力控工艺包 v1.2 分类演示四种工艺模式：
  一、柔顺 [compliance]：全轴导纳柔顺，关节往复运动
  二、恒力 [constant_force]：Z 轴恒力跟踪，运行中在线调整目标力
  三、接触 [contact]：Z 向 -10N 找面，X/Y 柔顺
  四、搜孔 [search]：Z 向 5N 按压，法面螺旋搜索，沉入 7mm 判落孔

  六维轴顺序 [X, Y, Z, Rx, Ry, Rz]：0 位置 / 1 力 / 2 柔顺
  v1.2 的阻尼在 initForceCtrl 配置，刚度在各模式 initXxx 配置，无质量项。

【前置条件】
  - 控制器固件支持力控工艺包 v1.2（action 指令）
  - 已装六维力传感器、负载配置正确、可远程控制、允许上使能
  - 零力校准：机器人静止、无外部接触
  - 进入力控前 TCP 速度须 ≈ 0（>1 mm/s 会被拒绝）
  - 上次扎空/保护停会锁存系统错误，启动时自动 ClearSystemError，否则上使能无效

【涉及协议】
  - 控制器 TCP 9001，JSON 帧 {"id", "action", "ty": "Robot/<action>", "db": {...}}
  - 标准流程：forceCtrlZeroCalibration → initForceCtrl → initX → enableX →
    轮询 getForceState.state >= 10 → 运行 → stopForceCtrl
  - 力控坐标系：0 TCP / 1 用户系 / 2 世界系

【运行】
    均在项目根目录 CodroidPython/ 执行。

【注意】
  - 恒力/接触/搜孔会让机器人出力或按压，运行前确认工作空间无异物
  - 过力保护为内置安全机制，无法通过 API 关闭
  - 远程模式会锁住手柄/网页；脚本退出时自动下电并退出远程
  - 固件 2.4.2.11 切换中会上报 state=6（isSwitching=True）
"""
from __future__ import annotations

import argparse
import sys
import time

from codroid import (
    CodroidClient,
    CodroidError,
    ForceAxisMode,
    ForceFrame,
    ForceHealth,
    ForceSessionState,
    InitConsoleUtf8,
    JointPoint,
)

# 导纳参数：刚度 K、阻尼 D（v1.2 无质量项）
STIFFNESS = [800, 800, 800, 50, 50, 50]        # N/m, N·m/rad
DAMPING = [250, 250, 250, 7.5, 7.5, 7.5]       # N·s/m, N·m·s/rad

AXIS_ALL_COMPLIANT = [ForceAxisMode.COMPLIANT] * 6
AXIS_Z_FORCE = [ForceAxisMode.POSITION, ForceAxisMode.POSITION, ForceAxisMode.FORCE,
                ForceAxisMode.POSITION, ForceAxisMode.POSITION, ForceAxisMode.POSITION]
AXIS_SURFACE_FOLLOW = [ForceAxisMode.COMPLIANT, ForceAxisMode.COMPLIANT, ForceAxisMode.FORCE,
                       ForceAxisMode.POSITION, ForceAxisMode.POSITION, ForceAxisMode.POSITION]
# 搜索表同手册示例 [2,2,1,2,2,2]：控制器初始化时把孔轴覆写为力、法面覆写为柔顺
AXIS_SEARCH = [ForceAxisMode.COMPLIANT, ForceAxisMode.COMPLIANT, ForceAxisMode.FORCE,
               ForceAxisMode.COMPLIANT, ForceAxisMode.COMPLIANT, ForceAxisMode.COMPLIANT]
AXIS_ALL_POSITION = [ForceAxisMode.POSITION] * 6


def show(robot, tag: str) -> None:
    """打印一行关键力控状态。"""
    s = robot.GetForceState()
    print(f"  [{tag}] 状态 {s.state} 模式 {s.mode} | "
          f"外力 {[f'{v:.2f}' for v in s.wrench_tcp]} | "
          f"期望 {[f'{v:.2f}' for v in s.desired_wrench]} | "
          f"误差 {[f'{v:.2f}' for v in s.track_error]} | "
          f"接触 {s.is_contact} 过力 {s.is_overforce} 健康 {ForceHealth(s.health).name}")


def wait_mode(robot, expected: ForceSessionState, timeout_s: float = 10.0) -> None:
    """enableX 受理后轮询 getForceState.state 到目标模式（0 → 1 → 3 → 10..13）。"""
    deadline = time.monotonic() + timeout_s
    while True:
        s = robot.GetForceState()
        if s.state == expected:
            return
        if s.state == ForceSessionState.ERROR:
            raise CodroidError(f"力控进入失败: lastError={s.last_error}")
        if time.monotonic() >= deadline:
            raise CodroidError(f"力控进入超时: state={s.state} 目标 {expected}")
        time.sleep(0.1)


def stop_force(robot) -> None:
    """退出力控并等到 Disabled，避免下一次 Init 被 16167 拒绝。"""
    try:
        robot.StopForceCtrl(smooth_time_ms=500)
    except CodroidError:
        pass
    deadline = time.monotonic() + 5
    while robot.GetForceState().state != ForceSessionState.DISABLED and time.monotonic() < deadline:
        time.sleep(0.1)


def clear_force(robot, tag: str) -> None:
    """零力校准：清除六维力零点漂移（机器人须静止、无外部接触）。"""
    resp = robot.ForceCtrlZeroCalibration(calibration_time_ms=1000)
    print(f"  [{tag}] 已清除外力: {resp.db.get('extWrenchAfterTare')}")


def demo_compliance(robot) -> None:
    """全轴柔顺 + 关节往复运动。"""
    print("\n===== 演示一 [compliance]：导纳-柔顺 =====")
    clear_force(robot, "compliance")
    robot.InitForceCtrl(frame=ForceFrame.TCP, damping=DAMPING)
    robot.InitCompliance(axis_mode=AXIS_ALL_COMPLIANT, stiffness=STIFFNESS)
    robot.EnableCompliance(switch_time_ms=200)
    wait_mode(robot, ForceSessionState.COMPLIANCE)
    time.sleep(2)

    p1 = JointPoint.Degrees([160, 0, 90, 0, 90, 0])
    p2 = JointPoint.Degrees([180, 0, 90, 0, 90, 0])
    for _ in range(2):
        robot.MovJ(p1, 30, 100)
        time.sleep(3)
        show(robot, "compliance")
        robot.MovJ(p2, 30, 100)
        time.sleep(3)
        show(robot, "compliance")

    stop_force(robot)


def demo_constant_force(robot) -> None:
    """Z 轴恒力 2N，运行中在线调参。"""
    print("\n===== 演示二 [constant_force]：导纳-恒力跟踪 =====")
    clear_force(robot, "constant_force")
    # 力控会话：TCP 坐标系 + 阻尼（v1.2 无质量项）
    robot.InitForceCtrl(frame=ForceFrame.TCP, damping=DAMPING)
    # 恒力表：Z 轴力控、其余位控；纯力跟踪刚度取 0；期望力带符号
    robot.InitConstForce(
        axis_mode=AXIS_Z_FORCE,
        desired_force=[0, 0, 2, 0, 0, 0],      # Z 向下 2N
        stiffness=[0] * 6,                     # 纯力跟踪取 0
    )
    # 进入恒力模式，等 state 从 1→3→11
    robot.EnableConstForce(switch_time_ms=500)
    wait_mode(robot, ForceSessionState.CONST_FORCE)
    time.sleep(3)                              # 等出力稳定

    # 运行中在线调参：仅 state=11 受理，过渡完成回到 11
    for fz in (5,2):
        print(f"  [constant_force] 在线调整 Z 目标力到 {fz}N")
        robot.TuneForceParams(desired_force=[0, 0, fz, 0, 0, 0])
        wait_mode(robot, ForceSessionState.CONST_FORCE)
        time.sleep(3)
        show(robot, "constant_force")

    stop_force(robot)                          # 退力控并等 state 回 0


def demo_contact(robot) -> None:
    """Z 向 -10N 找面，X/Y 柔顺。"""
    print("\n===== 演示三 [contact]：接触 =====")
    clear_force(robot, "contact")
    # 力控会话：TCP 坐标系 + 阻尼（v1.2 无质量项）
    robot.InitForceCtrl(frame=ForceFrame.TCP, damping=DAMPING)
    # 接触表：沿 Z 以 5N 压向工件，力达标即判定接触并切到 contacted 表
    robot.InitContact(
        contact_axis=2,                        # 接触轴：0=X / 1=Y / 2=Z
        contact_force=5.0,                   # 接触力，N，带符号
        axis_mode=AXIS_SURFACE_FOLLOW,         # X/Y 柔顺、Z 力控、姿态位控
        stiffness=[400, 400, 0, 0, 0, 0],      # X/Y 柔顺轴刚度；Z 轴由控制器覆写为 0
        max_travel=150.0,                      # 最大接触行程 mm，超出判扎空
        timeout_ms=10000.0,                    # 最大接触时间 ms，超时判扎空
        contacted={"axisMode": AXIS_ALL_POSITION},  # 接触后全轴位控，保持位姿
    )
    # doContact = enableContact + 轮询到终态：0 已接触 / -2 扎空
    r = robot.DoContact(timeout_s=15.0)
    print(f"  [contact] 接触结果 {r}（0 已接触 / -2 扎空）")
    show(robot, "contact")
    stop_force(robot)                          # 退力控并等 state 回 0


def demo_search(robot) -> None:
    """按力控 API §8.3：Z 向 5N 压紧，法面螺旋搜索，沉入 7mm 判落孔。"""
    print("\n===== 演示四 [search]：搜孔 =====")
    clear_force(robot, "search")
    robot.InitForceCtrl(frame=ForceFrame.TCP, damping=DAMPING)
    # 进入前把孔轴对准孔口，法面偏差宜在 maxAmplitude/K = 6/500 ≈ 12mm 内
    robot.InitForceSearch(
        hole_axis=2,                            # 孔轴：0=X / 1=Y / 2=Z
        press_force=5.0,                        # 按压力 N，带符号，绝对值须 > 1N
        axis_mode=AXIS_SEARCH,                  # 孔轴由控制器覆写为力、法面覆写为柔顺
        stiffness=[500, 500, 0, 30, 30, 30],    # 法面 500 N/m；孔轴刚度由控制器覆写为 0
        sink_depth=15.0,                         # 沉入超过 7mm 判落孔
        timeout_ms=20000.0,                     # 最大搜索时间 20s
        orient_search_axis=2,                   # 姿态搜索轴：Rz
        orient_search_amp=0.0,                  # 0 = 关闭姿态搜索
        orient_search_freq=0.5,                 # 姿态搜索频率 Hz，须 > 0
        search_pattern={                        # 法面螺旋力-时间曲线
            "type": "spiral",
            "amplitudeStepPerRev": 1.0,         # 每圈幅值增量 N/圈，须 > 0
            "freqHz": 0.5,                      # 0.5 圈/s
            "maxAmplitude": 6.0,                # 最大力幅 N，搜索半径 ≈ 6/500 = 12mm
            "sweep": "pingpong",                # 到上限后回落再上升
        },
        found={                                 # 落孔后参数表：六维柔顺
            "axisMode": [ForceAxisMode.COMPLIANT] * 6,
            "stiffness": [300, 300, 300, 10, 10, 10],
            "desiredForce": [0.0] * 6,
        },
    )
    r = robot.DoForceSearch(timeout_s=25.0)
    print(f"  [search] 搜孔结果 {r}（0 已落孔 / -2 超时）")
    s = robot.GetForceSearchState()
    print(f"  [search] 子状态 {s.search_state}（1 按压中 / 2 搜索中 / 0 已落孔 / -2 超时）| "
          f"沉入 {s.sink_depth:.2f}mm | 径向 {s.radial_displacement:.2f}mm")
    if s.found_pose:
        print(f"  [search] 落孔位姿 {[f'{v:.2f}' for v in s.found_pose]}")
    show(robot, "search")
    stop_force(robot)


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(description="力控工艺包演示")
    p.add_argument("--robot", default="192.168.1.136", help="控制器 IP")
    p.add_argument("--demo", nargs="+",
                   choices=["compliance", "constant_force", "contact", "search", "all"],
                   default=["all"], help="选择演示场景，可多选：--demo contact search")
    args = p.parse_args(argv)

    robot = CodroidClient(host=args.robot)
    robot.Connect()
    try:
        robot.EnterRemoteModeViaAuto()
        robot.ClearSystemError()      # 锁存错误会让 SwitchOn 无效
        robot.SwitchOn()
        time.sleep(3)

        try:
            robot.StopForceCtrl(smooth_time_ms=0)   # 上次会话未退出时先退出
            time.sleep(1)
        except CodroidError:
            pass

        selected = set(args.demo)
        if selected & {"compliance", "all"}:
            demo_compliance(robot)
        if selected & {"constant_force", "all"}:
            demo_constant_force(robot)
        if selected & {"contact", "all"}:
            demo_contact(robot)
        if selected & {"search", "all"}:
            demo_search(robot)
    except KeyboardInterrupt:
        print("\n已中断，正在安全退出力控...")
    finally:
        try:
            robot.StopForceCtrl(smooth_time_ms=300)
        except Exception:
            pass
        robot.ToAuto()
        robot.ToManual()
        time.sleep(1)
        robot.SwitchOff()
        try:
            robot.Disconnect()
        except CodroidError as exc:
            if "10074" not in str(exc):     # 退出远程后停 CRI 推送会被拒
                print(f"断开连接失败: {exc}")
        print("✓ 已下电")

    return 0


if __name__ == "__main__":
    InitConsoleUtf8()
    raise SystemExit(main(sys.argv[1:]))
