"""Text streaming example. Pass a delay in seconds to allow more time to press Stop."""
import os
import sys
import time

prompt = sys.stdin.buffer.read().decode("utf-8")
print(f"cwd = {os.getcwd()}\n第一段", end="", flush=True)
time.sleep(float(sys.argv[1]) if len(sys.argv) > 1 else 2)
print(f"\n第二段\n{prompt}", end="", flush=True)
