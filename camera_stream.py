# -*- coding: utf-8 -*-
"""成员①：由后台线程监控独立采集进程，避免驱动阻塞拖住 Web 服务。"""
import multiprocessing as mp
import threading
import time
from contextlib import suppress
from pathlib import Path

import numpy as np

from config import (
    CAMERA_RETRY_INTERVAL_SEC, CAMERA_START_TIMEOUT_SEC, CAMERA_TIMEOUT_SEC,
    FRAME_HEIGHT, FRAME_WIDTH, TARGET_FPS,
)


def read_pi_cpu_temp() -> float:
    """读取树莓派 CPU 温度（℃），非 Linux 环境返回 0.0。"""
    temp_path = Path("/sys/class/thermal/thermal_zone0/temp")
    try:
        return round(int(temp_path.read_text().strip()) / 1000.0, 1)
    except (OSError, ValueError):
        return 0.0


def _open_camera(width, height):
    """仅在子进程内访问硬件，保持 Picamera2 优先、OpenCV 回退。"""
    try:
        from picamera2 import Picamera2
    except ImportError:
        Picamera2 = None

    if Picamera2 is not None:
        camera = None
        try:
            camera = Picamera2()
            main = {"size": (width, height), "format": "RGB888"}
            try:
                cfg = camera.create_preview_configuration(main=main, controls={"FrameRate": TARGET_FPS})
            except (TypeError, ValueError, RuntimeError):
                cfg = camera.create_preview_configuration(main=main)
            camera.configure(cfg)
            camera.start()
            time.sleep(0.5)
            return camera, "Picamera2"
        except Exception as exc:
            print(f"[Camera] Picamera2 启动失败，尝试 OpenCV: {exc}", flush=True)
            if camera is not None:
                with suppress(Exception):
                    camera.close()

    import cv2
    cap = cv2.VideoCapture(0)
    try:
        if not cap.isOpened():
            raise RuntimeError("无法打开摄像头，请检查设备配置或占用情况")
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
        cap.set(cv2.CAP_PROP_FPS, TARGET_FPS)
        return cap, "OpenCV VideoCapture(0)"
    except Exception:
        cap.release()
        raise


def _capture_worker(conn, buffer, width, height, flip_h):
    """共享内存只放一帧。父进程确认已复制后才可覆盖，管道只传控制消息。"""
    camera = None
    try:
        dst = np.frombuffer(buffer, np.uint8).reshape(height, width, 3)
        camera, backend = _open_camera(width, height)
        if flip_h:
            dst = dst[:, ::-1, :]
        while not conn.poll():
            if backend == "Picamera2":
                frame = camera.capture_array()
            else:
                ok, frame = camera.read()
                if not ok:
                    frame = None
            if frame is None or not frame.size:
                # 允许瞬时空帧，持续断流由父进程统一处理。
                if conn.poll(0.03):
                    break
                continue
            if frame.shape[:2] != (height, width):
                import cv2
                frame = cv2.resize(frame, (width, height))
            np.copyto(dst, frame)
            conn.send((True, backend))
            if not conn.recv():
                break
    except (EOFError, BrokenPipeError):
        pass
    except Exception as exc:
        with suppress(OSError):
            conn.send((False, str(exc)[:300]))
    finally:
        conn.close()
        if camera is not None:
            if backend == "Picamera2":
                with suppress(Exception):
                    camera.stop()
                camera.close()
            else:
                camera.release()


def _shutdown_worker(proc, conn):
    """先请求正常退出，驱动卡死时只终止本次启动的采集进程。"""
    with suppress(OSError):
        conn.send(False)
    conn.close()
    proc.join(0.5)
    if proc.is_alive():
        proc.terminate()
        proc.join(0.5)
    if proc.is_alive():
        proc.kill()
        # 内核尚未释放设备时不允许另一进程并发打开同一摄像头。
        proc.join()
    proc.close()


class AsyncCameraStream:
    def __init__(self, width: int = FRAME_WIDTH, height: int = FRAME_HEIGHT, flip_h: bool = True):
        self.width = width
        self.height = height
        self.flip_h = flip_h
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        self._frame_id = 0
        self._offline("摄像头已停止")

    def _offline(self, status):
        with self._lock:
            self._frame = None
            self._backend = status
            self._capture_fps = 0.0

    @property
    def online(self) -> bool:
        with self._lock:
            return self._frame is not None

    @property
    def backend(self) -> str:
        with self._lock:
            return self._backend

    @property
    def capture_fps(self) -> float:
        with self._lock:
            return self._capture_fps

    def start(self):
        if self._thread is not None and self._thread.is_alive():
            if self._stop.is_set():
                raise RuntimeError("旧采集进程尚未退出")
            return self
        self._offline("摄像头启动中")
        self._stop.clear()
        self._thread = threading.Thread(target=self._capture_loop, daemon=True, name="camera-monitor")
        self._thread.start()
        return self

    def _capture_loop(self):
        # spawn 避免在已有 OpenCV/Flask 线程的进程中 fork。
        ctx = mp.get_context("spawn")
        while not self._stop.is_set():
            try:
                self._session(ctx)
            except Exception as exc:
                if not self._stop.is_set():
                    print(f"[Camera] {exc}，{CAMERA_RETRY_INTERVAL_SEC:g} 秒后重试", flush=True)
            if self._stop.wait(CAMERA_RETRY_INTERVAL_SEC):
                break

    def _session(self, ctx):
        buf = ctx.RawArray("B", self.width * self.height * 3)
        shared = np.frombuffer(buf, np.uint8).reshape(self.height, self.width, 3)
        parent, child = ctx.Pipe()
        proc = ctx.Process(target=_capture_worker, daemon=True, name="camera-reader",
                           args=(child, buf, self.width, self.height, self.flip_h))
        try:
            proc.start()
            child.close()
            deadline = time.monotonic() + CAMERA_START_TIMEOUT_SEC
            first = True
            count = 0
            while not self._stop.is_set():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("等待首帧超时" if first else "摄像头断流")
                if not parent.poll(min(0.1, remaining)):
                    continue
                try:
                    ok, message = parent.recv()
                except EOFError:
                    raise RuntimeError("采集进程已退出") from None
                if not ok:
                    raise RuntimeError(f"采集失败: {message}")
                frame = shared.copy()
                parent.send(True)
                now = time.monotonic()
                deadline = now + CAMERA_TIMEOUT_SEC
                if first:
                    print(f"[Camera] 已连接 {message}，采集进程 PID={proc.pid}", flush=True)
                    first = False
                    since = now
                else:
                    count += 1
                with self._lock:
                    if self._stop.is_set():
                        break
                    self._backend = message
                    self._frame = frame
                    self._frame_id += 1
                    if now - since >= 1.0:
                        self._capture_fps = round(count / (now - since), 1)
                        count = 0
                        since = now
        finally:
            self._offline("摄像头已停止" if self._stop.is_set() else "摄像头离线，正在重连")
            child.close()
            if proc.pid is not None:
                _shutdown_worker(proc, parent)
            else:
                parent.close()

    def read(self):
        """返回 (frame_id, frame_bgr_copy)。离线时不返回旧帧，重连后帧号递增。"""
        with self._lock:
            fid, frame = self._frame_id, self._frame
        return (0, None) if frame is None else (fid, frame.copy())

    def stop(self):
        self._stop.set()
        self._offline("摄像头已停止")
        if self._thread is not None:
            self._thread.join(timeout=3.0)
            if self._thread.is_alive():
                print("[Camera] 仍在等待旧采集进程退出，已禁止重复启动。", flush=True)
                return
            self._thread = None
