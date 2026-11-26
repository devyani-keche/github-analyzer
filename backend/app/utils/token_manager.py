"""GitHub token configuration.

GITHUB_TOKENS accepts comma-separated tokens. GITHUB_TOKEN is also supported.
An empty configuration is valid for public repositories (lower API rate limit).
"""
import os


class TokenManager:
    def __init__(self):
        raw = os.getenv("GITHUB_TOKENS", "").strip()
        if not raw:
            raw = os.getenv("GITHUB_TOKEN", "").strip()
        self.github_tokens = [token.strip() for token in raw.split(",") if token.strip()]
        self._index = 0

    def get_github_token(self):
        if not self.github_tokens:
            return ""
        token = self.github_tokens[self._index % len(self.github_tokens)]
        self._index += 1
        return token


token_manager = TokenManager()
