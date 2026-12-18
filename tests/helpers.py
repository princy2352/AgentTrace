"""Test doubles shared by the test modules."""


class StubTokenizer:
    """Word-level tokenizer with a tiny chat template; enough to exercise core's prompt code."""

    eos_token = "<eos>"
    pad_token_id = 0

    def __init__(self):
        self.vocab: dict[str, int] = {}
        self.words: list[str] = []

    def apply_chat_template(self, messages, tokenize=False, add_generation_prompt=True, enable_thinking=False):
        assert tokenize is False and add_generation_prompt is True and enable_thinking is False
        body = " ".join(f"<{m['role']}> {m['content']}" for m in messages)
        return f"{body} <assistant>"

    def encode(self, text, add_special_tokens=False):
        ids = []
        for word in text.split():
            if word not in self.vocab:
                self.vocab[word] = len(self.words)
                self.words.append(word)
            ids.append(self.vocab[word])
        return ids

    def decode(self, ids, skip_special_tokens=False):
        return " ".join(self.words[i] for i in ids)
