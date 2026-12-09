"""
运动状态防护（内部模块） / Motion state guard (internal).

控制器在 ``Robot/move`` / ``Robot/moveTo`` 执行中报错时，会把当前运动置为
「暂停」状态；此时内核只接受 ``Robot/resume`` 与 ``Robot/stop``。若直接下发
新的运动指令，控制器会在旧暂停轨迹尚未清理的情况下重新规划，表现为指令跳变。

控制器没有通过 CRI 状态字暴露该暂停状态，因此由 SDK 在本地维护：

* 运动指令被控制器拒绝（``CodroidError``）→ 视为暂停；
* ``PauseRobotMotion`` 成功 → 暂停；
* CRI 显示运动中发生碰撞 / 报警 → 暂停；
* ``StopRobotMove`` / ``ResumeRobotMotion`` / ``SwitchOn`` / ``SwitchOff`` 成功 → 清除。

同时记录运动是否正在进行（CRI ``InMotion`` 优先，命令状态兜底），供
``StopRobotMove`` 判断「是否有必要下发 stop」：

* 有暂停运动 → 必须 stop（清理暂停轨迹）；
* 点动中 → 用 ``Robot/stopJog`` 正确结束点动，而不是 ``Robot/stop``；
* CRI 确认 ``InMotion``（含脚本 / 其它客户端发起的运动）→ 保留停止能力；
* 其余情况 → 吞掉 stop，避免控制器收到多余 ``Robot/stop`` 后下一次运动跳变。
"""
from __future__ import annotations

import threading
import time
from typing import Optional

from .define import CriStatus


class MotionGuard:
    """运动暂停 / 进行状态的本地跟踪器（线程安全）。"""

    SOURCE_MOVE = "move"
    SOURCE_MOVE_TO = "moveTo"
    SOURCE_JOG = "jog"

    def __init__(
        self,
        settle_samples: int = 3,
        recovery_stop_time_ms: int = 200,
        jog_stale_timeout: float = 1.0,
        jog_stop_grace: float = 1.0,
        cri_stale_timeout: float = 0.5,
        start_grace: float = 0.5,
    ):
        """
        Args:
            settle_samples: 连续多少帧 CRI ``InMotion=False`` 才认为运动结束。
            recovery_stop_time_ms: 清理暂停运动时内部 ``Robot/stop`` 的减速时间 (ms)。
            jog_stale_timeout: 点动心跳超过该秒数视为已结束（控制器心跳超时）。
            jog_stop_grace: ``StopJog`` 成功后的保护窗口（秒）：窗口内不再补发
                ``Robot/stop``，避免「点动 → stop → 运动」的跳变。
            cri_stale_timeout: CRI 数据超过该秒数视为过期，不再作为判定依据。
            start_grace: 运动指令下发后至少等待该秒数，避免规划启动前的
                ``InMotion=False`` 被误判为运动已结束。
        """
        self._lock = threading.RLock()
        self.settle_samples = max(1, int(settle_samples))
        self.recovery_stop_time_ms = max(0, int(recovery_stop_time_ms))
        self.jog_stale_timeout = max(0.1, float(jog_stale_timeout))
        self.jog_stop_grace = max(0.0, float(jog_stop_grace))
        self.cri_stale_timeout = max(0.05, float(cri_stale_timeout))
        self.start_grace = max(0.0, float(start_grace))

        self._paused = False
        self._moving = False
        self._pending = False
        self._pending_since = 0.0
        self._settled = 0
        self._source: Optional[str] = None
        self._jog_active = False
        self._last_jog_utc = 0.0
        self._jog_stopped_utc = 0.0
        self._last_cri_utc = 0.0
        self._cri_moving = False

    # --- 状态查询 / State queries ---

    def is_paused(self) -> bool:
        """当前运动是否处于暂停状态（需要先 stop 才能下发新运动）。"""
        with self._lock:
            return self._paused

    def is_jog_active(self) -> bool:
        """点动是否仍在进行（以最近一次点动心跳判定，超时视为控制器已自动停止）。"""
        with self._lock:
            return self._jog_active and self._jog_fresh()

    def is_motion_active(self) -> bool:
        """
        停止前是否需要真正下发 ``Robot/stop`` / Whether a real stop is needed.

        * 运动指令刚下发（启动宽限期内）→ 是；
        * 有新鲜 CRI → 以 ``InMotion`` 为准（脚本 / 其它客户端发起的运动同样生效）；
        * 无 CRI 数据 → 否：无暂停运动时不下发 stop（避免多余 stop 导致跳变），
          确需强制停止请使用 ``StopRobotMove(force=True)``。
        """
        with self._lock:
            if self._pending and (time.monotonic() - self._pending_since) < self.start_grace:
                return True
            if self.cri_is_fresh():
                return self._cri_moving
            return False

    def jog_stop_recent(self) -> bool:
        """``StopJog`` 是否刚完成（此窗口内不要再补发 ``Robot/stop``）。"""
        with self._lock:
            return (
                self._jog_stopped_utc > 0.0
                and (time.monotonic() - self._jog_stopped_utc) <= self.jog_stop_grace
            )

    def cri_is_fresh(self) -> bool:
        """最近是否收到过未过期的 CRI 数据。"""
        with self._lock:
            return (
                self._last_cri_utc > 0.0
                and (time.monotonic() - self._last_cri_utc) <= self.cri_stale_timeout
            )

    def _jog_fresh(self) -> bool:
        return (time.monotonic() - self._last_jog_utc) <= self.jog_stale_timeout

    # --- 状态更新 / State updates ---

    def mark_motion_sent(self, source: str) -> None:
        """运动指令已被控制器接受。"""
        with self._lock:
            self._moving = True
            self._pending = True
            self._pending_since = time.monotonic()
            self._settled = 0
            self._source = source
            # 新运动已下发，点动停止保护窗口不再适用。
            self._jog_stopped_utc = 0.0

    def mark_motion_stopped(self, source: Optional[str] = None) -> None:
        """运动已停止；``source`` 为 None 表示无条件清除。"""
        with self._lock:
            if source is not None and self._source not in (None, source):
                return
            self._moving = False
            self._pending = False
            self._pending_since = 0.0
            self._settled = 0
            self._source = None

    def mark_paused(self) -> None:
        """标记运动内核进入暂停状态。"""
        with self._lock:
            self._paused = True

    def clear_paused(self) -> None:
        """清除暂停标志（stop 已清理暂停轨迹）。"""
        with self._lock:
            self._paused = False

    def mark_resumed(self) -> None:
        """恢复运动：清除暂停状态。"""
        with self._lock:
            self._paused = False
            self._moving = True
            self._pending = True
            self._pending_since = time.monotonic()
            self._settled = 0
            self._source = None

    def mark_jog_started(self) -> None:
        """点动已启动（StartJog 成功）。"""
        with self._lock:
            now = time.monotonic()
            self._jog_active = True
            self._last_jog_utc = now
            self._jog_stopped_utc = 0.0
            self._moving = True
            self._pending = True
            self._pending_since = now
            self._settled = 0
            self._source = self.SOURCE_JOG

    def mark_jog_heartbeat(self) -> None:
        """点动心跳成功：刷新点动存活时间（仅对已启动的点动生效）。"""
        with self._lock:
            if self._jog_active:
                self._last_jog_utc = time.monotonic()

    def mark_jog_stopped(self) -> None:
        """点动已停止（StopJog 成功），不影响其它路径运动的活跃状态。"""
        with self._lock:
            self._jog_active = False
            self._last_jog_utc = 0.0
            self._jog_stopped_utc = time.monotonic()
            if self._source == self.SOURCE_JOG:
                self._moving = False
                self._pending = False
                self._pending_since = 0.0
                self._settled = 0
                self._source = None

    def mark_motion_command_failed(self) -> None:
        """运动指令被控制器拒绝：运动内核可能已进入暂停状态。"""
        with self._lock:
            self._pending = False
            self._paused = True

    def reset(self) -> None:
        """控制器运动状态被整体清除（下使能 / 上使能）。"""
        with self._lock:
            self._paused = False
            self._moving = False
            self._pending = False
            self._pending_since = 0.0
            self._settled = 0
            self._source = None
            self._jog_active = False
            self._last_jog_utc = 0.0
            self._jog_stopped_utc = 0.0
            self._cri_moving = False

    def on_cri(self, status: CriStatus) -> None:
        """
        用 CRI 状态刷新运动活跃状态 / 捕获运动中的异常。

        仅在本地已有运动（``_moving`` / ``_pending``）时读取
        ``collision_stop`` / ``has_alarm``，避免静止时的既有报警被误判为
        「暂停中的运动」而触发多余 stop。报警出现在运动停止后的第一帧同样有效。
        """
        with self._lock:
            self._last_cri_utc = time.monotonic()
            self._cri_moving = bool(status.is_moving)

            abnormal = status.collision_stop or status.has_alarm
            if self._source != self.SOURCE_JOG and abnormal and (self._moving or self._pending):
                # 报错瞬间机器人可能已经停下：下一帧 CRI 看到的是
                # InMotion=False + 碰撞/报警，同样要判定为暂停。
                self._paused = True

            if status.is_moving:
                self._moving = True
                self._pending = False
                self._settled = 0
                return

            if not (self._moving or self._pending):
                return

            if self._pending and (time.monotonic() - self._pending_since) < self.start_grace:
                # 指令刚下发，控制器可能还在规划；不要把启动前的静止当成结束。
                return

            self._settled += 1
            if self._settled >= self.settle_samples:
                # 无法区分「正常到达 / 外部停止 / 暂停」，统一按运动结束处理；
                # 暂停标志只由显式信号（PauseRobotMotion / 报错 / 碰撞）置位。
                self._moving = False
                self._pending = False
                self._settled = 0
                self._source = None
