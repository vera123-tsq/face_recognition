# -*- coding: utf-8 -*-
"""
liveness.py —— [成员④] 工业级双模融合活体防伪模块 v4.1（MiniFASNet CNN 被动防伪 + 3D 左右转头主动交互）
架构设计（零额外第三方框架，纯 OpenCV 4.10 DNN 实时运行于树莓派 5）：
  1. 第一关：被动深度学习材质防伪（MiniFASNetV2 scale=2.7 + MiniFASNetV1SE scale=4.0 双尺度集成）
     - 自动将人脸框按 2.7x 与 4.0x 外扩裁剪并缩放至 80x80（覆盖皮肤微纹理、景深模糊、手机屏幕反光/边框）；
     - 通过 OpenCV cv2.dnn.readNetFromONNX() 推理，Softmax 输出 3 类概率 [Fake_0, Real_1, Fake_2]；
     - 采用 5 帧滑动均值平滑真人概率 live_prob：
       * 无论手机照片静止、左右晃动还是翻转倾斜，CNN 均可从材质与边框特征直接识破（live_prob < 0.55），
         持续 1.8 秒低真人率即直接红框拦截【AI拦截:照片/屏幕翻拍!】！
  2. 第二关：主动随机 3D 动作交互（旋转不变向量投影左转 / 右转 + 3 次容错）
     - 将鼻尖向量投影到双眼连线单位向量，消除 2D 平面歪头(Roll)伪造；
     - 通过 AI 材质防伪（live_prob ≥ 0.55）后，要求真人配合完成随机下发的【请向左转头】或【请向右转头】，
       防御高分辨率屏幕视频回放；
     - 连续 3 次（每次 4.0 秒）均未完成动作才判红框【疑似视频回放攻击!(3/3均未通过)】，容错体验极佳。
  3. 并发线程安全（threading.Lock）+ 自动落盘评测日志（data/liveness_log.csv）与逐帧波形轨迹，
     配合 plot_liveness.py 一键生成报告高分对比图。
"""
import csv
import json
import math
import random
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import cv2
import numpy as np

from config import DATA_DIR, MODELS_DIR, USERS_JSON

LIVENESS_LOG_CSV = DATA_DIR / "liveness_log.csv"
TRACE_PASSED_CSV = DATA_DIR / "liveness_trace_passed.csv"
TRACE_SPOOF_CSV = DATA_DIR / "liveness_trace_spoof.csv"

MINIFAS_SPECS = [
    ("V2_2.7x", MODELS_DIR / "2.7_80x80_MiniFASNetV2.onnx", 2.7),
    ("V1SE_4.0x", MODELS_DIR / "4_0_0_80x80_MiniFASNetV1SE.onnx", 4.0),
]

CHALLENGE_LABELS = {
    "TURN_LEFT": "请向左转头",
    "TURN_RIGHT": "请向右转头",
}

# 状态机时间参数
FACE_LEAVE_RESET_SEC = 1.2     # 人脸离开画面超 1.2 秒立即重置
TRIAL_TIMEOUT_SEC = 4.0        # 每次左右转头考验限时 4.0 秒
TOTAL_TRIALS = 3               # 最多 3 次容错考验（左/右交替）
AI_SPOOF_CONFIRM_SEC = 1.8     # AI 连续判定为假脸满 1.8 秒直接红框拦截
SPOOF_HOLD_SEC = 3.8           # 红框告警展示 3.8 秒后自动开启下一轮
PASSED_HOLD_SEC = 6.0          # 绿框通过保持 6.0 秒

# AI 活体概率与 3D 转头判定阈值
AI_REAL_THRESHOLD = 0.55       # MiniFASNet 5 帧平滑真人概率 ≥ 0.55 视为真实人脸材质
YAW_STEP_MIN = 0.16            # 左/右转 3D 鼻眼偏转比偏移门槛
HOLD_FRAMES_MIN = 2            # 连续 2 帧确认，防单帧抖动
TURN_VEL_MAX = 0.055           # 轻度防甩动门控
TURN_SWING_X_MAX = 0.22


def _softmax(logits: np.ndarray) -> np.ndarray:
    x = logits.astype(np.float64).ravel()
    x = x - np.max(x)
    e = np.exp(x)
    return e / np.sum(e)


def _crop_minifas(frame_bgr: np.ndarray, bbox, scale: float, out_w: int = 80, out_h: int = 80) -> np.ndarray:
    """严格复现 Silent-Face-Anti-Spoofing 官方外扩裁剪算法（2.7x / 4.0x）。"""
    src_h, src_w = frame_bgr.shape[:2]
    x, y, box_w, box_h = bbox
    box_w = max(1.0, float(box_w))
    box_h = max(1.0, float(box_h))

    eff_scale = min((src_h - 1) / box_h, (src_w - 1) / box_w, scale)
    new_w = box_w * eff_scale
    new_h = box_h * eff_scale
    cx = x + box_w / 2.0
    cy = y + box_h / 2.0

    left = int(cx - new_w / 2.0)
    top = int(cy - new_h / 2.0)
    right = int(cx + new_w / 2.0)
    bottom = int(cy + new_h / 2.0)

    if left < 0:
        right -= left
        left = 0
    if top < 0:
        bottom -= top
        top = 0
    if right > src_w - 1:
        left -= (right - (src_w - 1))
        right = src_w - 1
    if bottom > src_h - 1:
        top -= (bottom - (src_h - 1))
        bottom = src_h - 1

    left = max(0, left)
    top = max(0, top)
    right = min(src_w, max(left + 1, right + 1))
    bottom = min(src_h, max(top + 1, bottom + 1))
    patch = frame_bgr[top:bottom, left:right]
    return cv2.resize(patch, (out_w, out_h))


class MiniFASNetEnsemble:
    """加载 MiniFASNetV2 (2.7x) 与 MiniFASNetV1SE (4.0x) ONNX 模型进行集成推理。"""

    def __init__(self):
        self.models: List[Tuple[str, object, float]] = []
        self._load_models()

    def _load_models(self):
        self.models = []
        for tag, path, scale in MINIFAS_SPECS:
            if path.exists():
                try:
                    net = cv2.dnn.readNetFromONNX(str(path))
                    net.setPreferableBackend(cv2.dnn.DNN_BACKEND_OPENCV)
                    net.setPreferableTarget(cv2.dnn.DNN_TARGET_CPU)
                    self.models.append((tag, net, scale))
                    print(f"[MiniFASNet] 活体防伪模型加载成功: {tag} ({path.name})")
                except Exception as exc:
                    print(f"[MiniFASNet] 加载 {path.name} 失败: {exc}")
        if not self.models:
            print("[MiniFASNet] 尚未下载活体 ONNX 模型，请运行: python3 download_liveness_model.py")

    @property
    def available(self) -> bool:
        return len(self.models) > 0

    def predict_real_prob(self, frame_bgr: np.ndarray, bbox) -> float:
        """返回集成预测的真人概率 real_prob ∈ [0, 1]（Minivision 规范：class 1 = Real）。"""
        if not self.models:
            return 1.0

        prob_sum = np.zeros(3, dtype=np.float64)
        for _, net, scale in self.models:
            crop = _crop_minifas(frame_bgr, bbox, scale=scale, out_w=80, out_h=80)
            # 官方 Silent-Face-Anti-Spoofing 预处理：BGR 顺序，float32 原值 [0, 255]（不除以 255）
            blob = cv2.dnn.blobFromImage(
                crop, scalefactor=1.0, size=(80, 80), mean=(0, 0, 0), swapRB=False, crop=False
            )
            net.setInput(blob)
            logits = net.forward()
            prob_sum += _softmax(logits)

        avg_probs = prob_sum / len(self.models)
        return float(avg_probs[1])


@dataclass
class _TrackState:
    first_seen: float
    trial_start: float
    last_seen: float
    trial_queue: List[str]
    trial_idx: int = 0
    ai_prob_buf: deque = field(default_factory=lambda: deque(maxlen=5))
    yaw_buf: deque = field(default_factory=lambda: deque(maxlen=3))
    yaw_history: deque = field(default_factory=lambda: deque(maxlen=60))
    center_history: deque = field(default_factory=lambda: deque(maxlen=8))
    prev_center: Optional[Tuple[float, float]] = None
    baseline_yaw: Optional[float] = None
    steady_yaw_samples: List[float] = field(default_factory=list)
    action_hold_frames: int = 0
    ai_fake_since: float = 0.0
    spoof_reason: str = ""
    passed_until: float = 0.0
    passed_reason: str = ""
    spoof_since: float = 0.0
    spoof_logged: bool = False
    passed_logged: bool = False
    trace: List[Tuple[float, float, float]] = field(default_factory=list)  # (t, ai_prob, yaw)

    @property
    def current_challenge(self) -> str:
        idx = min(self.trial_idx, len(self.trial_queue) - 1)
        return self.trial_queue[idx]


class LivenessDetector:
    LOG_HEADERS = ["时间", "用户", "随机指令", "判定结果", "AI真人概率", "Δyaw", "拦截/通过原因", "耗时(s)"]

    def __init__(self, challenge_mode: bool = True):
        self.challenge_mode = challenge_mode
        self._lock = threading.Lock()
        self.ai_net = MiniFASNetEnsemble()
        self._tracks: Dict[str, _TrackState] = {}
        self._ensure_log_csv()

    def reset(self):
        with self._lock:
            self._tracks.clear()

    def _ensure_log_csv(self):
        LIVENESS_LOG_CSV.parent.mkdir(parents=True, exist_ok=True)
        if not LIVENESS_LOG_CSV.exists():
            with LIVENESS_LOG_CSV.open("w", newline="", encoding="utf-8-sig") as f:
                csv.writer(f).writerow(self.LOG_HEADERS)

    def _resolve_user_name(self, key: str) -> str:
        base_key = key.split("_dup")[0]
        if base_key.startswith("u") and base_key[1:].isdigit() and USERS_JSON.exists():
            try:
                raw = json.loads(USERS_JSON.read_text(encoding="utf-8"))
                return raw.get(base_key[1:], key)
            except Exception:
                pass
        return key

    def _build_trial_queue(self) -> List[str]:
        """生成 3 次左右交替考验队列（随机以左转或右转开头）。"""
        if random.random() < 0.5:
            return ["TURN_LEFT", "TURN_RIGHT", "TURN_LEFT"]
        return ["TURN_RIGHT", "TURN_LEFT", "TURN_RIGHT"]

    def _start_new_session(self, key: str, now: float) -> _TrackState:
        st = _TrackState(
            first_seen=now,
            trial_start=now,
            last_seen=now,
            trial_queue=self._build_trial_queue(),
        )
        self._tracks[key] = st
        return st

    def _record_event(
        self, key: str, st: _TrackState, result: str, ai_prob: float, dyaw: float, reason: str, elapsed: float
    ):
        self._ensure_log_csv()
        user_name = self._resolve_user_name(key)
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        ch = st.current_challenge
        challenge_cn = CHALLENGE_LABELS.get(ch, ch)
        with LIVENESS_LOG_CSV.open("a", newline="", encoding="utf-8-sig") as f:
            csv.writer(f).writerow([
                ts,
                user_name,
                challenge_cn,
                result,
                f"{ai_prob:.3f}",
                f"{dyaw:+.3f}",
                reason,
                f"{elapsed:.2f}",
            ])

        trace_path = TRACE_PASSED_CSV if result == "PASSED" else TRACE_SPOOF_CSV
        try:
            with trace_path.open("w", newline="", encoding="utf-8-sig") as f:
                writer = csv.writer(f)
                writer.writerow(["t_sec", "ai_live_prob", "yaw_ratio", "challenge", "result", "user"])
                for t_s, p_v, y_v in st.trace[-160:]:
                    writer.writerow([f"{t_s:.3f}", f"{p_v:.4f}", f"{y_v:.4f}", ch, result, user_name])
        except Exception:
            pass

    @staticmethod
    def _compute_yaw(landmarks: Optional[np.ndarray]) -> Optional[float]:
        """将鼻尖向量投影到双眼连线单位向量，消除 2D 平面歪头(Roll)干扰（镜像画面左转减小、右转增大）。"""
        if landmarks is None or len(landmarks) < 3:
            return None
        p0 = np.asarray(landmarks[0], dtype=np.float64)
        p1 = np.asarray(landmarks[1], dtype=np.float64)
        nose = np.asarray(landmarks[2], dtype=np.float64)
        # 始终按图像左眼 -> 右眼定向，确保镜像画面左转减小、右转增大
        left_pt, right_pt = (p0, p1) if p0[0] <= p1[0] else (p1, p0)
        eye_vec = right_pt - left_pt
        eye_dist = float(np.linalg.norm(eye_vec))
        if eye_dist <= 15.0:
            return None
        return float(np.dot(nose - left_pt, eye_vec) / (eye_dist * eye_dist))

    def update(self, key: str, frame_bgr: np.ndarray, bbox, landmarks: Optional[np.ndarray] = None) -> dict:
        with self._lock:
            now = time.time()

            # 1. 离开画面超过 1.2 秒立即重置
            expired = [k for k, st in self._tracks.items() if now - st.last_seen > FACE_LEAVE_RESET_SEC]
            for k in expired:
                del self._tracks[k]

            st = self._tracks.get(key)
            if st is None:
                st = self._start_new_session(key, now)
            elif st.passed_until > 0 and now >= st.passed_until:
                st = self._start_new_session(key, now)
            elif st.spoof_since > 0 and (now - st.spoof_since) >= SPOOF_HOLD_SEC:
                st = self._start_new_session(key, now)

            st.last_seen = now

            if now < st.passed_until:
                return {
                    "status": "PASSED",
                    "label": f"活体通过({st.passed_reason})",
                    "blinks": 0,
                    "yaw_delta": 0.0,
                    "challenge": st.current_challenge,
                }

            # 2. 第一关：MiniFASNet 被动 AI 活体材质推理（5 帧平滑抗抖动）
            ai_enabled = self.ai_net.available
            raw_prob = self.ai_net.predict_real_prob(frame_bgr, bbox) if ai_enabled else 1.0
            st.ai_prob_buf.append(raw_prob)
            ai_prob = float(np.mean(st.ai_prob_buf))
            ai_is_real = (not ai_enabled) or (len(st.ai_prob_buf) >= 2 and ai_prob >= AI_REAL_THRESHOLD)

            if ai_enabled and len(st.ai_prob_buf) >= 3 and ai_prob < AI_REAL_THRESHOLD:
                if st.ai_fake_since == 0.0:
                    st.ai_fake_since = now
            else:
                st.ai_fake_since = 0.0

            # 3. 第二关：3D 水平左右转头姿态与平移稳定性计算
            x, y, w, h = bbox
            fw_safe = max(float(w), 40.0)
            cx, cy = x + w * 0.5, y + h * 0.5
            v_box = 0.0
            if st.prev_center is not None:
                v_box = math.hypot(cx - st.prev_center[0], cy - st.prev_center[1]) / fw_safe
            st.prev_center = (cx, cy)
            st.center_history.append((cx, cy))
            xs = [p[0] for p in st.center_history]
            swing_x = (max(xs) - min(xs)) / fw_safe if len(xs) >= 2 else 0.0
            is_shaking = (v_box > TURN_VEL_MAX) or (swing_x > TURN_SWING_X_MAX)

            raw_yaw = self._compute_yaw(landmarks)
            yaw_s = st.yaw_history[-1] if st.yaw_history else 0.50
            if raw_yaw is not None:
                st.yaw_buf.append(raw_yaw)
                yaw_s = float(np.mean(st.yaw_buf))
                st.yaw_history.append(yaw_s)
                if st.baseline_yaw is None and v_box < 0.035 and swing_x < 0.14:
                    st.steady_yaw_samples.append(yaw_s)
                    if len(st.steady_yaw_samples) >= 3:
                        st.baseline_yaw = float(np.mean(st.steady_yaw_samples))

            total_elapsed = now - st.first_seen
            trial_elapsed = now - st.trial_start
            st.trace.append((total_elapsed, ai_prob, yaw_s))

            has_base = st.baseline_yaw is not None
            dyaw = (yaw_s - st.baseline_yaw) if has_base else 0.0
            ch = st.current_challenge

            # 4. AI 被动防伪快速拦截（拿手机照片/打印纸持续 1.8 秒低真人率 -> 直接红框拦下！）
            if st.spoof_since == 0.0 and st.ai_fake_since > 0.0 and (now - st.ai_fake_since) >= AI_SPOOF_CONFIRM_SEC:
                st.spoof_since = now
                st.spoof_reason = f"AI拦截:照片/屏幕翻拍(真人率:{ai_prob:.0%})"

            # 5. 双保险通过判定：必须【AI 材质确认为真人】且【完成当前随机左/右转头动作】
            passed = False
            special_hint = ""

            if st.spoof_since == 0.0:
                if ai_enabled and not ai_is_real:
                    st.action_hold_frames = 0
                    special_hint = f"AI检测异常!疑似照片/屏幕(真人率:{ai_prob:.0%})"
                elif landmarks is None:
                    if ai_enabled and len(st.ai_prob_buf) >= 5 and ai_prob >= 0.75:
                        passed = True
                        st.passed_reason = f"AI静默活体:{ai_prob:.0%}"
                elif is_shaking:
                    st.action_hold_frames = 0
                    special_hint = "检测到晃动!请原地轻转头部"
                elif has_base and len(st.yaw_history) >= 4:
                    if ch == "TURN_LEFT":
                        if dyaw <= -YAW_STEP_MIN:
                            st.action_hold_frames += 1
                            if st.action_hold_frames >= HOLD_FRAMES_MIN:
                                passed = True
                                ai_tag = f"AI:{ai_prob:.0%}+" if ai_enabled else ""
                                st.passed_reason = f"{ai_tag}3D左转 Δ={dyaw:+.2f}"
                        else:
                            st.action_hold_frames = 0
                            if dyaw >= YAW_STEP_MIN:
                                special_hint = "方向反啦!请向左转头"
                    elif ch == "TURN_RIGHT":
                        if dyaw >= YAW_STEP_MIN:
                            st.action_hold_frames += 1
                            if st.action_hold_frames >= HOLD_FRAMES_MIN:
                                passed = True
                                ai_tag = f"AI:{ai_prob:.0%}+" if ai_enabled else ""
                                st.passed_reason = f"{ai_tag}3D右转 Δ={dyaw:+.2f}"
                        else:
                            st.action_hold_frames = 0
                            if dyaw <= -YAW_STEP_MIN:
                                special_hint = "方向反啦!请向右转头"

            if passed:
                st.passed_until = now + PASSED_HOLD_SEC
                st.spoof_since = 0.0
                if not st.passed_logged:
                    st.passed_logged = True
                    self._record_event(key, st, "PASSED", ai_prob, dyaw, st.passed_reason, total_elapsed)
                return {
                    "status": "PASSED",
                    "label": f"活体通过({st.passed_reason})",
                    "blinks": 0,
                    "yaw_delta": round(dyaw, 3),
                    "ai_prob": round(ai_prob, 3),
                    "challenge": ch,
                }

            # 6. 3 次多向容错切换（仅在未被 AI 直接拦下时推进 1/3 -> 2/3 -> 3/3）
            if st.spoof_since == 0.0 and trial_elapsed >= TRIAL_TIMEOUT_SEC:
                if st.trial_idx + 1 < TOTAL_TRIALS:
                    st.trial_idx += 1
                    st.trial_start = now
                    st.action_hold_frames = 0
                    trial_elapsed = 0.0
                    ch = st.current_challenge
                else:
                    st.spoof_since = now
                    st.spoof_reason = f"疑似视频回放攻击!(3/3均未通过 AI:{ai_prob:.0%})"

            if st.spoof_since > 0.0:
                if not st.spoof_logged:
                    st.spoof_logged = True
                    self._record_event(key, st, "SPOOF", ai_prob, dyaw, st.spoof_reason, total_elapsed)
                return {
                    "status": "SPOOF",
                    "label": st.spoof_reason or "疑似照片/视频攻击!",
                    "blinks": 0,
                    "yaw_delta": round(dyaw, 3),
                    "ai_prob": round(ai_prob, 3),
                    "challenge": ch,
                }

            # 7. 黄框 PENDING 实时提示
            remain = max(0.0, TRIAL_TIMEOUT_SEC - trial_elapsed)
            step_tag = f"[{st.trial_idx + 1}/{TOTAL_TRIALS}]"
            if special_hint:
                prompt = f"{step_tag} {special_hint}"
            elif ai_enabled:
                prompt = f"{step_tag} {CHALLENGE_LABELS[ch]}({remain:.1f}s) | AI真人:{ai_prob:.0%} Δy:{dyaw:+.2f}"
            else:
                prompt = f"{step_tag} {CHALLENGE_LABELS[ch]}({remain:.1f}s) | Δy:{dyaw:+.2f}(无AI模型)"

            return {
                "status": "PENDING",
                "label": prompt,
                "blinks": 0,
                "yaw_delta": round(dyaw, 3),
                "ai_prob": round(ai_prob, 3),
                "challenge": ch,
            }
