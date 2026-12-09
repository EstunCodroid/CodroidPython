#!/usr/bin/env python3
"""
力控状态轮询示例

只获取传感器状态并打印，每秒轮询一次，Ctrl+C 退出。

【运行】
  PYTHONPATH=src python3 examples/force_read_state.py
  PYTHONPATH=src python3 examples/force_read_state.py 192.168.1.136
"""
from __future__ import annotations

import sys
import time

from codroid import (
    CodroidControlInterface,
    ForceErrorFlags,
    ForceHealth,
    ForceMode,
    ForceSessionState,
    InitConsoleUtf8,
)


def fmt6(arr, prec=2):
    """安全格式化 6 元素列表，不足补零。"""
    v = list(arr) + [0.0] * 6
    return f"[{v[0]:7.{prec}f}, {v[1]:7.{prec}f}, {v[2]:7.{prec}f}, {v[3]:7.{prec}f}, {v[4]:7.{prec}f}, {v[5]:7.{prec}f}]"


def main():
    host = sys.argv[1] if len(sys.argv) > 1 else "192.168.1.136"

    with CodroidControlInterface(host=host) as robot:
        print(f"已连接 {host}，每秒轮询力控状态，Ctrl+C 退出\n")

        try:
            while True:
                state = robot.GetForceState()
                contact = robot.GetContactState()
                search = robot.GetForceSearchState()

                print(f"会话: {ForceSessionState(state.state).name}  |  工艺: {ForceMode(state.mode).name}"
                      f"  |  切换中: {state.is_switching}  |  已初始化: {state.inited}")
                print(f"已进入: {state.enabled}  |  数据有效: {state.valid}  |  健康: {ForceHealth(state.health).name}"
                      f"  |  错误: {ForceErrorFlags(state.error_flags).name}  |  过力: {state.is_overforce}")
                print(f"  TCP 外力:  {fmt6(state.wrench_tcp)}")
                print(f"  基座外力:  {fmt6(state.wrench_base)}")
                print(f"  期望力:    {fmt6(state.desired_wrench)}")
                print(f"  跟踪误差:  {fmt6(state.track_error, 4)}")
                print(f"  修正位姿:  {fmt6(state.delta_pose, 4)}")
                # 力控未初始化时 contact/search 返回 success=False，子状态为 -1
                contact_txt = (f"{contact.contact_state}  (行程 {contact.travel:.1f}mm)"
                               if contact.success else f"不可用: {contact.msg}")
                search_txt = (f"{search.search_state}  (沉入 {search.sink_depth:.1f}mm,"
                              f" 径向位移 {search.radial_displacement:.1f}mm)"
                              if search.success else f"不可用: {search.msg}")
                print(f"  接触子状态:   {contact_txt}")
                print(f"  搜孔子状态:   {search_txt}")
                print()

                time.sleep(1)
        except KeyboardInterrupt:
            print("\n已退出")


if __name__ == "__main__":
    InitConsoleUtf8()
    main()
