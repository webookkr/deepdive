"""Launch one Vampire Crawlers round with agent.py's profile (avoids shell mangling Korean args).
usage: python run_vc.py <run number> [seconds]"""
import os, subprocess, sys
sys.path.insert(0, "D:/freefall/motor")
os.chdir("D:/freefall/motor")
import agent  # noqa: E402  (module only defines things; main() is guarded)
from run_motor import planner_url  # noqa: E402

n = sys.argv[1]
secs = sys.argv[2] if len(sys.argv) > 2 else "3600"
prof = agent.APPS["Vampire Crawlers"]
extra = sys.argv[3:]
flags = prof["flags"]
if "--bare" in extra:  # 모델만으로: 코드 도우미(--goto/--combo/--battle-keys/--vc-guard) 빼고 확대 미니맵만 보여줌
    extra.remove("--bare")
    flags = ["--zoom", "0.508,0.708,0.732,0.991", "--keys-only"]
script = "qdive3.py" if ("--q3" in extra or os.path.exists("USE_Q3")) else "qdive2.py"  # USE_Q3 파일: 반복 루프에서 새 구조로
if "--q3" in extra:
    extra.remove("--q3")
cmd = [sys.executable, "-u", "-W", "ignore", script, "--app", "Vampire Crawlers", "--seconds", secs,
       *flags, *extra, "--hand-url", agent.hand_url(planner_url()), agent.VC_GOAL]
env = dict(os.environ, PYTHONIOENCODING="utf-8")
with open(f"qdive2_run{n}.log", "w", encoding="utf-8") as f:
    rc = subprocess.call(cmd, stdout=f, stderr=subprocess.STDOUT, env=env)
print("exit", rc)
