import glob
import os
import re
import statistics

# Chỉnh lại đường dẫn thư mục log và regex khớp format log của bạn
LOG_GLOB = "logs/tests/*.log"
LATENCY_RE = re.compile(r"(?:latency|elapsed|duration|took)[=:\s]+(\d+(?:\.\d+)?)\s*(ms|s)\b", re.I)

log_dir = os.path.dirname(LOG_GLOB)
log_files = sorted(glob.glob(LOG_GLOB))
print(f"CWD: {os.getcwd()}")
print(f"Thu muc '{log_dir}' ton tai: {os.path.isdir(log_dir)}")
print(f"So file khop '{LOG_GLOB}': {len(log_files)}")

fast_ms, llm_ms = [], []

for path in log_files:
    with open(path, encoding="utf-8", errors="ignore") as f:
        for line in f:
            m = LATENCY_RE.search(line)
            if not m:
                continue
            val = float(m.group(1))
            if m.group(2).lower() == "s":
                val *= 1000.0
            # Phân loại lượt đi qua fast-path/cache (< 300ms hoặc có tag Fast-rule/0-LLM) vs lượt gọi LLM
            if "Fast-rule" in line or "0-LLM" in line or val < 300:
                fast_ms.append(val)
            else:
                llm_ms.append(val)

if fast_ms and llm_ms:
    avg_fast = statistics.mean(fast_ms)
    avg_llm = statistics.mean(llm_ms)
    speedup = avg_llm / avg_fast
    fast_ratio = len(fast_ms) / (len(fast_ms) + len(llm_ms)) * 100
    print(f"[A] Avg Fast-path/Cached latency: {avg_fast:.0f} ms")
    print(f"[B] Avg LLM turn latency:         {avg_llm / 1000:.2f} s")
    print(f"[X] Speedup factor:               {speedup:.1f}x")
    print(f"[Y] 0-LLM turn share:             {fast_ratio:.0f}%")