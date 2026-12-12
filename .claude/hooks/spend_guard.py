"""PreToolUse hook (Bash): blocks shell commands that would call paid model APIs directly.
Live checks with real keys are done by the user. Tests must use a mock provider."""
import json, re, sys

data = json.load(sys.stdin)
cmd = str((data.get("tool_input") or {}).get("command", ""))

PAID_HOSTS = re.compile(
    r"openrouter\.ai|api\.anthropic\.com|api\.openai\.com|generativelanguage\.googleapis\.com|api\.x\.ai|api\.deepseek\.com|api\.z\.ai|api\.moonshot\.ai",
    re.I,
)
if PAID_HOSTS.search(cmd):
    print("Blocked: agents do not call paid model APIs. Use the mock provider in tests; "
          "list the live check for the user instead.", file=sys.stderr)
    sys.exit(2)
sys.exit(0)
