
"""
GitHub Service - Handles GitHub API interactions
"""

import os
import re
import base64
from typing import Dict, List, Optional, Tuple

import httpx
from fastapi import HTTPException
from app.utils.token_manager import token_manager


class GitHubService:
    """Service for interacting with GitHub API"""

    def __init__(self):
        self.base_url = "https://api.github.com"
        self.token = token_manager.get_github_token()

        self.headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "PrettyEasy-GitHub-Analyzer",
        }

        if self.token:
            self.headers["Authorization"] = (
                f"Bearer {self.token.strip()}"
            )

    async def _get_with_auth_fallback(
        self,
        client: httpx.AsyncClient,
        url: str,
        timeout: float = 30.0
    ):
        """Fetch GitHub data with redirect and authentication support."""

        response = await client.get(
            url,
            headers=self.headers,
            timeout=timeout,
            follow_redirects=True
        )

        if (
            response.status_code == 401
            and "Authorization" in self.headers
        ):
            public_headers = {
                key: value
                for key, value in self.headers.items()
                if key.lower() != "authorization"
            }

            response = await client.get(
                url,
                headers=public_headers,
                timeout=timeout,
                follow_redirects=True
            )

        return response

    def _handle_github_error(self, response: httpx.Response):

        status = response.status_code

        if status == 401:
            raise HTTPException(
                status_code=502,
                detail="GitHub authentication failed. Check GITHUB_TOKENS."
            )

        if status in (403, 429):

            remaining = response.headers.get(
                "X-RateLimit-Remaining"
            )

            retry_after = response.headers.get(
                "Retry-After"
            )

            try:
                message = response.json().get("message", "")
            except ValueError:
                message = ""

            if remaining == "0":
                raise HTTPException(
                    status_code=429,
                    detail="GitHub API rate limit exhausted. Try again later."
                )

            if retry_after or "rate limit" in message.lower():
                raise HTTPException(
                    status_code=429,
                    detail="GitHub API temporarily rate limited. Try again later."
                )

            raise HTTPException(
                status_code=status,
                detail=f"GitHub access denied: {message}"
            )

        response.raise_for_status()

    def parse_github_url(
        self,
        repo_url: str
    ) -> Tuple[str, str]:

        pattern = r'github\.com/([^/]+)/([^/?#]+)'
        match = re.search(pattern, repo_url.strip())

        if not match:
            raise HTTPException(
                status_code=400,
                detail="Invalid GitHub URL format"
            )

        owner, repo = match.groups()

        if repo.endswith(".git"):
            repo = repo[:-4]

        return owner, repo

    async def fetch_readme(
        self,
        owner: str,
        repo: str
    ) -> str:

        url = f"{self.base_url}/repos/{owner}/{repo}/readme"

        async with httpx.AsyncClient(
            follow_redirects=True,
            timeout=30.0
        ) as client:

            try:
                response = await self._get_with_auth_fallback(
                    client,
                    url
                )

                if response.status_code == 404:
                    return "No README found"

                self._handle_github_error(response)

                data = response.json()

                content = base64.b64decode(
                    data["content"]
                ).decode("utf-8", errors="replace")

                return content

            except HTTPException:
                raise

            except httpx.TimeoutException:
                raise HTTPException(
                    status_code=504,
                    detail="GitHub README request timed out"
                )

            except httpx.HTTPStatusError as e:
                raise HTTPException(
                    status_code=e.response.status_code,
                    detail=f"Failed to fetch README: {str(e)}"
                )

            except Exception as e:
                raise HTTPException(
                    status_code=500,
                    detail=f"Error fetching README: {str(e)}"
                )

    async def fetch_repo_tree(
        self,
        owner: str,
        repo: str
    ) -> List[Dict]:

        async with httpx.AsyncClient(
            follow_redirects=True,
            timeout=30.0
        ) as client:

            try:
                # Fetch repository metadata
                repo_url = (
                    f"{self.base_url}/repos/{owner}/{repo}"
                )

                repo_response = await self._get_with_auth_fallback(
                    client,
                    repo_url
                )

                self._handle_github_error(repo_response)

                repo_data = repo_response.json()

                # Automatically detect the default branch
                default_branch = repo_data.get(
                    "default_branch", "main"
                )

                url = (
                    f"{self.base_url}/repos/{owner}/{repo}"
                    f"/git/trees/{default_branch}?recursive=1"
                )

                response = await self._get_with_auth_fallback(
                    client,
                    url
                )

                self._handle_github_error(response)

                data = response.json()

                return data.get("tree", [])

            except HTTPException:
                raise

            except httpx.HTTPStatusError:
                return []

            except Exception:
                return []

    async def fetch_file_content(
        self,
        owner: str,
        repo: str,
        file_path: str
    ) -> Optional[str]:

        url = (
            f"{self.base_url}/repos/{owner}/{repo}"
            f"/contents/{file_path}"
        )

        async with httpx.AsyncClient(
            follow_redirects=True,
            timeout=30.0
        ) as client:

            try:
                response = await self._get_with_auth_fallback(
                    client,
                    url
                )

                self._handle_github_error(response)

                data = response.json()

                if not isinstance(data, dict):
                    return None

                # Skip files larger than 1 MB
                if data.get("size", 0) > 1_000_000:
                    return None

                if not data.get("content"):
                    return None

                content = base64.b64decode(
                    data["content"]
                ).decode("utf-8", errors="replace")

                return content

            except HTTPException:
                raise

            except Exception:
                return None

    def filter_important_files(
        self,
        tree: List[Dict],
        max_files: int = 10
    ) -> List[str]:

        important_extensions = {
            ".py", ".js", ".jsx", ".ts", ".tsx",
            ".java", ".cpp", ".c", ".go", ".rs",
            ".rb", ".php", ".swift", ".kt", ".cs",
            ".scala", ".sql"
        }

        important_filenames = {
            "package.json",
            "requirements.txt",
            "Cargo.toml",
            "go.mod",
            "pom.xml",
            "build.gradle",
            "Dockerfile",
            "docker-compose.yml",
            "setup.py",
            "pyproject.toml",
            "Makefile"
        }

        config_files = []
        source_files = []

        for item in tree:

            if item.get("type") != "blob":
                continue

            path = item["path"]
            filename = os.path.basename(path)
            _, ext = os.path.splitext(filename)

            if any(
                skip in path.lower()
                for skip in [
                    "test",
                    "node_modules",
                    ".git",
                    "dist",
                    "build"
                ]
            ):
                continue

            if filename in important_filenames:
                config_files.append(path)

            elif ext in important_extensions:
                source_files.append(path)

        selected_configs = config_files[:3]

        selected_files = (
            selected_configs
            + source_files[
                :max(0, max_files - len(selected_configs))
            ]
        )

        return selected_files[:max_files]

    async def analyze_repository(
        self,
        repo_url: str
    ) -> Dict:

        owner, repo = self.parse_github_url(repo_url)

        # Fetch README
        readme = await self.fetch_readme(owner, repo)

        # Fetch repository tree
        tree = await self.fetch_repo_tree(owner, repo)

        # Extract folder structure
        folders = set()

        for item in tree:

            if "/" in item["path"]:
                folder = item["path"].split("/")[0]
                folders.add(folder)

        # Select important files
        important_files_paths = self.filter_important_files(
            tree
        )

        file_contents = {}

        for file_path in important_files_paths:

            content = await self.fetch_file_content(
                owner,
                repo,
                file_path
            )

            if content:
                file_contents[file_path] = content[:5000]

        return {
            "owner": owner,
            "repo_name": repo,
            "readme": readme,
            "folder_structure": sorted(list(folders)),
            "important_files": file_contents,
            "total_files": len([
                item for item in tree
                if item.get("type") == "blob"
            ])
        }
