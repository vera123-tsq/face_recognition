# -*- coding: utf-8 -*-
"""
download_liveness_model.py —— [成员④] 下载轻量化 AI 活体防伪 ONNX 模型（MiniFASNetV2 + MiniFASNetV1SE）
说明：
  - 优先使用国内直连高速镜像（hf-mirror / ghfast），超时自动切换，下载完自动用 OpenCV DNN 校验；
  - 只需成功下载 1 个或 2 个模型即可直接启动 liveness.py v4.0！
"""
import sys
import urllib.request
from pathlib import Path

import cv2

from config import MODELS_DIR, ensure_dirs

LIVENESS_MODELS = [
    {
        "name": "MiniFASNetV2 (scale=2.7, 人脸与材质防伪)",
        "dest": MODELS_DIR / "2.7_80x80_MiniFASNetV2.onnx",
        "min_bytes": 400_000,
        "urls": [
            "https://hf-mirror.com/garciafido/minifasnet-v2-anti-spoofing-onnx/resolve/main/minifasnet_v2.onnx",
            "https://ghfast.top/https://github.com/yakhyo/face-anti-spoofing/releases/latest/download/MiniFASNetV2.onnx",
            "https://hf-mirror.com/danelcsb/face/resolve/main/minifasnet_v2.onnx",
            "https://github.com/yakhyo/face-anti-spoofing/releases/latest/download/MiniFASNetV2.onnx",
            "https://huggingface.co/garciafido/minifasnet-v2-anti-spoofing-onnx/resolve/main/minifasnet_v2.onnx",
        ],
    },
    {
        "name": "MiniFASNetV1SE (scale=4.0, 手机边框与环境防伪)",
        "dest": MODELS_DIR / "4_0_0_80x80_MiniFASNetV1SE.onnx",
        "min_bytes": 400_000,
        "urls": [
            "https://ghfast.top/https://github.com/yakhyo/face-anti-spoofing/releases/latest/download/MiniFASNetV1SE.onnx",
            "https://github.com/yakhyo/face-anti-spoofing/releases/latest/download/MiniFASNetV1SE.onnx",
        ],
    },
]


def _verify_onnx(path: Path) -> bool:
    try:
        net = cv2.dnn.readNetFromONNX(str(path))
        return not net.empty()
    except Exception as exc:
        print(f"    [校验失败] OpenCV DNN 无法加载该 ONNX: {exc}")
        return False


def download_file(url: str, dest: Path, min_bytes: int) -> bool:
    tmp = dest.with_suffix(dest.suffix + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            total = int(resp.headers.get("Content-Length", "0") or "0")
            downloaded = 0
            with tmp.open("wb") as f:
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    f.write(chunk)
                    downloaded += len(chunk)
                    if total > 0:
                        pct = downloaded * 100.0 / total
                        sys.stdout.write(f"\r    下载进度: {pct:5.1f}% ({downloaded / 1024:.0f} / {total / 1024:.0f} KB)")
                        sys.stdout.flush()
            print()
        if tmp.stat().st_size < min_bytes:
            print(f"    [警告] 文件过小 ({tmp.stat().st_size} bytes)，切换下一个镜像...")
            tmp.unlink(missing_ok=True)
            return False
        if not _verify_onnx(tmp):
            tmp.unlink(missing_ok=True)
            return False
        tmp.replace(dest)
        return True
    except Exception as exc:
        print(f"\n    [失败] {exc}")
        tmp.unlink(missing_ok=True)
        return False


def main():
    ensure_dirs()
    loaded = 0
    for item in LIVENESS_MODELS:
        dest: Path = item["dest"]
        if dest.exists() and dest.stat().st_size >= item["min_bytes"] and _verify_onnx(dest):
            print(f"[已就绪] {item['name']} ({dest.stat().st_size / 1024 / 1024:.2f} MB)")
            loaded += 1
            continue
        print(f"[准备下载] {item['name']}")
        for url in item["urls"]:
            print(f"  尝试地址: {url}")
            if download_file(url, dest, item["min_bytes"]):
                print(f"  [成功] 已保存并验证通过: {dest}")
                loaded += 1
                break

    if loaded > 0:
        print(f"\n✅ 活体防伪 AI 模型已就绪（共 {loaded}/{len(LIVENESS_MODELS)} 个）！现在可直接启动 python3 app.py")
    else:
        print(f"\n❌ 下载失败，请检查网络或手动将 MiniFASNetV2.onnx 放入 {MODELS_DIR}")


if __name__ == "__main__":
    main()
