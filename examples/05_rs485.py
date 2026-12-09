#!/usr/bin/env python3
"""
示例 05 — 末端 RS485（初始化 / 清空 / 写 / 按长度读）

【目的】
  演示通过 TCP 转发的末端 485 收发，示例帧为 Modbus 读保持寄存器（仅作格式参考）。

【前置条件】
  - 末端 485 硬件与从站已连接
  - 波特率与从站一致（示例 115200 8N1）

【涉及协议】
  - TCP RS485Flange/init、RS485Flange/flush、RS485Flange/write、RS485Flange/read

【运行】
  均在项目根目录 CodroidPython/ 执行。

  临时启动（未安装 SDK，直接使用 src 源码）：
    Linux / macOS:   PYTHONPATH=src python examples/05_rs485.py [参数...]
    Windows PS:      $env:PYTHONPATH="src"; python examples/05_rs485.py [参数...]
    Windows cmd:     set PYTHONPATH=src && python examples\05_rs485.py [参数...]

  本地安装启动（pip install -e . 后）：
    python examples/05_rs485.py --robot 192.168.8.136

【注意】
  - RS485Flange/read 不携带超时字段；无数据时 db 为空，示例通过轮询等待
"""
from __future__ import annotations

import argparse
import sys
import time

from codroid import CodroidControlInterface, InitConsoleUtf8, RS485BaudRate, PrintBanner


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(description="RS485 init / flush / write / read")
    p.add_argument("--robot", default="192.168.1.136", help="控制器 IP")
    args = p.parse_args(argv)

    PrintBanner("05 — RS485", subtitle=args.robot)

    try:
        with CodroidControlInterface(host=args.robot) as robot:
            robot.EnterRemoteModeViaAuto()

            # 配置末端 485 参数（枚举与 C# RS485BaudRate 对齐）
            print("初始化 115200 N 8 1 / RS485 init")
            robot.Rs485Init(baudrate=RS485BaudRate.B115200)
            robot.Rs485Flush()

            # 示例 Modbus RTU：站号 1，功能码 03，读 2 个寄存器（CRC 已含在帧内）
            cmd = b"\x01\x03\x00\x00\x00\x02\xC4\x0B"
            print(f"发送 / TX: {cmd.hex()}")
            robot.Rs485Write(cmd)

            print("读取响应（7 字节）/ Read...")
            res = None
            for _ in range(20):
                res = robot.Rs485Read(length=7)
                if res.is_success and res.db:
                    break
                time.sleep(0.05)
            if res is not None and res.is_success and res.db:
                received = bytes(res.db)
                print(f"收到 / RX (hex): {received.hex()}")
            else:
                print("未收到或失败 / No data or read failed")
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    InitConsoleUtf8()
    raise SystemExit(main(sys.argv[1:]))
