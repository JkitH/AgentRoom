"""What a companion says on the way starts over at each tool call or new message; its newest words stay the reply."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from adapters import Acc, claude_parse, gemini_parse

with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, AGENTROOM_DATA=folder):
    import agentroom  # the service loads its token at import

fold = agentroom.fold_thought


class NewMessages(unittest.TestCase):
    def acc(self):
        self.sent, self.marks = [], []
        return Acc(self.sent.append, lambda tool: None, lambda: self.marks.append("".join(self.sent)))

    def finish(self, acc, text=None):
        """What the finished message keeps, worked out from the stream the way a turn does."""
        text = acc.final if text is None else text
        return fold(text.strip(), self.marks[-1] if self.marks else "", "".join(self.sent), acc.whole if text == acc.final else None)

    def step(self, acc, index, kind, **body):
        gemini_parse({"event": "step_update", "step_update": dict(step_type=kind, step_index=index, **body)}, acc)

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
            self.step(acc, index, "agent_response", text_delta=text)
        self.assertEqual(acc.text, "正在測試，稍等。\n\n已經改好了。")  # its own line break counts toward the gap
        self.assertEqual(self.marks, ["正在測試，稍等。\n"])

    def test_antigravity_answer_is_only_its_last_step(self):
        # The final response repeats every step, one line apart instead of a blank line apart.
        acc = self.acc()
        self.step(acc, 1, "agent_response", text_delta="Reading the pointer.\n")
        self.step(acc, 2, "tool", tool_name="read_file", tool_info={"parameters": {"path": "first.txt"}})
        self.step(acc, 3, "agent_response", text_delta="Checking the target.\n")
        self.step(acc, 4, "tool", tool_name="read_file", tool_info={"parameters": {"path": "end.txt"}})
        self.step(acc, 5, "agent_response", text_delta="AR37-2411")
        response = "Reading the pointer.\nChecking the target.\nAR37-2411"
        gemini_parse({"event": "result", "result": {"status": "SUCCESS", "response": response}}, acc)
        self.assertEqual(acc.text, "Reading the pointer.\n\nChecking the target.\n\nAR37-2411")
        self.assertEqual((acc.final, acc.whole), (response, True))
        kept = self.finish(acc)
        self.assertEqual(set(kept), {"thought_end"})
        self.assertEqual(response[:kept["thought_end"]], "Reading the pointer.\nChecking the target.")
        self.assertEqual(response[kept["thought_end"]:].strip(), "AR37-2411")
        # Its last step may read differently from what streamed: the notes still fold off the front.
        self.assertEqual(fold(response, self.marks[-1], acc.text + " (draft)", True), kept)

    def test_claude_reply_that_only_starts_like_its_note_stays_whole(self):
        acc = self.acc()
        say = lambda text: claude_parse({"type": "assistant", "message": {"content": [{"type": "text", "text": text}]}}, acc)
        say("Status")
        claude_parse({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "t", "name": "Write", "input": {}}]}}, acc)
        say("Status: AR37 written.")
        claude_parse({"type": "result", "result": "Status: AR37 written.", "session_id": "s"}, acc)
        self.assertEqual((acc.final, acc.whole), ("Status: AR37 written.", False))  # its last message only
        self.assertEqual(self.finish(acc), {"thought": "Status"})
        # A final text that repeats the whole stream folds right after the note.
        kept = self.finish(acc, acc.text)
        self.assertEqual(acc.text[:kept["thought_end"]], "Status")
        self.assertEqual(acc.text[kept["thought_end"]:].strip(), "Status: AR37 written.")

    def test_unknown_final_texts_are_never_cut(self):
        said = "先看一下。\n\n答案是 42。"
        self.assertEqual(fold("答案是 42。", "先看一下。", said), {"thought": "先看一下。"})
        # It begins like the note, but nothing says it repeats the stream: it stays as it is.
        self.assertEqual(fold("Status: AR37 written.", "Status", "Status\n\nStatus: AR37 written."), {})

    def test_positions_count_an_emoji_as_one_character(self):
        acc = self.acc()
        acc.text_delta("🔎 Checking sample. 🙂👍")
        acc.tool("read_file", "sample.txt")
        acc.text_delta("AR37-456a3b ✅")
        kept = self.finish(acc, acc.text)
        self.assertEqual(kept, {"thought_end": len("🔎 Checking sample. 🙂👍")})
        self.assertEqual(kept["thought_end"], 21)  # the page counts 24 places for the same words, and converts

    def test_nothing_folds_without_a_reply_after_it(self):
        self.assertEqual(fold("Done.", "Done.", "Done."), {})
        self.assertEqual(fold("Done.", "", "Done."), {})
        self.assertEqual(fold("Done.", "Done.", "Done.\n\nDone.", False), {})


if __name__ == "__main__":
    unittest.main()
