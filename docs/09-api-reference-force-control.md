# 力控 API 参考

## 概述

力控工艺包提供四种工艺模式，任一时刻仅一种生效，笛卡尔六自由度的轴模式可独立配置。

| 工艺模式 | 工艺参数 | 典型用途 |
|---|---|---|
| 柔顺 `Compliance` | `axisMode` + `stiffness` | 拖动顺从、插入时的横向顺应 |
| 恒力 `ConstForce` | `axisMode` + `stiffness` + `desiredForce` 等 | 打磨、抛光、压紧 |
| 接触 `Contact` | `contactAxis` + `contactForce` 等 | 找面、插入 |
| 搜孔 `Search` | `holeAxis` + `pressForce` + `searchPattern` 等 | 轴孔装配找孔 |

轴模式（逐轴）：

| `axisMode` | 控制律 | 刚度 K | 期望力 F_des |
|---|---|---|---|
| `0` 位置 | 不参与力控，透传规划位姿 | — | — |
| `1` 力 | 恒力跟踪 | 恒为 0 | 取表中 `desiredForce` |
| `2` 柔顺 | 虚拟弹簧 | 取表中 `stiffness` | 恒为 0 |

### 前置条件

1. 机器人已上使能、可远程控制
2. 已安装六维力传感器且负载配置正确
3. 建议先执行 `ForceCtrlZeroCalibration()` 零力校准（机器人静止、无外部接触）
4. 接触/搜孔运行前确认按压方向无异物

### 调用约定

- 力控 API 均为 action 指令，SDK 由 `_send_action_command` 收发：`{"id", "action", "ty", "db"}`
- **回执表示受理**（约 1–2 个控制周期），是否生效看 `GetForceState().state`
- **拒绝没有副作用**：切换中/进入中/退出中不接受 `enableX` / `tuneForceParams`；过力 `Error` 不接受 `enableX`
- `Error` 会保持到明确清除：过力解除后自动回到过力前状态；扎空（bit1）与搜孔超时（bit2）为粘性标志，只有这些位时可直接 `initX` + `enableX` 原地重试

### 单位

| 量 | 单位 |
|---|---|
| 力 / 力矩 | N / N·m |
| 刚度 / 阻尼 | N/m、N·m/rad；N·s/m、N·m·s/rad |
| `maxTravel`、`sinkDepth`、`radialGap`、`travel`、`radialDisplacement` | mm |
| `contactPose`、`foundPose`、`deltaPose` 平动 / 姿态 | mm / deg（RPY） |
| `userFrameRpy` | deg |
| 时间 | ms |

> 六维顺序统一为 [X, Y, Z, RX, RY, RZ]。

---

## 枚举类型

### ForceFrame

力控坐标系。

```python
class ForceFrame(IntEnum):
    TCP = 0    # 工具系
    USER = 1   # 用户系
    WORLD = 2  # 世界系
```

### ForceAxisMode

力控轴模式。

```python
class ForceAxisMode(IntEnum):
    POSITION = 0   # 位控: 跟踪规划轨迹
    FORCE = 1      # 力控: 跟踪期望力 F_des
    COMPLIANT = 2  # 柔顺: 导纳/阻抗顺从
```

### ForceHealth

力控数据健康状态。

```python
class ForceHealth(IntEnum):
    OK = 0          # 正常
    INVALID = 1     # 数值无效 (NaN/Inf)
    TIMEOUT = 2     # 超时
    SATURATED = 3   # 饱和
    PACKET_LOSS = 4 # 丢包超限
```


### ForceSessionState

会话状态（`GetForceState().state`）。

```python
class ForceSessionState(IntEnum):
    DISABLED = 0      # 未进入
    PENDING = 1       # 进入中
    STOPPING = 2      # 退出中
    SWITCHING = 3     # 模式切换中
    ERROR = 4         # 异常
    COMPLIANCE = 10   # 柔顺运行中
    CONST_FORCE = 11  # 恒力运行中
    CONTACT = 12      # 接触运行中
    SEARCH = 13       # 搜孔运行中
```

### ForceMode

工艺模式（`GetForceState().mode`，切换中为目标模式）。

```python
class ForceMode(IntEnum):
    NONE = 0
    COMPLIANCE = 1  # 柔顺
    CONST_FORCE = 2 # 恒力
    CONTACT = 3     # 接触
    SEARCH = 4      # 搜孔
```

### ForceErrorFlags

错误标志（非零时 `state == ERROR`）。

```python
class ForceErrorFlags(IntFlag):
    NONE = 0
    OVERFORCE = 1        # bit0 过力，解除后自动清除
    CONTACT_MISS = 2     # bit1 扎空，粘性
    SEARCH_TIMEOUT = 4   # bit2 搜孔超时，粘性
```

---

## 数据类型

### ForceControlState

力控实时状态（由 `GetForceState()` 返回）。

```python
@dataclass
class ForceControlState:
    inited: bool                    # 已调用 InitForceCtrl
    inited_mode_mask: int           # 已配表: bit1 柔顺 / bit2 恒力 / bit3 接触 / bit4 搜孔（实测 2.4.1.29）
    enabled: bool                   # 已进入力控
    state: int                      # 会话状态 (ForceSessionState)
    mode: int                       # 工艺模式 (ForceMode)
    error_flags: int                # 错误标志 (ForceErrorFlags)
    last_error: int                 # 最近一次异常退出的事件码
    is_switching: bool              # 切换中
    axis_mode: List[int]            # 当前表轴模式 (ForceAxisMode)
    valid: bool                     # 外力数据有效性
    health: int                     # 数据健康状态 (ForceHealth)
    is_overforce: bool              # 过力
    is_contact: bool                # 接触判据
    contact_state: int              # 接触子状态
    is_found: bool                  # 落孔判据
    search_state: int               # 搜孔子状态
    wrench_tcp: List[float]         # # TCP 系外力 [Fx,Fy,Fz,Mx,My,Mz] (N/N·m)
    wrench_base: List[float]        # 基座系外力
    desired_wrench: List[float]     # 期望力
    track_error: List[float]        # 力跟踪误差
    delta_pose: List[float]         # 叠加到规划位姿的修正 (mm + 旋转矢量 deg)
```

### ContactState

接触子状态（`GetContactState()`）。力控未初始化时 `success = False`，其余字段走默认值。

```python
@dataclass
class ContactState:
    success: bool                   # 是否可用
    msg: Optional[str]              # 失败原因
    contact_state: int              # -2 扎空 / -1 未启动 / 0 已接触 / 1 搜索中
    is_contact: bool                # == (contact_state == 0)
    contact_axis: int               # 0/1/2，非接触模式为 -1
    travel: float                   # 沿按压方向行程, mm
    contact_pose: Optional[List[float]]  # 判定时刻基座系位姿，仅已接触后存在
```

### ForceSearchState

搜孔子状态（`GetForceSearchState()`）。力控未初始化时 `success = False`。

```python
@dataclass
class ForceSearchState:
    success: bool                   # 是否可用
    msg: Optional[str]              # 失败原因
    search_state: int               # -2 超时 / -1 未启动 / 0 已落孔 / 1 按压中 / 2 搜索中
    is_found: bool                  # == (search_state == 0)
    hole_axis: int                  # 0/1/2，非搜孔模式为 -1
    sink_depth: float               # 相对压紧基线沿压向的沉入量, mm
    radial_displacement: float      # 法面内相对搜索原点的偏离, mm
    found_pose: Optional[List[float]]    # 判定时刻基座系位姿，仅已落孔后存在
```

---

## API 方法

| 方法 | 说明 |
|---|---|
| `ForceCtrlZeroCalibration` | 零力校准 |
| `InitForceCtrl` | 初始化会话（坐标系 / 阻尼） |
| `InitCompliance` / `InitConstForce` / `InitContact` / `InitForceSearch` | 配置四种工艺表 |
| `EnableCompliance` / `EnableConstForce` / `EnableContact` / `EnableForceSearch` | 进入 / 切换模式 |
| `StopForceCtrl` | 平滑退出 |
| `TuneForceParams` | 运行中调参（仅柔顺/恒力） |
| `SetOverforceProtection` / `SetForceDataHealth` | 安全参数（任何状态可调） |
| `GetForceState` / `GetContactState` / `GetForceSearchState` | 状态读取 |
| `DoContact` / `DoForceSearch` | 阻塞式接触 / 搜孔 |

### ForceCtrlZeroCalibration

清除六维力零点漂移，可带载。机器人须静止且无外部接触，负载配置须正确。校准结果写入配置，长期有效。

```python
def ForceCtrlZeroCalibration(
    self, 
    calibration_time_ms: int = 1000
) -> CommonResponse
```

**可选参数**

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `calibration_time_ms` | int | `1000` | 校准时长，ms。至少一个控制周期 |

| 返回 | 类型 | 说明 |
|---|---|---|
| `success` | bool | 是否成功 |
| `msg` | string | 失败原因，仅失败时存在 |
| `extWrenchAfterTare` | float[6] | 校准后的外力，世界系。无外部接触时应接近 0 |

- 失败：无传感器 `16100`、未静止 `16101`、时长非法 `16103`、配置写入失败 `13835`

### InitForceCtrl

初始化力控会话，清空已配表（`initedModeMask` 归零），`state` 仍为 0。`state == 0` 时可配置任意表；运行中只能配置当前未生效的工艺。

```python
def InitForceCtrl(
    self, 
    frame: int, 
    user_frame_rpy: List[float] = None,
    damping: List[float] = None
) -> CommonResponse
```
**必填参数**

| 参数 | 类型 | 说明 |
|---|---|---|
| `frame` | int | `0` TCP / `1` 用户系 / `2` 世界系 |

**可选参数**

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `user_frame_rpy` | float[3] | `[0, 0, 0]` | 用户系相对世界系的姿态，deg。`frame = 1` 时必填；`frame` 为 TCP 或世界系时传入报错 |
| `damping` | float[6] | `[250, 250, 250, 7.5, 7.5, 7.5]` | 笛卡尔空间各方向阻尼，须 `≥ 0`。X/Y/Z 为 N·s/m，Rx/Ry/Rz 为 N·m·s/rad |

### InitCompliance

配置柔顺模式。柔顺轴受外力时顺从，外力撤销后回到规划位置。

```python
def InitCompliance(
    self,
    axis_mode: List[int],
    stiffness: List[float] = None
) -> CommonResponse
```
**必填参数**

| 参数 | 类型 | 说明 |
|---|---|---|
| `axis_mode` | int[6] | `[X, Y, Z, Rx, Ry, Rz]`，取 `0` 位置 / `2` 柔顺，至少一个非位置 |

**可选参数**

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `stiffness` | float[6] | `[800, 800, 800, 50, 50, 50]` | 柔顺轴刚度，`≥ 0`。X/Y/Z 为 N/m，Rx/Ry/Rz 为 N·m/rad。非柔顺轴忽略。刚度越低越顺从 |

### InitConstForce

配置恒力模式：力轴按期望力持续出力，柔顺轴提供支撑刚度。

```python
def InitConstForce(
    self, 
    axis_mode: List[int], 
    desired_force: List[float],
    stiffness: List[float] = None, modulation_freq_hz: List[float] = None,
    modulation_amplitude: List[float] = None
) -> CommonResponse
```

**必填参数**

| 参数 | 类型 | 说明 |
|---|---|---|
| `axis_mode` | int[6] | 逐轴 `0` 位置 / `1` 力 / `2` 柔顺，至少一个非位置 |
| `desired_force` | float[6] | 期望力 `[Fx..Trz]`，带符号。X/Y/Z 为 N，Rx/Ry/Rz 为 N·m。只在力控轴生效 |

**可选参数**

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `stiffness` | float[6] | `[0, 0, 0, 0, 0, 0]` | 柔顺轴刚度，X/Y/Z 为 N/m，Rx/Ry/Rz 为 N·m/rad。非柔顺轴忽略 |
| `modulation_freq_hz` | float[6] | `[0, 0, 0, 0, 0, 0]` | 叠加正弦力的频率，Hz。该轴为 `0` 表示不调制 |
| `modulation_amplitude` | float[6] | `[0, 0, 0, 0, 0, 0]` | 叠加正弦力的幅值，X/Y/Z 为 N，Rx/Ry/Rz 为 N·m |

力波动须同时满足：该轴为力控、`modulation_freq_hz > 0`、`modulation_amplitude ≠ 0`。调制参数不由 `TuneForceParams` 修改。

### InitContact

配置接触模式。沿`接触轴`以`接触力`压向工件，用于"找面"。
力达标即判定接触并自动切换到接触后行为(`contacted`参数表)；超出行程或超时则判定失败。

```python
def InitContact(
    self, 
    contact_axis: int, 
    contact_force: float,
    axis_mode: List[int] = None, stiffness: List[float] = None,
    max_travel: float = None, timeout_ms: float = None,
    contacted: dict = None
) -> CommonResponse
```

**必填参数**

| 参数 | 类型 | 说明 |
|---|---|---|
| `contact_axis` | int | 接触轴：`0` X / `1` Y / `2` Z |
| `contact_force` | float | 接触力，N，带符号。绝对值须大于 `epsilon`（默认 1N） |

**可选参数**

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `axis_mode` | int[6] | `[2, 2, 2, 2, 2, 2]` | 接触阶段各方向的力控模式。初始化时 `axis_mode[contact_axis]` 用 `1(力)` 覆盖 |
| `stiffness` | float[6] | `[800, 800, 800, 25, 25, 25]` | 接触阶段各方向的刚度，X/Y/Z 为 N/m，Rx/Ry/Rz 为 N·m/rad。初始化时 `stiffness[contact_axis]` 用 `0` 覆盖 |
| `max_travel` | float | `200` | 最大接触行程，mm，必须 `> 0`。超出即失败 |
| `timeout_ms` | float | `20000` | 最大接触时间，ms。`0` 表示不限时 |
| `contacted` | object | 见下 | 接触后的力控参数表，允许全位置模式 |

`contacted` 参数表：

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `axis_mode` | int[6] | `[2, 2, 2, 2, 2, 2]` | 接触后各方向的力控模式 |
| `stiffness` | float[6] | `[400, 400, 400, 12.5, 12.5, 12.5]` | 接触后各方向的刚度 |
| `desired_force` | float[6] | `[0, 0, 0, 0, 0, 0]` | 接触后的期望力，带符号。只在力控轴生效 |

`epsilon` 默认 `1`，`avg_window_ms` 默认 `200`，二者只在控制器配置中设置，报文携带即拒绝。

### InitForceSearch

配置搜孔模式。沿孔轴恒力按压，法面按力-时间曲线搜索。满足任一条件即判定落孔，超时则判定失败：

- TCP 沿压向的沉入量达到 `sink_depth`；
- 径向位移在 `radial_window_ms` 内持续小于 `radial_gap`，用于在已落孔的位置启用搜孔的场景。

```python
def InitForceSearch(
    self, 
    hole_axis: int, press_force: float,
    axis_mode: List[int] = None, stiffness: List[float] = None,
    sink_depth: float = None, radial_gap: float = None,
    radial_window_ms: float = None, timeout_ms: float = None,
    orient_search_axis: int = None, orient_search_amp: float = None,
    orient_search_freq: float = None,
    search_pattern: dict = None, found: dict = None
) -> CommonResponse
```

**必填参数**

| 参数 | 类型 | 说明 |
|---|---|---|
| `hole_axis` | int | 孔轴：`0` X / `1` Y / `2` Z |
| `press_force` | float | 按压力，N，带符号。绝对值须大于 `epsilon`（默认 1N） |

**可选参数**

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `axis_mode` | int[6] | `[2, 2, 2, 2, 2, 2]` | 搜索阶段各方向的力控模式。初始化时 `axis_mode[hole_axis]` 覆写为 `1(力)`，法面两根平动轴覆写为 `2(柔顺)`；开启姿态搜索时姿态搜索轴也覆写为 `2(柔顺)`。法面为去掉孔轴后按下标升序的两根平动轴：`2→(X, Y)`、`1→(X, Z)`、`0→(Y, Z)` |
| `stiffness` | float[6] | `[400, 400, 400, 25, 25, 25]` | 各方向的刚度，X/Y/Z 为 N/m，Rx/Ry/Rz 为 N·m/rad。初始化时 `stiffness[hole_axis]` 用 `0` 覆盖。搜索半径约等于曲线力幅值除以刚度 |
| `sink_depth` | float | `3` | 沉入深度，mm。接触后开始判定 TCP 沿孔轴方向的沉入深度，大于该值即落孔。必须 `> 0` |
| `radial_gap` | float | `0` | 轴孔径向间隙，mm。`≤ 0` 表示关闭，见上 |
| `radial_window_ms` | float | `1000` | 径向判定窗长，ms。必须 `> 0`；开启径向判据时还须 `< timeout_ms` |
| `timeout_ms` | float | `15000` | 最大搜索时间，ms，必须 `> 0` |
| `orient_search_axis` | int | `2` | 姿态搜索轴：`0` Rx / `1` Ry / `2` Rz |
| `orient_search_amp` | float | `0` | 沿姿态搜索轴的姿态 sine 力搜索幅值，N·m。`0` 表示关闭，与法面力搜索同时起停 |
| `orient_search_freq` | float | `0.5` | 姿态搜索频率，Hz，须 `> 0` |
| `search_pattern` | object | `{ type: "lissajous", amplitude: 5, freqHz: 1, period: 6.283 }` | 法面力-时间搜索曲线，见下 |
| `found` | object | 见下 | 落孔后的力控参数表，允许全位置模式 |

`found` 参数表：

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `axis_mode` | int[6] | `[2, 2, 2, 2, 2, 2]` | 落孔后各方向的力控模式 |
| `stiffness` | float[6] | `[0, 0, 0, 12.5, 12.5, 12.5]` | 落孔后各方向的刚度 |
| `desired_force` | float[6] | `[0, 0, 0, 0, 0, 0]` | 落孔后的期望力，带符号。只在力控轴生效 |

`search_pattern` 定义法面力关于时间的函数，`type` 与当前曲线的字段写在同一层，`t` 从进入搜索相起算。

**`"lissajous"`（默认）**

`q = 2π·freqHz`，`Δf = 2π/period`。`F_u = amplitude·sin((q+Δf)·t)`，`F_v = amplitude·sin(q·t)`。

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `amplitude` | float | `5` | 幅值，N，`> 0` |
| `freqHz` | float | `1` | 频率，Hz，`> 0` |
| `period` | float | `6.283` | 周期，s，`> 0`。`Δf = 2π/period`，默认约 `1 rad/s` |

**`"spiral"`**

幅值从 0 起，每圈增加 `amplitudeStepPerRev`，直到 `maxAmplitude`。`θ = 2π·freqHz·t`，`F_u = A·cos θ`，`F_v = A·sin θ`。旋向由控制器配置决定，报文不可设置。

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `amplitudeStepPerRev` | float | `1` | 每圈幅值增量，N/圈，`> 0` |
| `freqHz` | float | `0.5` | 转速，圈/s，`> 0` |
| `maxAmplitude` | float | `5` | 幅值上限，N，`> 0` |
| `sweep` | string | `"pingpong"` | `"hold"`：到上限后保持；`"pingpong"`：到上限后降回 0 再上升 |

**`"sine"`**

`u`、`v` 为法面两个正交方向，各自是子对象：
`f(t) = min(amplitudeSlope·t + amplitudeOffset, maxAmplitude) · sin(2π·freqHz·t + phaseDeg·π/180)`。
至少一个方向的 `maxAmplitude > 0`，`maxAmplitude = 0` 的方向不出力。

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `amplitudeSlope` | float | `0` | 幅值斜率，N/s，`≥ 0` |
| `amplitudeOffset` | float | `3` | 幅值偏置，N，`≥ 0` |
| `maxAmplitude` | float | `5` | 幅值上限，N，`≥ 0`。大于 0 时该方向 `freqHz` 须 `> 0` |
| `freqHz` | float | `1` | 频率，Hz |
| `phaseDeg` | float | `u` 为 `0` / `v` 为 `90` | 相位，deg |

### EnableCompliance / EnableConstForce / EnableContact / EnableForceSearch

进入或切换到对应工艺模式。

```python
def EnableCompliance(
    self, 
    switch_time_ms: float = None
) -> CommonResponse
```

**可选参数**

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `switch_time_ms` | float | `200` | 启动/切换模式的平滑窗口，ms。`0` 表示立即切换，不建议。只作用于本次 |

- 状态迁移：`0 → 1 → 3 → 10/11/12/13`，受理约 1–2 拍
- 首次进入不满足前置条件即拒绝（`16111`）；切换中、进入中、退出中、过力 `Error` 会被拒绝（`16121`，原因见 `db.msg`）

### StopForceCtrl

```python
def StopForceCtrl(
    self, 
    smooth_time_ms: int = -1
) -> CommonResponse
```

**可选参数**

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `smooth_time_ms` | int | `-1`（等效 300） | 卸压斜坡时长，ms。`0` 表示立即 |

- 已进入的状态都可退出，含切换中与 `Error`；`state == 1` 直接撤销回到 `0`
- 轨迹正在执行时拒绝，须先停止运动；`state == 0` 返回"力控未启用"，`state == 2` 拒绝

### TuneForceParams

运行中调参，经平滑切换时间生效。**仅柔顺/恒力运行中受理**，接触/搜孔与任何 `Error` 拒绝。

```python
def TuneForceParams(
    self, 
    stiffness: List[float] = None,
    damping: List[float] = None,
    desired_force: List[float] = None,
    switch_time_ms: float = None
) -> CommonResponse
```

**可选参数**

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `stiffness` | float[6] | 不改 | 刚度，X/Y/Z 为 N/m，Rx/Ry/Rz 为 N·m/rad，逐轴 `≥ 0`。只在柔顺轴上改变软硬 |
| `damping` | float[6] | 不改 | 阻尼，X/Y/Z 为 N·s/m，Rx/Ry/Rz 为 N·m·s/rad，逐轴 `> 0`。修改后参数常驻，直到退出力控 |
| `desired_force` | float[6] | 不改 | 期望力，带符号，X/Y/Z 为 N，Rx/Ry/Rz 为 N·m。仅恒力模式下生效 |
| `switch_time_ms` | float | `250` | 本次过渡时长，ms |

数组长度须为 6，刚度或阻尼为负时拒绝，未列出的字段忽略。无 `mass` / `kp` / `kd`。

### SetOverforceProtection

过力保护配置，部分更新，任何状态可调，下一控制周期生效。

```python
def SetOverforceProtection(
    self, 
    enable: bool = None, 
    force_threshold: List[float] = None,
    hold_ms: float = None
) -> CommonResponse
```

**可选参数**

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `enable` | bool | `true` | 总开关。`false` 时不检测、不触发停止 |
| `force_threshold` | float[6] | `[150, 150, 150, 40, 40, 40]` | 各方向阈值，N / N·m。`0` 表示该方向不监测 |
| `hold_ms` | float | `0` | 超阈须持续的时间，ms。`0` 表示立即触发 |

缓停时间、缓停距离、升级时长与恢复比例仍由控制器配置设定。

### SetForceDataHealth

外力数据健康监控配置，部分更新，任何状态可调。

```python
def SetForceDataHealth(
    self, 
    enable: bool = None, 
    timeout_ms: float = None,
    max_packet_loss_ratio: float = None, 
    packet_loss_window: float = None,
    force_saturation: float = None,
    torque_saturation: float = None
) -> CommonResponse
```

**可选参数**

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `enable` | bool | `true` | 总开关。`false` 时始终判为健康 |
| `timeout_ms` | float | `100` | 数据更新超时，ms |
| `max_packet_loss_ratio` | float | `0.875` | 滑窗丢包率上限，范围 `[0, 1]` |
| `packet_loss_window` | int | `1000` | 丢包统计窗长，周期数。修改会重建滑窗，宜在未进入力控时设置 |
| `force_saturation` | float | `0` | 力量程饱和阈值，N。小于 `1e-3` 表示不检测 |
| `torque_saturation` | float | `0` | 力矩量程饱和阈值，N·m。小于 `1e-3` 表示不检测 |

### GetForceState / GetContactState / GetForceSearchState

只读快照，不改变会话。返回值见「数据类型」。

```python
state = session.GetForceState()          # ForceControlState
contact = session.GetContactState()      # ContactState（未初始化时 success=False）
search = session.GetForceSearchState()   # ForceSearchState（未初始化时 success=False）
```

### DoContact / DoForceSearch

阻塞式封装（对齐 Lua `doContact` / `doForceSearch`）：使能对应模式并轮询到终态。

```python
def DoContact(
    self, 
    timeout_s: float = 60.0, 
    poll_interval_s: float = 0.1
) -> int
def DoForceSearch(
    self, 
    timeout_s: float = 60.0, 
    poll_interval_s: float = 0.1
) -> int
```

**可选参数**

| 参数 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `timeout_s` | float | `60.0` | 最长等待时间，s |
| `poll_interval_s` | float | `0.1` | 轮询间隔，s |

- 返回子状态：`0` 成功（已接触 / 已落孔），`-2` 业务失败（扎空 / 超时）；业务失败不抛异常
- 使能被拒或过力中断抛 `CodroidError`，等待超时抛 `CodroidTimeoutError`
- 失败后由调用方决定 `StopForceCtrl()` 或原地重试

---

## 典型流程

```
ForceCtrlZeroCalibration          // 可选：零力校准
        │
        ▼
InitForceCtrl                     // 会话不变量；state 仍为 0
        │
        ▼
InitCompliance / InitConstForce / InitContact / InitForceSearch
        │
        ▼
EnableCompliance / EnableConstForce / EnableContact / EnableForceSearch
        │                         // state: 0 → 1 → 3 → 10/11/12/13
        ▼
轮询 GetForceState().state >= 10
        │
[ 运行中 ]
  ├─ InitX                        // 预配其他模式的表
  ├─ EnableX                      // 换模式: 10..13 → 3 → 目标模式
  ├─ TuneForceParams              // 仅柔顺/恒力
  ├─ GetContactState / GetForceSearchState
  └─ GetForceState
        │
        ▼
StopForceCtrl
```

### 恒力打磨

```python
session.InitForceCtrl(frame=ForceFrame.TCP)
session.InitConstForce(
    axis_mode=[ForceAxisMode.COMPLIANT, ForceAxisMode.COMPLIANT, ForceAxisMode.FORCE,
               ForceAxisMode.POSITION, ForceAxisMode.POSITION, ForceAxisMode.POSITION],
    desired_force=[0, 0, -15, 0, 0, 0],
    stiffness=[150, 150, 0, 0, 0, 0],
)
session.EnableConstForce()
session.MovLSync(target, 50, 500)          # 运行中可用
session.StopForceCtrl()
```

### 找面接触

```python
session.InitForceCtrl(frame=ForceFrame.TCP)
session.InitContact(contact_axis=2, contact_force=-10, max_travel=50, timeout_ms=10000)
if session.DoContact() == 0:
    print(session.GetContactState().travel)
session.StopForceCtrl()
```

### 搜孔装配

```python
session.InitForceCtrl(frame=ForceFrame.TCP)
session.InitForceSearch(
    hole_axis=2, press_force=-10, sink_depth=3, timeout_ms=15000,
    search_pattern={"type": "spiral", "freqHz": 0.5, "maxAmplitude": 6, "sweep": "pingpong"},
)
if session.DoForceSearch() == 0:
    print(session.GetForceSearchState().found_pose)
session.StopForceCtrl()
```

### 失败重试

扎空或搜孔超时后，若 `state == 4` 且 `error_flags` 只含粘性位（`CONTACT_MISS` / `SEARCH_TIMEOUT`）：

```python
session.InitContact(contact_axis=2, contact_force=-10)   # 原地重配
session.DoContact()                                      # enable 受理即清除粘性标志
```

过力与粘性标志同时存在时按过力处理，过力解除后恢复受理。卸压切换未走完时 `enableX` 会被拒绝（`16121`），稍后再试。

---

## 安全机制

下列监控默认开启，关闭后对应保护不再起作用。

- **过力保护**：超过阈值先保护性停止（`16109`，进入 `Error` bit0）；力持续超阈达 `escalateMs` 升级为紧急停止（`16112`，退出力控）。恢复后自动清除 bit0 回到过力前状态
- **扎空**（`16108`）：接触轴切位置模式并卸压，进入 `Error`（bit1，粘性）
- **搜孔超时**（`16120`）：孔轴保持力控、期望力与曲线力归零，进入 `Error`（bit2，粘性）
- **数据健康**：超时、饱和、丢包或数值无效时退出力控并保位（`16115`–`16119`），写入 `lastError`
- `SetOverforceProtection` / `SetForceDataHealth` 可在线调整阈值与开关

### 事件码

| 事件码 | 级别 | 含义 |
|---|---|---|
| 16100 | Category2 | 零力校准：无六维力传感器 |
| 16101 | Category2 | 零力校准：机器人未静止 |
| 16102 | Category2 | 未初始化即调用 |
| 16103 | Category2 | 参数非法 |
| 16104 | Category2 | 模型或雅可比不可用 |
| 16105 | Category2 | 逆解或雅可比求解失败 |
| 16108 | Category2 | 接触扎空（进入 Error，不退出） |
| 16109 | Category2 | 过力：保护性停止 |
| 16110 | Category2 | 进入失败 |
| 16111 | Category2 | 带速度进入，或进入前置条件不满足 |
| 16112 | Category0 | 过力升级为紧急停止 |
| 16115–16119 | Category2 | 外力数据失效 / 数值无效 / 超时 / 饱和 / 丢包超限 |
| 16120 | Category2 | 搜孔超时（进入 Error，不退出） |
| 16121 | Category2 | 调用时机不当，已拒绝，原因写入 `msg` |

---

## 参数默认值

各参数的默认值见对应 API 的「可选参数」表。未在 API 中给出的字段取控制器配置默认值（如 `contact.epsilon` 为 1、`contact.avgWindowMs` 为 200）。

---

## 相关示例

- `examples/16_force_control.py` — 柔顺 / 恒力 / 接触 / 搜孔四场景
- `examples/force_z_5n.py` — Z 轴恒力 + 正方形环绕
- `examples/force_compliant_drag.py` — Z 轴柔顺拖拽
- `examples/force_read_state.py` — 状态轮询
- `tests/test_force_ctrl_payloads.py` — 离线 payload 形状自检；加 `--robot <ip>` 转真机模式（逐条发送并打印响应，默认不动机器人）
