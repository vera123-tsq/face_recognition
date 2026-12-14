"""在树莓派上单独运行 python3 verify_camera_reconnect.py，运行前关闭占用摄像头的应用。"""
import multiprocessing as mp
import os
import signal
import time

from camera_stream import AsyncCameraStream
from config import CAMERA_RETRY_INTERVAL_SEC, CAMERA_START_TIMEOUT_SEC, CAMERA_TIMEOUT_SEC


def wait_for(check, timeout, failure):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if check():
            return
        time.sleep(0.05)
    raise RuntimeError(failure)


def main():
    if not hasattr(signal, "SIGSTOP"):
        raise SystemExit("请在树莓派 Linux 上运行本脚本")
    cam = AsyncCameraStream().start()
    try:
        wait_for(lambda: cam.online and cam.capture_fps > 0, CAMERA_START_TIMEOUT_SEC + 5,
                 "没有获取稳定画面，请检查摄像头配置、依赖和设备占用")
        children = [p for p in mp.active_children() if p.name == "camera-reader"]
        if len(children) != 1:
            raise RuntimeError("无法确定唯一的采集子进程，取消测试")
        reader = children[0]
        fid, frame = cam.read()
        if frame is None:
            raise RuntimeError("测试前已断流，请检查摄像头")
        print(f"1/3 在线  {cam.backend}  帧号 {fid}  {cam.capture_fps} FPS")
        # 只暂停本脚本创建的采集进程。监控线程应自动清理它并重新打开设备。
        os.kill(reader.pid, signal.SIGSTOP)
        wait_for(lambda: not cam.online, CAMERA_TIMEOUT_SEC + 3, "未检测到断流")
        if cam.read()[1] is not None or cam.capture_fps != 0:
            raise RuntimeError("断流后仍返回缓存帧或旧帧率")
        print("2/3 已检测到断流，缓存已清空，FPS 为 0")
        wait_for(lambda: cam.online and cam.capture_fps > 0,
                 2 * (CAMERA_START_TIMEOUT_SEC + CAMERA_RETRY_INTERVAL_SEC + 3),
                 "未自动重连，请检查摄像头驱动和日志")
        new_id, frame = cam.read()
        if frame is None or new_id <= fid:
            raise RuntimeError("重连后没有获得新帧")
        print(f"3/3 PASS  已自动恢复  {cam.backend}  帧号 {new_id}  {cam.capture_fps} FPS")
    finally:
        cam.stop()


if __name__ == "__main__":
    main()
