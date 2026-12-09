# Codroid Python SDK 版本说明

## 未发布 — 运动暂停状态防护（防止指令跳变）

### 行为变更

- **`StopRobotMove(time_ms=0, force=False)` 仅在确有运动需要停止时下发 `Robot/stop`**：
  - 运动处于暂停状态（运动中报错 / `PauseRobotMotion` / 碰撞或报警中断）→ 下发 stop 清理暂停轨迹；
  - 点动进行中 → 自动映射为 `StopJog`（`Robot/stop` 会破坏后续轨迹）；
  - 运动刚下发（启动宽限期内）或 CRI 确认 `InMotion` → 保留原有停止能力；
  - 其余情况（空闲 / 无 CRI 可确认 / 点动刚结束）→ **本地吞掉**，不下发控制器。
  - 需要强制停止正在执行的运动时传 `force=True`。

### 新增

- **运动状态防护**：`Move` / `MovJ` / `MovL` / `MovC` / `MovCircle` / `MoveTo` / `StartJog`
  下发前自动检测暂停中的运动。若存在，内部先 `Robot/stop` 并等待 CRI 确认停稳后再下发新运动；
  正常状态下不会额外发送 stop，避免「每次 mov 前先 stop」造成的「点动 → stop → 运动」跳变。
- 运动报错、碰撞 / 报警中断、`PauseRobotMotion` 会标记暂停状态；`StopRobotMove`、
  `ResumeRobotMotion`、`SwitchOn` / `SwitchOff` 会清除该状态。
- CRI 在运动过程中上报碰撞 / 报警时，即使机器人已经停下，也会判定为暂停。

---

## 2.1.13 — 搜孔落孔判据改版

### Breaking Change

- **`InitForceSearch` 删除 `radial_force_threshold`**（协议 `radialForceThreshold`，径向力落孔判据已废弃）
- **`ForceSearchState.lateral_offset` 更名 `radial_displacement`**（协议字段 `lateralOffset` → `radialDisplacement`，语义不变）
- **`searchPattern.spiral` 不再接受 `direction`**：旋向改由控制器配置文件决定，报文不可设置，固定逆时针

### 新增

- **`InitForceSearch(radial_gap=…, radial_window_ms=…)`**：径向位移落孔判据。
  `radial_gap` 轴孔径向间隙 (mm)，默认 0（关闭）；`radial_window_ms` 径向判定窗长 (ms)，默认 1000。
  径向位移在窗内持续小于 `radial_gap` 即判定落孔，适用于启用搜孔时工具已在孔内的场景

---

## 2.1.12 — 力控接口迁移至力控工艺包 

### Breaking Change

- **力控改为 action 指令**：请求帧为 `{"id", "action", "ty", "db"}`（`ty = Robot/<action>`），
  新增 `CodroidClient._send_action_command` 覆写（异步传输按 id 配对，避免与接收线程抢包）
- **删除旧力控方法**：`FTSensorDriftCalibration`（→ `ForceCtrlZeroCalibration`）、
  `InitForceControl`（→ `InitForceCtrl` + `InitCompliance`/`InitConstForce`/`InitContact`/`InitForceSearch`）、
  `StartForceControl`（→ `EnableCompliance` 等）、`StopForceControl`（→ `StopForceCtrl`）
- **`InitConstForce` 起不再接受 `mass`**；`TuneForceParams` 移除 `mass`/`kp`/`kd`，新增 `switch_time_ms`
- **`ForceControlState` 字段变更**：移除 `pending`/`algo`，新增 `inited`/`inited_mode_mask`/`state`/`mode`/
  `error_flags`/`last_error`/`is_switching`/`contact_state`/`is_found`/`search_state`/`delta_pose`

### 新增

- **四种工艺模式**：`InitCompliance` / `InitConstForce` / `InitContact` / `InitForceSearch`
  与 `EnableCompliance` / `EnableConstForce` / `EnableContact` / `EnableForceSearch`
- **`ForceCtrlZeroCalibration(calibration_time_ms=1000)`**：零力校准，返回 `extWrenchAfterTare`
- **`StopForceCtrl(smooth_time_ms=-1)` / `TuneForceParams(...)`**：退出与运行中调参
- **`SetOverforceProtection(...)` / `SetForceDataHealth(...)`**：安全参数在线配置（部分更新）
- **`GetContactState()` / `GetForceSearchState()`**：接触/搜孔子状态，返回 `ContactState` / `ForceSearchState`
- **`DoContact()` / `DoForceSearch()`**：阻塞式接触/搜孔（enable + 轮询到终态，返回 0 成功 / -2 失败）
- **新枚举**：`ForceSessionState` / `ForceMode` / `ForceErrorFlags`
- 示例 `16_force_control.py` 重写为四场景演示；`docs/09-api-reference-force-control.md` 重写

---

## 2.1.11 — 新增关节偏移计算

### 新增

- **`CalculateRelativeJointPose(jp, offset)`**：关节偏移计算（协议 `Robot/calculateRelativeJointPose`），关节空间逐轴相加，返回 `CommonResponse`（偏移后关节角在 `db` 中），对应指令手册 3.4.15 `jointRel`
- 示例：`examples/17_calculate_relative_joint_pose.py`

---

## 2.1.10 — 容差字段彻底移除

### Breaking Change

- **`MotionWaitOptions` 容差字段彻底移除**：`joint_tolerance_deg`、`cartesian_position_tolerance_mm`、`cartesian_orientation_tolerance_deg` 已删除，旧代码引用会报 `AttributeError`

---

## 2.1.9 — Sync 判定逻辑简化（PyPI 2.1.8 已删除，跳版本号）

### Breaking Change

- **`*Sync` 阻塞运动完成判定逻辑简化**：仅依据 CRI `InMotion` 标志（曾运动 + 连续 `SettledSamples` 次停稳），**不再**比对关节角或 TCP 与目标点误差
  - 碰撞、急停、报警仍会抛 `CodroidError`
  - 外部 `StopRobotMove` 打断视为正常结束
  - 移除「运动已停止，但未到达目标点」异常
- **`MotionWaitOptions` 容差字段废弃**：`joint_tolerance_deg`、`cartesian_position_tolerance_mm`、`cartesian_orientation_tolerance_deg` 标记为 deprecated，不再生效

---

## 2.1.7 — 补齐 CposToCpos + 跨语言对齐修复

### 新增

- **`CposToCpos` / `CposToCposPose`**：坐标系转换（协议 `Robot/cpostocpos`），将 TCP 位姿从坐标系1+工具1 转换到坐标系2+工具2，与 C# 对齐

### Bug Fixes

- **修复 `blend`/`relativeBlend` 互斥逻辑**：同时传入时只发 `blend`
- **修复 publish handler 阻塞接收线程**：改为 `threading.Thread(daemon=True)` 后台调用

### 改进

- **新增接收缓冲区溢出保护**：512KB 缓冲区上限，超限后清空并断开
- **新增 publish 订阅去重**：同一 topic 只发送一次订阅帧

---

## 2.1.5 — 隐患修复

### Bug Fixes

- **修复 `RunStep` 发错指令**：发送 `"project/run"` 改为 `"project/runStep"`，之前会导致单步调试变成完整运行
- **修复 `CriData` 返回可变引用**：改为返回深拷贝，与 C# 行为一致，避免 UDP 线程更新时主线程读到不一致数据
- **修复 `_id_counter` 竞态**：加 `threading.Lock` 保护，避免多线程并发发指令时 ID 冲突
- **修复 `GetDi`/`GetDo` 缺少端口校验**：与 `SetDo`/`SetAo` 一致，传入非法端口时抛出 `CodroidError`
- **修复 `_dispatch_publish` 静默吞异常**：publish handler 的异常现在会输出到日志

### 改进

- **`StartCriControl` 参数校验**：新增 `filter_type`（0-3）、`duration`（1-16 且整除 1000）、`start_buffer`（1-100）校验
- **便捷运动方法补 `relative_blend` 参数**：`MovJ`、`MovL`、`MovC`、`MovCircle` 及其 `*Sync` 变体、`MotionPath` 构建方法全部支持 `relative_blend`，与 C# 对齐
- **`CposToApos` 默认参考关节改为当前关节角度**：`rj=None` 时优先使用 `CriData.JointPosition`，CRI 未启动时兜底 `[20,20,20,20,20,20]`，与 C# 行为一致
- **`CriStreamHandler.parse_packet()` 舍位方式修正**：从银行家舍位改为四舍五入（AwayFromZero），与 C# `Math.Round` 行为一致

---

## 2.1.4 — blend 参数改为可选 + 欧拉角判定修复

### Bug Fixes

- **修复阻塞运动欧拉角到达判定**：`180°` 和 `-180°` 是同一姿态，但之前直接算差值 `|180-(-180)|=360°`，导致判定永远不通过。现在归一化到 `[-180, 180]` 后再比较

### Breaking Changes

- **`blend` 参数类型变更**：`float`（默认 `0.0`）→ `Optional[float]`（默认 `None`）
  - 之前不传 `blend` 会发送 `0.0` 到控制器，现在不传表示**无过渡**
  - 如需保持旧行为，请显式传入 `blend=0`
- **`relative_blend` 参数类型变更**：`int`（默认 `0`）→ `Optional[float]`（默认 `None`）
  - 之前不传会发送 `0` 到控制器，现在不传表示**不使用相对平滑**
  - 如需保持旧行为，请显式传入 `relative_blend=0`
- **`blend` 与 `relative_blend` 互斥**：同时传入时 `relative_blend` 无效
- **`coor`/`tool` 语义明确**：`None` 表示指令中不包含该字段

### 涉及方法

- `MoveInstruction` 工厂方法：`MovJ`、`MovL`、`MovC`、`MovCircle`
- `MotionPath`：`MovJ`、`MovL`、`MovC`
- `CodroidClient`：`MovJ`、`MovL`、`MovC`、`MovCircle` 及其 `*Sync` 变体

---

## 2.1.2 — 阻塞式运动 API / RunScript 完整参数 / StopMoveTo

### Added

- **阻塞式运动 API**（对齐 C# `*Sync` 方法）：
  - `MoveSync`、`MovJSync`、`MovLSync`、`MovCSync`、`MovCircleSync`
  - `MotionWaitOptions`：可配置超时、轮询间隔、CRI 过期判定、稳定采样数、关节/笛卡尔容差
  - 内部 CRI 新鲜度追踪（`_last_cri_received_utc`）
- **`RunScript` 完整参数**：新增 `sub_threads`、`sub_programs`、`interrupts` 可选字典参数（对齐 C# `RunScript(main, subThreads, subPrograms, interrupts, vars)`）
- **`StopMoveTo()`**：发送 `type=-1` 停止 MoveTo 运动
- `MoveToType.STOP = -1` 枚举值
- 更新示例：`08_move.py` 增加 Sync 阻塞运动演示；`02_run_script.py` 增加子线程/子程序/中断演示；`07_move_to.py` 增加 StopMoveTo 演示

## 2.1.1 — 机器人设置 API（协议 19.x）

### Added

- `robot_settings.py`：`RobotFrame`、`RobotPayloadFrame`、`RobotParameters`
- `SetCollisionSensitivity`、`GetRobotParameters`
- 仅改默认编号：`SetDefaultPayloadId`、`SetDefaultToolId`、`SetDefaultUserCoordinateId`
- 先读后改：`SetToolFrame`、`SetPayloadFrame`、`SetUserCoordinateFrame`
- 整表下发：`SaveToolFrames`、`SavePayloadFrames`、`SaveUserCoordinateFrames`
- 示例：`examples/14_robot_parameters.py`；`codroid_test.py robotparam`；`examples/08_move.py` 四组合 + MovC

### Changed / Breaking

- 运动门面仅保留 C# 同名：`MovJ`、`MovL`、`MovC`、`MovCircle`、`Move`、`MoveTo`、`MoveToHeartbeat`
- 移除 `move_j` / `move_l` / `move_c` / `move_circle` / `execute_path` / `move` / `move_to` / `move_to_heartbeat`
- `MoveTarget` 更名为 `MoveToTarget`（与 C# 一致）；`MotionPath.mov_*` 更名为 `MovJ` / `MovL` / `MovC`
- **`CodroidSession` / `CodroidClient` 全部公开方法改为 PascalCase**（`Connect`、`SwitchOn`、`GetDi`、`StartCriDataPush` 等）；移除文件末尾历史 snake_case 别名
- `get_cri_data()` 改为属性 **`CriData`**（对齐 C#）
- `close` / `disconnect` 合并为 **`Disconnect`**
- `CriRealtimeDispatcher.send_command` → **`SendCommand`**，`send_trajectory` → **`SendTrajectory`**
- 移除 `subscribe_publish_topic` 别名

## 2.1.0 — 运动 API 类型化（Breaking）

与 C++ SDK v2.1.1 / `update1.md` 对齐。

### Added

- `JointPoint`、`CartesianPoint`、`MoveInstruction` 及工厂（`Degrees`、`MmDeg`、`MmDegWithRef`、`MovJ`/`MovL`/…）
- `pack_move_point` / `pack_instruction`（`jp` 优先；笛卡尔缺省 `rj=[20,…,20]`）
- 门面 API：`MovJ`、`MovL`、`MovC`、`MovCircle`、`Move`、`MoveTo`、`MoveToHeartbeat`
- `MoveToTarget.Joint` / `MoveToTarget.Cartesian`
- `InitConsoleUtf8()`（Windows 控制台 UTF-8）

### Changed

- `MovePoint.to_dict()` 经统一打包逻辑，仅 `cp` 时 JSON 会带默认 `rj`
- 示例与 `codroid_test` 运动段改用类型化 API

### Deprecated

- 旧版 snake_case 运动方法（2.1.1 起已删除，见 2.1.1 Breaking）
- 直接 `MovePoint(jp=…)` 作业务目标（请改用 `JointPoint` / `CartesianPoint`）

### Migration

1. 程序入口首行：`InitConsoleUtf8()`
2. 关节目标 → `JointPoint.Degrees([...])` + `MovJ` / `MoveInstruction.MovJ`
3. TCP 目标 → `CartesianPoint.MmDeg` 或 `MmDegWithRef(pose, cri_joint)`
4. 多段路径 → `Move([MoveInstruction.MovJ(...), ...])`
