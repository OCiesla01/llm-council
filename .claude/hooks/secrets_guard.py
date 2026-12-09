"""PreToolUse hook: blocks any agent from reading or editing .env files (except .env.example)."""
import json, re, sys

data = json.load(sys.stdin)
tool = data.get("tool_name", "")
inp = data.get("tool_input", {}) or {}

ENV_FILE = re.compile(r"(^|[\\/\s\"'])\.env(?!\.example)(\.[\w-]+)?($|[\s\"'])")

target = ""
if tool in ("Read", "Edit", "Write", "MultiEdit"):
    target = str(inp.get("file_path", ""))
elif tool == "Bash":
    target = str(inp.get("command", ""))
elif tool in ("Grep", "Glob"):
    target = f"{inp.get('path', '')} {inp.get('pattern', '')} {inp.get('glob', '')}"

if target and ENV_FILE.search(target):
    print("Blocked: agents may not access .env files. Keys are read from environment variables only. "
          "Use .env.example to document required variables.", file=sys.stderr)
    sys.exit(2)

sys.exit(0)
