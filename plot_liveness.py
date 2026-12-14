# -*- coding: utf-8 -*-
"""
plot_liveness.py —— [成员④] 岗位 ④ 双模活体防伪数据分析与波形绘图脚本（适配 v4.0 MiniFASNet + 3D转头）
输出 2 张报告高分图表：
  1. data/benchmark/liveness_waveform.png
     - 上图：MiniFASNet CNN 被动防伪【真人概率 ai_live_prob】时序对比（真人高位 ~90%+ vs 照片低位 ~10%~35%）
     - 下图：3D 水平鼻眼偏转比【yaw_ratio】时序对比（真人按指令左/右转偏移 vs 照片）
  2. data/benchmark/liveness_stats.png
     - 活体认证统计柱状图（真人通过 PASSED vs AI材质拦截 vs 动作超时拦截 + 平均认证耗时）
"""
import csv
from collections import Counter
from pathlib import Path
from typing import List, Tuple

from config import BENCHMARK_DIR, ensure_dirs
from liveness import LIVENESS_LOG_CSV, TRACE_PASSED_CSV, TRACE_SPOOF_CSV


def _read_trace(path: Path) -> Tuple[List[float], List[float], List[float], str]:
    t_list, prob_list, yaw_list = [], [], []
    challenge = ""
    if not path.exists():
        return t_list, prob_list, yaw_list, challenge
    with path.open("r", newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            t_list.append(float(row["t_sec"]))
            prob_list.append(float(row.get("ai_live_prob", "0.5")))
            yaw_list.append(float(row["yaw_ratio"]))
            challenge = row.get("challenge", challenge)
    return t_list, prob_list, yaw_list, challenge


def plot_waveforms(out_png: Path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    pt, p_prob, p_yaw, p_ch = _read_trace(TRACE_PASSED_CSV)
    st, s_prob, s_yaw, s_ch = _read_trace(TRACE_SPOOF_CSV)

    if not pt and not st:
        print("⚠️ 尚未发现波形轨迹文件，请先运行 app.py 并各测一次【真人通过】和【手机照片拦截】。")
        return

    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(9.5, 6.4), dpi=150, sharex=False)

    # 上图：MiniFASNet AI 真人概率对比曲线
    if pt:
        ax1.plot(pt, p_prob, "-o", markersize=3, linewidth=2.2, color="#16a34a", label=f"Real Face - PASSED ({p_ch})")
    if st:
        ax1.plot(st, s_prob, "--s", markersize=3, linewidth=2.2, color="#dc2626", label=f"Photo/Screen Attack - SPOOF ({s_ch})")
    ax1.axhline(0.55, color="#f59e0b", linestyle="-.", linewidth=1.3, label="MiniFASNet Real Threshold (0.55)")
    ax1.set_title("MiniFASNet CNN Passive Liveness Score (Real Probability): Real Face vs Photo/Screen")
    ax1.set_ylabel("Real Probability")
    ax1.set_ylim(-0.05, 1.08)
    ax1.grid(True, linestyle="--", alpha=0.35)
    ax1.legend(loc="best", fontsize=8.5)

    # 下图：3D 水平转头偏航比 yaw_ratio
    if pt:
        ax2.plot(pt, p_yaw, "-o", markersize=3, linewidth=2.0, color="#0ea5e9", label="Real Face 3D Head Turn (yaw_ratio)")
    if st:
        ax2.plot(st, s_yaw, "--s", markersize=3, linewidth=2.0, color="#94a3b8", label="Spoof Attack (yaw_ratio)")
    ax2.axhline(0.50, color="#64748b", linestyle=":", linewidth=1.0, label="Frontal Baseline (~0.50)")
    ax2.set_title("Active 3D Nose-Eye Yaw Ratio Trajectory (Challenge-Response)")
    ax2.set_xlabel("Time (seconds)")
    ax2.set_ylabel("yaw_ratio")
    ax2.set_ylim(0.10, 0.90)
    ax2.grid(True, linestyle="--", alpha=0.35)
    ax2.legend(loc="best", fontsize=8.5)

    plt.tight_layout()
    plt.savefig(str(out_png))
    plt.close()
    print(f"📈 AI 活体概率 + 3D 姿态双曲线对比图已生成: {out_png}")


def plot_stats(out_png: Path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np

    if not LIVENESS_LOG_CSV.exists():
        print("⚠️ 尚未发现 data/liveness_log.csv，暂无统计数据。")
        return

    rows = []
    with LIVENESS_LOG_CSV.open("r", newline="", encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            rows.append(r)

    if not rows:
        print("⚠️ data/liveness_log.csv 目前为空。")
        return

    counts = Counter()
    passed_times = []
    real_probs_pass = []
    real_probs_spoof = []

    for r in rows:
        res = r.get("判定结果", "")
        reason = r.get("拦截/通过原因", "")
        try:
            prob = float(r.get("AI真人概率", "0"))
        except ValueError:
            prob = 0.0

        if res == "PASSED":
            counts["Real Passed"] += 1
            real_probs_pass.append(prob)
            try:
                passed_times.append(float(r.get("耗时(s)", "0")))
            except ValueError:
                pass
        elif res == "SPOOF":
            real_probs_spoof.append(prob)
            if "AI拦截" in reason:
                counts["AI Blocked\n(Photo/Screen)"] += 1
            else:
                counts["Action Timeout\n(Video/NoMove)"] += 1

    avg_t = sum(passed_times) / len(passed_times) if passed_times else 0.0
    avg_p_real = sum(real_probs_pass) / len(real_probs_pass) if real_probs_pass else 0.0
    avg_p_spoof = sum(real_probs_spoof) / len(real_probs_spoof) if real_probs_spoof else 0.0

    print("\n================ 岗位 ④ 双模 AI 活体防伪测试统计 ================")
    print(f"总测试次数: {sum(counts.values())} | 真人通过: {counts['Real Passed']} | "
          f"AI拦截照片/屏: {counts['AI Blocked\n(Photo/Screen)']} | 3次动作超时拦截: {counts['Action Timeout\n(Video/NoMove)']}")
    print(f"真人平均 AI 概率: {avg_p_real:.1%} | 攻击平均 AI 概率: {avg_p_spoof:.1%} | 真人平均认证耗时: {avg_t:.2f} s")

    labels = ["Real Passed", "AI Blocked\n(Photo/Screen)", "Action Timeout\n(Video/NoMove)"]
    vals = [counts[k] for k in labels]
    colors = ["#22c55e", "#ef4444", "#f59e0b"]

    fig, ax = plt.subplots(figsize=(7.8, 4.3), dpi=150)
    x = np.arange(len(labels))
    bars = ax.bar(x, vals, width=0.45, color=colors)
    ax.set_title(
        f"MiniFASNet + 3D Turn Liveness Stats (Real AI:{avg_p_real:.0%} vs Spoof AI:{avg_p_spoof:.0%}, Avg:{avg_t:.2f}s)"
    )
    ax.set_xticks(x)
    ax.set_xticklabels(labels)
    ax.set_ylabel("Count")
    ax.grid(axis="y", linestyle="--", alpha=0.4)
    for bar in bars:
        h = bar.get_height()
        ax.text(bar.get_x() + bar.get_width() / 2, h + 0.15, f"{int(h)}", ha="center", va="bottom", fontsize=10)

    plt.tight_layout()
    plt.savefig(str(out_png))
    plt.close()
    print(f"📊 双模活体防伪统计柱状图已生成: {out_png}")


def main():
    ensure_dirs()
    plot_waveforms(BENCHMARK_DIR / "liveness_waveform.png")
    plot_stats(BENCHMARK_DIR / "liveness_stats.png")


if __name__ == "__main__":
    main()
