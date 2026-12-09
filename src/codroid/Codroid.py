"""
协议会话与指令实现（原 ``CodroidControlInterface`` 模块；与 C# ``CodroidClient`` 能力对应）。

对外类：``CodroidSession``；``CodroidControlInterface`` 为兼容别名。
"""
from __future__ import annotations

import copy
import threading
import socket
import time
from typing import Any, Dict, List, Mapping, Optional, Union, Sequence, cast
from .async_tcp_client import JsonStreamClient
from .exceptions import CodroidError, CodroidNetworkError, CodroidTimeoutError
from .define import *
from .utils import is_valid_variable_name
from .cri_realtime_packet_parser import CRI_PACKET_SIZE, CriStreamHandler
from ._motion_guard import MotionGuard


class CodroidSession:
    """
    TCP/UDP 协议会话与指令封装。

    C# 侧等价能力内聚于 ``CodroidClient``；Python 中 ``CodroidClient`` 继承本类并替换传输层。
    对外请优先使用 ``CodroidClient``；公开方法名与 C# / AGENTS.md §4.1 一致（PascalCase）。
    """
    
    def __init__(self, host: str = "192.168.1.136", port: int = 9001,
                 local_ip: str = "192.168.1.150", udp_port: int = 10086):
        """
        初始化控制接口 / Initialize the control interface.

        Args:
            host (str): 机器人 IP 地址 / Robot IP address.
            port (int): 端口号 (默认 9001) / Port number (default 9001).
        """
        self._net = JsonStreamClient(host, port)
        self._id_counter = 1
        self._id_lock = threading.Lock()
        self.debug = False
        # --- 新增属性 ---
        self.local_ip = local_ip
        self.udp_port = udp_port
        self.cri_cache: Optional[CriRealTimeData] = None  # 实时数据缓存
        self._cri_thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._last_cri_received_utc: float = 0.0  # time.monotonic() of last CRI packet
        # 运动目标里的外部轴数量；None 时按 CRI 返回的逻辑轴数校验。
        self._external_axis_target_count: Optional[int] = None
        # 运动状态防护：记录暂停中的运动，保证 stop / 新运动的下发顺序正确。
        self._motion_guard = MotionGuard()
        # 串行化运动类指令（预清理 + 下发），避免多线程竞争导致状态错乱。
        self._motion_op_lock = threading.RLock()

    def _send_command(self, ty: str, db: Any = None) -> CommonResponse:
        """
        内部指令发送逻辑 / Internal command transmission logic.

        Args:
            ty (str): 请求类型 / Request type.
            db (Any): 请求数据 / Request data.

        Returns:
            CommonResponse: 响应对象 / Response object.
        """
        with self._id_lock:
            self._id_counter += 1
            current_id = self._id_counter
        # 构造请求模型
        request = CodroidRequest(id=current_id, ty=ty, db=db)
        
        # 转换为字典并发送 (排除 db 为 None 的情况可根据具体接口微调)
        payload: Dict[str, Any] = {
            "id": request.id,
            "ty": request.ty
        }
        # 只有当 db 确实有值时，才放入 payload
        if request.db is not None:
            payload["db"] = request.db

        if self.debug:
            print(payload)
        self._net.send(payload)
        raw_res = self._net.receive_one()
        if self.debug:
            print(f"[recv]: {raw_res}")

        # 将原始字典映射到 CommonResponse 模型
        response = CommonResponse(
            id=raw_res.get("id", 0),
            ty=raw_res.get("ty", ""),
            db=raw_res.get("db"),
            err=raw_res.get("err")
        )

        # 协议要求：检查响应中的 err 字段处理错误
        if not response.is_success:
            # 你可以选择抛出异常，或者让用户自己判断 is_success
            # 为了 SDK 的易用性，建议捕获到 err 就抛出异常
            raise CodroidError(f"API Error [{response.ty}]: {response.err}")
        
        return response

    def _send_action_command(self, action: str, db: Any = None, timeout: Optional[float] = None,
                             allow_reject: bool = False) -> CommonResponse:
        """
        力控 action 指令发送 / Send a force-control action command.

        Args:
            action (str): 动作名称，如 "initForceCtrl"，ty 取 "Robot/<action>"。
            db (Any): 请求数据，None 发空字典。
            timeout (Optional[float]): 本次应答超时秒数，None 用连接默认值。
            allow_reject (bool): True 时不因 db.success=False 抛异常（状态读取用）。

        Returns:
            CommonResponse: 响应对象。
        """
        with self._id_lock:
            self._id_counter += 1
            current_id = self._id_counter

        payload: Dict[str, Any] = {
            "id": current_id,
            "action": action,
            "ty": f"Robot/{action}",
            "db": db if db is not None else {},
        }

        if self.debug:
            print(payload)
        sock = getattr(self._net, "_sock", None)
        old_timeout = sock.gettimeout() if (sock is not None and timeout is not None) else None
        if old_timeout is not None:
            sock.settimeout(timeout)
        try:
            self._net.send(payload)
            raw_res = self._net.receive_one()
        finally:
            if old_timeout is not None:
                try:
                    sock.settimeout(old_timeout)
                except Exception:
                    pass
        if self.debug:
            print(f"[recv]: {raw_res}")

        response = CommonResponse(
            id=raw_res.get("id", 0),
            ty=raw_res.get("ty", ""),
            db=raw_res.get("db"),
            err=raw_res.get("err"),
        )
        self._raise_action_failed(action, response, allow_reject)
        return response

    @staticmethod
    def _raise_action_failed(action: str, response: CommonResponse, allow_reject: bool = False):
        """
        力控指令失败判定 / Raise on failed force-control action.

        ``err`` 非空为框架错误；``db.success == False`` 为业务拒绝（携带 msg）。
        """
        if response.err:
            raise CodroidError(f"API Error [{action}]: {response.err}")
        if not allow_reject and isinstance(response.db, dict) and response.db.get("success") is False:
            raise CodroidError(f"力控指令 {action} 被拒绝 / rejected: {response.db.get('msg')}")

    # --- 连接管理 / Connection Management ---

    def Connect(self) -> "CodroidSession":
        """
        建立 TCP 连接 / Establish TCP connection.

        Returns:
            CodroidSession: 返回自身以支持链式调用 / Returns self for chaining.
        """
        self._net.connect()

        return self

    def _stop_cri_receiver(self) -> None:
        """停止 CRI UDP 接收线程并释放绑定端口（避免 Address already in use）。"""
        self._stop_event.set()
        t = self._cri_thread
        self._cri_thread = None
        if t is not None and t.is_alive():
            t.join(timeout=5.0)

    def _start_cri_receiver(self, mask: int = 0xFFFF):
        """启动 UDP 接收线程"""
        self._stop_cri_receiver()
        self._stop_event.clear()
        self._cri_thread = threading.Thread(
            target=self._cri_receiver_loop, 
            daemon=True
        )
        self._cri_thread.start()

    def _cri_receiver_loop(self):
        """UDP 接收循环（308 字节基础布局，兼容尾部附加轴数据）"""
        handler = CriStreamHandler(
            high_precision=True,
            mask=0xFFFF,
            joint_count=6,
            extra_axis_count=0,
        )

        try:
            handler.bind(self.udp_port)
            handler._sock.settimeout(1.0)
            print(f"UDP 监听已启动: {self.local_ip}:{self.udp_port}")  # 调试信息

            while not self._stop_event.is_set():
                try:
                    data, addr = handler._sock.recvfrom(2048)
                    if self.debug:
                        print(f"收到来自 {addr} 的数据，长度: {len(data)} 字节")
                    extra_bytes = len(data) - CRI_PACKET_SIZE
                    if extra_bytes < 0 or extra_bytes % 8 != 0:
                        if self.debug:
                            print(f"跳过非 308+N*8 字节 CRI 包: {len(data)} 字节")
                        continue
                    handler.extra_axis_count = extra_bytes // 8
                    parsed = handler.parse_packet(data)
                    self.cri_cache = parsed
                    self._last_cri_received_utc = time.monotonic()
                    self._motion_guard.on_cri(parsed.status)
                except socket.timeout:
                    continue
                except Exception as e:
                    if not self._stop_event.is_set():
                        print(f"CRI 数据接收或解析错误: {e}")
        finally:
            handler._sock.close()


    def _close_connection(self):
        """
        关闭连接 / Close connection.
        """
        try:
            self.StopCriDataPush()
        except Exception:
            # 连接已被对端重置时，清理阶段不应再抛异常（会掩盖原始错误）
            pass
        finally:
            self._stop_cri_receiver()
            self._net.close()

    def Disconnect(self):
        """断开 TCP 并停止 CRI 接收（C# ``Disconnect``）。"""
        self._close_connection()

    @property
    def CriData(self) -> Optional[CriRealTimeData]:
        """最新 CRI 快照（线程安全深拷贝，与 C# ``CriData`` 行为一致）。"""
        cache = self.cri_cache
        return copy.deepcopy(cache) if cache is not None else None

    def WaitForCriData(self, timeout: float = 5.0) -> CriRealTimeData:
        """
        等待第一个 CRI 数据包到达 / Wait for the first CRI packet.

        调用 ``*Sync`` 阻塞运动方法前，需确保 CRI 数据已开始推送。
        本方法阻塞直到收到第一个 CRI 包或超时。

        Args:
            timeout: 最大等待秒数，默认 5.0。

        Returns:
            CriRealTimeData: 首个 CRI 快照。

        Raises:
            CodroidTimeoutError: 超时未收到 CRI 数据。
        """
        start = time.monotonic()
        while (time.monotonic() - start) < timeout:
            if self.cri_cache is not None:
                return self.cri_cache
            time.sleep(0.05)
        raise CodroidTimeoutError(
            f"WaitForCriData timed out ({timeout:.1f}s). "
            "Ensure StartListenUdp / StartCriDataPush is called first."
        )

    def StartListenUdp(self): 
        try:            
            # 1. 先停止旧的推送
            self.StopCriDataPush()
            time.sleep(0.1)
            
            # 2. 先在本地打开 UDP 监听端口
            self._start_cri_receiver() 
            
            # 3. 再通知机器人开始推送数据
            self.StartCriDataPush(ip=self.local_ip, port=self.udp_port)
            
            if self.debug:
                print(f"实时数据同步已开启，监听端口: {self.udp_port}")
                
        except Exception as e:
            # 二进制环境下，务必捕获并打印具体的异常
            print(f"UDP 监听启动失败: {type(e).__name__}: {e}")
            raise e

    # --- 接口实现 ---

    def RunScript(
        self,
        main_script: str,
        sub_threads: Optional[Dict[str, str]] = None,
        sub_programs: Optional[Dict[str, str]] = None,
        interrupts: Optional[Dict[str, str]] = None,
        vars: Optional[Dict[str, Any]] = None,
    ) -> CommonResponse:
        """
        2.1 运行脚本 / Run script（C# ``RunScript``）。

        Args:
            main_script (str): Lua 脚本代码 / Lua script code.
            sub_threads (dict, optional): 子线程脚本 ``{name: lua_code}``。
            sub_programs (dict, optional): 子程序脚本 ``{name: lua_code}``。
            interrupts (dict, optional): 中断处理脚本 ``{name: lua_code}``。
            vars (dict, optional): 脚本共享变量 / Shared variables for the script.

        Returns:
            CommonResponse: 响应对象 / Response object.
        """
        scripts: Dict[str, Any] = {"main": main_script}
        if sub_threads:
            scripts["subThreads"] = sub_threads
        if sub_programs:
            scripts["subPrograms"] = sub_programs
        if interrupts:
            scripts["interrupts"] = interrupts
        db: Dict[str, Any] = {"scripts": scripts}
        if vars:
            db["vars"] = vars
        return self._send_command("project/runScript", db)

    def __run_script(self, main_script: str, vars: Optional[Dict[str, Any]] = None) -> CommonResponse:
        """兼容旧代码调用 ``__run_script``。"""
        return self.RunScript(main_script, vars=vars)

    def EnterRemoteScriptMode(self) -> CommonResponse:
        """
        2.2 进入远程脚本模式 / Enter remote script mode.

        Returns:
            CommonResponse: 响应对象 / Response object.
        """
        return self._send_command("project/enterRemoteScriptMode")

    def Run(self, project_id: str) -> CommonResponse:
        """
        2.3 运行指定工程 / Run specified project.

        Args:
            project_id (str): 工程唯一标识 ID / Unique project ID.

        Returns:
            CommonResponse: 响应对象 / Response object.
        """
        return self._send_command("project/run", {"id": project_id})

    def RunByIndex(self, index: int) -> CommonResponse:
        """
        2.4 通过索引号运行工程 / Run project by index（C# ``RunByIndex``）。

        Args:
            index (int): 工程映射索引号 / Project mapping index.

        Returns:
            CommonResponse: 响应对象 / Response object.
        """
        return self._send_command("project/runByIndex", index)

    def RunStep(self, project_id: str) -> CommonResponse:
        """
        2.5 单步运行（C# ``RunStep``）。
        """
        return self._send_command("project/runStep", {"id": project_id})

    def PauseProject(self) -> CommonResponse:
        """
        2.6 暂停工程 / Pause project.

        Returns:
            CommonResponse: 响应对象 / Response object.
        """
        return self._send_command("project/pause")

    def ResumeProject(self) -> CommonResponse:
        """
        2.7 恢复运行 / Resume project.

        Returns:
            CommonResponse: 响应对象 / Response object.
        """
        return self._send_command("project/resume")

    def StopProject(self) -> CommonResponse:
        """
        2.8 停止运行 / Stop project.

        Returns:
            CommonResponse: 响应对象 / Response object.
        """
        return self._send_command("project/stop")

    def SetStartLine(self, line: int) -> CommonResponse:
        """
        2.13 设置启动行 / Set start line.

        Args:
            line (int): 主程序开始执行的行号 / Starting line number.

        Returns:
            CommonResponse: 响应对象 / Response object.
        """
        return self._send_command("project/setStartLine", line)

    def ClearStartLine(self) -> CommonResponse:
        """
        2.14 清除启动行设置 / Clear start line setting.

        Returns:
            CommonResponse: 响应对象 / Response object.
        """
        return self._send_command("project/clearStartLine")

    def GetGlobalVars(self):
        """
        3.2 获取全局变量 / Get global variables（C# ``GetGlobalVars``）。

        Returns:
            CommonResponse: 响应对象 / Response object.
        """
        return self._send_command("globalVar/getVars")

    def GetGlobalVarsCatalog(self):
        """
        C# ``GetGlobalVarsCatalog``：与 ``get_global_vars`` 相同 TCP 请求（``globalVar/getVars``）；
        C# 侧再经 ``GlobalVarCatalogParser`` 解析；Python 当前直接返回原始 ``CommonResponse``。
        """
        return self.GetGlobalVars()

    def SaveGlobalVars(self, variables: Dict[str, GlobalVariable]) -> CommonResponse:
        """
        3.3 保存全局变量 / Save global variables（C# ``SaveGlobalVars``）。

        Args:
            variables (Dict[str, GlobalVariable]): 变量名与变量对象的映射 / Map of variable names to GlobalVariable objects.

        Returns:
            CommonResponse: 响应对象 / Response object.
        """
        db_payload = {}
        
        for var_name, var_obj in variables.items():
            # 1. 校验变量名是否合法
            if not is_valid_variable_name(var_name):
                raise CodroidError(f"非法变量名 / Illegal variable name: '{var_name}'")
            
            # 2. 转换数据格式
            db_payload[var_name] = var_obj.to_robot_format()
            
        return self._send_command("globalVar/saveVars", db_payload)

    def SaveGlobalVar(self, name: str, variable: GlobalVariable) -> CommonResponse:
        """C# ``SaveGlobalVar``：单变量增量保存。"""
        return self.SaveGlobalVars({name: variable})
    
    def RemoveGlobalVars(self, names: List[str]) -> CommonResponse:
        """
        3.4 删除全局变量 / Remove global variables（C# ``RemoveGlobalVars``）。

        Args:
            names (List[str]): 要删除的变量名列表 / List of variable names to remove.

        Returns:
            CommonResponse: 响应对象 / Response object.
        """
        # 校验变量名合法性
        for name in names:
            if not is_valid_variable_name(name):
                raise CodroidError(f"试图删除非法的变量名 / Illegal variable name: '{name}'")
                
        return self._send_command("globalVar/removeVars", names)

    def GetProjectVar(self):
        """
        4.1 获取当前所有工程变量值(仅在工程运行中有效) / Get the values of all current project variables (only valid when the project is running)

        Returns:
            CommonResponse: 响应对象 / Response object.
        """
        return self._send_command("globalVar/GetProjectVarUpdate")

    def Rs485Init(
        self, baudrate: Union[RS485BaudRate, int], 
        stop_bit: RS485StopBits = RS485StopBits.ONE, 
        parity: RS485Parity = RS485Parity.NONE
    ) -> CommonResponse:
        """
        5.1 初始化末端 485 / Initialize RS485（协议 ``RS485Flange/init``）。

        Args:
            baudrate (int): 波特率 / Baud rate.
            stop_bit (RS485StopBits): 停止位 (1或2) / Stop bits (1 or 2).
            parity (RS485Parity): 校验位 / Parity mode.

        Returns:
            CommonResponse: 响应对象 / Response object.
        """
        db = {
            "baudrate": int(baudrate),
            "stopBit": int(stop_bit),
            "parity": int(parity),
        }
        return self._send_command("RS485Flange/init", db)

    def Rs485Flush(self) -> CommonResponse:
        """
        5.2 清空 485 读取缓存 / Flush RS485 read buffer（协议 ``RS485Flange/flush``）。

        Returns:
            CommonResponse: 响应对象 / Response object.
        """
        return self._send_command("RS485Flange/flush")

    def Rs485Read(self, length: int) -> CommonResponse:
        """
        5.3 读取 485 数据 / Read RS485 data（协议 ``RS485Flange/read``）。

        Args:
            length (int): 读取字节数，最大 250 / Bytes to read (max 250).

        Returns:
            CommonResponse: 响应对象，``db`` 为字节数组；无数据时为空数组 /
            Response object; ``db`` is a byte list, empty on read failure.
        """
        if length <= 0:
            raise CodroidError("读取长度必须大于 0")
        if length > 250:
            raise CodroidError("单次读取长度不能超过 250 字节")
        return self._send_command("RS485Flange/read", {"length": int(length)})

    def Rs485Write(self, data: Union[List[int], bytes]) -> CommonResponse:
        """
        5.4 发送 485 数据 / Write RS485 data（协议 ``RS485Flange/write``）。

        Args:
            data (Union[List[int], bytes]): 要发送的数据，每个元素为 0~255 的字节值 /
                Data to send; each element must be a byte value 0~255.

        Returns:
            CommonResponse: 响应对象 / Response object.
        """
        # 如果用户传的是 bytes，转换成 list[int]
        if isinstance(data, bytes):
            send_data = list(data)
        else:
            send_data = list(data)

        for index, value in enumerate(send_data):
            if not isinstance(value, int) or not (0 <= value <= 255):
                raise CodroidError(
                    f"第 {index} 个发送值不是合法字节: {value!r}（要求 0~255 整数）"
                )

        return self._send_command("RS485Flange/write", send_data)

    # --- 10. 机器人计算接口 / Robot Calculation ---

    def AposToCpos(
        self, 
        jp: Sequence[float], 
        coor: Optional[Sequence[float]] = None, 
        tool: Optional[Sequence[float]] = None, 
        ep: Sequence[float] = []
    ) -> CommonResponse:
        """
        10.1 正解 (关节 → 笛卡尔) / Forward kinematics（C# ``AposToCpos`` / ``AposToCposPose``）。

        Args:
            jp (Sequence[float]): 6个关节角 [j1...j6], 单位: deg / 6 joint angles in deg.
            coor (Optional[Sequence[float]]): 用户坐标系 [x,y,z,a,b,c]，不传则不发送 / User coordinate system.
            tool (Optional[Sequence[float]]): 工具坐标系 [x,y,z,a,b,c]，不传则不发送 / Tool coordinate system.
            ep (Sequence[float]): 附加轴位置 / Additional axis positions.

        Returns:
            CommonResponse: 响应对象 / Response object.
        """
        db: Dict[str, Any] = {
            "jp": jp,
            "ep": ep
        }
        # 动态字段处理：只有传了参数才发送对应字段
        if coor is not None:
            db["coor"] = coor
        if tool is not None:
            db["tool"] = tool
            
        return self._send_command("Robot/apostocpos", db)

    def CposToApos(
        self, 
        cp: Sequence[float], 
        rj: Optional[Sequence[float]] = None, 
        ep: Sequence[float] = []
    ) -> CommonResponse:
        """
        10.2 逆解 (笛卡尔 → 关节) / Inverse kinematics（C# ``CposToApos`` / ``CposToAposJoints``）。

        Args:
            cp (Sequence[float]): 末端位置 [x,y,z,a,b,c] / TCP pose.
            rj (Optional[Sequence[float]]): 参考关节角，默认 [20,20,20,20,20,20] / Reference joint angles.
            ep (Sequence[float]): 附加轴位置 / Additional axis positions.

        Returns:
            CommonResponse: 响应对象 / Response object.
        """
        # 处理默认参考关节角：优先用当前关节角度，CRI 未启动时兜底
        if rj is None:
            cri = self.CriData
            rj = list(cri.joint_position) if cri is not None and len(cri.joint_position) >= 6 else [20.0, 20.0, 20.0, 20.0, 20.0, 20.0]
            
        db = {
            "cp": cp, 
            "rj": rj, 
            "ep": ep
        }
        return self._send_command("Robot/cpostoapos", db)

    def CalculateRelativePose(
        self,
        pos: Sequence[float],
        offset: Sequence[float],
        coor_type: CoordinateType = CoordinateType.TOOL,
        pos_coor: Optional[Sequence[float]] = None,
        coor: Optional[Sequence[float]] = None
    ) -> CommonResponse:
        """
        10.3 笛卡尔坐标偏移计算 / Calculate relative pose.

        Args:
            pos (Sequence[float]): 当前末端TCP坐标 / Current TCP pose.
            offset (Sequence[float]): 偏移量 / Offset values.
            coor_type (CoordinateType): 坐标系类型 (USER 或 TOOL) / Coordinate type.
            pos_coor (Optional[Sequence[float]]): 当前末端TCP坐标系 / Current TCP coordinate system.
            coor (Optional[Sequence[float]]): 偏移坐标系 / Offset coordinate system.
        """
        db = {
            "pos": pos,
            "offset": offset,
            "coorType": coor_type.value  # 获取枚举对应的字符串 "user" 或 "tool"
        }
        if pos_coor is not None:
            db["posCoor"] = pos_coor
        if coor is not None:
            db["coor"] = coor
            
        return self._send_command("Robot/calculateRelativePose", db)

    def CposToCpos(
        self,
        cp: Sequence[float],
        coor1: Sequence[float],
        tool1: Sequence[float],
        coor2: Sequence[float],
        tool2: Sequence[float],
    ) -> List[float]:
        """
        10.4 坐标系转换 / Coordinate system transformation（C# ``CposToCposDouble``）。

        将 TCP 位姿从坐标系1+工具1 转换到坐标系2+工具2。

        Args:
            cp: 当前 TCP 位姿 [x,y,z,a,b,c]（mm+度）。
            coor1: 源坐标系 [x,y,z,a,b,c]。
            tool1: 源工具 [x,y,z,a,b,c]。
            coor2: 目标坐标系 [x,y,z,a,b,c]。
            tool2: 目标工具 [x,y,z,a,b,c]。

        Returns:
            转换后的 TCP 位姿 [x,y,z,a,b,c]。
        """
        db = {
            "cp": list(cp),
            "coor1": list(coor1),
            "tool1": list(tool1),
            "coor2": list(coor2),
            "tool2": list(tool2),
        }
        resp = self._send_command("Robot/cpostocpos", db)
        return resp.db

    def CalculateRelativeJointPose(
        self,
        jp: Sequence[float],
        offset: Sequence[float],
    ) -> CommonResponse:
        """
        10.5 关节偏移计算 / Calculate relative joint pose（指令手册 3.4.15 ``jointRel``）。

        Args:
            jp (Sequence[float]): 6个关节角 [j1...j6], 单位: deg / 6 joint angles in deg.
            offset (Sequence[float]): 关节偏移量 [d1...d6], 单位: deg / Joint offsets in deg.

        Returns:
            CommonResponse: 响应对象 / Response object.
        """
        db = {
            "jp": jp,
            "offset": offset,
        }
        return self._send_command("Robot/calculateRelativeJointPose", db)

    # --- 11. 机器人运动控制接口 / Robot Motion Control ---

    def StartJog(
        self, 
        mode: JogMode, 
        index: int, 
        speed: float, 
        coor_type: JogCoorType = JogCoorType.USER, 
        coor_id: int = 1
    ) -> CommonResponse:
        """
        11.1 启动点动 / Start jog（C# ``StartJog``）。
        注意：需要每 500ms 调用一次 jog_heartbeat() 维持运动。

        Args:
            mode (JogMode): 点动模式 (JOINT/LINEAR).
            index (int): 关节序号(1-6) 或 直线轴序号(1-6对应xyzabc).
            speed (float): 速度 (-1.0 ~ 1.0).
            coor_type (JogCoorType): 坐标系类型 (USER/TOOL).
            coor_id (int): 用户坐标系 ID.
        """
        db = {
            "mode": int(mode),
            "speed": max(min(speed, 1.0), -1.0),
            "index": index,
            "coorType": int(coor_type),
            "coorId": coor_id
        }
        with self._motion_op_lock:
            # 暂停中的旧运动或进行中的点动必须先清理，否则新点动会跳变。
            self._prepare_new_motion("Robot/jog")
            # 点动报错不视为「暂停中的运动」：点动没有暂停轨迹需要清理，
            # 误标暂停反而会在下一次运动前补发 Robot/stop 引起跳变。
            response = self._send_command("Robot/jog", db)
            self._motion_guard.mark_jog_started()
            return response

    def StopJog(self) -> CommonResponse:
        """
        11.2 停止点动 / Stop robot jogging.
        """
        with self._motion_op_lock:
            response = self._send_command("Robot/stopJog", "")
            self._motion_guard.mark_jog_stopped()
            return response

    def JogHeartbeat(self) -> CommonResponse:
        """
        11.3 点动心跳 / Jog heartbeat.
        需在点动期间每隔 0.5s 发送一次。
        """
        response = self._send_command("Robot/jogHeartbeat", "")
        self._motion_guard.mark_jog_heartbeat()
        return response

    def MoveTo(
        self,
        move_type: MoveToType,
        target: Optional[MoveToTarget] = None,
    ) -> CommonResponse:
        """
        11.4 运动到指定位置（C# ``MoveTo`` / ``Robot/moveTo``）。

        关节/直线目标请用 ``MoveToTarget.Joint`` / ``MoveToTarget.Cartesian`` 构造。
        启动后须每 0.5s 调用 ``MoveToHeartbeat()``。
        """
        db: Dict[str, Any] = {"type": int(move_type)}
        if target is not None:
            db["target"] = target.to_dict()

        is_stop = int(move_type) == int(MoveToType.STOP)
        with self._motion_op_lock:
            if not is_stop:
                # 暂停中的旧运动必须先 stop 清理，否则 moveTo 会从旧轨迹跳变。
                self._prepare_new_motion("Robot/moveTo")
            try:
                response = self._send_command("Robot/moveTo", db)
            except (CodroidNetworkError, CodroidTimeoutError):
                raise
            except CodroidError:
                if not is_stop:
                    self._motion_guard.mark_motion_command_failed()
                raise
            if is_stop:
                self._motion_guard.mark_motion_stopped(MotionGuard.SOURCE_MOVE_TO)
            else:
                self._motion_guard.mark_motion_sent(MotionGuard.SOURCE_MOVE_TO)
            return response

    def MoveToHeartbeat(self) -> CommonResponse:
        """11.5 moveTo 心跳（C# ``MoveToHeartbeat``）。"""
        return self._send_command("Robot/moveToHeartbeat")

    def StopMoveTo(self) -> CommonResponse:
        """
        11.5b 停止 MoveTo 运动 / Stop MoveTo motion（C# ``StopMoveTo``）。

        发送 ``type=-1`` 停止当前 MoveTo 运动。

        Returns:
            CommonResponse: 响应对象 / Response object.
        """
        with self._motion_op_lock:
            response = self._send_command("Robot/moveTo", {"type": MoveToType.STOP})
            self._motion_guard.mark_motion_stopped(MotionGuard.SOURCE_MOVE_TO)
            return response

    def SetManualMoveRate(self, rate: int) -> CommonResponse:
        """
        11.6 设置手动运动倍率 / Set manual move rate.

        Args:
            rate (int): 速度百分比 / magnification range (1 ~ 100).
        """
        if not (1 <= rate <= 100):
            raise CodroidError("倍率范围必须在 1~100 之间 / The magnification range must be between 1 and 100")
        return self._send_command("Robot/setManualMoveRate", rate)

    def SetAutoMoveRate(self, rate: int) -> CommonResponse:
        """
        11.7 设置自动运动倍率 / Set auto move rate.

        Args:
            rate (int): 速度百分比 / magnification range (1 ~ 100).
        """
        if not (1 <= rate <= 100):
            raise CodroidError("倍率范围必须在 1~100 之间 / The magnification range must be between 1 and 100")
        return self._send_command("Robot/setAutoMoveRate", rate)

    def _external_axis_count(self) -> int:
        """CRI 中当前逻辑外部轴数量；未收到 CRI 时返回 0。"""
        cache = self.cri_cache
        return len(cache.extra_axis_pos) if cache is not None else 0

    def _validate_move_external_axes(self, commands: List[Dict[str, Any]]) -> None:
        """拦截缺失/长度不符的外部轴 ``ep``，避免控制器 PositionerModel 断言崩溃。"""
        expected = self._external_axis_target_count or self._external_axis_count()
        if expected <= 0:
            return
        for index, command in enumerate(commands):
            if not isinstance(command, dict):
                continue
            motion_type = str(command.get("type", "")).lower()
            target = command.get("targetPoint") or {}
            middle = command.get("middlePoint") or {}
            needs_ep = motion_type in ("movl", "movc", "movcircle") or target.get("cp") is not None
            if not needs_ep:
                continue
            positioner = target.get("positionerAxisPos")
            linear_guide = target.get("linearGuideAxisPos")
            if positioner is not None or linear_guide is not None:
                total = len(positioner or []) + len(linear_guide or [])
                if total != expected:
                    raise CodroidError(
                        f"Robot/move 第 {index + 1} 条（{motion_type}）的 "
                        f"positionerAxisPos + linearGuideAxisPos 共 {total} 个，"
                        f"控制器有 {expected} 个逻辑外部轴。"
                    )
                continue
            ep = target.get("ep")
            if not ep or len(ep) != expected:
                raise CodroidError(
                    f"Robot/move 第 {index + 1} 条（{motion_type}）的 targetPoint.ep "
                    f"缺失或长度不符：收到 {ep}，控制器有 {expected} 个逻辑外部轴。"
                    "ep 不完整会触发控制器 PositionerModel 断言崩溃，已阻止下发。"
                )
            if motion_type in ("movc", "movcircle"):
                middle_ep = middle.get("ep")
                if not middle_ep or len(middle_ep) != expected:
                    raise CodroidError(
                        f"Robot/move 第 {index + 1} 条（{motion_type}）的 middlePoint.ep "
                        f"缺失或长度不符：收到 {middle_ep}，控制器有 {expected} 个逻辑外部轴。"
                        "ep 不完整会触发控制器 PositionerModel 断言崩溃，已阻止下发。"
                    )

    def _send_move_commands(self, commands: List[Dict[str, Any]]) -> CommonResponse:
        """内部：发送 ``Robot/move`` 指令列表。"""
        self._validate_move_external_axes(commands)
        with self._motion_op_lock:
            # 运动报错后内核只接受 resume / stop：先清掉暂停中的旧运动再下发新运动。
            self._prepare_new_motion("Robot/move")
            try:
                response = self._send_command("Robot/move", commands)
            except (CodroidNetworkError, CodroidTimeoutError):
                raise
            except CodroidError:
                self._motion_guard.mark_motion_command_failed()
                raise
            self._motion_guard.mark_motion_sent(MotionGuard.SOURCE_MOVE)
            return response

    # --- 运动状态防护 / Motion state guard ---

    def _prepare_new_motion(self, op_name: str) -> None:
        """
        新运动下发前的状态清理 / Pre-flight before a new motion command.

        * 当前运动处于暂停状态 → 内部 ``Robot/stop``，等待停稳后再由调用方下发新运动；
        * 点动仍在进行 → 用 ``Robot/stopJog`` 结束点动（``Robot/stop`` 会破坏后续轨迹）；
        * 正常空闲 / 运动中 → 不发送任何 stop（多余的 stop 会导致下一次运动跳变）。
        """
        guard = self._motion_guard

        if guard.is_paused():
            if self.debug:
                print(f"[motion-guard] {op_name}: 检测到暂停中的运动，内部先 stop 清理")
            self._stop_robot_move_internal(guard.recovery_stop_time_ms)
            try:
                self._wait_motion_settled(op_name)
            except CodroidError:
                # 未确认停稳：重新标记暂停，下次仍会先 stop，绝不带病下发新运动。
                guard.mark_paused()
                raise
            return

        if guard.is_jog_active():
            if self.debug:
                print(f"[motion-guard] {op_name}: 点动进行中，先 stopJog")
            self.StopJog()
            self._wait_motion_settled(op_name)
            return

        if guard.jog_stop_recent():
            # 点动刚结束（可能还在减速）：等待停稳后再下发，不要补发 Robot/stop。
            self._wait_motion_settled(op_name)

    def _wait_motion_settled(self, op_name: str, timeout: float = 2.0) -> None:
        """
        stop 之后等待 CRI 确认机器人停稳 / Wait until CRI reports not moving.

        没有可用的 CRI 数据时，退化为依赖 ``StopRobotMove`` 的阻塞时长。
        若超时仍在运动，则拒绝继续下发新运动，避免指令跳变。
        """
        guard = self._motion_guard
        if not guard.cri_is_fresh():
            return

        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if not guard.cri_is_fresh():
                # CRI 中断，无法继续确认；交给控制器侧的 stop 阻塞时长兜底。
                return
            snapshot = self.cri_cache
            if snapshot is not None and not snapshot.status.is_moving:
                return
            time.sleep(0.02)

        raise CodroidError(
            f"{op_name}: 停止后机器人仍处于运动状态，已阻止下发新的运动指令（避免指令跳变）。"
        )

    @staticmethod
    def _motion_noop_response(ty: str) -> CommonResponse:
        """本地吞掉指令时返回的成功响应 / Synthetic success for a swallowed command."""
        return CommonResponse(id=0, ty=ty, db=None, err=None)

    def _stop_robot_move_internal(self, time_ms: int) -> CommonResponse:
        """
        内部停止运动（不经过 ``StopRobotMove`` 的吞掉逻辑）。

        控制器收到 stop 并完成减速后才返回；成功即表示暂停轨迹已清理。
        """
        start = time.monotonic()
        response = self._send_command("Robot/stop", {"time": int(time_ms)})
        # 总阻塞 time + 255ms（含请求应答耗时）
        remaining = (int(time_ms) + 255) / 1000.0 - (time.monotonic() - start)
        if remaining > 0:
            time.sleep(remaining)
        self._motion_guard.mark_motion_stopped()
        self._motion_guard.clear_paused()
        return response

    def _motion_instruction_item(
        self,
        instruction: MoveInstruction,
    ) -> Dict[str, Any]:
        return instruction.to_dict()

    def Move(
        self,
        path: Union[
            MotionPath,
            List[MoveInstruction],
            List[Dict[str, Any]],
        ],
    ) -> CommonResponse:
        """
        11.8 运动指令列表（C# ``Move`` / ``Robot/move``）。

        推荐 ``List[MoveInstruction]``（``MoveInstruction.MovJ`` / ``MovL`` 等工厂构建）。
        亦兼容 ``MotionPath`` 与已序列化的 dict 列表。
        """
        if isinstance(path, MotionPath):
            cmds = path.get_commands()
        elif isinstance(path, list):
            if path and isinstance(path[0], MoveInstruction):
                cmds = [inst.to_dict() for inst in cast(List[MoveInstruction], path)]
            else:
                cmds = cast(List[Dict[str, Any]], path)
        else:
            raise CodroidError(
                f"Move 需要 MotionPath 或 list，收到 {type(path).__name__}"
            )
        if not cmds:
            raise CodroidError("运动指令列表不能为空 / Move command list cannot be empty")
        return self._send_move_commands(cmds)

    def MovJ(
        self,
        target: Union[JointPoint, CartesianPoint, MovePoint],
        speed: float,
        acceleration: float,
        blend: Optional[float] = None,
        relative_blend: Optional[float] = None,
        coor: Optional[Sequence[float]] = None,
        tool: Optional[Sequence[float]] = None,
    ) -> CommonResponse:
        """
        关节运动 movJ。目标为 ``JointPoint``（发 jp）或 ``CartesianPoint``（发 cp+rj）。
        高级用法可传已构建的 ``MovePoint``。
        """
        if isinstance(target, MovePoint):
            from .robot_motion import pack_instruction

            item = pack_instruction(
                MotionType.MOVJ,
                target,
                speed,
                acceleration,
                blend=blend,
                relative_blend=relative_blend,
                coor=coor,
                tool=tool,
            )
            return self._send_move_commands([item])
        inst = MoveInstruction.MovJ(
            target,
            speed,
            acceleration,
            blend=blend,
            relative_blend=relative_blend,
            coor=coor,
            tool=tool,
        )
        return self._send_move_commands([self._motion_instruction_item(inst)])

    def MovL(
        self,
        target: Union[CartesianPoint, JointPoint, MovePoint],
        speed: float,
        acceleration: float,
        blend: Optional[float] = None,
        relative_blend: Optional[float] = None,
        coor: Optional[Sequence[float]] = None,
        tool: Optional[Sequence[float]] = None,
    ) -> CommonResponse:
        """
        直线运动 movL。目标为 ``CartesianPoint`` 或 ``JointPoint``。
        """
        if isinstance(target, MovePoint):
            from .robot_motion import pack_instruction

            item = pack_instruction(
                MotionType.MOVL,
                target,
                speed,
                acceleration,
                blend=blend,
                relative_blend=relative_blend,
                coor=coor,
                tool=tool,
            )
            return self._send_move_commands([item])
        inst = MoveInstruction.MovL(
            target,
            speed,
            acceleration,
            blend=blend,
            relative_blend=relative_blend,
            coor=coor,
            tool=tool,
        )
        return self._send_move_commands([self._motion_instruction_item(inst)])

    def MovC(
        self,
        middle: Union[CartesianPoint, MovePoint],
        target: Union[CartesianPoint, MovePoint],
        speed: float,
        acceleration: float,
        blend: Optional[float] = None,
        relative_blend: Optional[float] = None,
        coor: Optional[Sequence[float]] = None,
        tool: Optional[Sequence[float]] = None,
    ) -> CommonResponse:
        """圆弧运动 movC（中间点与目标均为 TCP；可传带 ep 的 MovePoint）。"""
        inst = MoveInstruction.MovC(
            middle,
            target,
            speed,
            acceleration,
            blend=blend,
            relative_blend=relative_blend,
            coor=coor,
            tool=tool,
        )
        return self._send_move_commands([self._motion_instruction_item(inst)])

    def MovCircle(
        self,
        middle: Union[CartesianPoint, MovePoint],
        target: Union[CartesianPoint, MovePoint],
        circle_num: int,
        speed: float,
        acceleration: float,
        blend: Optional[float] = None,
        relative_blend: Optional[float] = None,
        coor: Optional[Sequence[float]] = None,
        tool: Optional[Sequence[float]] = None,
    ) -> CommonResponse:
        """整圆运动 movCircle（可传带 ep 的 MovePoint）。"""
        inst = MoveInstruction.MovCircle(
            middle,
            target,
            circle_num,
            speed,
            acceleration,
            blend=blend,
            relative_blend=relative_blend,
            coor=coor,
            tool=tool,
        )
        return self._send_move_commands([self._motion_instruction_item(inst)])

    # --- 11.9 - 11.11 运动控制 ---

    def PauseRobotMotion(self) -> CommonResponse:
        """
        11.9 暂停运动 / Pause robot motion（C# ``PauseRobotMotion``）。

        暂停后内核只接受 resume / stop；下一次运动指令会由 SDK 自动先 stop 清理。
        """
        with self._motion_op_lock:
            response = self._send_command("Robot/pause", "")
            self._motion_guard.mark_paused()
            return response

    def ResumeRobotMotion(self) -> CommonResponse:
        """11.10 恢复运动 / Resume robot motion（C# ``ResumeRobotMotion``）。"""
        with self._motion_op_lock:
            response = self._send_command("Robot/resume", "")
            self._motion_guard.mark_resumed()
            return response

    def StopRobotMove(self, time_ms: int = 0, force: bool = False) -> CommonResponse:
        """
        11.11 停止运动 / Stop robot move（C# ``StopRobotMove``）。

        仅在「确有运动需要停止」时下发 ``Robot/stop``：

        * 当前运动处于暂停状态 → 下发 stop 清理暂停轨迹（恢复用）；
        * 点动进行中 → 自动映射为 ``StopJog``（``Robot/stop`` 会破坏后续运动轨迹）；
        * 运动刚下发（启动宽限期内）或 CRI 确认 ``InMotion`` → 保持原有停止能力；
        * 其余情况（空闲 / 无 CRI 可确认 / 点动刚结束）→ **本地吞掉**，不下发控制器。

        静默丢弃空闲状态下的 stop 是为了避免客户在每次 mov 前调用 stop 时，
        控制器收到多余 ``Robot/stop`` 而导致下一次指令跳变（点动 → stop → 运动）。
        确需强制下发（例如紧急停止正在执行的运动）时传 ``force=True``。

        Args:
            time_ms: 停止 / 减速时间 (ms)，以 ``db.time`` 下发。
            force: True 时跳过本地吞掉逻辑，始终下发 ``Robot/stop``。

        Returns:
            CommonResponse: 响应对象；本地吞掉时返回构造的成功响应。
        """
        guard = self._motion_guard

        with self._motion_op_lock:
            if force or guard.is_paused():
                return self._stop_robot_move_internal(time_ms)

            if guard.is_jog_active():
                # 点动必须用 stopJog 结束；Robot/stop 会让后续运动从旧轨迹跳变。
                try:
                    return self.StopJog()
                except (CodroidNetworkError, CodroidTimeoutError):
                    raise
                except CodroidError as exc:
                    # 点动可能已被控制器自动结束；stop 语义上按成功处理。
                    if self.debug:
                        print(f"[motion-guard] StopRobotMove -> StopJog 失败，按已停止处理: {exc}")
                    self._motion_guard.mark_jog_stopped()
                    return self._motion_noop_response("Robot/stopJog")

            if guard.jog_stop_recent():
                # 点动刚结束：此时的 Robot/stop 会破坏后续轨迹（点动→stop→运动 跳变）。
                if self.debug:
                    print("[motion-guard] 点动刚结束，StopRobotMove 已本地吞掉（不下发控制器）")
                return self._motion_noop_response("Robot/stop")

            if guard.is_motion_active():
                return self._stop_robot_move_internal(time_ms)

            if self.debug:
                print("[motion-guard] 无暂停/执行中的运动，StopRobotMove 已本地吞掉（不下发控制器）")
            return self._motion_noop_response("Robot/stop")

    # --- 11b. 阻塞式运动接口 / Synchronous (Blocking) Motion ---

    @staticmethod
    def _max_abs_diff(actual: List[float], expected: List[float]) -> float:
        """六轴最大绝对误差 / Max absolute joint error across 6 axes."""
        if len(actual) < 6 or len(expected) < 6:
            return float("inf")
        return max(abs(actual[i] - expected[i]) for i in range(6))

    @staticmethod
    def _euclidean_3mm(actual_pose: List[float], target_pose: List[float]) -> float:
        """笛卡尔位置欧氏距离（mm）/ Euclidean distance of xyz (mm)."""
        if len(actual_pose) < 3 or len(target_pose) < 3:
            return float("inf")
        dx = actual_pose[0] - target_pose[0]
        dy = actual_pose[1] - target_pose[1]
        dz = actual_pose[2] - target_pose[2]
        return (dx * dx + dy * dy + dz * dz) ** 0.5

    @staticmethod
    def _max_abs_euler_diff_deg(actual_pose: List[float], target_pose: List[float]) -> float:
        """笛卡尔姿态最大欧拉角误差（度）/ Max absolute Euler angle error (deg)."""
        if len(actual_pose) < 6 or len(target_pose) < 6:
            return float("inf")
        def _angle_diff(a: float, b: float) -> float:
            d = (a - b) % 360
            return min(d, 360 - d)
        return max(_angle_diff(actual_pose[i], target_pose[i]) for i in range(3, 6))

    @staticmethod
    def _is_cartesian_target_reached(
        actual_pose: List[float], target_pose: List[float], options: "MotionWaitOptions"
    ) -> bool:
        """笛卡尔目标到达判定（位置 + 姿态）/ Cartesian target-reached check."""
        pos_err = CodroidSession._euclidean_3mm(actual_pose, target_pose)
        ori_err = CodroidSession._max_abs_euler_diff_deg(actual_pose, target_pose)
        return (pos_err <= options.cartesian_position_tolerance_mm
                and ori_err <= options.cartesian_orientation_tolerance_deg)

    def _ensure_cri_fresh(self, options: "MotionWaitOptions", op_name: str) -> None:
        """检查 CRI 数据是否新鲜 / Ensure CRI data is not stale."""
        last = self._last_cri_received_utc
        if last <= 0:
            raise CodroidError(
                f"{op_name} wait failed: CRI data not yet received. "
                "Call StartListenUdp / StartCriDataPush first."
            )
        age = time.monotonic() - last
        if age > options.cri_stale_timeout:
            raise CodroidTimeoutError(
                f"{op_name} wait failed: CRI data stale {age * 1000:.0f}ms, "
                f"threshold {options.cri_stale_timeout * 1000:.0f}ms."
            )

    def _build_move_target_reached_predicate(
        self, instructions: List[Dict[str, Any]], options: "MotionWaitOptions"
    ):
        """根据最后一条指令的目标类型构建到达判定谓词 / Build target-reached predicate from last instruction."""
        if not instructions:
            raise CodroidError("At least one instruction required.")
        from .robot_motion import pack_move_point, DEFAULT_RJ
        last = instructions[-1]
        tp = last.get("targetPoint", {})
        jp = tp.get("jp")
        cp = tp.get("cp")
        if jp is not None and len(jp) >= 6:
            return lambda data: self._max_abs_diff(data.joint_position, jp) <= options.joint_tolerance_deg
        if cp is not None and len(cp) >= 6:
            return lambda data: self._is_cartesian_target_reached(
                data.tcp_pose, cp, options)
        return lambda data: True

    def _wait_until_settled_by_cri(
        self,
        op_name: str,
        options: "MotionWaitOptions",
        instructions: Optional[List[Dict[str, Any]]] = None,
    ) -> None:
        """轮询 CRI 数据直到机器人停稳 / Poll CRI until robot settles.

        Args:
            op_name: 操作名称（用于错误信息）。
            options: 等待参数。
            instructions: 运动指令列表（仅 use_tolerance=True 时需要，用于容差前置判断）。
        """
        if options.settled_samples <= 0:
            raise CodroidError("MotionWaitOptions.settled_samples must be > 0.")
        if options.poll_interval <= 0:
            raise CodroidError("MotionWaitOptions.poll_interval must be > 0.")

        # 容差前置判断：如果目标已在容差范围内，直接返回
        if options.use_tolerance and instructions:
            self._ensure_cri_fresh(options, op_name)
            snapshot = self.CriData
            if snapshot is not None:
                predicate = self._build_move_target_reached_predicate(instructions, options)
                if predicate(snapshot):
                    return  # 目标已在容差内，短路返回

        start = time.monotonic()
        settled = 0
        had_motion = False
        motion_started = False

        while (time.monotonic() - start) <= options.timeout:
            self._ensure_cri_fresh(options, op_name)
            snapshot = self.CriData
            if snapshot is None:
                time.sleep(options.poll_interval)
                continue

            if snapshot.status.is_moving:
                had_motion = True
                motion_started = True

            if snapshot.status.collision_stop or snapshot.status.is_emergency_stop or snapshot.status.has_alarm:
                if snapshot.status.collision_stop or snapshot.status.has_alarm:
                    # 运动因碰撞 / 报警中断时内核可能处于暂停状态，
                    # 下一次运动前必须先 stop 清理，否则会从旧轨迹跳变。
                    self._motion_guard.mark_paused()
                raise CodroidError(
                    f"{op_name} failed: abnormal state detected "
                    f"(CollisionStopped={snapshot.status.collision_stop}, "
                    f"EmergencyStopPressed={snapshot.status.is_emergency_stop}, "
                    f"HasAlarm={snapshot.status.has_alarm})."
                )

            # 启动超时检测：如果 InMotion 在 motion_start_timeout 内从未变为 true，直接报错
            if not motion_started:
                elapsed = time.monotonic() - start
                if elapsed >= options.motion_start_timeout:
                    jp_str = ", ".join(f"{v:.3f}" for v in (snapshot.joint_position if snapshot else []))
                    raise CodroidError(
                        f"{op_name} failed: robot never started moving (InMotion never True within {options.motion_start_timeout:.1f}s). "
                        f"Target may be unreachable or controller not responding. "
                        f"Last state: jp=[{jp_str}]"
                    )

            still = not snapshot.status.is_moving
            if had_motion and still:
                settled += 1
                if settled >= options.settled_samples:
                    self._motion_guard.mark_motion_stopped()
                    return
            else:
                settled = 0

            time.sleep(options.poll_interval)

        # 整体超时
        tail = self.CriData
        jp_str = ", ".join(f"{v:.3f}" for v in (tail.joint_position if tail else []))
        raise CodroidTimeoutError(
            f"{op_name} wait timed out ({options.timeout:.1f}s). "
            f"Last state: InMotion={tail.status.is_moving if tail else '?'}, "
            f"jp=[{jp_str}]"
        )

    def MoveSync(
        self,
        path: Union[MotionPath, List[MoveInstruction], List[Dict[str, Any]]],
        wait: Optional[MotionWaitOptions] = None,
    ) -> bool:
        """
        阻塞式路径执行，等待 CRI 确认最后一段到达目标 / Blocking path execution.

        Args:
            path: 运动路径（MotionPath / List[MoveInstruction] / List[Dict]）。
            wait: 等待参数，None 使用默认值。

        Returns:
            bool: 到达目标返回 True。
        """
        options = wait or MotionWaitOptions()
        self.Move(path)
        self._wait_until_settled_by_cri("MoveSync", options)
        return True

    def MovJSync(
        self,
        target: Union[JointPoint, CartesianPoint, MovePoint],
        speed: float, acceleration: float,
        wait: Optional[MotionWaitOptions] = None,
        blend: Optional[float] = None,
        relative_blend: Optional[float] = None,
        coor: Optional[Sequence[float]] = None,
        tool: Optional[Sequence[float]] = None,
    ) -> bool:
        """
        阻塞式关节运动 / Blocking joint moveJ.

        Args:
            target: JointPoint 或 CartesianPoint 目标。
            speed: 速度。
            acceleration: 加速度。
            wait: 等待参数，None 使用默认值。
            blend: 平滑半径。与 relative_blend 互斥。
            relative_blend: 相对平滑比（0-100）。与 blend 互斥。
            coor: 用户坐标系。
            tool: 工具坐标系。

        Returns:
            bool: 到达目标返回 True。
        """
        options = wait or MotionWaitOptions()
        resp = self.MovJ(target, speed, acceleration, blend=blend, relative_blend=relative_blend, coor=coor, tool=tool)
        # 构造指令用于容差判断
        instructions = self._build_instructions_for_tolerance(target)
        self._wait_until_settled_by_cri("MovJSync", options, instructions=instructions)
        return True

    def _build_instructions_for_tolerance(self, target) -> List[Dict[str, Any]]:
        """根据目标类型构造指令列表（用于容差前置判断）。"""
        from .robot_motion import pack_move_point
        if isinstance(target, JointPoint):
            mp = MovePoint.FromJoint(target)
        elif isinstance(target, CartesianPoint):
            mp = MovePoint.FromCartesian(target)
        elif isinstance(target, MovePoint):
            mp = target
        else:
            return []
        return [{"targetPoint": pack_move_point(mp)}]

    def MovLSync(
        self,
        target: Union[CartesianPoint, JointPoint],
        speed: float, acceleration: float,
        wait: Optional[MotionWaitOptions] = None,
        blend: Optional[float] = None,
        relative_blend: Optional[float] = None,
        coor: Optional[Sequence[float]] = None,
        tool: Optional[Sequence[float]] = None,
    ) -> bool:
        """
        阻塞式直线运动 / Blocking linear moveL.

        Args:
            target: CartesianPoint 或 JointPoint 目标。
            speed: 速度。
            acceleration: 加速度。
            wait: 等待参数，None 使用默认值。
            blend: 平滑半径。与 relative_blend 互斥。
            relative_blend: 相对平滑比（0-100）。与 blend 互斥。
            coor: 用户坐标系。
            tool: 工具坐标系。

        Returns:
            bool: 到达目标返回 True。
        """
        options = wait or MotionWaitOptions()
        self.MovL(target, speed, acceleration, blend=blend, relative_blend=relative_blend, coor=coor, tool=tool)
        instructions = self._build_instructions_for_tolerance(target)
        self._wait_until_settled_by_cri("MovLSync", options, instructions=instructions)
        return True

    def MovCSync(
        self,
        middle: CartesianPoint,
        target: CartesianPoint,
        speed: float, acceleration: float,
        wait: Optional[MotionWaitOptions] = None,
        blend: Optional[float] = None,
        relative_blend: Optional[float] = None,
        coor: Optional[Sequence[float]] = None,
        tool: Optional[Sequence[float]] = None,
    ) -> bool:
        """
        阻塞式圆弧运动 / Blocking arc moveC.

        Returns:
            bool: 到达目标返回 True。
        """
        options = wait or MotionWaitOptions()
        self.MovC(middle, target, speed, acceleration, blend=blend, relative_blend=relative_blend, coor=coor, tool=tool)
        instructions = self._build_instructions_for_tolerance(target)
        self._wait_until_settled_by_cri("MovCSync", options, instructions=instructions)
        return True

    def MovCircleSync(
        self,
        middle: CartesianPoint,
        target: CartesianPoint,
        circle_num: int,
        speed: float, acceleration: float,
        wait: Optional[MotionWaitOptions] = None,
        blend: Optional[float] = None,
        relative_blend: Optional[float] = None,
        coor: Optional[Sequence[float]] = None,
        tool: Optional[Sequence[float]] = None,
    ) -> bool:
        """
        阻塞式整圆运动 / Blocking full-circle moveCircle.

        Returns:
            bool: 到达目标返回 True。
        """
        options = wait or MotionWaitOptions()
        self.MovCircle(middle, target, circle_num, speed, acceleration, blend=blend, relative_blend=relative_blend, coor=coor, tool=tool)
        instructions = self._build_instructions_for_tolerance(target)
        self._wait_until_settled_by_cri("MovCircleSync", options, instructions=instructions)
        return True

    # --- 12. 机器人控制命令 / Robot Control Commands ---

    def SwitchOn(self) -> CommonResponse:
        """
        12.1 上使能 / Enable the robot.

        Returns:
            CommonResponse: 响应对象 / Response object.
        """
        with self._motion_op_lock:
            response = self._send_command("Robot/switchOn", "")
            # 上下使能会清空控制器运动内核，本地暂停/运动状态一并复位。
            self._motion_guard.reset()
            return response

    def SwitchOff(self) -> CommonResponse:
        """
        12.2 下使能 / Disable the robot.

        Returns:
            CommonResponse: 响应对象 / Response object.
        """
        with self._motion_op_lock:
            response = self._send_command("Robot/switchOff", "")
            self._motion_guard.reset()
            return response

    def ToManual(self) -> CommonResponse:
        """
        12.3 进入手动模式 / ``Robot/toManual``（C# ``ToManual``，不含模式跳转组合）。

        Returns:
            CommonResponse: 响应对象 / Response object.
        """
        return self._send_command("Robot/toManual", "")

    def EnterManualModeViaAuto(self) -> CommonResponse:
        """12.3 C# ``EnterManualModeViaAuto``：先 ``ToAuto`` 再 ``ToManual``。"""
        self.ToAuto()
        return self.ToManual()

    def ToAuto(self) -> CommonResponse:
        """
        12.4 进入自动模式 / Switch to auto mode.

        Returns:
            CommonResponse: 响应对象 / Response object.
        """
        return self._send_command("Robot/toAuto", "")

    def ToRemote(self) -> CommonResponse:
        """
        12.5 进入远程模式 / ``Robot/toRemote``（C# ``ToRemote``，不含前置 Auto）。

        Returns:
            CommonResponse: 响应对象 / Response object.
        """
        return self._send_command("Robot/toRemote", "")

    def _reconnect(self) -> None:
        """连接被控制器重置后重连 / Reconnect after the controller resets TCP."""
        try:
            self._net.close()
        except Exception:
            pass
        # 等待旧接收线程退出（CodroidClient/TransportClient 场景），避免重连后无人收包
        time.sleep(0.05)
        self.Connect()

    def EnterRemoteModeViaAuto(self) -> CommonResponse:
        """12.5 C# ``EnterRemoteModeViaAuto``：先 ``ToAuto`` 再 ``ToRemote``。"""
        try:
            self.ToAuto()
        except (ConnectionResetError, OSError):
            # 控制器切换模式时会重置规划器并可能断开 TCP 连接：
            # 重连后继续，ToRemote 依然有效
            self._reconnect()
        return self.ToRemote()

    def ToSimulation(self) -> CommonResponse:
        """
        12.7 进入仿真模式 / Switch to simulation mode.

        Returns:
            CommonResponse: 响应对象 / Response object.
        """
        return self._send_command("Robot/toSimulation", "")

    def ToActual(self) -> CommonResponse:
        """
        12.8 进入实机模式 / Switch to actual mode.

        Returns:
            CommonResponse: 响应对象 / Response object.
        """
        return self._send_command("Robot/toActual", "")

    def StartDrag(self) -> CommonResponse:
        """
        12.9 进入拖拽模式 / Enable drag-and-teach mode.
        注意：只可在远程模式和手动模式下使用 / Note: Only available in remote or manual mode.

        Returns:
            CommonResponse: 响应对象 / Response object.
        """
        return self._send_command("Robot/startDrag", "")

    def StopDrag(self) -> CommonResponse:
        """
        12.10 退出拖拽模式 / Disable drag-and-teach mode.

        Returns:
            CommonResponse: 响应对象 / Response object.
        """
        return self._send_command("Robot/stopDrag", "")

    def ClearSystemError(self) -> CommonResponse:
        """
        12.11 清除错误 / Clear system errors（C# ``ClearSystemError``，协议 ``System/clearError``）。

        Returns:
            CommonResponse: 响应对象 / Response object.
        """
        return self._send_command("System/clearError", "")

    # --- 13. 辅助校验方法 / Internal Validation ---

    def _validate_io(self, io_type: IOType, port: int):
        """校验端口范围 / Validate IO port range."""
        if io_type in (IOType.DI, IOType.DO):
            if not (0 <= port <= 15):
                raise CodroidError(f"数字 IO 端口范围错误: {port} (应为 0~15) / Digital IO port error.")
        elif io_type in (IOType.AI, IOType.AO):
            if not (0 <= port <= 3):
                raise CodroidError(f"模拟 IO 端口范围错误: {port} (应为 0~3) / Analog IO port error.")

    # --- 13.1 获取 IO 相关接口 / Get IO Interface ---

    def GetIoValues(self, io_requests: List[Dict[str, Any]]) -> CommonResponse:
        """
        13.1 获取多个 IO 的当前值 / Get multiple IO values.
        
        Args:
            io_requests: 包含 type 和 port 的列表，如 [{"type": "DI", "port": 0}]
        """
        for req in io_requests:
            self._validate_io(req["type"], req["port"])
        return self._send_command("IOManager/GetIOValue", io_requests)

    def GetDi(self, port: int) -> int:
        """
        获取数字输入 (DI) 值 / Get Digital Input value.

        Args:
            port (int): 端口号 (0~15).

        Returns:
            int: 0 或 1 / 0 or 1.
        """
        self._validate_io(IOType.DI, port)
        res = self.GetIoValues([{"type": IOType.DI, "port": port}])
        if res.db is not None and len(res.db) > 0:
            return int(res.db[0]["value"])
        
        raise CodroidError(f"无法获取 DI{port} 的值，响应数据为空 / Failed to get DI value.")

    def GetDo(self, port: int) -> int:
        """
        获取数字输出 (DO) 值 / Get Digital Output value.

        Args:
            port (int): 端口号 (0~15).

        Returns:
            int: 0 或 1 / 0 or 1.
        """
        self._validate_io(IOType.DO, port)
        res = self.GetIoValues([{"type": IOType.DO, "port": port}])
        if res.db is not None and len(res.db) > 0:
            return int(res.db[0]["value"])
            
        raise CodroidError(f"无法获取 DO{port} 的值 / Failed to get DO value.")

    def GetAi(self, port: int) -> float:
        """
        获取模拟输入 (AI) 值 / Get Analog Input value.

        Args:
            port (int): 端口号 (0~3).

        Returns:
            float: 模拟量值 / Analog value (double).
        """
        res = self.GetIoValues([{"type": IOType.AI, "port": port}])
        if res.db is not None and len(res.db) > 0:
            return float(res.db[0]["value"])
            
        raise CodroidError(f"无法获取 AI{port} 的值 / Failed to get AI value.")
    
    def GetAo(self, port: int) -> float:
        """
        获取模拟输出 (AO) 值 / Get Analog Output value.

        Args:
            port (int): 端口号 (0~3).

        Returns:
            float: 模拟量值 / Analog value (double).
        """
        res = self.GetIoValues([{"type": IOType.AO, "port": port}])
        if res.db is not None and len(res.db) > 0:
            return float(res.db[0]["value"])
            
        raise CodroidError(f"无法获取 AO{port} 的值 / Failed to get AO value.")

    # --- 13.2 写入 IO 相关接口 / Set IO Interface ---

    def SetDo(self, port: int, value: int) -> CommonResponse:
        """
        设置数字输出 (DO) 值 / Set Digital Output value.

        Args:
            port (int): 端口号 (0~15).
            value (int): 0 或 1.
        """
        self._validate_io(IOType.DO, port)
        if value not in (0, 1):
            raise CodroidError("数字输出值必须为 0 或 1 / Digital output value must be 0 or 1.")
        
        db = {"type": IOType.DO, "port": port, "value": value}
        return self._send_command("IOManager/SetIOValue", db)

    def SetAo(self, port: int, value: float) -> CommonResponse:
        """
        设置模拟输出 (AO) 值 / Set Analog Output value.

        Args:
            port (int): 端口号 (0~3).
            value (float): 模拟输出值.
        """
        self._validate_io(IOType.AO, port)
        db = {"type": IOType.AO, "port": port, "value": value}
        return self._send_command("IOManager/SetIOValue", db)

    def SetIoValues(self, io_list: List[Dict[str, Any]]) -> List[CommonResponse]:
        """
        批量设置 IO 值 / Bulk set IO values.
        注：由于协议 13.2 是单点设置，此处通过循环调用实现。

        Args:
            io_list: 包含 type, port, value 的字典列表.
        """
        results = []
        for item in io_list:
            if item["type"] in (IOType.DO, IOType.DI): # 协议通常只写 DO/AO
                results.append(self.SetDo(item["port"], item["value"]))
            else:
                results.append(self.SetAo(item["port"], item["value"]))
        return results

    # --- 14. 寄存器相关接口 / Register Interface ---

    def GetRegisterValues(self, addresses: List[int]) -> CommonResponse:
        """
        14.1 获取多个寄存器值 / Get multiple register values.

        Args:
            addresses (List[int]): 寄存器地址列表 / List of register addresses.

        Returns:
            CommonResponse: 响应对象 / Response object.
        """
        return self._send_command("RegisterManager/GetRegisterValue", addresses)

    def GetRegisterValue(self, address: int) -> Any:
        """
        快捷方法：获取单个寄存器值 / Get a single register value.

        Args:
            address (int): 寄存器地址 / Register address.

        Returns:
            Any: 寄存器的值 / The value of the register.
        """
        res = self.GetRegisterValues([address])
        if res.db is not None and len(res.db) > 0:
            return res.db[0]["value"]
        raise CodroidError(f"无法获取寄存器 {address} 的值 / Failed to get register value.")

    def SetRegisterValue(self, address: int, value: Any) -> CommonResponse:
        """
        14.2 写入寄存器值 / Set a single register value.

        Args:
            address (int): 寄存器地址 / Register address.
            value (Any): 要写入的值 / Value to write.

        Returns:
            CommonResponse: 响应对象 / Response object.
        """
        db = {"address": address, "value": value}
        return self._send_command("RegisterManager/SetRegisterValue", db)

    def SetExtendArrayType(self, index: int, data_type: ExtendArrayType) -> CommonResponse:
        """
        14.3 设置扩展数组数据类型 / Set extended array data type.

        Args:
            index (int): 数组索引 (0-999) / Array index (0-999).
            data_type (ExtendArrayType): 数据类型枚举 / Data type enum.

        Returns:
            CommonResponse: 响应对象 / Response object.
        """
        if not (0 <= index <= 999):
            raise CodroidError(f"扩展数组索引范围错误: {index} (应为 0~999) / Invalid index.")
        
        db = {
            "index": index,
            "type": data_type.value
        }
        return self._send_command("RegisterManager/setExtendArrayType", db)

    def RemoveExtendArray(self, index: int) -> CommonResponse:
        """
        14.4 删除扩展数组索引 (重置数据) / Remove extended array index.

        Args:
            index (int): 数组索引 (0-999) / Array index (0-999).

        Returns:
            CommonResponse: 响应对象 / Response object.
        """
        if not (0 <= index <= 999):
            raise CodroidError(f"扩展数组索引范围错误: {index} (应为 0~999)")
            
        return self._send_command("RegisterManager/removeExtendArray", {"index": index})

    # --- 17. CRI 实时控制接口 / Codroid RealTime Interface ---

    def StartCriDataPush(
        self,
        ip: str,
        port: int,
        duration: int = 100,
        high_percision: bool = True,
        mask: int = 0xFFFF,
    ) -> CommonResponse:
        """
        17.2/17.4 开启 CRI UDP 推送 / Start CRI data push（C# ``StartCriDataPush``，``CRI/StartDataPush``）。

        Args:
            ip: 本机接收 IP。
            port: 本机 UDP 端口（10000–65534）。
            duration: 推送周期 (ms)。
            high_percision: 是否双精度（协议字段名 ``highPercision`` 拼写固定）。
            mask: 位掩码，默认 ``0xFFFF``。
        """
        if port < 10000 or port > 65534:
            raise CodroidError("接收端口须在 10000–65534 / Port must be in (10000-65534)")
        db = {
            "ip": ip,
            "port": port,
            "duration": duration,
            "mask": int(mask),
            "highPercision": high_percision,
        }
        return self._send_command("CRI/StartDataPush", db)

    def StopCriDataPush(self, ip: Optional[str] = None, port: Optional[int] = None) -> CommonResponse:
        """
        17.3/17.5 停止 CRI 推送 / Stop CRI data push（C# ``StopCriDataPush``）。
        """
        db = {}
        if ip and port:
            db = {"ip": ip, "port": port}
        try:
            return self._send_command("CRI/StopDataPush", db if db else "")
        finally:
            self._stop_cri_receiver()

    def StartCriControl(
        self,
        filter_type: CriFilterType = CriFilterType.NONE,
        duration: int = 1,
        start_buffer: int = 3,
    ) -> CommonResponse:
        """
        17.6 开启实时控制 / Start CRI control mode（C# ``StartCriControl``，``CRI/StartControl``）。

        Args:
            filter_type: 滤波类型（0=关闭，1=平均，2=二阶低通，3=椭圆）。
            duration: 指令间隔 ms（1–16，且可整除 1000）。
            start_buffer: 启动缓冲点数（1–100）。
        """
        if int(filter_type) not in (0, 1, 2, 3):
            raise ValueError(f"filter_type 须为 0-3，收到 {int(filter_type)}")
        if not (1 <= duration <= 16) or 1000 % duration != 0:
            raise ValueError(f"duration 须为 1-16 且整除 1000，收到 {duration}")
        if not (1 <= start_buffer <= 100):
            raise ValueError(f"start_buffer 须为 1-100，收到 {start_buffer}")
        db = {
            "filterType": int(filter_type),
            "duration": duration,
            "startBuffer": start_buffer,
        }
        return self._send_command("CRI/StartControl", db)

    def StopCriControl(self) -> CommonResponse:
        """17.7 关闭实时控制 / Stop CRI control（C# ``StopCriControl``）。"""
        return self._send_command("CRI/StopControl", "")

    def ConnectRemoteAndSwitchOn(self) -> CommonResponse:
        """
        与 C# ``ConnectRemoteAndSwitchOn`` 一致：``EnterRemoteModeViaAuto`` → ``SwitchOn``。
        须先 ``Connect()`` / ``with`` 已建立 TCP。
        """
        self.EnterRemoteModeViaAuto()
        return self.SwitchOn()

    # --- 19. 机器人设置相关接口 / Robot Settings ---
    
    @staticmethod
    def _frame_to_mapping(frame: Any, label: str = "frame") -> Dict[str, Any]:
        """将 RobotFrame / dict 转为可下发的 dict。"""
        if isinstance(frame, Mapping):
            return dict(frame)
        to_dict = getattr(frame, "to_dict", None)
        if callable(to_dict):
            return cast(Dict[str, Any], to_dict())
        raise CodroidError(
            f"{label} 须为 dict 或 RobotFrame，收到 {type(frame).__name__}"
        )

    @classmethod
    def _normalize_frame_table(
        cls, frames: Sequence[Any], label: str, expected: int = 16
    ) -> List[Dict[str, Any]]:
        """规整 16 项工具 / 坐标系列表并校验 id 覆盖 0~15。"""
        table = [cls._frame_to_mapping(frame, label) for frame in frames]
        if len(table) != expected:
            raise CodroidError(
                f"{label} 须为 {expected} 项，收到 {len(table)} 项。"
            )
        ids = sorted(int(item.get("id", -1)) for item in table)
        if ids != list(range(expected)):
            raise CodroidError(f"{label} 的 id 须完整覆盖 0~{expected - 1}。")
        return table

    def SetCollisionSensitivity(self, sensitivity: int) -> CommonResponse:
        """
        19.1 设置碰撞检测灵敏度（``Robot/setCollisionSensitivity``，db 为 0~100 整数）。
        """
        from .robot_settings import validate_collision_sensitivity

        validate_collision_sensitivity(sensitivity)
        return self._send_command("Robot/setCollisionSensitivity", sensitivity)

    def SetPayload(self, payload_id: int) -> CommonResponse:
        """19.2 设置负载编号（``Robot/setPayload``，db 为 0~15 整数）。"""
        from .robot_settings import validate_default_slot_id

        validate_default_slot_id(payload_id, "payload_id")
        return self._send_command("Robot/setPayload", int(payload_id))

    def GetTools(self) -> CommonResponse:
        """
        19.3 获取工具列表（``Robot/getTools``）。

        返回 ``db.defaultToolId`` 与 ``db.Tool``（16 项，含名称、TCP、偏置）。
        """
        return self._send_command("Robot/getTools")

    def SetTools(
        self, default_tool_id: int, tools: Sequence[Any]
    ) -> CommonResponse:
        """
        19.4 设置工具列表（``Robot/setTools``）。

        Args:
            default_tool_id: 默认工具 id（0~15），同时切换为当前工具。
            tools: 16 项工具表，元素为 dict 或 ``RobotFrame``。

        Returns:
            CommonResponse: ``db`` 为 bool。
        """
        from .robot_settings import validate_default_slot_id

        validate_default_slot_id(default_tool_id, "default_tool_id")
        table = self._normalize_frame_table(tools, "tools")
        return self._send_command(
            "Robot/setTools",
            {"defaultToolId": int(default_tool_id), "Tool": table},
        )

    def SetDefaultTool(self, tool_id: int) -> CommonResponse:
        """
        19.5 设置默认工具（``Robot/setDefaultTool``）。

        同时切换为当前工具并写入配置文件。
        """
        from .robot_settings import validate_default_slot_id

        validate_default_slot_id(tool_id, "tool_id")
        return self._send_command("Robot/setDefaultTool", int(tool_id))

    def GetCurrentTool(self) -> CommonResponse:
        """
        19.6 获取当前工具（``Robot/getCurrentToolAsJsonString``）。

        返回运行时当前工具的实际 TCP（含偏置叠加后的值）。
        """
        return self._send_command("Robot/getCurrentToolAsJsonString")

    def GetCoordinates(self) -> CommonResponse:
        """
        19.7 获取坐标系列表（``Robot/getCoordinates``）。

        返回 ``db.defaultCoordinateId`` 与 ``db.Coordinate``（16 项）。
        """
        return self._send_command("Robot/getCoordinates")

    def SetCoordinates(
        self, default_coordinate_id: int, coordinates: Sequence[Any]
    ) -> CommonResponse:
        """
        19.8 设置坐标系列表（``Robot/setCoordinates``）。

        Args:
            default_coordinate_id: 默认用户坐标系 id（0~15），同时切换为当前坐标系。
            coordinates: 16 项坐标系列表，元素为 dict 或 ``RobotFrame``。

        Returns:
            CommonResponse: ``db`` 为 bool。
        """
        from .robot_settings import validate_default_slot_id

        validate_default_slot_id(default_coordinate_id, "default_coordinate_id")
        table = self._normalize_frame_table(coordinates, "coordinates")
        return self._send_command(
            "Robot/setCoordinates",
            {"defaultCoordinateId": int(default_coordinate_id), "Coordinate": table},
        )

    def SetDefaultCoordinate(self, coordinate_id: int) -> CommonResponse:
        """
        19.9 设置默认坐标系（``Robot/setDefaultCoordinate``）。

        同时切换为当前坐标系并写入配置文件。
        """
        from .robot_settings import validate_default_slot_id

        validate_default_slot_id(coordinate_id, "coordinate_id")
        return self._send_command("Robot/setDefaultCoordinate", int(coordinate_id))

    def SetCurrentCoordinateId(self, coordinate_id: int) -> CommonResponse:
        """
        19.10 设置当前坐标系（``Robot/SetCurrentCoordinateId``）。

        仅切换运行时当前用户坐标系，不修改默认项，不写入配置文件。
        """
        from .robot_settings import validate_default_slot_id

        validate_default_slot_id(coordinate_id, "coordinate_id")
        return self._send_command("Robot/SetCurrentCoordinateId", int(coordinate_id))

    def GetFlangePosition(self) -> CommonResponse:
        """19.11 获取法兰位姿（``Robot/GetFlangePosition``，空工具、世界坐标系）。"""
        return self._send_command("Robot/GetFlangePosition")

    def ToolCalibrationFourPoint(
        self, flange_poses: Sequence[Any]
    ) -> CommonResponse:
        """
        19.12 工具四点标定（``Robot/ToolCalibrationFourPoint``）。

        用 4 个不同姿态下同一尖点对应的法兰位姿计算工具 TCP 位置；
        仅返回计算结果，不写入工具表（写入需再调用 ``SetTools``）。
        """
        poses = [self._frame_to_mapping(p, "flange_pose") for p in flange_poses]
        if len(poses) != 4:
            raise CodroidError(f"flange_poses 须为 4 项，收到 {len(poses)} 项。")
        for pose in poses:
            pose.pop("id", None)
        return self._send_command("Robot/ToolCalibrationFourPoint", poses)

    def ToolCalibrationOnePoint(self, flange_pose: Any) -> CommonResponse:
        """
        19.13 工具一点姿态标定（``Robot/ToolCalibrationOnePoint``）。

        用 1 个法兰姿态计算工具姿态；仅返回计算结果，不写入工具表。
        """
        pose = self._frame_to_mapping(flange_pose, "flange_pose")
        pose.pop("id", None)
        return self._send_command("Robot/ToolCalibrationOnePoint", [pose])

    def CoordinateCalibration(self, points: Sequence[Any]) -> CommonResponse:
        """
        19.14 用户坐标系三点标定（``Robot/CoordinateCalibration``）。

        ``points`` 依次为原点、X 向点、XY 平面点；
        仅返回计算结果，不写入坐标表（写入需再调用 ``SetCoordinates``）。
        """
        table = [self._frame_to_mapping(p, "point") for p in points]
        if len(table) != 3:
            raise CodroidError(f"points 须为 3 项，收到 {len(table)} 项。")
        for point in table:
            point.pop("id", None)
        return self._send_command("Robot/CoordinateCalibration", table)

    # --- 20. 力控接口 ---

    def ForceCtrlZeroCalibration(self, calibration_time_ms: int = 1000) -> CommonResponse:
        """
        力控零力校准

        Args:
            calibration_time_ms: 校准时长 (ms)，默认 1000。

        Returns:
            CommonResponse: db 含 extWrenchAfterTare（校准后世界系外力，应接近 0）。

        Raises:
            CodroidError: 无传感器 (16100) / 未静止 (16101) / 时长非法 (16103) 等。
        """
        db: Dict[str, Any] = {"calibrationTimeMs": int(calibration_time_ms)}
        return self._send_action_command(
            "forceCtrlZeroCalibration",
            db,
            timeout=calibration_time_ms / 1000.0 + 5.0,
        )

    def InitForceCtrl(
        self,
        frame: int,
        user_frame_rpy: Optional[List[float]] = None,
        damping: Optional[List[float]] = None,
    ) -> CommonResponse:
        """
        初始化力控会话（清空已配表，state 仍为 0）。

        Args:
            frame: 力控坐标系 (ForceFrame): 0=TCP, 1=用户系, 2=世界系。
            user_frame_rpy: 用户系姿态 [rx,ry,rz] (deg)，frame=用户系时有效 。
            damping: 阻尼 [Dx..Drz] (N·s/m, N·m·s/rad)，默认 [250,250,250,7.5,7.5,7.5] 。

        Returns:
            CommonResponse: 响应对象。
        """
        db: Dict[str, Any] = {"frame": int(frame)}
        if user_frame_rpy is not None and int(frame) == ForceFrame.USER:
            db["userFrameRpy"] = user_frame_rpy
        if damping is not None:
            db["damping"] = damping
        return self._send_action_command("initForceCtrl", db)

    def StopForceCtrl(self, smooth_time_ms: int = -1) -> CommonResponse:
            """
            平滑退出力控
    
            Args:
                smooth_time_ms: 卸压斜坡时长 (ms)，-1=默认 300ms，0=立即。
    
            Returns:
                CommonResponse: 响应对象。
            """
            return self._send_action_command("stopForceCtrl", {"smoothTimeMs": int(smooth_time_ms)})

    def InitCompliance(
        self,
        axis_mode: List[int],
        stiffness: Optional[List[float]] = None,
    ) -> CommonResponse:
        """
        配置柔顺表

        Args:
            axis_mode: 轴模式 [X,Y,Z,Rx,Ry,Rz]，取 0 位置 / 2 柔顺，至少一个非位置。
            stiffness: 柔顺轴刚度 (N/m, N·m/rad)，默认 [800,800,800,50,50,50] 。

        Returns:
            CommonResponse: 响应对象。
        """
        db: Dict[str, Any] = {"axisMode": axis_mode}
        if stiffness is not None:
            db["stiffness"] = stiffness
        return self._send_action_command("initCompliance", db)

    def InitConstForce(
        self,
        axis_mode: List[int],
        desired_force: List[float],
        stiffness: Optional[List[float]] = None,
        modulation_freq_hz: Optional[List[float]] = None,
        modulation_amplitude: Optional[List[float]] = None,
    ) -> CommonResponse:
        """
        配置恒力表

        Args:
            axis_mode: 轴模式 [X,Y,Z,Rx,Ry,Rz]，取 0 位置 / 1 力 / 2 柔顺，至少一个非位置。
            desired_force: 期望力 [Fx..Trz] (N/N·m)，带符号，只在力控轴生效。
            stiffness: 柔顺轴刚度，默认 [0,0,0,0,0,0] (可选)。
            modulation_freq_hz / modulation_amplitude: 叠加正弦力的频率 (Hz) 与幅值 (N/N·m) (可选)。

        Returns:
            CommonResponse: 响应对象。
        """
        db: Dict[str, Any] = {"axisMode": axis_mode, "desiredForce": desired_force}
        if stiffness is not None:
            db["stiffness"] = stiffness
        if modulation_freq_hz is not None:
            db["modulationFreqHz"] = modulation_freq_hz
        if modulation_amplitude is not None:
            db["modulationAmplitude"] = modulation_amplitude
        return self._send_action_command("initConstForce", db)

    def InitContact(
        self,
        contact_axis: int,
        contact_force: float,
        axis_mode: Optional[List[int]] = None,
        stiffness: Optional[List[float]] = None,
        max_travel: Optional[float] = None,
        timeout_ms: Optional[float] = None,
        contacted: Optional[Dict[str, Any]] = None,
    ) -> CommonResponse:
        """
        配置接触表
        Args:
            contact_axis: 接触轴 0=X / 1=Y / 2=Z。
            contact_force: 接触力 (N)，带符号。
            axis_mode / stiffness: 接触阶段轴模式与刚度，缺省由控制器按轴生成。
            max_travel: 最大接触行程 (mm)，默认 200，须 > 0 。
            timeout_ms: 最大接触时间 (ms)，默认 20000，0 不限时 。
            contacted: 接触后参数表 {axisMode, stiffness, desiredForce}。

        Returns:
            CommonResponse: 响应对象。
        """
        db: Dict[str, Any] = {"contactAxis": int(contact_axis), "contactForce": contact_force}
        for key, value in (("axisMode", axis_mode), ("stiffness", stiffness),
                           ("maxTravel", max_travel), ("timeoutMs", timeout_ms),
                           ("contacted", contacted)):
            if value is not None:
                db[key] = value
        return self._send_action_command("initContact", db)

    def InitForceSearch(
        self,
        hole_axis: int,
        press_force: float,
        axis_mode: Optional[List[int]] = None,
        stiffness: Optional[List[float]] = None,
        sink_depth: Optional[float] = None,
        radial_gap: Optional[float] = None,
        radial_window_ms: Optional[float] = None,
        timeout_ms: Optional[float] = None,
        orient_search_axis: Optional[int] = None,
        orient_search_amp: Optional[float] = None,
        orient_search_freq: Optional[float] = None,
        search_pattern: Optional[Dict[str, Any]] = None,
        found: Optional[Dict[str, Any]] = None,
    ) -> CommonResponse:
        """
        配置搜孔表

        Args:
            hole_axis: 孔轴 0=X / 1=Y / 2=Z。
            press_force: 按压力 (N)，带符号。
            axis_mode / stiffness: 搜索阶段轴模式与刚度，缺省由控制器按轴生成 。
            sink_depth: 落孔判定沉入深度 (mm)，默认 3，须 > 0 。
            radial_gap: 轴孔径向间隙 (mm)，径向位移在 radial_window_ms 内持续小于该值即落孔，
                默认 0，≤ 0 关闭 (可选)。
            radial_window_ms: 径向判定窗长 (ms)，默认 1000，须 > 0 且小于 timeout_ms 。
            timeout_ms: 最大搜索时间 (ms)，默认 15000，须 > 0。
            orient_search_axis / orient_search_amp / orient_search_freq:
                姿态搜索轴 (0=Rx/1=Ry/2=Rz)、幅值 (N·m)、频率 (Hz)，默认 2/0/0.5 。
            search_pattern: 法面力-时间曲线 {type: lissajous/spiral/sine, ...}。
            found: 落孔后参数表 {axisMode, stiffness, desiredForce} 。

        Returns:
            CommonResponse: 响应对象。
        """
        db: Dict[str, Any] = {"holeAxis": int(hole_axis), "pressForce": press_force}
        for key, value in (("axisMode", axis_mode), ("stiffness", stiffness),
                           ("sinkDepth", sink_depth),
                           ("radialGap", radial_gap), ("radialWindowMs", radial_window_ms),
                           ("timeoutMs", timeout_ms),
                           ("orientSearchAxis", orient_search_axis),
                           ("orientSearchAmp", orient_search_amp),
                           ("orientSearchFreq", orient_search_freq),
                           ("searchPattern", search_pattern), ("found", found)):
            if value is not None:
                db[key] = value
        return self._send_action_command("initForceSearch", db)

    def EnableCompliance(self, switch_time_ms: Optional[float] = None) -> CommonResponse:
        """
        进入/切换到柔顺模式

        Args:
            switch_time_ms: 模式切换平滑时间 (ms)，默认 200 (可选)。

        Returns:
            CommonResponse: 响应对象。
        """
        db: Dict[str, Any] = {}
        if switch_time_ms is not None:
            db["switchTimeMs"] = switch_time_ms
        return self._send_action_command("enableCompliance", db)

    def EnableConstForce(self, switch_time_ms: Optional[float] = None) -> CommonResponse:
        """
        进入/切换到恒力模式

        Args:
            switch_time_ms: 模式切换平滑时间 (ms)，默认 200 (可选)。

        Returns:
            CommonResponse: 响应对象。
        """
        db: Dict[str, Any] = {}
        if switch_time_ms is not None:
            db["switchTimeMs"] = switch_time_ms
        return self._send_action_command("enableConstForce", db)

    def EnableContact(self, switch_time_ms: Optional[float] = None) -> CommonResponse:
        """
        进入/切换到接触模式

        Args:
            switch_time_ms: 模式切换平滑时间 (ms)，默认 200 (可选)。

        Returns:
            CommonResponse: 响应对象。
        """
        db: Dict[str, Any] = {}
        if switch_time_ms is not None:
            db["switchTimeMs"] = switch_time_ms
        return self._send_action_command("enableContact", db)

    def EnableForceSearch(self, switch_time_ms: Optional[float] = None) -> CommonResponse:
        """
        进入/切换到搜孔模式

        Args:
            switch_time_ms: 模式切换平滑时间 (ms)，默认 200 (可选)。

        Returns:
            CommonResponse: 响应对象。
        """
        db: Dict[str, Any] = {}
        if switch_time_ms is not None:
            db["switchTimeMs"] = switch_time_ms
        return self._send_action_command("enableForceSearch", db)

    def TuneForceParams(
        self,
        stiffness: Optional[List[float]] = None,
        damping: Optional[List[float]] = None,
        desired_force: Optional[List[float]] = None,
        switch_time_ms: Optional[float] = None,
    ) -> CommonResponse:
        """
        运行中调参（仅柔顺/恒力运行中受理；调制参数不可改）。

        Args:
            stiffness: 刚度 [Kx..Krz] (N/m, N·m/rad) (可选)。
            damping: 阻尼 [Dx..Drz] (N·s/m, N·m·s/rad) (可选)。
            desired_force: 期望力 [Fx..Trz] (N/N·m) (可选)。
            switch_time_ms: 平滑切换时间 (ms)，默认 250 (可选)。

        Returns:
            CommonResponse: 响应对象。
        """
        db: Dict[str, Any] = {}
        for key, value in (("stiffness", stiffness), ("damping", damping),
                           ("desiredForce", desired_force), ("switchTimeMs", switch_time_ms)):
            if value is not None:
                db[key] = value
        return self._send_action_command("tuneForceParams", db)

    def SetOverforceProtection(
        self,
        enable: Optional[bool] = None,
        force_threshold: Optional[List[float]] = None,
        hold_ms: Optional[float] = None,
    ) -> CommonResponse:
        """
        过力保护配置。

        Args:
            enable: 是否使能 (可选)。
            force_threshold: 过力阈值 [Fx..Trz] (N/N·m)，默认 [150,150,150,40,40,40] (可选)。
            hold_ms: 触发保持时间 (ms)，默认 0 (可选)。

        Returns:
            CommonResponse: 响应对象。
        """
        db: Dict[str, Any] = {}
        for key, value in (("enable", enable), ("forceThreshold", force_threshold),
                           ("holdMs", hold_ms)):
            if value is not None:
                db[key] = value
        return self._send_action_command("setOverforceProtection", db)

    def SetForceDataHealth(
        self,
        enable: Optional[bool] = None,
        timeout_ms: Optional[float] = None,
        max_packet_loss_ratio: Optional[float] = None,
        packet_loss_window: Optional[float] = None,
        force_saturation: Optional[float] = None,
        torque_saturation: Optional[float] = None,
    ) -> CommonResponse:
        """
        力数据健康检查配置（部分更新：只改传入字段，任何状态可调）。

        Args:
            enable: 是否使能 (可选)。
            timeout_ms: 数据超时 (ms)，默认 100 (可选)。
            max_packet_loss_ratio: 最大丢包率，默认 0.875 (可选)。
            packet_loss_window: 丢包统计窗长 (周期数)，默认 1000 (可选)。
            force_saturation / torque_saturation: 力 / 力矩量程饱和阈值 (N / N·m)，默认 0 不检测 (可选)。

        Returns:
            CommonResponse: 响应对象。
        """
        db: Dict[str, Any] = {}
        for key, value in (("enable", enable), ("timeoutMs", timeout_ms),
                           ("maxPacketLossRatio", max_packet_loss_ratio),
                           ("packetLossWindow", packet_loss_window),
                           ("forceSaturation", force_saturation),
                           ("torqueSaturation", torque_saturation)):
            if value is not None:
                db[key] = value
        return self._send_action_command("setForceDataHealth", db)

    def GetForceState(self) -> "ForceControlState":
        """
        查询力控会话状态快照。

        Returns:
            ForceControlState: inited/state/mode/error_flags/axis_mode/wrench_* 等。
        """
        resp = self._send_action_command("getForceState", {})
        return ForceControlState.from_db(resp.db)

    def GetContactState(self) -> "ContactState":
        """
        查询接触子状态

        Returns:
            ContactState: contact_state / is_contact / contact_axis / travel / contact_pose。
        """
        resp = self._send_action_command("getContactState", {}, allow_reject=True)
        return ContactState.from_db(resp.db)

    def GetForceSearchState(self) -> "ForceSearchState":
        """
        查询搜孔子状态

        Returns:
            ForceSearchState: search_state / is_found / hole_axis / sink_depth / radial_displacement / found_pose。
        """
        resp = self._send_action_command("getForceSearchState", {}, allow_reject=True)
        return ForceSearchState.from_db(resp.db)

    def DoContact(self, timeout_s: float = 60.0, poll_interval_s: float = 0.1) -> int:
        """
        阻塞式接触：使能接触模式并轮询到终态（对齐 Lua doContact）。

        Args:
            timeout_s: 最长等待秒数，默认 60.0。
            poll_interval_s: 轮询间隔秒数，默认 0.1。

        Returns:
            int: 接触子状态，0=已接触，-2=扎空（业务失败不抛异常）。

        Raises:
            CodroidError: 使能被拒或过力保护中断。
            CodroidTimeoutError: 超时仍未到终态。
        """
        self.EnableContact()
        return self._wait_force_terminal("contact_state", "DoContact", timeout_s, poll_interval_s)

    def DoForceSearch(self, timeout_s: float = 60.0, poll_interval_s: float = 0.1) -> int:
        """
        阻塞式搜孔：使能搜孔模式并轮询到终态（对齐 Lua doForceSearch）。

        Args:
            timeout_s: 最长等待秒数，默认 60.0。
            poll_interval_s: 轮询间隔秒数，默认 0.1。

        Returns:
            int: 搜孔子状态，0=已落孔，-2=超时失败。

        Raises:
            CodroidError: 使能被拒或过力保护中断。
            CodroidTimeoutError: 超时仍未到终态。
        """
        self.EnableForceSearch()
        return self._wait_force_terminal("search_state", "DoForceSearch", timeout_s, poll_interval_s)

    def _wait_force_terminal(
        self,
        field_name: str,
        op: str,
        timeout_s: float,
        poll_interval_s: float,
    ) -> int:
        """轮询 getForceState 到子状态终态（0 成功 / -2 失败）。"""
        deadline = time.monotonic() + timeout_s
        while True:
            state = self.GetForceState()
            value = getattr(state, field_name)
            if value in (0, -2):
                return value
            if state.state == ForceSessionState.ERROR and (state.error_flags & ForceErrorFlags.OVERFORCE):
                raise CodroidError(
                    f"{op} 被过力保护中断 / interrupted by overforce: lastError={state.last_error}"
                )
            if time.monotonic() >= deadline:
                raise CodroidTimeoutError(f"{op} 超时 / timed out ({timeout_s:.1f}s): last={field_name}={value}")
            time.sleep(poll_interval_s)

    # 支持 with 语句
    def __enter__(self):
        self.Connect()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.Disconnect()


CodroidControlInterface = CodroidSession