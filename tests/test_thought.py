"""What a companion says on the way starts over at each tool call or new message; its newest words stay the reply."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from adapters import Acc, gemini_parse


class NewMessages(unittest.TestCase):
    def acc(self):
        self.sent, self.marks = [], []
        return Acc(self.sent.append, lambda tool: None, lambda: self.marks.append("".join(self.sent)))

    def test_a_tool_call_starts_a_new_message(self):
        acc = self.acc()
        acc.tool("read_file", "a.txt")  # nothing said yet, so nothing folds
        acc.text_delta("先看一下。")
        acc.tool("read_file", "b.txt")
        acc.text_delta("答案是 42。")
        self.assertEqual(acc.text, "先看一下。\n\n答案是 42。")
        self.assertEqual(self.marks, ["先看一下。"])

    def test_each_antigravity_response_step_is_its_own_message(self):
        acc = self.acc()
        for index, text in ((3, "正在測試，"), (3, "稍等。\n"), (7, "已經改好了。")):
            gemini_parse({"event": "step_update", "step_update": {
                "step_type": "agent_response", "step_index": index, "text_delta": text}}, acc)
        self.assertEqual(acc.text, "正在測試，稍等。\n\n\n已經改好了。")
        self.assertEqual(self.marks, ["正在測試，稍等。\n"])


if __name__ == "__main__":
    unittest.main()
