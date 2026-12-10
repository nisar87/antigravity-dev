# Test harness: start agy-guard like the dispatcher would, write a run record, wait, log exit.
import json, os, subprocess, sys, time
run_id, ws, runs_dir, guard, model, prompt = sys.argv[1:7]
extra_env = dict(kv.split("=", 1) for kv in sys.argv[7:])
env = dict(os.environ); env.update(extra_env)
os.makedirs(runs_dir, exist_ok=True)
out = open(os.path.join(runs_dir, run_id + ".stdout.txt"), "wb")
err = open(os.path.join(runs_dir, run_id + ".stderr.txt"), "wb")
t0 = time.time()
p = subprocess.Popen([guard, "--print", prompt, "--model", model, "--dangerously-skip-permissions"],
                     cwd=ws, env=env, stdout=out, stderr=err)
rec = {"run_id": run_id, "pid": p.pid, "state": "running", "model": model, "cwd": ws,
       "started_at": t0, "stderr_path": err.name}
json.dump(rec, open(os.path.join(runs_dir, run_id + ".json"), "w"))
print(json.dumps({"started": run_id, "pid": p.pid}), flush=True)
rc = p.wait()
rec.update(state="exited", exit_code=rc, ended_at=time.time(), elapsed=round(time.time() - t0, 1))
json.dump(rec, open(os.path.join(runs_dir, run_id + ".json"), "w"))
print(json.dumps({"exit": rc, "elapsed": rec["elapsed"]}), flush=True)
