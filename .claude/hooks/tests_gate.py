"""Stop hook: the lead cannot finish while backend tests or the frontend build fail."""
import json, os, subprocess, sys

data = json.load(sys.stdin)
root = os.environ.get("CLAUDE_PROJECT_DIR", ".")
counter = os.path.join(root, ".claude", "hooks", ".attempts")
MAX_ATTEMPTS = 3

if not data.get("stop_hook_active"):
    open(counter, "w").write("0")

suites = []
if os.path.isdir(os.path.join(root, "tests")) or os.path.isdir(os.path.join(root, "backend", "tests")):
    suites.append(("backend tests", "uv run pytest -q", root))
pkg = os.path.join(root, "frontend", "package.json")
if os.path.exists(pkg):
    try:
        if "build" in json.load(open(pkg, encoding="utf-8")).get("scripts", {}):
            suites.append(("frontend build", "npm run build --silent", os.path.join(root, "frontend")))
    except Exception:
        pass
if not suites:
    sys.exit(0)

failures = []
for name, cmd, cwd in suites:
    r = subprocess.run(cmd, cwd=cwd, shell=True, capture_output=True, text=True, timeout=600)
    if r.returncode not in (0, 5):  # pytest 5 = no tests collected
        failures.append(f"--- {name} ---\n{(r.stdout + r.stderr)[-1500:]}")

if not failures:
    open(counter, "w").write("0")
    sys.exit(0)

attempts = int(open(counter).read() or 0) if os.path.exists(counter) else 0
if attempts >= MAX_ATTEMPTS:
    sys.exit(0)
open(counter, "w").write(str(attempts + 1))
print(f"Checks are failing (attempt {attempts + 1}/{MAX_ATTEMPTS}). Delegate a fix, then run the reviewer.\n\n"
      + "\n".join(failures), file=sys.stderr)
sys.exit(2)
