"""JSONL streaming example. Pass a delay in seconds to pause between deltas."""
import json
import os
import sys
import time


def emit(**event):
    print(json.dumps(event, ensure_ascii=False), flush=True)


prompt = sys.stdin.buffer.read().decode("utf-8")
emit(type="delta", text=f"cwd = {os.getcwd()}\n第一段")
time.sleep(float(sys.argv[1]) if len(sys.argv) > 1 else 2)
emit(type="delta", text=f"\n第二段\n{prompt}")
emit(type="done")
