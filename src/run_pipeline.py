"""Run the analysis steps in order and stop at the first error.

Usage (from the repository root):
  python src/run_pipeline.py part1   # event study, steps 06 to 09b (about 1.5 h)
  python src/run_pipeline.py part2   # real-time backtests, steps 10 to 12
  python src/run_pipeline.py all
Steps 00 to 05 (download, checks, candidate selection) and 06b are run once, by hand.
"""

import subprocess
import sys
import time
from pathlib import Path

SRC = Path(__file__).resolve().parent
PARTS = {
    "part1": ["06_extract_event_trades.py", "07_wallet_features.py", "08_suspicion_score.py",
              "08b_suspicion_score_v2.py", "09_validation.py", "09b_excess_returns.py"],
    "part2": ["10_build_universe.py", "11_backtest_simple.py", "11b_backtest_walk_forward.py",
              "11c_backtest_large_bets.py", "11d_backtest_late_large_bets.py", "12_diagnostic_2025_2026.py"],
}
PARTS["all"] = PARTS["part1"] + PARTS["part2"]

part = sys.argv[1] if len(sys.argv) > 1 else "all"
if part not in PARTS:
    sys.exit(f"Unknown part '{part}'. Choose among: {', '.join(PARTS)}")

t0 = time.time()
for script in PARTS[part]:
    print(f"\n{'=' * 70}\n{script}\n{'=' * 70}", flush=True)
    t = time.time()
    if subprocess.run([sys.executable, str(SRC / script)], cwd=SRC).returncode != 0:
        sys.exit(f"\nStopped: error in {script}")
    print(f"\n{script} done in {(time.time() - t) / 60:.1f} min", flush=True)
print(f"\nCompleted in {(time.time() - t0) / 60:.1f} min")
