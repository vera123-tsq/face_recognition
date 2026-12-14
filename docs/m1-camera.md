# 成员①  摄像头断流与重连验证

在项目根目录运行。先关闭占用摄像头的应用，例如正在运行的 app.py。无需拔插 CSI 排线或下载人脸识别模型。

## 1. 无硬件模拟测试

需要 Python 3 和 NumPy。测试覆盖了空帧、读取抛异常、读取阻塞、首帧超时、等待重试时退出、停止后再次启动。

```bash
python3 -m unittest discover -s tests -p test_camera_stream.py -v
```

预期最后显示 `Ran 6 tests` 和 `OK`。测试过程中出现的断流与重试日志来自模拟驱动。

## 2. 树莓派真机测试

```bash
rpicam-hello --list-cameras
python3 verify_camera_reconnect.py
```

先确认设备列表中有 IMX219。脚本等待首帧及有效采集帧率，然后暂停自身创建的采集进程，模拟驱动读取卡住。通过条件为离线期间不返回缓存画面、采集 FPS 降到 0，随后能获得更大的帧号与正帧率。看到 `3/3 PASS` 表示通过。记录恢复前后的后端名称，验证 CSI 时应均为 Picamera2。此测试模拟采集进程卡住，无法验证损坏的排线或硬件是否可用。

## 3. Web 联调

真机测试结束后，在已配置好项目依赖的环境中执行 `python3 app.py`。打开树莓派的 5000 端口，查看摄像头状态和实时画面。访问 `/api/status` 可查看 `camera_online`、`camera_backend`、`capture_fps` 和 `fps`。离线时网页隐藏旧画面，禁止保存旧截图，恢复后继续推流。

## 行为和参数

- 保留 `AsyncCameraStream().start()`、`read()`、`stop()` 接口。启动异步进行，未收到首帧或已离线时返回 `(0, None)`。使用 spawn 的脚本应在 `if __name__ == "__main__":` 保护下启动采集。
- 采集进程独占硬件，监控线程用单调时钟检测超时。共享内存只保留一帧，处理端无需排队读取旧帧。退出时先请求释放设备，阻塞不退时终止本次子进程，确认退出后才重新打开设备。
- config.py 中 `CAMERA_START_TIMEOUT_SEC` 默认 10 秒，`CAMERA_TIMEOUT_SEC` 默认 3 秒。空帧持续到超时才判定断流。设备打开失败、读取异常或子进程退出时直接进入重试。清理完成后等待 `CAMERA_RETRY_INTERVAL_SEC`（默认 2 秒），直到恢复或主动停止。
- 断流判断依据是没有成功交付新帧。镜头被遮挡或画面静止时，设备仍可能输出新帧。
