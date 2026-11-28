"""Start a live run, SIGKILL it after K request_end records, then report."""
import glob, os, signal, subprocess, sys, time
ws, k = sys.argv[1], int(sys.argv[2])
cmd = ["uv", "run", "--project", "/Users/cefalo/hr-steward", "hr-steward", "run", "--once",
       "--env-file", "/Users/cefalo/hr-steward/.env"]
proc = subprocess.Popen(cmd, cwd=ws, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
deadline = time.monotonic() + 300
while time.monotonic() < deadline:
    ends = 0
    for path in glob.glob(os.path.join(ws, "traces", "run-*.jsonl")):
        with open(path) as f:
            ends += sum(1 for line in f if '"control":"request_end"' in line)
    if ends >= k:
        # A started request is in flight: kill the whole group without warning.
        time.sleep(0.8)
        os.killpg(proc.pid, signal.SIGKILL)
        print(f"SIGKILL after {ends} request_end records at", time.strftime("%H:%M:%S"))
        break
    if proc.poll() is not None:
        print("run ended before the kill"); break
    time.sleep(0.05)
proc.wait()
print("exit", proc.returncode)
