"""Exercise the two CLI wire formats and record what each process received."""

from __future__ import annotations

import json
import runpy
import sys
from pathlib import Path

TEST = """from pathlib import Path
import os

assert Path("value.txt").read_bytes() == b"local-only-value"
Path(os.environ["TEST_PROOF"]).write_text(str(Path(__file__).resolve()), encoding="utf-8")
"""


def main() -> None:
    folder, role, *args = sys.argv[1:]
    evidence = Path(folder)
    cwd = Path.cwd()
    assert cwd.is_relative_to(evidence.resolve())
    if role == "claude":
        assert json.loads(sys.stdin.readline())["request"]["subtype"] == "initialize"
        prompt = json.loads(sys.stdin.readline())["message"]["content"]
    else:
        assert role == "codex" and args[0] == "exec" and "resume" not in args
        assert Path(args[args.index("--cd") + 1]).resolve() == cwd
        prompt = sys.stdin.read()
    (evidence / f"{role}.cwd").write_text(str(cwd), encoding="utf-8")
    (evidence / f"{role}.prompt").write_text(prompt, encoding="utf-8")
    target = Path("test_value.py")
    if role == "claude":
        target.write_bytes(TEST.encode())
        content = [{"type": "text", "text": f"Created {target.name} for the working value."}]
        print(json.dumps({"type": "assistant", "message": {"id": "m", "content": content}}))
        print(json.dumps({"type": "result", "subtype": "success", "is_error": False}))
    else:
        assert target.name in prompt
        if target.exists():
            assert target.read_bytes() == TEST.encode()
            runpy.run_path(str(target), run_name="__main__")
            answer = "Test passed."
        else:
            answer = "Test absent."
        item = {"id": "i", "type": "agent_message", "text": answer}
        print(json.dumps({"type": "item.completed", "item": item}))
        print(json.dumps({"type": "turn.completed", "usage": {}}))


if __name__ == "__main__":
    main()
