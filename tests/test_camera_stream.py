"""无摄像头测试：用可控的假驱动运行实际的监控线程、子进程和共享内存。"""
import time
import unittest
from unittest.mock import patch

import numpy as np

import camera_stream as cam

# 保存原函数，避免测试中对入口的替换造成递归。
_worker = cam._capture_worker


class _FakeCapture:
    def __init__(self, mode):
        self.mode = mode
        self.n = 0

    def read(self):
        time.sleep(0.02)
        self.n += 1
        if self.mode == "no_start":
            return False, None
        if self.n > 2 and self.mode == "block":
            time.sleep(60)
        if self.n > 2 and self.mode == "error":
            raise RuntimeError("fake read error")
        if self.n > 2 and self.mode == "empty":
            return False, None
        if self.n == 2 and self.mode == "live":
            return False, None
        return True, np.full((6, 8, 3), 42, dtype=np.uint8)

    def release(self):
        pass


def _simulate(mode, *args):
    with patch.object(cam, "_open_camera", return_value=(_FakeCapture(mode), "mock")):
        _worker(*args)


def _live(*args):
    _simulate("live", *args)


def _blocked(*args):
    _simulate("block", *args)


def _empty(*args):
    _simulate("empty", *args)


def _error(*args):
    _simulate("error", *args)


def _no_start(*args):
    _simulate("no_start", *args)


class CameraTest(unittest.TestCase):
    def setUp(self):
        self.stream = cam.AsyncCameraStream(8, 6, flip_h=False)
        params = patch.multiple(cam, CAMERA_RETRY_INTERVAL_SEC=0.3,
                                CAMERA_TIMEOUT_SEC=0.5, CAMERA_START_TIMEOUT_SEC=5.0)
        params.start()
        self.addCleanup(params.stop)
        self.addCleanup(self.stream.stop)

    def wait_for(self, check, timeout=10):
        deadline = time.monotonic() + timeout
        while not check():
            if time.monotonic() >= deadline:
                self.fail(f"状态等待超时: {self.stream.backend}")
            time.sleep(0.01)

    def check_recovery(self, fault):
        s = self.stream
        with patch.object(cam, "_capture_worker", fault):
            s.start()
            self.wait_for(lambda: s.online)
            fid, frame = s.read()
            self.assertEqual(frame.shape, (6, 8, 3))
            self.assertGreater(fid, 0)
            self.wait_for(lambda: not s.online)
            self.assertEqual(s.read(), (0, None))
            self.assertEqual(s.capture_fps, 0)
        with patch.object(cam, "_capture_worker", _live):
            self.wait_for(lambda: s.online)
            self.assertGreater(s.read()[0], fid)
            self.wait_for(lambda: s.capture_fps > 0)

    def test_blocking_driver(self):
        self.check_recovery(_blocked)

    def test_empty_frames(self):
        self.check_recovery(_empty)

    def test_read_exception(self):
        self.check_recovery(_error)

    def test_first_frame_timeout(self):
        s = self.stream
        with patch.object(cam, "CAMERA_START_TIMEOUT_SEC", 1.5), patch.object(cam, "_capture_worker", _no_start):
            s.start()
            self.wait_for(lambda: "离线" in s.backend)
            self.assertEqual(s.read(), (0, None))
        with patch.object(cam, "_capture_worker", _live):
            self.wait_for(lambda: s.online)

    def test_stop_during_backoff(self):
        s = self.stream
        with patch.object(cam, "_capture_worker", _error), patch.object(cam, "CAMERA_RETRY_INTERVAL_SEC", 30):
            s.start()
            self.wait_for(lambda: "离线" in s.backend)
            s.stop()
            self.assertIsNone(s._thread)
            self.assertFalse(s.online)

    def test_stop_restart_and_frame_copy(self):
        s = self.stream
        with patch.object(cam, "_capture_worker", _live):
            s.start()
            self.wait_for(lambda: s.online)
            fid, frame = s.read()
            frame.fill(0)
            self.assertTrue(np.all(s.read()[1] == 42))
            s.stop()
            self.assertEqual(s.read(), (0, None))
            s.start()
            self.wait_for(lambda: s.online)
            self.assertGreater(s.read()[0], fid)


if __name__ == "__main__":
    unittest.main()
