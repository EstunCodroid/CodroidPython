# CodroidPython SDK Manual

**Version:** 2.4.2.17 | **Package:** `codroid-robot-sdk` | **Python:** 3.7+

---

## Table of Contents

| # | Chapter | Description |
|---|---------|-------------|
| 1 | [Quick Start](#quick-start) | Install, connect, and run your first program |
| 2 | [Core Concepts](#core-concepts) | Lifecycle, TCP model, unit conventions, error handling |
| 3 | [CodroidSession / CodroidClient API](#codroidsession--codroidclient-api-reference) | Main client full API reference |
| 4 | [Motion API](#motion-api-reference) | JointPoint, CartesianPoint, MoveInstruction, MotionWaitOptions |
| 5 | [Data Types & Enums](#data-types--enums) | CommonResponse, CriRealTimeData, RobotFrame, GlobalVariable |
| 6 | [CRI Real-time Data & Control](#cri-real-time-data--control-api-reference) | CriRealtimeDispatcher, TrajectoryGenerator, PacketParser |
| 7 | [IO & Registers](#io--registers-api-reference) | DI/DO/AI/AO operations, register read/write |
| 8 | [Utilities](#utilities-api-reference) | Publish/Subscribe, global variables, kinematics, ConsoleUtf8 |
| 9 | [Force Control](#force-control-api-reference) | Compliance, constant force, contact, hole search |

---

## Requirements

| Item | Requirement |
|------|-------------|
| Python | 3.7+ (CPython / PyPy, 3.7 ~ 3.14) |
| OS | Linux, Windows, macOS |
| Runtime deps | None (optional `colorama` for colored terminal output) |

### Install

```bash
pip install codroid-robot-sdk
```

Optional colored terminal output:

```bash
pip install "codroid-robot-sdk[color]"
```

### Verify Installation

```bash
python3 -c "import codroid; print(codroid.__version__)"
```

---

## API Naming Convention

All public methods use **PascalCase** (consistent with C# / C++ SDKs).

```python
# Correct
robot.ConnectRemoteAndSwitchOn()
di = robot.GetDi(0)

# Wrong — snake_case removed in 2.1.1
robot.connect_remote_and_switch_on()  # does not exist
```

---

## Unit Conventions

| Layer | Linear | Angular |
|-------|--------|---------|
| SDK public API | **mm** | **deg (degrees)** |
| TCP JSON protocol | **mm** | **deg** |
| CRI UDP binary (wire) | **m** | **rad (radians)** |
| `CriRealTimeData` (parsed) | **mm** | **deg** |

`CriRealtimePacketParser.parse()` and `CriRealtimeDispatcher` (`convert_to_si=True`) automatically handle m↔mm and rad↔deg conversion.

<div style="page-break-after: always;"></div>

## Quick Start

### Install

#### Via pip

```bash
pip install codroid-robot-sdk
```

#### From Source

```bash
git clone https://github.com/guybod/CodroidSDK.git
cd CodroidSDK/CodroidPython
pip install -e .
```

---

### Minimal Example

Connect to the controller, enter remote mode, and enable.

```python
from codroid import CodroidControlInterface, InitConsoleUtf8

InitConsoleUtf8()  # Windows cmd UTF-8 fix; no-op on Linux

ROBOT_IP = "192.168.1.136"

with CodroidControlInterface(host=ROBOT_IP) as robot:
    robot.EnterRemoteModeViaAuto()
    robot.SwitchOn()
```

Run:

```bash
python3 demo.py
```

---

### Complete Workflow Example

```python
from codroid import (
    CodroidControlInterface,
    JointPoint,
    CartesianPoint,
    MoveInstruction,
    InitConsoleUtf8,
)

InitConsoleUtf8()

ROBOT_IP = "192.168.1.136"

with CodroidControlInterface(host=ROBOT_IP) as robot:
    # 1. Connect and power on
    robot.EnterRemoteModeViaAuto()
    robot.SwitchOn()

    # 2. IO operations
    di0 = robot.GetDi(0)
    robot.SetDo(10, di0)

    # 3. Registers
    reg_val = robot.GetRegisterValue(0)
    robot.SetRegisterValue(0, reg_val + 1)

    # 4. Joint motion
    robot.MovJ(JointPoint.Degrees([0, 0, 90, 0, 90, 0]), speed=40, acceleration=100)

    # 5. Linear motion
    robot.MovL(CartesianPoint.MmDeg([400, 200, 500, 180, 0, 90]),
               speed=150, acceleration=500)
```

---

### Using CodroidClient

`CodroidClient` inherits from `CodroidSession`, uses a background thread for receiving data, and supports publish/subscribe event dispatch.

```python
from codroid import CodroidClient, InitConsoleUtf8

InitConsoleUtf8()

with CodroidClient(host="192.168.1.136") as robot:
    robot.EnterRemoteModeViaAuto()
    robot.SwitchOn()
```

---

### Running Examples

```bash
# Basic usage
PYTHONPATH=src python examples/01_basic_usage.py --robot 192.168.8.136

# Motion examples
PYTHONPATH=src python examples/08_move.py --robot 192.168.8.136

# Blocking motion
PYTHONPATH=src python examples/15_sync_motion.py --robot 192.168.8.136

# Robot settings
PYTHONPATH=src python examples/14_robot_parameters.py --robot 192.168.8.136

# Joint offset + virtual robot motion
PYTHONPATH=src python examples/17_calculate_relative_joint_pose.py --robot 192.168.8.136 --local-ip 192.168.8.150

# Cartesian offset + virtual robot motion
PYTHONPATH=src python examples/18_calculate_relative_pose.py --robot 192.168.8.136 --local-ip 192.168.8.150
```

---

### Error Handling

All TCP commands throw exceptions on failure:

| Exception | Condition |
|-----------|-----------|
| `CodroidError` | Base exception |
| `CodroidCommandException` | Controller returned `err` field |
| `CodroidNetworkError` | TCP connection or communication failure |
| `CodroidTimeoutError` | Operation timeout |

```python
from codroid import CodroidControlInterface, CodroidError, CodroidTimeoutError

try:
    with CodroidControlInterface(host="192.168.1.136") as robot:
        robot.EnterRemoteModeViaAuto()
        robot.SwitchOn()
        robot.MovJ([0, 0, 90, 0, 90, 0], speed=40, acceleration=100)
except CodroidTimeoutError:
    print("Operation timed out")
except CodroidError as e:
    print(f"SDK error: {e}")
```

---

### Windows Console UTF-8

When running examples with Chinese characters in `cmd` (not Windows Terminal), call at entry:

```python
from codroid import InitConsoleUtf8

InitConsoleUtf8()
```

All `examples/*.py` call this at the top of `if __name__ == "__main__"`. No-op on Linux / macOS.

<div style="page-break-after: always;"></div>

## Core Concepts

### Client Lifecycle

Typical lifecycle for `CodroidSession` (alias `CodroidControlInterface`) and `CodroidClient`:

```python
from codroid import CodroidClient

# Option 1: with statement (recommended)
with CodroidClient(host="192.168.1.136") as robot:
    robot.EnterRemoteModeViaAuto()
    robot.SwitchOn()
    # ... use API ...
# Disconnect() called automatically

# Option 2: manual management
robot = CodroidClient(host="192.168.1.136")
robot.Connect()
try:
    robot.EnterRemoteModeViaAuto()
    robot.SwitchOn()
    # ... use API ...
finally:
    robot.Disconnect()
```

### CodroidSession vs CodroidClient

| Feature | CodroidSession | CodroidClient |
|---------|---------------|---------------|
| Transport | `JsonStreamClient` (sync blocking) | `TransportClient` (background thread) |
| Request/Response matching | Sync send-receive | Async ID matching |
| Publish/Subscribe | Not supported | Supported |
| Use case | Simple scripts, one-shot ops | Continuous receive, event-driven |

---

### TCP Command Model

SDK communicates with the controller via TCP JSON. Each command flow:

1. SDK assigns auto-incrementing `id`
2. Sends request: `{"id": N, "ty": "command/path", "db": {...}}`
3. Controller responds: `{"id": N, "ty": "...", "db": {...}, "err": ...}`
4. SDK matches request and response by `id`

```python
# SDK handles id assignment and matching internally
response = robot._send_command("Robot/switchOn", "")
# response = CommonResponse(id=1, ty="Robot/switchOn", db=None, err=None)
```

#### CommonResponse

All TCP commands return `CommonResponse`:

```python
@dataclass
class CommonResponse:
    id: Union[int, str]   # Request ID
    ty: str               # Response type
    db: Optional[Any]     # Response data
    err: Optional[Any]    # Error info (None means success)

    @property
    def is_success(self) -> bool:
        return self.err is None
```

---

### Error Handling

SDK defines four exception types:

| Exception | Trigger |
|-----------|---------|
| `CodroidError` | Base exception; parameter validation failure, illegal operations |
| `CodroidCommandException` | Controller returned `err` field (protocol-level error) |
| `CodroidNetworkError` | TCP connection failure, communication interruption |
| `CodroidTimeoutError` | Operation timeout (connection, CRI wait, blocking motion) |

```python
from codroid import (
    CodroidError,
    CodroidCommandException,
    CodroidNetworkError,
    CodroidTimeoutError,
)

try:
    with CodroidClient(host="192.168.1.136") as robot:
        robot.ConnectRemoteAndSwitchOn()
except CodroidNetworkError:
    print("Cannot connect to controller")
except CodroidTimeoutError:
    print("Connection timed out")
except CodroidCommandException as e:
    print(f"Controller error: {e}")
except CodroidError as e:
    print(f"SDK error: {e}")
```

---

### Thread Safety

- `CriData` property returns the current cached CRI snapshot, readable from any thread.
- TCP methods (`GetDi`, `MovJ`, etc.) can be called from any thread, but concurrent calls on the same client instance are not supported.
- `CriRealtimeDispatcher`'s `SendCommand` / `SendTrajectory` are thread-safe (UDP is stateless).

---

### Publish / Subscribe

`CodroidClient` supports subscribing to controller push event topics:

```python
from codroid import CodroidClient, PublishTopics

def on_robot_status(notification):
    print(f"Received {notification.ty}: {notification.db}")

with CodroidClient(host="192.168.1.136") as robot:
    sub = robot.SubscribePublishTopic(PublishTopics.ROBOT_STATUS, on_robot_status)
    # ... run ...
    sub.dispose()  # Unsubscribe
```

Available topics in `PublishTopics`:
- `PROJECT_STATE` — Project state change
- `VAR_UPDATE` — Variable update
- `ROBOT_STATUS` — Robot status
- `ROBOT_POSTURE` — Robot posture
- `ROBOT_COORDINATE` — Robot coordinate
- `LOG` — Log
- `ERROR` — Error

<div style="page-break-after: always;"></div>

## CodroidSession / CodroidClient API Reference

`CodroidSession` (alias `CodroidControlInterface`) is the main session class encapsulating all TCP commands. `CodroidClient` inherits it and replaces the transport layer, adding publish/subscribe capabilities.

---

### Constructor

#### CodroidSession

```python
CodroidSession(
    host: str = "192.168.1.136",
    port: int = 9001,
    local_ip: str = "192.168.1.150",
    udp_port: int = 10086,
)
```

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `host` | `str` | `"192.168.1.136"` | Controller IP address |
| `port` | `int` | `9001` | TCP port |
| `local_ip` | `str` | `"192.168.1.150"` | Local IP (for CRI UDP push) |
| `udp_port` | `int` | `10086` | Local UDP listening port |

#### CodroidClient

```python
CodroidClient(
    host: str = "192.168.1.136",
    port: int = 9001,
    local_ip: str = "192.168.1.150",
    udp_port: int = 10086,
    timeout: float = 10.0,
)
```

Additional parameter:

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `timeout` | `float` | `10.0` | TCP request timeout (seconds) |

---

### Properties

#### CriData

```python
@property
def CriData(self) -> Optional[CriRealTimeData]
```

Latest CRI real-time data snapshot. Requires calling `StartListenUdp()` or `StartCriDataPush()` first.

```python
robot.StartListenUdp()
robot.WaitForCriData()
data = robot.CriData
print(f"Joint angles: {data.joint_position}")
print(f"TCP pose: {data.tcp_pose}")
print(f"Is moving: {data.status.is_moving}")
```

---

### Connection Management

#### Connect

```python
def Connect(self) -> CodroidSession
```

Establish TCP connection. Returns self for chaining. Called automatically with `with` statement.

#### Disconnect

```python
def Disconnect(self) -> None
```

Disconnect TCP and stop CRI receive. Called automatically with `with` statement.

---

### Convenience Connect

#### ConnectRemoteAndSwitchOn

```python
def ConnectRemoteAndSwitchOn(self) -> CommonResponse
```

Combined operation: `EnterRemoteModeViaAuto()` → `SwitchOn()`. Must `Connect()` first or be inside `with` block.

```python
with CodroidClient(host="192.168.1.136") as robot:
    robot.ConnectRemoteAndSwitchOn()
```

#### EnterRemoteModeViaAuto

```python
def EnterRemoteModeViaAuto(self) -> CommonResponse
```

Calls `ToAuto()` then `ToRemote()`.

#### EnterManualModeViaAuto

```python
def EnterManualModeViaAuto(self) -> CommonResponse
```

Calls `ToAuto()` then `ToManual()`.

---

### Mode Switching

#### SwitchOn / SwitchOff

```python
def SwitchOn(self) -> CommonResponse
def SwitchOff(self) -> CommonResponse
```

Enable / disable the robot.

#### ToRemote / ToManual / ToAuto

```python
def ToRemote(self) -> CommonResponse
def ToManual(self) -> CommonResponse
def ToAuto(self) -> CommonResponse
```

Switch to remote / manual / auto mode.

#### ToSimulation / ToActual

```python
def ToSimulation(self) -> CommonResponse
def ToActual(self) -> CommonResponse
```

Switch to simulation / actual mode.

#### StartDrag / StopDrag

```python
def StartDrag(self) -> CommonResponse
def StopDrag(self) -> CommonResponse
```

Enter / exit drag-and-teach mode. Only available in remote or manual mode.

#### ClearSystemError

```python
def ClearSystemError(self) -> CommonResponse
```

Clear system errors.

---

### Non-Blocking Motion Commands

#### MovJ

```python
def MovJ(
    self,
    target: Union[JointPoint, CartesianPoint, MovePoint],
    speed: float,
    acceleration: float,
    blend: Optional[float] = None,
    coor: Optional[Sequence[float]] = None,
    tool: Optional[Sequence[float]] = None,
) -> CommonResponse
```

Joint interpolation motion. Target can be `JointPoint` (sends jp) or `CartesianPoint` (sends cp+rj).

| Parameter | Type | Description |
|-----------|------|-------------|
| `target` | `JointPoint` / `CartesianPoint` | Motion target |
| `speed` | `float` | Speed |
| `acceleration` | `float` | Acceleration |
| `blend` | `float` | Blend radius, default 0 (exact arrival) |
| `coor` | `Sequence[float]` | User coordinate `[x,y,z,a,b,c]` |
| `tool` | `Sequence[float]` | Tool coordinate `[x,y,z,a,b,c]` |

```python
robot.MovJ(JointPoint.Degrees([0, 0, 90, 0, 90, 0]), speed=40, acceleration=100)
robot.MovJ(CartesianPoint.MmDeg([400, 200, 500, 180, 0, 90]), speed=40, acceleration=100)
```

#### MovL

```python
def MovL(
    self,
    target: Union[CartesianPoint, JointPoint, MovePoint],
    speed: float,
    acceleration: float,
    blend: Optional[float] = None,
    coor: Optional[Sequence[float]] = None,
    tool: Optional[Sequence[float]] = None,
) -> CommonResponse
```

Linear interpolation motion. Target can be `CartesianPoint` or `JointPoint`.

#### MovC

```python
def MovC(
    self,
    middle: CartesianPoint,
    target: CartesianPoint,
    speed: float,
    acceleration: float,
    blend: Optional[float] = None,
    coor: Optional[Sequence[float]] = None,
    tool: Optional[Sequence[float]] = None,
) -> CommonResponse
```

Circular arc motion. Both middle and target are `CartesianPoint`.

#### MovCircle

```python
def MovCircle(
    self,
    middle: CartesianPoint,
    target: CartesianPoint,
    circle_num: int,
    speed: float,
    acceleration: float,
    blend: Optional[float] = None,
    coor: Optional[Sequence[float]] = None,
    tool: Optional[Sequence[float]] = None,
) -> CommonResponse
```

Full circle motion. `circle_num` is the number of revolutions.

#### Move

```python
def Move(
    self,
    path: Union[MotionPath, List[MoveInstruction], List[Dict[str, Any]]],
) -> CommonResponse
```

Multi-segment path execution. `List[MoveInstruction]` is recommended.

```python
path = [
    MoveInstruction.MovJ(JointPoint.Degrees([0, 0, 90, 0, 90, 0]), speed=40, acc=100),
    MoveInstruction.MovL(CartesianPoint.MmDeg([400, 200, 500, 180, 0, 90]), speed=150, acc=500),
    MoveInstruction.MovL(JointPoint.Degrees([0, 0, 0, 0, 0, 0]), speed=150, acc=500),
]
robot.Move(path)
```

---

### Blocking Motion Commands

`*Sync` methods send the motion command then automatically poll CRI data until the robot stops. CRI data push must be started first.

> **2.1.10 behavior change:** Completion is determined solely by the CRI `InMotion` flag (was moving + consecutive `settled_samples` stable reads). Joint/TCP position vs target is **no longer checked**. `MotionWaitOptions` tolerance fields are deprecated.

#### MovJSync

```python
def MovJSync(
    self,
    target: Union[JointPoint, CartesianPoint],
    speed: float,
    acceleration: float,
    wait: Optional[MotionWaitOptions] = None,
    blend: Optional[float] = None,
    coor: Optional[Sequence[float]] = None,
    tool: Optional[Sequence[float]] = None,
) -> bool
```

Blocking joint motion. Returns `True` on reaching the target.

```python
robot.StartListenUdp()
robot.WaitForCriData()
robot.MovJSync(JointPoint.Degrees([0, 0, 90, 0, 90, 0]), speed=40, acceleration=100)
```

#### MovLSync

```python
def MovLSync(
    self,
    target: Union[CartesianPoint, JointPoint],
    speed: float,
    acceleration: float,
    wait: Optional[MotionWaitOptions] = None,
    blend: Optional[float] = None,
    coor: Optional[Sequence[float]] = None,
    tool: Optional[Sequence[float]] = None,
) -> bool
```

Blocking linear motion.

#### MovCSync

```python
def MovCSync(
    self,
    middle: CartesianPoint,
    target: CartesianPoint,
    speed: float,
    acceleration: float,
    wait: Optional[MotionWaitOptions] = None,
    blend: Optional[float] = None,
    coor: Optional[Sequence[float]] = None,
    tool: Optional[Sequence[float]] = None,
) -> bool
```

Blocking circular arc motion.

#### MovCircleSync

```python
def MovCircleSync(
    self,
    middle: CartesianPoint,
    target: CartesianPoint,
    circle_num: int,
    speed: float,
    acceleration: float,
    wait: Optional[MotionWaitOptions] = None,
    blend: Optional[float] = None,
    coor: Optional[Sequence[float]] = None,
    tool: Optional[Sequence[float]] = None,
) -> bool
```

Blocking full circle motion.

#### MoveSync

```python
def MoveSync(
    self,
    path: Union[MotionPath, List[MoveInstruction], List[Dict[str, Any]]],
    wait: Optional[MotionWaitOptions] = None,
) -> bool
```

Blocking path execution. Waits for CRI to confirm the last segment reached the target.

#### MotionWaitOptions

Controls blocking motion wait behavior.

> **2.1.10 change:** Completion is determined solely by the CRI `InMotion` flag. Tolerance fields are deprecated.

```python
@dataclass
class MotionWaitOptions:
    timeout: float = 60.0                              # Overall timeout (seconds)
    poll_interval: float = 0.05                        # Poll interval (seconds)
    cri_stale_timeout: float = 0.5                     # CRI data stale threshold (seconds)
    settled_samples: int = 3                           # Consecutive settled sample count
    use_tolerance: bool = False                        # Enable tolerance pre-check
    joint_tolerance_deg: float = 0.5                   # Joint tolerance (degrees)
    cartesian_position_tolerance_mm: float = 1.0       # Position tolerance (mm)
    cartesian_orientation_tolerance_deg: float = 1.0   # Orientation tolerance (degrees)
    motion_start_timeout: float = 1.0                  # Wait for InMotion to start (seconds)
```

```python
from codroid import MotionWaitOptions

# Default options
opts = MotionWaitOptions(timeout=30.0)
robot.MovJSync(JointPoint.Degrees([0, 0, 90, 0, 90, 0]),
               speed=40, acceleration=100, wait=opts)

# Enable tolerance pre-check (returns immediately if target is within tolerance)
opts = MotionWaitOptions(use_tolerance=True, joint_tolerance_deg=0.5)
robot.MovJSync(target, speed=50, acceleration=500, wait=opts)
```

---

### Motion Control

#### PauseRobotMotion / ResumeRobotMotion

```python
def PauseRobotMotion(self) -> CommonResponse
def ResumeRobotMotion(self) -> CommonResponse
```

Pause / resume current motion.

#### StopRobotMove

```python
def StopRobotMove(self, time_ms: int = 0, force: bool = False) -> CommonResponse
```

Stop current motion. Since firmware 2.4.2.11 the command is `Robot/stop`
(formerly `Robot/stopMove`) and accepts a stop/deceleration time via `time`.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `time_ms` | `int` | `0` | Stop/deceleration time in ms, sent as `db.time`; `0` stops immediately |
| `force` | `bool` | `False` | Skip the local swallow logic and always send `Robot/stop` |

**Blocking behavior:** after sending, the method blocks for `time_ms + 255` ms
(255 ms covers communication and controller processing), ensuring the robot is fully
stopped when it returns; the next motion command can be issued immediately.

**Motion-state guard:** `Robot/stop` is only sent when there is motion to stop:

- Current motion is paused (motion error / `PauseRobotMotion` / collision or alarm):
  stop is sent to clear the paused trajectory;
- Jog is active: mapped to `StopJog` (`Robot/stop` corrupts later trajectories);
- Motion just issued (start grace) or CRI confirms `InMotion`: normal stop behavior is preserved;
- Otherwise (idle / no CRI confirmation / jog just stopped): the call is swallowed locally.

Before a new motion (`Move` / `MovJ` / `MovL` / `MovC` / `MovCircle` / `MoveTo` / `StartJog`),
the SDK checks for a paused motion first: if present it stops internally and waits for the
robot to settle before sending the new motion. No extra stop is sent in normal operation.

```python
robot.StopRobotMove(time_ms=200)   # blocks for about 455 ms
robot.MovJSync(target, speed=50, acceleration=500)
robot.StopRobotMove(force=True)    # force-stop an executing motion
```

**Returns:** N/A

**Raises:** `CodroidError` (on firmware older than 2.4.2.11 the command is still
`Robot/stopMove`; the SDK no longer falls back automatically)

---

### MoveTo Commands

#### MoveTo

```python
def MoveTo(
    self,
    move_type: MoveToType,
    target: Optional[MoveToTarget] = None,
) -> CommonResponse
```

Move to a preset position. `MoveToType` enum values:

| Value | Description |
|-------|-------------|
| `STOP` (-1) | Stop MoveTo |
| `HOME` (0) | Home position |
| `SAFE` (1) | Safe position |
| `CANDLE` (2) | Candle position |
| `PACK` (3) | Pack position |
| `JOINT` (4) | Joint planned to target |
| `LINEAR` (5) | Linear planned to target |
| `RESUME` (6) | Program resume point |

```python
from codroid import MoveToType

robot.MoveTo(MoveToType.HOME)  # Go to Home
robot.MoveTo(MoveToType.SAFE)  # Go to Safe
```

Must call `MoveToHeartbeat()` every 0.5s during MoveTo motion.

#### MoveToHeartbeat

```python
def MoveToHeartbeat(self) -> CommonResponse
```

MoveTo heartbeat. Must be called every 0.5s during MoveTo motion.

#### StopMoveTo

```python
def StopMoveTo(self) -> CommonResponse
```

Stop current MoveTo motion.

---

### Jog Commands

#### StartJog

```python
def StartJog(
    self,
    mode: JogMode,
    index: int,
    speed: float,
    coor_type: JogCoorType = JogCoorType.USER,
    coor_id: int = 1,
) -> CommonResponse
```

Start jogging.

| Parameter | Type | Description |
|-----------|------|-------------|
| `mode` | `JogMode` | `JOINT`(1) joint jog / `LINEAR`(2) linear jog |
| `index` | `int` | Joint number (1-6) or linear axis (1-6 for xyzabc) |
| `speed` | `float` | Speed (-1.0 ~ 1.0) |
| `coor_type` | `JogCoorType` | `USER`(0) / `TOOL`(1) |
| `coor_id` | `int` | User coordinate ID |

```python
from codroid import JogMode

robot.StartJog(JogMode.JOINT, index=1, speed=0.5)  # Joint 1 positive jog
```

#### StopJog

```python
def StopJog(self) -> CommonResponse
```

Stop jogging.

#### JogHeartbeat

```python
def JogHeartbeat(self) -> CommonResponse
```

Jog heartbeat. Must be called every 0.5s during jogging.

---

### Speed Rate

#### SetManualMoveRate / SetAutoMoveRate

```python
def SetManualMoveRate(self, rate: int) -> CommonResponse
def SetAutoMoveRate(self, rate: int) -> CommonResponse
```

Set manual / auto move rate. `rate` range 1~100.

---

### CRI Data Push

#### StartListenUdp

```python
def StartListenUdp(self) -> None
```

One-click CRI data receive setup: stop old push → start local UDP listener → notify controller to start push.

```python
robot.StartListenUdp()
robot.WaitForCriData()
data = robot.CriData
```

#### WaitForCriData

```python
def WaitForCriData(self, timeout: float = 5.0) -> CriRealTimeData
```

Wait for the first CRI data packet. Throws `CodroidTimeoutError` on timeout.

#### StartCriDataPush

```python
def StartCriDataPush(
    self,
    ip: str,
    port: int,
    duration: int = 100,
    high_percision: bool = True,
    mask: int = 0xFFFF,
) -> CommonResponse
```

Manually start CRI UDP push. `port` range 10000–65534. `duration` is push period (ms).

#### StopCriDataPush

```python
def StopCriDataPush(self, ip: Optional[str] = None, port: Optional[int] = None) -> CommonResponse
```

Stop CRI push.

#### StartCriControl

```python
def StartCriControl(
    self,
    filter_type: CriFilterType = CriFilterType.NONE,
    duration: int = 1,
    start_buffer: int = 3,
) -> CommonResponse
```

Start CRI real-time control mode. `duration` is command interval (ms, 1–16, must divide 1000).

#### StopCriControl

```python
def StopCriControl(self) -> CommonResponse
```

Stop CRI real-time control.

---

### IO Operations

#### GetDi / GetDo / GetAi / GetAo

```python
def GetDi(self, port: int) -> int       # Digital input, port 0~15, returns 0 or 1
def GetDo(self, port: int) -> int       # Digital output, port 0~15, returns 0 or 1
def GetAi(self, port: int) -> float     # Analog input, port 0~3
def GetAo(self, port: int) -> float     # Analog output, port 0~3
```

```python
di0 = robot.GetDi(0)
do5 = robot.GetDo(5)
ai0 = robot.GetAi(0)
```

#### SetDo / SetAo

```python
def SetDo(self, port: int, value: int) -> CommonResponse     # value: 0 or 1
def SetAo(self, port: int, value: float) -> CommonResponse
```

```python
robot.SetDo(10, 1)
robot.SetAo(0, 3.14)
```

#### GetIoValues

```python
def GetIoValues(self, io_requests: List[Dict[str, Any]]) -> CommonResponse
```

Batch read IO. `io_requests` format: `[{"type": "DI", "port": 0}, ...]`.

---

### Register Operations

#### GetRegisterValue / GetRegisterValues

```python
def GetRegisterValue(self, address: int) -> Any
def GetRegisterValues(self, addresses: List[int]) -> CommonResponse
```

```python
val = robot.GetRegisterValue(0)
vals = robot.GetRegisterValues([0, 1, 2])
```

#### SetRegisterValue

```python
def SetRegisterValue(self, address: int, value: Any) -> CommonResponse
```

```python
robot.SetRegisterValue(0, 42)
```

#### SetExtendArrayType / RemoveExtendArray

```python
def SetExtendArrayType(self, index: int, data_type: ExtendArrayType) -> CommonResponse
def RemoveExtendArray(self, index: int) -> CommonResponse
```

Set / remove extended array data type. `index` range 0~999.

---

### Robot Settings

#### GetRobotParameters

```python
def GetRobotParameters(self) -> RobotParameters
```

Get settings interface parameter snapshot. Returns `RobotParameters` containing tool frame table, payload frame table, coordinate frame table, and default IDs.

```python
params = robot.GetRobotParameters()
print(f"Default tool: {params.default_tool_id}")
print(f"Default payload: {params.default_payload_id}")
for frame in params.tool:
    print(f"  Tool[{frame.id}]: x={frame.x}, y={frame.y}, z={frame.z}")
```

#### SetToolFrame / SaveToolFrames

```python
def SetToolFrame(self, frame_id: int, frame) -> CommonResponse
def SaveToolFrames(self, frames) -> CommonResponse
```

`SetToolFrame` modifies a single tool frame (read-modify-write, `frame_id` 1~15 only). `SaveToolFrames` replaces the full table (16 items, id=0 must be all zeros).

```python
from codroid import RobotFrame

robot.SetToolFrame(1, RobotFrame(id=1, x=100, y=0, z=50, a=0, b=0, c=0))
```

#### SetPayloadFrame / SavePayloadFrames

```python
def SetPayloadFrame(self, frame_id: int, frame) -> CommonResponse
def SavePayloadFrames(self, frames) -> CommonResponse
```

`SetPayloadFrame` modifies a single payload frame (`frame_id` 1~15 only). `SavePayloadFrames` replaces the full table.

```python
from codroid import RobotPayloadFrame

robot.SetPayloadFrame(1, RobotPayloadFrame(id=1, m=2.5, mx=0, my=0, mz=50))
```

#### SetUserCoordinateFrame / SaveUserCoordinateFrames

```python
def SetUserCoordinateFrame(self, frame_id: int, frame) -> CommonResponse
def SaveUserCoordinateFrames(self, frames) -> CommonResponse
```

Modify single / replace full user coordinate frame table.

#### SetDefaultToolId / SetDefaultPayloadId / SetDefaultUserCoordinateId

```python
def SetDefaultToolId(self, tool_id: int) -> CommonResponse
def SetDefaultPayloadId(self, payload_id: int) -> CommonResponse
def SetDefaultUserCoordinateId(self, coordinate_id: int) -> CommonResponse
```

Set default tool / payload / user coordinate ID. Range 0~15.

#### SetCollisionSensitivity

```python
def SetCollisionSensitivity(self, sensitivity: int) -> CommonResponse
```

Set collision detection sensitivity. Range 0~100. Firmware 2.3.2.10+ only.

#### SetPayload

```python
def SetPayload(self, payload_id: int) -> CommonResponse
```

Set current payload ID. Firmware 2.3.2.10+ only.

---

### Project & Script

#### RunScript

```python
def RunScript(
    self,
    main_script: str,
    sub_threads: Optional[Dict[str, str]] = None,
    sub_programs: Optional[Dict[str, str]] = None,
    interrupts: Optional[Dict[str, str]] = None,
    vars: Optional[Dict[str, Any]] = None,
) -> CommonResponse
```

Run Lua script.

```python
robot.RunScript('print("hello")', vars={"speed": 100})
```

#### Run / RunByIndex / RunStep

```python
def Run(self, project_id: str) -> CommonResponse
def RunByIndex(self, index: int) -> CommonResponse
def RunStep(self, project_id: str) -> CommonResponse
```

Run / single-step a project.

#### PauseProject / ResumeProject / StopProject

```python
def PauseProject(self) -> CommonResponse
def ResumeProject(self) -> CommonResponse
def StopProject(self) -> CommonResponse
```

Pause / resume / stop a project.

#### EnterRemoteScriptMode

```python
def EnterRemoteScriptMode(self) -> CommonResponse
```

Enter remote script mode.

#### SetStartLine / ClearStartLine

```python
def SetStartLine(self, line: int) -> CommonResponse
def ClearStartLine(self) -> CommonResponse
```

Set / clear start line.

---

### RS485 Communication

#### Rs485Init

```python
def Rs485Init(
    self,
    baudrate: Union[RS485BaudRate, int],
    stop_bit: RS485StopBits = RS485StopBits.ONE,
    parity: RS485Parity = RS485Parity.NONE,
) -> CommonResponse
```

Initialize end-effector RS485.

```python
from codroid import RS485BaudRate

robot.Rs485Init(RS485BaudRate.B115200)
```

#### Rs485Flush

```python
def Rs485Flush(self) -> CommonResponse
```

Flush RS485 read buffer.

#### Rs485Read

```python
def Rs485Read(self, length: int) -> CommonResponse
```

Read end-effector RS485 data (`RS485Flange/read`). `length` is 1–250 bytes.
`db` is a byte array; an empty array means the read failed.

#### Rs485Write

```python
def Rs485Write(self, data: Union[List[int], bytes]) -> CommonResponse
```

Write end-effector RS485 data (`RS485Flange/write`). Each element is a byte value 0–255.

---

### Kinematics

#### AposToCpos

```python
def AposToCpos(
    self,
    jp: Sequence[float],
    coor: Optional[Sequence[float]] = None,
    tool: Optional[Sequence[float]] = None,
    ep: Sequence[float] = [],
) -> CommonResponse
```

Forward kinematics (joint → Cartesian). `jp` is 6 joint angles (degrees).

#### CposToApos

```python
def CposToApos(
    self,
    cp: Sequence[float],
    rj: Optional[Sequence[float]] = None,
    ep: Sequence[float] = [],
) -> CommonResponse
```

Inverse kinematics (Cartesian → joint). `cp` is `[x,y,z,a,b,c]`, `rj` is reference joint angles (default `[20,20,20,20,20,20]`).

#### CalculateRelativePose

```python
def CalculateRelativePose(
    self,
    pos: Sequence[float],
    offset: Sequence[float],
    coor_type: CoordinateType = CoordinateType.TOOL,
    pos_coor: Optional[Sequence[float]] = None,
    coor: Optional[Sequence[float]] = None,
) -> CommonResponse
```

Cartesian coordinate offset calculation.

---

### Publish / Subscribe (CodroidClient only)

#### SubscribePublishTopic

```python
def SubscribePublishTopic(
    self,
    topic_ty: str,
    handler: Callable[[PublishNotification], None],
    tc_milliseconds: int = 100,
) -> PublishTopicSubscription
```

Subscribe to controller push topic. Returns `PublishTopicSubscription`, call `.dispose()` to unsubscribe.

```python
from codroid import CodroidClient, PublishTopics

def on_status(notification):
    print(f"{notification.ty}: {notification.db}")

with CodroidClient(host="192.168.1.136") as robot:
    sub = robot.SubscribePublishTopic(PublishTopics.ROBOT_STATUS, on_status)
    # ... run ...
    sub.dispose()
```

---

### Debug

```python
robot.debug = True  # Print sent/received raw JSON
```

<div style="page-break-after: always;"></div>

## Motion API Reference

### Motion Target Types

#### JointPoint

```python
@dataclass
class JointPoint:
    jp: List[float]  # 6 joint angles (degrees)
```

Joint target. Used at the business layer to declare "this is a 6-axis joint angle", avoiding confusion with TCP pose.

##### Factory Method

```python
JointPoint.Degrees(joints_deg: Sequence[float]) -> JointPoint
```

Construct from six joint angles (degrees).

```python
jp = JointPoint.Degrees([0, 0, 90, 0, 90, 0])
```

---

#### CartesianPoint

```python
@dataclass
class CartesianPoint:
    cp: List[float]                    # TCP pose [x,y,z,rx,ry,rz] (mm + degrees)
    rj: Optional[List[float]] = None   # IK reference joint angles (degrees)
```

Cartesian target. `cp` is required; `rj` is optional (defaults to controller default reference joints when packing).

##### Factory Methods

```python
CartesianPoint.MmDeg(pose_mm_deg: Sequence[float]) -> CartesianPoint
```

TCP pose `[x,y,z,rx,ry,rz]` (mm + degrees), no reference joints.

```python
CartesianPoint.MmDegWithRef(
    pose_mm_deg: Sequence[float],
    ref_joints_deg: Sequence[float],
) -> CartesianPoint
```

TCP pose + IK reference joints (degrees). Recommended when using movJ/movL to TCP and caring about orientation solution.

```python
cp = CartesianPoint.MmDeg([400, 200, 500, 180, 0, 90])
cp_with_ref = CartesianPoint.MmDegWithRef(
    [400, 200, 500, 180, 0, 90],
    [0, 0, 90, 0, 90, 0],
)
```

---

#### MovePoint

```python
@dataclass
class MovePoint:
    jp: Optional[Sequence[float]] = None
    cp: Optional[Sequence[float]] = None
    rj: Optional[Sequence[float]] = None
    ep: Optional[Sequence[float]] = None
```

General motion point definition. Usually not used directly; constructed via `JointPoint` / `CartesianPoint`.

##### Factory Methods

```python
MovePoint.FromJoint(joint: JointPoint) -> MovePoint
MovePoint.FromCartesian(cart: CartesianPoint) -> MovePoint
```

---

### Motion Instructions

#### MoveInstruction

```python
@dataclass
class MoveInstruction:
    motion_type: MotionType
    target: MovePoint
    speed: float
    acc: float
    blend: Optional[float] = None
    relative_blend: Optional[float] = None
    middle: Optional[MovePoint] = None
    circle_num: Optional[int] = None
    coor: Optional[Sequence[float]] = None
    tool: Optional[Sequence[float]] = None
```

Single-segment `Robot/move` instruction. Use class methods to construct; do not manually write `type` + bare `MovePoint`.

##### Factory Methods

###### MoveInstruction.MovJ

```python
MoveInstruction.MovJ(
    target: Union[JointPoint, CartesianPoint],
    speed: float,
    acc: float,
    blend: Optional[float] = None,
    relative_blend: Optional[float] = None,
    coor: Optional[Sequence[float]] = None,
    tool: Optional[Sequence[float]] = None,
) -> MoveInstruction
```

Joint motion movJ. Target can be joint or TCP.

###### MoveInstruction.MovL

```python
MoveInstruction.MovL(
    target: Union[CartesianPoint, JointPoint],
    speed: float,
    acc: float,
    blend: Optional[float] = None,
    relative_blend: Optional[float] = None,
    coor: Optional[Sequence[float]] = None,
    tool: Optional[Sequence[float]] = None,
) -> MoveInstruction
```

Linear motion movL. Target can be TCP or joint.

###### MoveInstruction.MovC

```python
MoveInstruction.MovC(
    middle: CartesianPoint,
    target: CartesianPoint,
    speed: float,
    acc: float,
    blend: Optional[float] = None,
    relative_blend: Optional[float] = None,
    coor: Optional[Sequence[float]] = None,
    tool: Optional[Sequence[float]] = None,
) -> MoveInstruction
```

Circular arc motion movC. Both middle and target are TCP.

###### MoveInstruction.MovCircle

```python
MoveInstruction.MovCircle(
    middle: CartesianPoint,
    target: CartesianPoint,
    circle_num: int,
    speed: float,
    acc: float,
    blend: Optional[float] = None,
    relative_blend: Optional[float] = None,
    coor: Optional[Sequence[float]] = None,
    tool: Optional[Sequence[float]] = None,
) -> MoveInstruction
```

Full circle motion movCircle.

---

#### MotionType

```python
class MotionType(str, Enum):
    MOVJ = "movJ"
    MOVL = "movL"
    MOVC = "movC"
    MOVCIRCLE = "movCircle"
```

---

### MoveTo Targets

#### MoveToTarget

```python
@dataclass
class MoveToTarget:
    cp: Optional[Sequence[float]] = None
    jp: Optional[Sequence[float]] = None
    ep: Sequence[float] = field(default_factory=list)
```

MoveTo-specific target structure.

##### Factory Methods

```python
MoveToTarget.Joint(joint: JointPoint) -> MoveToTarget
MoveToTarget.Cartesian(cart: CartesianPoint) -> MoveToTarget
```

#### MoveToType

```python
class MoveToType(IntEnum):
    STOP = -1      # Stop MoveTo
    HOME = 0       # Home position
    SAFE = 1       # Safe position
    CANDLE = 2     # Candle position
    PACK = 3       # Pack position
    JOINT = 4      # Joint planned
    LINEAR = 5     # Linear planned
    RESUME = 6     # Program resume point
```

---

### Jog Parameters

#### JogMode

```python
class JogMode(IntEnum):
    JOINT = 1    # Joint jog
    LINEAR = 2   # Linear jog
```

#### JogCoorType

```python
class JogCoorType(IntEnum):
    USER = 0     # User coordinate
    TOOL = 1     # Tool coordinate
```

---

### MotionPath (Legacy API)

```python
class MotionPath:
    def add(self, instruction: MoveInstruction) -> MotionPath
    def MovJ(self, target, speed, acc, blend=None) -> MotionPath
    def MovL(self, target, speed, acc, blend=None) -> MotionPath
    def MovC(self, target, middle, speed, acc, blend=None) -> MotionPath
    def clear(self) -> None
    def get_commands(self) -> List[Dict[str, Any]]
```

Motion path builder. New code should prefer `List[MoveInstruction]` + `Move()`.

---

### Complete Multi-Segment Path Example

```python
from codroid import (
    CodroidClient,
    JointPoint,
    CartesianPoint,
    MoveInstruction,
    MotionWaitOptions,
    InitConsoleUtf8,
)

InitConsoleUtf8()

with CodroidClient(host="192.168.8.136") as robot:
    robot.ConnectRemoteAndSwitchOn()

    # Four-combination path
    path = [
        MoveInstruction.MovJ(JointPoint.Degrees([0, 0, 90, 0, 90, 0]),
                             speed=40, acc=100),
        MoveInstruction.MovJ(CartesianPoint.MmDeg([400, 200, 500, 180, 0, 90]),
                             speed=40, acc=100),
        MoveInstruction.MovL(CartesianPoint.MmDeg([400, -200, 500, 180, 0, 90]),
                             speed=150, acc=500),
        MoveInstruction.MovL(JointPoint.Degrees([0, 0, 0, 0, 0, 0]),
                             speed=150, acc=500),
    ]
    robot.Move(path)

    # Blocking path execution
    robot.StartListenUdp()
    robot.WaitForCriData()
    robot.MoveSync(path, wait=MotionWaitOptions(timeout=120.0))
```

---

### Motion Parameter Notes

#### speed / acceleration

- `speed`: Speed value. Exact unit depends on motion type and controller configuration.
- `acceleration`: Acceleration value.

#### blend

Blend radius. Default `0.0` (exact arrival at target). When set to a value > 0, the robot smoothly transitions near the target without stopping.

#### coor / tool

Optional user coordinate and tool coordinate, format `[x, y, z, a, b, c]` (mm + degrees).

<div style="page-break-after: always;"></div>

## Data Types & Enums

### Communication Models

#### CommonResponse

```python
@dataclass
class CommonResponse:
    id: Union[int, str]
    ty: str
    db: Optional[Any] = None
    err: Optional[Any] = None

    @property
    def is_success(self) -> bool:
        return self.err is None
```

TCP JSON common response. All TCP commands return this type.

| Field | Type | Description |
|-------|------|-------------|
| `id` | `int / str` | Request ID |
| `ty` | `str` | Response type |
| `db` | `Any` | Response data |
| `err` | `Any` | Error info (`None` means success) |

Legacy alias: `CodroidResponse = CommonResponse`

---

#### CodroidRequest

```python
@dataclass
class CodroidRequest:
    id: Union[int, str]
    ty: str
    db: Optional[Any] = None
```

SDK internal request structure.

---

### CRI Real-time Data

#### CriRealTimeData

```python
@dataclass
class CriRealTimeData:
    timestamp: int = 0
    status: CriStatus = field(default_factory=CriStatus)
    joint_pos: List[float] = field(default_factory=list)
    joint_vel: List[float] = field(default_factory=list)
    cartesian_pos: List[float] = field(default_factory=list)
    cartesian_vel: List[float] = field(default_factory=list)
    tcp_speed: float = 0.0
    joint_torque: List[float] = field(default_factory=list)
    external_torque: List[float] = field(default_factory=list)
    extra_axis_pos: List[float] = field(default_factory=list)
```

CRI parsed real-time data. All values converted to mm + degrees.

| Field | Property Alias | Type | Unit | Description |
|-------|---------------|------|------|-------------|
| `timestamp` | `timestamp_ms` | `int` | ms | Timestamp |
| `status` | — | `CriStatus` | — | Status bits |
| `joint_pos` | `joint_position` | `List[float]` | deg | 6 joint angles |
| `joint_vel` | `joint_velocity` | `List[float]` | deg/s | 6 joint velocities |
| `cartesian_pos` | `tcp_pose` | `List[float]` | mm, deg | TCP pose [x,y,z,rx,ry,rz] |
| `cartesian_vel` | `tcp_velocity` | `List[float]` | mm/s, deg/s | TCP velocity |
| `tcp_speed` | `tcp_linear_velocity` | `float` | mm/s | TCP linear speed |
| `joint_torque` | `joint_output_torque` | `List[float]` | Nm | Joint output torque |
| `external_torque` | `joint_external_force` | `List[float]` | Nm | External torque |
| `extra_axis_pos` | `external_axis_position` | `List[float]` | — | External axis position |

Legacy alias: `CRIData = CriRealTimeData`

---

#### CriStatus

```python
@dataclass
class CriStatus:
    status1_raw: int = 0
    status2_raw: int = 0
    project_running: bool = False
    project_stopped: bool = False
    project_paused: bool = False
    is_enabling: bool = False
    is_disabled: bool = False
    is_manual: bool = False
    is_dragging: bool = False
    is_moving: bool = False
    collision_stop: bool = False
    is_at_safe_pos: bool = False
    has_alarm: bool = False
    is_simulation: bool = False
    is_emergency_stop: bool = False
    is_rescue: bool = False
    is_auto: bool = False
    is_remote: bool = False
    rt_control_mode: bool = False
    error_code: int = 0
```

CRI status bit parsing.

| Field | Description |
|-------|-------------|
| `project_running` | Project running |
| `project_stopped` | Project stopped |
| `project_paused` | Project paused |
| `is_enabling` | Enabled |
| `is_disabled` | Disabled |
| `is_manual` | Manual mode |
| `is_dragging` | Drag mode |
| `is_moving` | Moving |
| `collision_stop` | Collision stopped |
| `is_at_safe_pos` | At safe position |
| `has_alarm` | Has alarm |
| `is_simulation` | Simulation mode |
| `is_emergency_stop` | Emergency stop pressed |
| `is_rescue` | Rescue mode |
| `is_auto` | Auto mode |
| `is_remote` | Remote mode |
| `rt_control_mode` | Real-time control mode |
| `error_code` | Error code (high 8 bits) |

Legacy alias: `CRIStatus = CriStatus`

---

### Robot Settings

#### RobotFrame

```python
@dataclass
class RobotFrame:
    id: int
    x: float = 0.0
    y: float = 0.0
    z: float = 0.0
    a: float = 0.0
    b: float = 0.0
    c: float = 0.0
```

Tool / user coordinate single frame.

| Field | Type | Description |
|-------|------|-------------|
| `id` | `int` | Slot ID (0~15, 0 is reserved) |
| `x, y, z` | `float` | Position (mm) |
| `a, b, c` | `float` | Orientation (degrees) |

```python
frame = RobotFrame(id=1, x=100, y=0, z=50, a=0, b=0, c=0)
```

---

#### RobotPayloadFrame

```python
@dataclass
class RobotPayloadFrame:
    id: int
    m: float = 0.0
    mx: float = 0.0
    my: float = 0.0
    mz: float = 0.0
```

Payload coordinate single frame.

| Field | Type | Description |
|-------|------|-------------|
| `id` | `int` | Slot ID (0~15, 0 is reserved) |
| `m` | `float` | Mass (kg) |
| `mx, my, mz` | `float` | Center of mass (mm) |

```python
payload = RobotPayloadFrame(id=1, m=2.5, mx=0, my=0, mz=50)
```

---

#### RobotParameters

```python
@dataclass
class RobotParameters:
    default_tool_id: int = 0
    default_payload_id: int = 0
    default_coordinate_id: int = 0
    max_payload: float = 0.0
    tool: List[RobotFrame] = field(default_factory=list)
    payload: List[RobotPayloadFrame] = field(default_factory=list)
    coordinate: List[RobotFrame] = field(default_factory=list)
```

Settings interface parameter snapshot returned by `GetRobotParameters()`.

| Field | Type | Description |
|-------|------|-------------|
| `default_tool_id` | `int` | Default tool frame ID |
| `default_payload_id` | `int` | Default payload ID |
| `default_coordinate_id` | `int` | Default user coordinate ID |
| `max_payload` | `float` | Max payload (kg) |
| `tool` | `List[RobotFrame]` | Tool frame table (16 items) |
| `payload` | `List[RobotPayloadFrame]` | Payload frame table (16 items) |
| `coordinate` | `List[RobotFrame]` | User coordinate frame table (16 items) |

---

### Global Variables

#### GlobalVariable

```python
@dataclass
class GlobalVariable:
    value: Any
    note: Optional[str] = None
```

Global variable data model.

| Field | Type | Description |
|-------|------|-------------|
| `value` | `Any` | Variable value (supports int, float, str, list, dict) |
| `note` | `str` | Variable note |

```python
var = GlobalVariable(value=42, note="counter")
robot.SaveGlobalVar("counter", var)
```

---

### Enum Types

#### CoordinateType

```python
class CoordinateType(str, Enum):
    USER = "user"
    TOOL = "tool"
```

Coordinate system type.

#### IOType

```python
class IOType(str, Enum):
    DI = "DI"   # Digital Input
    DO = "DO"   # Digital Output
    AI = "AI"   # Analog Input
    AO = "AO"   # Analog Output
```

#### ExtendArrayType

```python
class ExtendArrayType(str, Enum):
    BOOL = "Bool"
    UINT8 = "UInt8"
    INT8 = "Int8"
    UINT16 = "UInt16"
    INT16 = "Int16"
    UINT32 = "UInt32"
    INT32 = "Int32"
    FLOAT32 = "Float32"
```

Extended array data type.

#### RS485BaudRate

```python
class RS485BaudRate(IntEnum):
    B110 = 110
    B300 = 300
    B600 = 600
    B1200 = 1200
    B2400 = 2400
    B4800 = 4800
    B9600 = 9600
    B14400 = 14400
    B19200 = 19200
    B38400 = 38400
    B56000 = 56000
    B57600 = 57600
    B115200 = 115200
    B128000 = 128000
    B230400 = 230400
    B460800 = 460800
    B921600 = 921600
    B1000000 = 1000000
    B2000000 = 2000000
```

#### RS485StopBits

```python
class RS485StopBits(IntEnum):
    ONE = 1
    TWO = 2
```

#### RS485Parity

```python
class RS485Parity(IntEnum):
    NONE = 0
    ODD = 1
    EVEN = 2
```

#### CriMask

```python
class CriMask(IntFlag):
    TIMESTAMP = 1 << 0
    STATUS_1 = 1 << 1
    STATUS_2 = 1 << 2
    JOINT_POS = 1 << 8
    JOINT_VEL = 1 << 9
    CARTESIAN_POS = 1 << 10
    CARTESIAN_VEL = 1 << 11
    TCP_SPEED = 1 << 12
    JOINT_TORQUE = 1 << 13
    EXTERNAL_TORQUE = 1 << 14
    EXTRA_AXIS_POS = 1 << 15
```

CRI push bitmask.

Legacy alias: `CRIMask = CriMask`

#### CriFilterType

```python
class CriFilterType(IntEnum):
    NONE = 0
    AVERAGE = 1
    LOW_PASS = 2
    ELLIPTIC = 3
```

CRI real-time control filter type.

Legacy alias: `CRIFilterType = CriFilterType`

---

### Exceptions

#### CodroidError

```python
class CodroidError(Exception):
    pass
```

Base exception. Parameter validation failure, illegal operations, etc.

#### CodroidCommandException

```python
class CodroidCommandException(CodroidError):
    pass
```

Controller returned `err` field.

#### CodroidNetworkError

```python
class CodroidNetworkError(CodroidError):
    pass
```

TCP connection or communication failure.

#### CodroidTimeoutError

```python
class CodroidTimeoutError(CodroidError):
    pass
```

Operation timeout.

<div style="page-break-after: always;"></div>

## CRI Real-time Data & Control API Reference

### CriRealtimePacketParser

```python
class CriRealtimePacketParser:
    @staticmethod
    def parse(data: bytes) -> Optional[CriRealTimeData]
```

Parse 308-byte CRI UDP packets into `CriRealTimeData` (mm + degrees). Returns `None` for non-308-byte packets.

Automatic wire-layer unit conversion:
- Joint angles: rad → deg
- TCP position: m → mm
- TCP orientation: rad → deg
- Velocity: m/s → mm/s, rad/s → deg/s

```python
from codroid import CriRealtimePacketParser

data = CriRealtimePacketParser.parse(raw_bytes)
if data is not None:
    print(f"Joint angles: {data.joint_position}")
    print(f"TCP pose: {data.tcp_pose}")
    print(f"Is moving: {data.status.is_moving}")
```

---

### CriStreamHandler

```python
class CriStreamHandler:
    def __init__(
        self,
        high_precision: bool = True,
        mask: int = 0xFFFF,
        joint_count: int = 6,
        extra_axis_count: int = 0,
    )
```

Variable mask/precision CRI UDP packet parser. Supports flexible bitmask and precision configuration.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `high_precision` | `bool` | `True` | Double (Float64) / Single (Float32) precision |
| `mask` | `int` | `0xFFFF` | Bitmask controlling which fields to parse |
| `joint_count` | `int` | `6` | Number of joints |
| `extra_axis_count` | `int` | `0` | Number of extra axes |

#### bind

```python
def bind(self, port: int) -> None
```

Bind UDP port.

#### parse_packet

```python
def parse_packet(self, data: bytes) -> CriRealTimeData
```

Parse a single CRI data packet.

```python
from codroid import CriStreamHandler

handler = CriStreamHandler(high_precision=True, mask=0xFFFF, joint_count=6)
handler.bind(10086)

try:
    while True:
        data, addr = handler._sock.recvfrom(2048)
        parsed = handler.parse_packet(data)
        print(f"Joint angles: {parsed.joint_position}")
finally:
    handler._sock.close()
```

---

### CriRealtimeDispatcher

```python
class CriRealtimeDispatcher:
    def __init__(
        self,
        controller_ip: str,
        controller_udp_port: int = 9030,
        convert_to_si: bool = True,
    )
```

UDP real-time command dispatcher. Sends 64-byte control commands to the controller.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `controller_ip` | `str` | — | Controller IP |
| `controller_udp_port` | `int` | `9030` | Controller UDP port |
| `convert_to_si` | `bool` | `True` | Auto-convert mm/deg to m/rad |

Supports `with` statement.

#### SendCommand

```python
def SendCommand(self, position6: Sequence[float], space: TrajectorySpace) -> None
```

Send a single real-time control frame.

| Parameter | Type | Description |
|-----------|------|-------------|
| `position6` | `Sequence[float]` | 6 position values (mm+deg or deg) |
| `space` | `TrajectorySpace` | `JOINT` or `CARTESIAN` |

#### SendTrajectory

```python
def SendTrajectory(
    self,
    trajectory: Iterable[TrajectoryPoint],
    space: TrajectorySpace,
    period_ms: int,
) -> None
```

Send a complete trajectory. Sends frame by frame at `period_ms` intervals.

```python
from codroid import CriRealtimeDispatcher, TrajectorySpace

with CriRealtimeDispatcher("192.168.1.136") as dispatcher:
    dispatcher.SendCommand([0, 0, 90, 0, 90, 0], TrajectorySpace.JOINT)
```

---

### TrajectoryGenerator

```python
class TrajectoryGenerator:
    @staticmethod
    def generate(
        start: Sequence[float],
        target: Sequence[float],
        request: TrajectoryRequest,
    ) -> List[TrajectoryPoint]

    @staticmethod
    def generate_multi_segment(
        waypoints: Sequence[Sequence[float]],
        request: TrajectoryRequest,
    ) -> List[TrajectoryPoint]
```

Offline trajectory generation.

#### generate

Single-segment trajectory generation. Both `start` and `target` are 6-element arrays.

#### generate_multi_segment

Multi-segment trajectory generation. `waypoints` must contain at least 2 waypoints.

```python
from codroid import (
    TrajectoryGenerator,
    TrajectoryRequest,
    TrajectorySpace,
    TrajectoryProfile,
)

request = TrajectoryRequest(
    space=TrajectorySpace.JOINT,
    frequency_hz=100,
    profile=TrajectoryProfile.CUBIC,
    acceleration=100,
    speed=40,
)

trajectory = TrajectoryGenerator.generate(
    [0, 0, 0, 0, 0, 0],
    [0, 0, 90, 0, 90, 0],
    request,
)

for point in trajectory:
    print(f"t={point.t:.3f}s, pos={point.position}")
```

---

### TrajectoryRequest

```python
@dataclass
class TrajectoryRequest:
    space: TrajectorySpace
    frequency_hz: float
    profile: TrajectoryProfile
    acceleration: float
    speed: Optional[float] = None
    duration_seconds: Optional[float] = None
```

Trajectory generation request parameters.

| Parameter | Type | Description |
|-----------|------|-------------|
| `space` | `TrajectorySpace` | `JOINT` (joint space) or `CARTESIAN` (Cartesian space) |
| `frequency_hz` | `float` | Sampling frequency (Hz) |
| `profile` | `TrajectoryProfile` | `CUBIC` (cubic polynomial) or `TRAPEZOIDAL` |
| `acceleration` | `float` | Acceleration |
| `speed` | `float` | Speed (mutually exclusive with `duration_seconds`) |
| `duration_seconds` | `float` | Total duration (mutually exclusive with `speed`) |

> **Note**: Exactly one of `speed` and `duration_seconds` must be set.

---

### TrajectorySpace

```python
class TrajectorySpace(Enum):
    JOINT = "Joint"
    CARTESIAN = "Cartesian"
```

---

### TrajectoryProfile

```python
class TrajectoryProfile(Enum):
    CUBIC = "Cubic"
    TRAPEZOIDAL = "Trapezoidal"
```

---

### TrajectoryPoint

```python
@dataclass
class TrajectoryPoint:
    t: float              # Time (seconds)
    position: List[float] # 6 position values
```

---

### Complete CRI Control Flow Example

```python
from codroid import (
    CodroidClient,
    CriRealtimeDispatcher,
    TrajectoryGenerator,
    TrajectoryRequest,
    TrajectorySpace,
    TrajectoryProfile,
    InitConsoleUtf8,
)

InitConsoleUtf8()

ROBOT_IP = "192.168.8.136"

with CodroidClient(host=ROBOT_IP) as robot:
    robot.ConnectRemoteAndSwitchOn()

    # 1. Start CRI real-time control
    robot.StartCriControl()

    # 2. Generate trajectory
    request = TrajectoryRequest(
        space=TrajectorySpace.JOINT,
        frequency_hz=250,
        profile=TrajectoryProfile.TRAPEZOIDAL,
        acceleration=100,
        speed=40,
    )
    trajectory = TrajectoryGenerator.generate(
        [0, 0, 0, 0, 0, 0],
        [0, 0, 90, 0, 90, 0],
        request,
    )

    # 3. Send trajectory
    with CriRealtimeDispatcher(ROBOT_IP) as dispatcher:
        dispatcher.SendTrajectory(trajectory, TrajectorySpace.JOINT, period_ms=4)

    # 4. Stop real-time control
    robot.StopCriControl()
```

### Workflow Diagram

```
┌─────────────┐     TCP JSON      ┌──────────────┐
│  Python SDK  │ ──────────────── │  Controller   │
│              │  CRI/StartControl │              │
│              │ ──────────────── │              │
│              │                   │              │
│  CriRealtime │     UDP 64B       │              │
│  Dispatcher  │ ──────────────── │  RT Control   │
│              │  every 4ms        │  Receiver     │
└─────────────┘                   └──────────────┘
       ▲
       │ UDP 308B (100ms period)
       │
┌─────────────┐
│  CRI Data    │
│  Push        │
└─────────────┘
```

<div style="page-break-after: always;"></div>

## IO & Registers API Reference

### IO Operations

#### Digital IO

##### GetDi

```python
def GetDi(self, port: int) -> int
```

Get Digital Input (DI) value. Port 0~15, returns 0 or 1.

##### GetDo

```python
def GetDo(self, port: int) -> int
```

Get Digital Output (DO) value. Port 0~15, returns 0 or 1.

##### SetDo

```python
def SetDo(self, port: int, value: int) -> CommonResponse
```

Set Digital Output (DO) value. Port 0~15, value 0 or 1.

```python
di0 = robot.GetDi(0)        # Read DI port 0
robot.SetDo(10, 1)          # Set DO port 10 to 1
robot.SetDo(10, di0)        # Write DI value to DO
```

---

#### Analog IO

##### GetAi

```python
def GetAi(self, port: int) -> float
```

Get Analog Input (AI) value. Port 0~3.

##### GetAo

```python
def GetAo(self, port: int) -> float
```

Get Analog Output (AO) value. Port 0~3.

##### SetAo

```python
def SetAo(self, port: int, value: float) -> CommonResponse
```

Set Analog Output (AO) value. Port 0~3.

```python
ai0 = robot.GetAi(0)        # Read AI port 0
robot.SetAo(0, 3.14)        # Set AO port 0
```

---

#### Batch IO

##### GetIoValues

```python
def GetIoValues(self, io_requests: List[Dict[str, Any]]) -> CommonResponse
```

Batch read multiple IO values.

| Parameter | Type | Description |
|-----------|------|-------------|
| `io_requests` | `List[Dict]` | List containing `type` and `port` |

```python
response = robot.GetIoValues([
    {"type": "DI", "port": 0},
    {"type": "DI", "port": 1},
    {"type": "AI", "port": 0},
])
for item in response.db:
    print(f"{item['type']}{item['port']} = {item['value']}")
```

##### SetIoValues

```python
def SetIoValues(self, io_list: List[Dict[str, Any]]) -> List[CommonResponse]
```

Batch set IO values. Internally loops through `SetDo` / `SetAo`.

```python
robot.SetIoValues([
    {"type": "DO", "port": 0, "value": 1},
    {"type": "DO", "port": 1, "value": 0},
    {"type": "AO", "port": 0, "value": 3.14},
])
```

---

#### IO Port Ranges

| Type | Port Range | Value Type |
|------|-----------|------------|
| DI (Digital Input) | 0~15 | 0 or 1 |
| DO (Digital Output) | 0~15 | 0 or 1 |
| AI (Analog Input) | 0~3 | float |
| AO (Analog Output) | 0~3 | float |

Out-of-range values throw `CodroidError`.

---

### Register Operations

#### GetRegisterValue

```python
def GetRegisterValue(self, address: int) -> Any
```

Get a single register value.

#### GetRegisterValues

```python
def GetRegisterValues(self, addresses: List[int]) -> CommonResponse
```

Batch get multiple register values.

```python
val = robot.GetRegisterValue(0)
vals = robot.GetRegisterValues([0, 1, 2])
for item in vals.db:
    print(f"R{item['address']} = {item['value']}")
```

#### SetRegisterValue

```python
def SetRegisterValue(self, address: int, value: Any) -> CommonResponse
```

Write register value.

```python
robot.SetRegisterValue(0, 42)
robot.SetRegisterValue(1, 3.14)
```

---

#### Extended Arrays

##### SetExtendArrayType

```python
def SetExtendArrayType(self, index: int, data_type: ExtendArrayType) -> CommonResponse
```

Set extended array data type. `index` range 0~999.

| Data Type | Description |
|-----------|-------------|
| `ExtendArrayType.BOOL` | Boolean |
| `ExtendArrayType.UINT8` | Unsigned 8-bit integer |
| `ExtendArrayType.INT8` | Signed 8-bit integer |
| `ExtendArrayType.UINT16` | Unsigned 16-bit integer |
| `ExtendArrayType.INT16` | Signed 16-bit integer |
| `ExtendArrayType.UINT32` | Unsigned 32-bit integer |
| `ExtendArrayType.INT32` | Signed 32-bit integer |
| `ExtendArrayType.FLOAT32` | 32-bit float |

```python
from codroid import ExtendArrayType

robot.SetExtendArrayType(0, ExtendArrayType.FLOAT32)
```

##### RemoveExtendArray

```python
def RemoveExtendArray(self, index: int) -> CommonResponse
```

Remove extended array index (reset data). `index` range 0~999.

---

### Complete IO + Register Example

```python
from codroid import CodroidClient, ExtendArrayType, InitConsoleUtf8

InitConsoleUtf8()

with CodroidClient(host="192.168.8.136") as robot:
    robot.ConnectRemoteAndSwitchOn()

    # --- IO ---
    # Read single DI
    di0 = robot.GetDi(0)
    print(f"DI 0 = {di0}")

    # Write single DO
    robot.SetDo(10, 1)

    # Batch read
    io_data = robot.GetIoValues([
        {"type": "DI", "port": 0},
        {"type": "DI", "port": 1},
        {"type": "AI", "port": 0},
    ])
    for item in io_data.db:
        print(f"  {item['type']}{item['port']} = {item['value']}")

    # --- Registers ---
    # Read single
    val = robot.GetRegisterValue(0)
    print(f"R0 = {val}")

    # Write
    robot.SetRegisterValue(0, val + 1)

    # Batch read
    regs = robot.GetRegisterValues([0, 1, 2])
    for item in regs.db:
        print(f"  R{item['address']} = {item['value']}")

    # Extended arrays
    robot.SetExtendArrayType(0, ExtendArrayType.FLOAT32)
    robot.RemoveExtendArray(0)
```

<div style="page-break-after: always;"></div>

## Utilities API Reference

### Publish / Subscribe

#### PublishTopics

```python
class PublishTopics:
    PROJECT_STATE = "publish/ProjectState"
    VAR_UPDATE = "publish/VarUpdate"
    ROBOT_STATUS = "publish/RobotStatus"
    ROBOT_POSTURE = "publish/RobotPosture"
    ROBOT_COORDINATE = "publish/RobotCoordinate"
    LOG = "publish/Log"
    ERROR = "publish/Error"
```

Controller push topic constants.

---

#### PublishNotification

```python
@dataclass
class PublishNotification:
    ty: str        # Topic type
    db: Any        # Push data
    raw_json: str  # Raw JSON string
```

---

#### PublishTopicSubscription

```python
class PublishTopicSubscription:
    def dispose(self) -> None
    def Dispose(self) -> None  # C# alias
```

Subscription handle. Call `dispose()` to remove local callback (does not send unsubscribe to controller).

---

#### SubscribePublishTopic (CodroidClient only)

```python
def SubscribePublishTopic(
    self,
    topic_ty: str,
    handler: Callable[[PublishNotification], None],
    tc_milliseconds: int = 100,
) -> PublishTopicSubscription
```

Subscribe to controller push topic. On first local subscription, automatically sends subscription request to controller.

```python
from codroid import CodroidClient, PublishTopics, InitConsoleUtf8

InitConsoleUtf8()

def on_status(notification):
    print(f"Received {notification.ty}: {notification.db}")

def on_error(notification):
    print(f"Error: {notification.db}")

with CodroidClient(host="192.168.8.136") as robot:
    robot.ConnectRemoteAndSwitchOn()

    sub1 = robot.SubscribePublishTopic(PublishTopics.ROBOT_STATUS, on_status)
    sub2 = robot.SubscribePublishTopic(PublishTopics.ERROR, on_error)

    # ... run ...

    sub1.dispose()
    sub2.dispose()
```

---

### Global Variables

#### GetGlobalVars

```python
def GetGlobalVars(self) -> CommonResponse
```

Get all global variables.

#### GetGlobalVarsCatalog

```python
def GetGlobalVarsCatalog(self) -> CommonResponse
```

Get global variables catalog (same TCP request as `GetGlobalVars`).

#### SaveGlobalVar

```python
def SaveGlobalVar(self, name: str, variable: GlobalVariable) -> CommonResponse
```

Save a single global variable.

#### SaveGlobalVars

```python
def SaveGlobalVars(self, variables: Dict[str, GlobalVariable]) -> CommonResponse
```

Batch save global variables. Variable names are validated against Lua reserved words.

#### RemoveGlobalVars

```python
def RemoveGlobalVars(self, names: List[str]) -> CommonResponse
```

Remove global variables.

#### GetProjectVar

```python
def GetProjectVar(self) -> CommonResponse
```

Get all current project variable values (only valid when project is running).

```python
from codroid import GlobalVariable

# Save
robot.SaveGlobalVar("counter", GlobalVariable(value=0, note="counter"))
robot.SaveGlobalVar("name", GlobalVariable(value="test"))

# Batch save
robot.SaveGlobalVars({
    "x": GlobalVariable(value=100.0),
    "y": GlobalVariable(value=200.0),
})

# Read
response = robot.GetGlobalVars()
print(response.db)

# Remove
robot.RemoveGlobalVars(["counter", "name"])

# Get project variables (while project is running)
proj_vars = robot.GetProjectVar()
```

---

### Kinematics

#### AposToCpos

```python
def AposToCpos(
    self,
    jp: Sequence[float],
    coor: Optional[Sequence[float]] = None,
    tool: Optional[Sequence[float]] = None,
    ep: Sequence[float] = [],
) -> CommonResponse
```

Forward kinematics (joint → Cartesian). `jp` is 6 joint angles (degrees).

| Parameter | Type | Description |
|-----------|------|-------------|
| `jp` | `Sequence[float]` | 6 joint angles (degrees) |
| `coor` | `Sequence[float]` | User coordinate `[x,y,z,a,b,c]` |
| `tool` | `Sequence[float]` | Tool coordinate `[x,y,z,a,b,c]` |
| `ep` | `Sequence[float]` | External axis positions |

```python
response = robot.AposToCpos([0, 0, 90, 0, 90, 0])
print(f"TCP pose: {response.db}")
```

#### CposToApos

```python
def CposToApos(
    self,
    cp: Sequence[float],
    rj: Optional[Sequence[float]] = None,
    ep: Sequence[float] = [],
) -> CommonResponse
```

Inverse kinematics (Cartesian → joint). `cp` is `[x,y,z,a,b,c]` (mm + degrees). `rj` is reference joint angles (default `[20,20,20,20,20,20]`).

```python
response = robot.CposToApos([400, 200, 500, 180, 0, 90])
print(f"Joint angles: {response.db}")
```

#### CalculateRelativePose

```python
def CalculateRelativePose(
    self,
    pos: Sequence[float],
    offset: Sequence[float],
    coor_type: CoordinateType = CoordinateType.TOOL,
    pos_coor: Optional[Sequence[float]] = None,
    coor: Optional[Sequence[float]] = None,
) -> CommonResponse
```

Cartesian coordinate offset calculation.

| Parameter | Type | Description |
|-----------|------|-------------|
| `pos` | `Sequence[float]` | Current TCP pose |
| `offset` | `Sequence[float]` | Offset values |
| `coor_type` | `CoordinateType` | `USER` or `TOOL` |
| `pos_coor` | `Sequence[float]` | Current TCP coordinate |
| `coor` | `Sequence[float]` | Offset coordinate |

```python
from codroid import CoordinateType

response = robot.CalculateRelativePose(
    pos=[400, 200, 500, 180, 0, 90],
    offset=[0, 0, -100, 0, 0, 0],
    coor_type=CoordinateType.TOOL,
)
print(f"Offset pose: {response.db}")
```

#### CposToCpos / CposToCposPose (2.1.10+)

Coordinate system transformation: convert a TCP pose from coordinate system 1 + tool 1 to coordinate system 2 + tool 2. Protocol `Robot/cpostocpos`.

```python
def CposToCpos(
    self,
    cp: Sequence[float],
    coor1: Sequence[float],
    tool1: Sequence[float],
    coor2: Sequence[float],
    tool2: Sequence[float],
) -> List[float]
```

| Parameter | Type | Description |
|-----------|------|-------------|
| `cp` | `Sequence[float]` | Current TCP pose `[x,y,z,a,b,c]` (mm+deg) |
| `coor1` | `Sequence[float]` | Source coordinate system `[x,y,z,a,b,c]` |
| `tool1` | `Sequence[float]` | Source tool `[x,y,z,a,b,c]` |
| `coor2` | `Sequence[float]` | Target coordinate system `[x,y,z,a,b,c]` |
| `tool2` | `Sequence[float]` | Target tool `[x,y,z,a,b,c]` |

```python
result = robot.CposToCpos(
    cp=[400, 200, 500, 180, 0, 90],
    coor1=[0,0,0,0,0,0], tool1=[0,0,0,0,0,0],
    coor2=[100,0,0,0,0,0], tool2=[0,0,100,0,0,0]
)
print(f"Converted pose: {result}")
```

`CposToCposPose` returns `CartesianPoint`:

```python
pose = robot.CposToCposPose(
    cp=CartesianPoint.MmDeg([400, 200, 500, 180, 0, 90]),
    coor1=[0,0,0,0,0,0], tool1=[0,0,0,0,0,0],
    coor2=[100,0,0,0,0,0], tool2=[0,0,100,0,0,0]
)
```

#### CalculateRelativeJointPose

Joint offset calculation: per-axis addition in joint space; the resulting joint angles are in `db`. Corresponds to instruction manual 3.4.15 `jointRel`.

```python
def CalculateRelativeJointPose(
    self,
    jp: Sequence[float],
    offset: Sequence[float],
) -> CommonResponse
```

| Parameter | Type | Description |
|-----------|------|-------------|
| `jp` | `Sequence[float]` | Current joint angles `[j1..j6]` (degrees) |
| `offset` | `Sequence[float]` | Joint offsets `[d1..d6]` (degrees), added per axis to `jp` |

```python
response = robot.CalculateRelativeJointPose(
    jp=[0, 0, 90, 0, 90, 0],
    offset=[90, 0, 0, 0, 0, 0]
)
print(f"Joint angles after offset: {response.db}")
```

---

### ConsoleUtf8

#### InitConsoleUtf8

```python
def InitConsoleUtf8() -> None
```

Windows console UTF-8 initialization. Must be called at entry when running examples with Chinese characters in `cmd` (not Windows Terminal). No-op on Linux / macOS.

```python
from codroid import InitConsoleUtf8

InitConsoleUtf8()
```

Legacy alias: `init_console_utf8 = InitConsoleUtf8`

---

### PrintBanner

```python
from codroid import PrintBanner

PrintBanner("Title", "Subtitle")
```

Print a colored banner title in the terminal. Requires `colorama`: `pip install "codroid-robot-sdk[color]"`.

---

### Complete Utilities Example

```python
from codroid import (
    CodroidClient,
    PublishTopics,
    GlobalVariable,
    CoordinateType,
    InitConsoleUtf8,
    PrintBanner,
)

InitConsoleUtf8()
PrintBanner("Utilities Example", "Publish / Global Vars / Kinematics")

ROBOT_IP = "192.168.8.136"

# --- Publish / Subscribe ---
def on_status(notification):
    print(f"[Publish] {notification.ty}: {notification.db}")

with CodroidClient(host=ROBOT_IP) as robot:
    robot.ConnectRemoteAndSwitchOn()

    sub = robot.SubscribePublishTopic(PublishTopics.ROBOT_STATUS, on_status)

    # --- Global Variables ---
    robot.SaveGlobalVar("test_var", GlobalVariable(value=42, note="test"))
    response = robot.GetGlobalVars()
    print(f"Global vars: {response.db}")
    robot.RemoveGlobalVars(["test_var"])

    # --- Kinematics ---
    fk = robot.AposToCpos([0, 0, 90, 0, 90, 0])
    print(f"FK result: {fk.db}")

    ik = robot.CposToApos([400, 200, 500, 180, 0, 90])
    print(f"IK result: {ik.db}")

    rel = robot.CalculateRelativePose(
        pos=[400, 200, 500, 180, 0, 90],
        offset=[0, 0, -100, 0, 0, 0],
        coor_type=CoordinateType.TOOL,
    )
    print(f"Offset result: {rel.db}")

    sub.dispose()
```

<div style="page-break-after: always;"></div>

## Force Control API Reference

### Overview

The force control package provides four process modes. Only one is in effect at any time; the axis mode of each of the six Cartesian degrees of freedom can be configured independently.

| Process Mode | Parameters | Typical Use |
|---|---|---|
| `Compliance` | `axisMode` + `stiffness` | Compliant dragging, lateral compliance during insertion |
| `ConstForce` | `axisMode` + `stiffness` + `desiredForce`, etc. | Grinding, polishing, pressing |
| `Contact` | `contactAxis` + `contactForce`, etc. | Surface finding, insertion |
| `Search` | `holeAxis` + `pressForce` + `searchPattern`, etc. | Hole finding in peg-in-hole assembly |

Axis mode (per axis):

| `axisMode` | Control Law | Stiffness K | Desired Force F_des |
|---|---|---|---|
| `0` Position | Not force-controlled; planned pose passes through | — | — |
| `1` Force | Constant force tracking | Always 0 | `desiredForce` from the table |
| `2` Compliant | Virtual spring | `stiffness` from the table | Always 0 |

#### Prerequisites

1. The robot is enabled and can be controlled remotely
2. A six-axis force/torque sensor is installed and the payload configuration is correct
3. `ForceCtrlZeroCalibration()` zero-force calibration is recommended first (robot stationary, no external contact)
4. Before running contact/hole search, make sure there is no obstruction along the pressing direction

#### Call Conventions

- All force control APIs are action commands; the SDK sends and receives them via `_send_action_command`: `{"id", "action", "ty", "db"}`
- **A receipt means accepted** (about 1–2 control cycles); whether it takes effect is shown by `GetForceState().state`
- **Rejections have no side effects**: `enableX` / `tuneForceParams` are not accepted while switching/entering/exiting; `enableX` is not accepted during overforce `Error`
- `Error` persists until explicitly cleared: after overforce is released the state before overforce is restored automatically; contact miss (bit1) and search timeout (bit2) are latched flags — when only these bits are set, retry in place directly with `initX` + `enableX`

#### Units

| Quantity | Unit |
|---|---|
| Force / Torque | N / N·m |
| Stiffness / Damping | N/m, N·m/rad; N·s/m, N·m·s/rad |
| `maxTravel`, `sinkDepth`, `radialGap`, `travel`, `radialDisplacement` | mm |
| `contactPose`, `foundPose`, `deltaPose` translation / orientation | mm / deg (RPY) |
| `userFrameRpy` | deg |
| Time | ms |

> The six-axis order is always [X, Y, Z, RX, RY, RZ].

---

### Enum Types

#### ForceFrame

Force control coordinate frame.

```python
class ForceFrame(IntEnum):
    TCP = 0    # Tool frame
    USER = 1   # User frame
    WORLD = 2  # World frame
```

#### ForceAxisMode

Force control axis mode.

```python
class ForceAxisMode(IntEnum):
    POSITION = 0   # Position: track the planned trajectory
    FORCE = 1      # Force: track the desired force F_des
    COMPLIANT = 2  # Compliant: admittance/impedance compliance
```

#### ForceHealth

Force data health status.

```python
class ForceHealth(IntEnum):
    OK = 0          # Normal
    INVALID = 1     # Invalid value (NaN/Inf)
    TIMEOUT = 2     # Timeout
    SATURATED = 3   # Saturated
    PACKET_LOSS = 4 # Packet loss over limit
```


#### ForceSessionState

Session state (`GetForceState().state`).

```python
class ForceSessionState(IntEnum):
    DISABLED = 0      # Not entered
    PENDING = 1       # Entering
    STOPPING = 2      # Exiting
    SWITCHING = 3     # Switching mode
    ERROR = 4         # Error
    COMPLIANCE = 10   # Compliance running
    CONST_FORCE = 11  # Constant force running
    CONTACT = 12      # Contact running
    SEARCH = 13       # Hole search running
```

#### ForceMode

Process mode (`GetForceState().mode`; the target mode during switching).

```python
class ForceMode(IntEnum):
    NONE = 0
    COMPLIANCE = 1  # Compliance
    CONST_FORCE = 2 # Constant force
    CONTACT = 3     # Contact
    SEARCH = 4      # Hole search
```

#### ForceErrorFlags

Error flags (when non-zero, `state == ERROR`).

```python
class ForceErrorFlags(IntFlag):
    NONE = 0
    OVERFORCE = 1        # bit0 overforce, cleared automatically after release
    CONTACT_MISS = 2     # bit1 contact miss, latched
    SEARCH_TIMEOUT = 4   # bit2 search timeout, latched
```

---

### Data Types

#### ForceControlState

Real-time force control state (returned by `GetForceState()`).

```python
@dataclass
class ForceControlState:
    inited: bool                    # InitForceCtrl has been called
    inited_mode_mask: int           # Configured tables: bit1 compliance / bit2 const force /
                                    # bit3 contact / bit4 search (measured on 2.4.1.29)
    enabled: bool                   # Force control entered
    state: int                      # Session state (ForceSessionState)
    mode: int                       # Process mode (ForceMode)
    error_flags: int                # Error flags (ForceErrorFlags)
    last_error: int                 # Event code of the most recent abnormal exit
    is_switching: bool              # Switching
    axis_mode: List[int]            # Current table axis modes (ForceAxisMode)
    valid: bool                     # External wrench data valid
    health: int                     # Data health status (ForceHealth)
    is_overforce: bool              # Overforce
    is_contact: bool                # Contact criterion
    contact_state: int              # Contact sub-state
    is_found: bool                  # Hole-found criterion
    search_state: int               # Hole search sub-state
    wrench_tcp: List[float]         # External wrench in TCP frame [Fx,Fy,Fz,Mx,My,Mz] (N/N·m)
    wrench_base: List[float]        # External wrench in base frame
    desired_wrench: List[float]     # Desired force
    track_error: List[float]        # Force tracking error
    delta_pose: List[float]         # Correction added to the planned pose (mm + rotation
                                    # vector deg)
```

#### ContactState

Contact sub-state (`GetContactState()`). When force control is not initialized, `success = False` and the other fields take default values.

```python
@dataclass
class ContactState:
    success: bool                   # Available
    msg: Optional[str]              # Failure reason
    contact_state: int              # -2 contact miss / -1 not started / 0 contacted / 1
                                    # searching
    is_contact: bool                # == (contact_state == 0)
    contact_axis: int               # 0/1/2; -1 when not in contact mode
    travel: float                   # Travel along the pressing direction, mm
    contact_pose: Optional[List[float]]  # Base-frame pose at detection, present only after
                                         # contact
```

#### ForceSearchState

Hole search sub-state (`GetForceSearchState()`). When force control is not initialized, `success = False`.

```python
@dataclass
class ForceSearchState:
    success: bool                   # Available
    msg: Optional[str]              # Failure reason
    search_state: int               # -2 timeout / -1 not started / 0 hole found / 1 pressing
                                    # / 2 searching
    is_found: bool                  # == (search_state == 0)
    hole_axis: int                  # 0/1/2; -1 when not in hole search mode
    sink_depth: float               # Sink depth along the pressing direction relative to the
                                    # pressing baseline, mm
    radial_displacement: float      # Deviation from the search origin within the normal
                                    # plane, mm
    found_pose: Optional[List[float]]    # Base-frame pose at detection, present only after
                                         # the hole is found
```

---

### API Methods

| Method | Description |
|---|---|
| `ForceCtrlZeroCalibration` | Zero-force calibration |
| `InitForceCtrl` | Initialize the session (frame / damping) |
| `InitCompliance` / `InitConstForce` / `InitContact` / `InitForceSearch` | Configure the four process tables |
| `EnableCompliance` / `EnableConstForce` / `EnableContact` / `EnableForceSearch` | Enter / switch mode |
| `StopForceCtrl` | Smooth exit |
| `TuneForceParams` | Tune parameters while running (compliance/constant force only) |
| `SetOverforceProtection` / `SetForceDataHealth` | Safety parameters (adjustable in any state) |
| `GetForceState` / `GetContactState` / `GetForceSearchState` | State readback |
| `DoContact` / `DoForceSearch` | Blocking contact / hole search |

#### ForceCtrlZeroCalibration

Clears the six-axis force zero drift; a payload may be attached. The robot must be stationary with no external contact, and the payload configuration must be correct. The calibration result is written to the configuration and stays valid.

```python
def ForceCtrlZeroCalibration(
    self, 
    calibration_time_ms: int = 1000
) -> CommonResponse
```

**Optional Parameters**

| Parameter | Type | Default | Description |
|---|---|---|---|
| `calibration_time_ms` | int | `1000` | Calibration duration, ms. At least one control cycle |

| Return | Type | Description |
|---|---|---|
| `success` | bool | Whether it succeeded |
| `msg` | string | Failure reason; present only on failure |
| `extWrenchAfterTare` | float[6] | External wrench after calibration, world frame. Should be close to 0 with no external contact |

- Failure: no sensor `16100`, not stationary `16101`, invalid duration `16103`, configuration write failed `13835`

#### InitForceCtrl

Initializes the force control session and clears the configured tables (`initedModeMask` reset to zero); `state` remains 0. Any table can be configured while `state == 0`; while running, only the process not currently in effect can be configured.

```python
def InitForceCtrl(
    self, 
    frame: int, 
    user_frame_rpy: List[float] = None,
    damping: List[float] = None
) -> CommonResponse
```
**Required Parameters**

| Parameter | Type | Description |
|---|---|---|
| `frame` | int | `0` TCP / `1` user frame / `2` world frame |

**Optional Parameters**

| Parameter | Type | Default | Description |
|---|---|---|---|
| `user_frame_rpy` | float[3] | `[0, 0, 0]` | User frame orientation relative to the world frame, deg. Required when `frame = 1`; passing it errors when `frame` is the TCP or world frame |
| `damping` | float[6] | `[250, 250, 250, 7.5, 7.5, 7.5]` | Cartesian damping per direction, must be `≥ 0`. X/Y/Z in N·s/m, Rx/Ry/Rz in N·m·s/rad |

#### InitCompliance

Configures compliance mode. Compliant axes yield to external forces and return to the planned position when the force is removed.

```python
def InitCompliance(
    self,
    axis_mode: List[int],
    stiffness: List[float] = None
) -> CommonResponse
```
**Required Parameters**

| Parameter | Type | Description |
|---|---|---|
| `axis_mode` | int[6] | `[X, Y, Z, Rx, Ry, Rz]`, `0` position / `2` compliance; at least one non-position axis |

**Optional Parameters**

| Parameter | Type | Default | Description |
|---|---|---|---|
| `stiffness` | float[6] | `[800, 800, 800, 50, 50, 50]` | Stiffness of compliant axes, `≥ 0`. X/Y/Z in N/m, Rx/Ry/Rz in N·m/rad. Ignored on non-compliant axes. The lower the stiffness, the more compliant |

#### InitConstForce

Configures constant force mode: force axes apply the desired force continuously, and compliant axes provide support stiffness.

```python
def InitConstForce(
    self, 
    axis_mode: List[int], 
    desired_force: List[float],
    stiffness: List[float] = None, modulation_freq_hz: List[float] = None,
    modulation_amplitude: List[float] = None
) -> CommonResponse
```

**Required Parameters**

| Parameter | Type | Description |
|---|---|---|
| `axis_mode` | int[6] | Per axis `0` position / `1` force / `2` compliance; at least one non-position axis |
| `desired_force` | float[6] | Desired force `[Fx..Trz]`, signed. X/Y/Z in N, Rx/Ry/Rz in N·m. Effective only on force axes |

**Optional Parameters**

| Parameter | Type | Default | Description |
|---|---|---|---|
| `stiffness` | float[6] | `[0, 0, 0, 0, 0, 0]` | Stiffness of compliant axes, X/Y/Z in N/m, Rx/Ry/Rz in N·m/rad. Ignored on non-compliant axes |
| `modulation_freq_hz` | float[6] | `[0, 0, 0, 0, 0, 0]` | Frequency of the superimposed sine force, Hz. `0` disables modulation on that axis |
| `modulation_amplitude` | float[6] | `[0, 0, 0, 0, 0, 0]` | Amplitude of the superimposed sine force, X/Y/Z in N, Rx/Ry/Rz in N·m |

Force oscillation requires all of: the axis is force-controlled, `modulation_freq_hz > 0`, and `modulation_amplitude ≠ 0`. Modulation parameters are not modified by `TuneForceParams`.

#### InitContact

Configures contact mode. The robot presses toward the workpiece along the `contact axis` with the `contact force`, for surface finding.
Contact is declared once the force is reached, and the robot automatically switches to the post-contact behavior (the `contacted` parameter table); exceeding the travel limit or the timeout is a failure.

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

**Required Parameters**

| Parameter | Type | Description |
|---|---|---|
| `contact_axis` | int | Contact axis: `0` X / `1` Y / `2` Z |
| `contact_force` | float | Contact force, N, signed. The absolute value must be greater than `epsilon` (default 1N) |

**Optional Parameters**

| Parameter | Type | Default | Description |
|---|---|---|---|
| `axis_mode` | int[6] | `[2, 2, 2, 2, 2, 2]` | Force control mode per direction during the contact phase. At initialization `axis_mode[contact_axis]` is overridden with `1 (force)` |
| `stiffness` | float[6] | `[800, 800, 800, 25, 25, 25]` | Stiffness per direction during the contact phase, X/Y/Z in N/m, Rx/Ry/Rz in N·m/rad. At initialization `stiffness[contact_axis]` is overridden with `0` |
| `max_travel` | float | `200` | Maximum contact travel, mm, must be `> 0`. Exceeding it is a failure |
| `timeout_ms` | float | `20000` | Maximum contact time, ms. `0` means unlimited |
| `contacted` | object | see below | Force control parameter table after contact; all-position mode is allowed |

`contacted` parameter table:

| Parameter | Type | Default | Description |
|---|---|---|---|
| `axis_mode` | int[6] | `[2, 2, 2, 2, 2, 2]` | Force control mode per direction after contact |
| `stiffness` | float[6] | `[400, 400, 400, 12.5, 12.5, 12.5]` | Stiffness per direction after contact |
| `desired_force` | float[6] | `[0, 0, 0, 0, 0, 0]` | Desired force after contact, signed. Effective only on force axes |

`epsilon` defaults to `1` and `avg_window_ms` defaults to `200`; both can only be set in the controller configuration, and including them in the command is rejected.

#### InitForceSearch

Configures hole search mode. The robot presses along the hole axis at constant force and searches in the normal plane with a force-time curve. The hole is declared found when either condition is met; on timeout the search fails:

- The TCP sink depth along the pressing direction reaches `sink_depth`;
- The radial displacement stays below `radial_gap` for `radial_window_ms`, for cases where hole search is started at an already-seated position.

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

**Required Parameters**

| Parameter | Type | Description |
|---|---|---|
| `hole_axis` | int | Hole axis: `0` X / `1` Y / `2` Z |
| `press_force` | float | Pressing force, N, signed. The absolute value must be greater than `epsilon` (default 1N) |

**Optional Parameters**

| Parameter | Type | Default | Description |
|---|---|---|---|
| `axis_mode` | int[6] | `[2, 2, 2, 2, 2, 2]` | Force control mode per direction during the search phase. At initialization `axis_mode[hole_axis]` is overwritten with `1 (force)`, and the two translational axes of the normal plane with `2 (compliance)`; when orientation search is enabled, the orientation search axis is also overwritten with `2 (compliance)`. The normal plane is the two translational axes other than the hole axis in ascending index order: `2→(X, Y)`, `1→(X, Z)`, `0→(Y, Z)` |
| `stiffness` | float[6] | `[400, 400, 400, 25, 25, 25]` | Stiffness per direction, X/Y/Z in N/m, Rx/Ry/Rz in N·m/rad. At initialization `stiffness[hole_axis]` is overridden with `0`. The search radius is approximately the curve force amplitude divided by the stiffness |
| `sink_depth` | float | `3` | Sink depth, mm. After contact, the TCP sink depth along the hole axis is monitored; the hole is found once it exceeds this value. Must be `> 0` |
| `radial_gap` | float | `0` | Radial clearance between shaft and hole, mm. `≤ 0` disables it; see above |
| `radial_window_ms` | float | `1000` | Radial criterion window length, ms. Must be `> 0`; when the radial criterion is enabled it must also be `< timeout_ms` |
| `timeout_ms` | float | `15000` | Maximum search time, ms, must be `> 0` |
| `orient_search_axis` | int | `2` | Orientation search axis: `0` Rx / `1` Ry / `2` Rz |
| `orient_search_amp` | float | `0` | Amplitude of the orientation sine force search along the orientation search axis, N·m. `0` disables it; it starts and stops together with the normal-plane force search |
| `orient_search_freq` | float | `0.5` | Orientation search frequency, Hz, must be `> 0` |
| `search_pattern` | object | `{ type: "lissajous", amplitude: 5, freqHz: 1, period: 6.283 }` | Normal-plane force-time search curve, see below |
| `found` | object | see below | Force control parameter table after the hole is found; all-position mode is allowed |

`found` parameter table:

| Parameter | Type | Default | Description |
|---|---|---|---|
| `axis_mode` | int[6] | `[2, 2, 2, 2, 2, 2]` | Force control mode per direction after the hole is found |
| `stiffness` | float[6] | `[0, 0, 0, 12.5, 12.5, 12.5]` | Stiffness per direction after the hole is found |
| `desired_force` | float[6] | `[0, 0, 0, 0, 0, 0]` | Desired force after the hole is found, signed. Effective only on force axes |

`search_pattern` defines the normal-plane force as a function of time; the fields of the current curve sit at the same level as `type`, and `t` counts from entering the search phase.

**`"lissajous"` (default)**

`q = 2π·freqHz`, `Δf = 2π/period`. `F_u = amplitude·sin((q+Δf)·t)`, `F_v = amplitude·sin(q·t)`.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `amplitude` | float | `5` | Amplitude, N, `> 0` |
| `freqHz` | float | `1` | Frequency, Hz, `> 0` |
| `period` | float | `6.283` | Period, s, `> 0`. `Δf = 2π/period`, about `1 rad/s` by default |

**`"spiral"`**

The amplitude starts at 0 and increases by `amplitudeStepPerRev` per revolution up to `maxAmplitude`. `θ = 2π·freqHz·t`, `F_u = A·cos θ`, `F_v = A·sin θ`. The rotation direction is determined by the controller configuration and cannot be set in the command.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `amplitudeStepPerRev` | float | `1` | Amplitude increment per revolution, N/rev, `> 0` |
| `freqHz` | float | `0.5` | Rotation speed, rev/s, `> 0` |
| `maxAmplitude` | float | `5` | Amplitude limit, N, `> 0` |
| `sweep` | string | `"pingpong"` | `"hold"`: hold after reaching the limit; `"pingpong"`: drop back to 0 then rise again |

**`"sine"`**

`u` and `v` are the two orthogonal directions of the normal plane, each a sub-object:
`f(t) = min(amplitudeSlope·t + amplitudeOffset, maxAmplitude) · sin(2π·freqHz·t + phaseDeg·π/180)`.
At least one direction must have `maxAmplitude > 0`; a direction with `maxAmplitude = 0` applies no force.

| Parameter | Type | Default | Description |
|---|---|---|---|
| `amplitudeSlope` | float | `0` | Amplitude slope, N/s, `≥ 0` |
| `amplitudeOffset` | float | `3` | Amplitude offset, N, `≥ 0` |
| `maxAmplitude` | float | `5` | Amplitude limit, N, `≥ 0`. When greater than 0, `freqHz` must be `> 0` for that direction |
| `freqHz` | float | `1` | Frequency, Hz |
| `phaseDeg` | float | `u` is `0` / `v` is `90` | Phase, deg |

#### EnableCompliance / EnableConstForce / EnableContact / EnableForceSearch

Enter or switch to the corresponding process mode.

```python
def EnableCompliance(
    self, 
    switch_time_ms: float = None
) -> CommonResponse
```

**Optional Parameters**

| Parameter | Type | Default | Description |
|---|---|---|---|
| `switch_time_ms` | float | `200` | Smooth window for starting/switching modes, ms. `0` switches immediately; not recommended. Applies to this call only |

- State transition: `0 → 1 → 3 → 10/11/12/13`, accepted in about 1–2 cycles
- The first entry is rejected if the prerequisites are not met (`16111`); switching, entering, exiting, and overforce `Error` are rejected (`16121`, see `db.msg` for the reason)

#### StopForceCtrl

```python
def StopForceCtrl(
    self, 
    smooth_time_ms: int = -1
) -> CommonResponse
```

**Optional Parameters**

| Parameter | Type | Default | Description |
|---|---|---|---|
| `smooth_time_ms` | int | `-1` (equivalent to 300) | Depressurization ramp duration, ms. `0` means immediate |

- Every entered state can exit, including switching and `Error`; `state == 1` is simply revoked back to `0`
- Rejected while a trajectory is executing; stop the motion first. `state == 0` returns "force control not enabled", `state == 2` is rejected

#### TuneForceParams

Tune parameters while running; changes take effect through the smooth switching time. **Accepted only while compliance/constant force is running**; contact/hole search and any `Error` are rejected.

```python
def TuneForceParams(
    self, 
    stiffness: List[float] = None,
    damping: List[float] = None,
    desired_force: List[float] = None,
    switch_time_ms: float = None
) -> CommonResponse
```

**Optional Parameters**

| Parameter | Type | Default | Description |
|---|---|---|---|
| `stiffness` | float[6] | unchanged | Stiffness, X/Y/Z in N/m, Rx/Ry/Rz in N·m/rad, `≥ 0` per axis. Only changes the softness of compliant axes |
| `damping` | float[6] | unchanged | Damping, X/Y/Z in N·s/m, Rx/Ry/Rz in N·m·s/rad, `> 0` per axis. The change persists until force control exits |
| `desired_force` | float[6] | unchanged | Desired force, signed, X/Y/Z in N, Rx/Ry/Rz in N·m. Effective only in constant force mode |
| `switch_time_ms` | float | `250` | Transition duration for this call, ms |

The array length must be 6; negative stiffness or damping is rejected, and unlisted fields are ignored. There is no `mass` / `kp` / `kd`.

#### SetOverforceProtection

Overforce protection configuration, partial update, adjustable in any state, effective on the next control cycle.

```python
def SetOverforceProtection(
    self, 
    enable: bool = None, 
    force_threshold: List[float] = None,
    hold_ms: float = None
) -> CommonResponse
```

**Optional Parameters**

| Parameter | Type | Default | Description |
|---|---|---|---|
| `enable` | bool | `true` | Master switch. When `false`, nothing is detected and no stop is triggered |
| `force_threshold` | float[6] | `[150, 150, 150, 40, 40, 40]` | Threshold per direction, N / N·m. `0` disables monitoring in that direction |
| `hold_ms` | float | `0` | Time the threshold must be exceeded, ms. `0` triggers immediately |

The stop ramp time, stop distance, escalation time, and recovery ratio are still set by the controller configuration.

#### SetForceDataHealth

External wrench data health monitoring configuration, partial update, adjustable in any state.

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

**Optional Parameters**

| Parameter | Type | Default | Description |
|---|---|---|---|
| `enable` | bool | `true` | Master switch. When `false`, data is always considered healthy |
| `timeout_ms` | float | `100` | Data update timeout, ms |
| `max_packet_loss_ratio` | float | `0.875` | Sliding-window packet loss limit, range `[0, 1]` |
| `packet_loss_window` | int | `1000` | Packet loss statistics window, in cycles. Changing it rebuilds the window; set it while force control is not entered |
| `force_saturation` | float | `0` | Force range saturation threshold, N. Less than `1e-3` disables detection |
| `torque_saturation` | float | `0` | Torque range saturation threshold, N·m. Less than `1e-3` disables detection |

#### GetForceState / GetContactState / GetForceSearchState

Read-only snapshots; the session is not changed. Return values are described in "Data Types".

```python
state = session.GetForceState()          # ForceControlState
contact = session.GetContactState()      # ContactState (success=False when not initialized)
search = session.GetForceSearchState()   # ForceSearchState (success=False when not
                                         # initialized)
```

#### DoContact / DoForceSearch

Blocking wrappers (aligned with Lua `doContact` / `doForceSearch`): enable the corresponding mode and poll until the terminal state.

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

**Optional Parameters**

| Parameter | Type | Default | Description |
|---|---|---|---|
| `timeout_s` | float | `60.0` | Maximum wait time, s |
| `poll_interval_s` | float | `0.1` | Polling interval, s |

- Returns the sub-state: `0` success (contacted / hole found), `-2` business failure (contact miss / timeout); a business failure does not raise
- A rejected enable or an overforce interrupt raises `CodroidError`; a wait timeout raises `CodroidTimeoutError`
- After a failure the caller decides whether to call `StopForceCtrl()` or retry in place

---

### Typical Workflow

```
ForceCtrlZeroCalibration          // optional: zero-force calibration
        │
        ▼
InitForceCtrl                     // session invariant; state remains 0
        │
        ▼
InitCompliance / InitConstForce / InitContact / InitForceSearch
        │
        ▼
EnableCompliance / EnableConstForce / EnableContact / EnableForceSearch
        │                         // state: 0 → 1 → 3 → 10/11/12/13
        ▼
poll GetForceState().state >= 10
        │
[ running ]
  ├─ InitX                        // pre-configure tables of other modes
  ├─ EnableX                      // switch mode: 10..13 → 3 → target mode
  ├─ TuneForceParams              // compliance/constant force only
  ├─ GetContactState / GetForceSearchState
  └─ GetForceState
        │
        ▼
StopForceCtrl
```

#### Constant Force Grinding

```python
session.InitForceCtrl(frame=ForceFrame.TCP)
session.InitConstForce(
    axis_mode=[ForceAxisMode.COMPLIANT, ForceAxisMode.COMPLIANT, ForceAxisMode.FORCE,
               ForceAxisMode.POSITION, ForceAxisMode.POSITION, ForceAxisMode.POSITION],
    desired_force=[0, 0, -15, 0, 0, 0],
    stiffness=[150, 150, 0, 0, 0, 0],
)
session.EnableConstForce()
session.MovLSync(target, 50, 500)          # usable while running
session.StopForceCtrl()
```

#### Surface Contact

```python
session.InitForceCtrl(frame=ForceFrame.TCP)
session.InitContact(contact_axis=2, contact_force=-10, max_travel=50, timeout_ms=10000)
if session.DoContact() == 0:
    print(session.GetContactState().travel)
session.StopForceCtrl()
```

#### Hole Search Assembly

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

#### Retry After Failure

After a contact miss or hole search timeout, if `state == 4` and `error_flags` contains only latched bits (`CONTACT_MISS` / `SEARCH_TIMEOUT`):

```python
session.InitContact(contact_axis=2, contact_force=-10)   # reconfigure in place
session.DoContact()                                      # enabling clears the latched flags
```

When overforce and latched flags are both present, overforce takes precedence; once overforce is released, calls are accepted again. While the depressurization transition has not finished, `enableX` is rejected (`16121`); try again later.

---

### Safety Mechanisms

The following monitors are enabled by default; turning them off disables the corresponding protection.

- **Overforce protection**: exceeding the threshold first triggers a protective stop (`16109`, enters `Error` bit0); if the force stays over the threshold for `escalateMs`, it escalates to an emergency stop (`16112`, exits force control). After recovery, bit0 is cleared automatically and the state before overforce is restored
- **Contact miss** (`16108`): the contact axis switches to position mode and depressurizes, entering `Error` (bit1, latched)
- **Search timeout** (`16120`): the hole axis stays force-controlled, the desired force and curve force are zeroed, and `Error` is entered (bit2, latched)
- **Data health**: on timeout, saturation, packet loss, or invalid values, force control exits and the pose is held (`16115`–`16119`), with `lastError` set
- `SetOverforceProtection` / `SetForceDataHealth` can adjust thresholds and switches online

#### Event Codes

| Event Code | Level | Meaning |
|---|---|---|
| 16100 | Category2 | Zero-force calibration: no six-axis force sensor |
| 16101 | Category2 | Zero-force calibration: robot not stationary |
| 16102 | Category2 | Called before initialization |
| 16103 | Category2 | Invalid parameter |
| 16104 | Category2 | Model or Jacobian unavailable |
| 16105 | Category2 | IK or Jacobian solve failed |
| 16108 | Category2 | Contact miss (enters Error, does not exit) |
| 16109 | Category2 | Overforce: protective stop |
| 16110 | Category2 | Entry failed |
| 16111 | Category2 | Entry with velocity, or entry prerequisites not met |
| 16112 | Category0 | Overforce escalated to emergency stop |
| 16115–16119 | Category2 | External wrench data invalid / invalid value / timeout / saturation / packet loss over limit |
| 16120 | Category2 | Hole search timeout (enters Error, does not exit) |
| 16121 | Category2 | Called at an inappropriate time; rejected, reason in `msg` |

---

### Parameter Defaults

Default values for each parameter are listed in the "Optional Parameters" table of the corresponding API. Fields not given in the API take the controller configuration defaults (e.g. `contact.epsilon` is 1 and `contact.avgWindowMs` is 200).

---

### Related Examples

- `examples/16_force_control.py` — compliance / constant force / contact / hole search
- `examples/force_z_5n.py` — Z-axis constant force with a square contour
- `examples/force_compliant_drag.py` — Z-axis compliant dragging
- `examples/force_read_state.py` — state polling
- `tests/test_force_ctrl_payloads.py` — offline payload shape self-check; add `--robot <ip>` for real-robot mode (sends each command and prints the response; does not move the robot by default)
