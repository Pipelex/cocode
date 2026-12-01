"""
GitHub repository manager for cloning and caching repositories.
"""

import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from urllib.parse import urlparse

from pipelex import log
from pipelex.system.environment import get_optional_env

from .github_wrapper import GithubWrapper

# The credential helper cocode gives git for https://github.com. It answers `get` with the token held in
# the COCODE_GITHUB_TOKEN environment variable, so the helper names the variable and never the token, and
# the token appears neither in argv nor in a stored git configuration.
_GITHUB_CREDENTIAL_HELPER_KEY = "credential.https://github.com.helper"
_GITHUB_CREDENTIAL_HELPER = '!f() { test "$1" = get && echo username=x-access-token && echo "password=$COCODE_GITHUB_TOKEN"; }; f'
_GITHUB_TOKEN_ENV_VAR = "COCODE_GITHUB_TOKEN"

# Variables that point git at a repository other than the one its working directory is in, such as those a
# git hook inherits. cocode drops them so that a command meant for a cached clone can only act on that clone.
_REPOSITORY_ENV_VARS = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_COMMON_DIR",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_NAMESPACE",
    "GIT_PREFIX",
)

# An origin URL carrying credentials, as cocode stored them in cached clones before it stopped doing so.
_CREDENTIALED_GITHUB_URL = re.compile(r"^https?://[^/@]+@github\.com/(?P<path>.+)$")


class GitHubRepoManagerError(Exception):
    """Exception raised for GitHub repository manager errors."""

    pass


class GitHubRepoManager:
    """Manages GitHub repository cloning and caching."""

    def __init__(self, cache_dir: Optional[str] = None):
        """
        Initialize the GitHub repository manager.

        Args:
            cache_dir: Directory to cache cloned repositories. If None, uses system temp directory.
        """
        if cache_dir is None:
            # Use a subdirectory in the user's home directory for persistent caching
            home_dir = Path.home()
            cache_dir = str(home_dir / ".cocode" / "cache" / "repos")

        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.github_wrapper = GithubWrapper()
        self._cache_scrubbed = False

    @staticmethod
    def is_github_url(url_or_path: str) -> bool:
        """
        Check if the given string is a GitHub URL or repository identifier.

        Args:
            url_or_path: String that might be a GitHub URL or local path

        Returns:
            True if it's a GitHub URL or repo identifier, False otherwise
        """
        # Check for full GitHub URLs
        if url_or_path.startswith(("https://github.com/", "http://github.com/", "git@github.com:")):
            return True

        # Check for short format (owner/repo)
        if "/" in url_or_path and not url_or_path.startswith((".", "/", "~")):
            # Simple heuristic: contains slash but doesn't look like a file path
            parts = url_or_path.split("/")
            if len(parts) == 2 and all(part.strip() for part in parts):
                # Additional check: shouldn't contain typical file extensions or multiple levels
                if not any(part.endswith((".txt", ".md", ".py", ".js", ".json", ".xml", ".html", ".css")) for part in parts):
                    # Basic validation: both parts should be non-empty after stripping
                    return True

        return False

    @staticmethod
    def parse_github_url(url_or_identifier: str) -> Tuple[str, str, Optional[str]]:
        """
        Parse a GitHub URL or identifier to extract owner, repo, and branch.

        Args:
            url_or_identifier: GitHub URL or owner/repo format

        Returns:
            Tuple of (owner, repo, branch) where branch can be None

        Raises:
            GitHubRepoManagerError: If the URL format is invalid
        """
        branch = None

        # Handle different GitHub URL formats
        if url_or_identifier.startswith("git@github.com:"):
            # SSH format: git@github.com:owner/repo.git
            match = re.match(r"git@github\.com:([^/]+)/([^/]+?)(?:\.git)?(?:/tree/(.+))?$", url_or_identifier)
            if not match:
                raise GitHubRepoManagerError(f"Invalid GitHub SSH URL format: {url_or_identifier}")
            owner, repo, branch = match.groups()

        elif url_or_identifier.startswith(("https://github.com/", "http://github.com/")):
            # HTTPS format: https://github.com/owner/repo[/tree/branch]
            parsed = urlparse(url_or_identifier)
            path_parts = parsed.path.strip("/").split("/")

            if len(path_parts) < 2:
                raise GitHubRepoManagerError(f"Invalid GitHub URL format: {url_or_identifier}")

            owner, repo = path_parts[0], path_parts[1]

            # Remove .git extension if present
            if repo.endswith(".git"):
                repo = repo[:-4]

            # Check for branch specification in URL
            if len(path_parts) >= 4 and path_parts[2] == "tree":
                branch = "/".join(path_parts[3:])

        elif "/" in url_or_identifier and not url_or_identifier.startswith((".", "/", "~")):
            # Short format: owner/repo[@branch]
            if "@" in url_or_identifier:
                repo_part, branch = url_or_identifier.rsplit("@", 1)
            else:
                repo_part = url_or_identifier

            parts = repo_part.split("/")
            if len(parts) != 2:
                raise GitHubRepoManagerError(f"Invalid GitHub repository identifier format: {url_or_identifier}")

            owner, repo = parts

        else:
            raise GitHubRepoManagerError(f"Invalid GitHub URL or identifier: {url_or_identifier}")

        return owner, repo, branch

    def _get_cache_path(self, owner: str, repo: str) -> Path:
        """Get the cache path for a repository."""
        return self.cache_dir / f"{owner}_{repo}"

    @staticmethod
    def _get_github_token() -> Optional[str]:
        """
        Get a GitHub token from `GITHUB_PAT` or, failing that, from the GitHub CLI.

        Returns:
            The token, or None when neither source provides one
        """
        token = get_optional_env("GITHUB_PAT")
        if token:
            return token

        try:
            result = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, check=True)
        except (subprocess.CalledProcessError, FileNotFoundError):
            return None
        return result.stdout.strip() or None

    @staticmethod
    def _get_clone_url(owner: str, repo: str) -> str:
        """
        Get the clone URL of a repository.

        The URL never carries credentials, because git stores the clone URL in the clone's
        `.git/config` and a failed command shows its argv. Authentication goes through the
        configuration and environment built by `_git_command` instead.

        Args:
            owner: Repository owner
            repo: Repository name

        Returns:
            The public HTTPS clone URL
        """
        return f"https://github.com/{owner}/{repo}.git"

    @staticmethod
    def _base_git_env() -> Dict[str, str]:
        """
        Build the environment every git command cocode runs starts from.

        Git never prompts, neither on the terminal nor through an askpass program, so a missing or
        rejected credential fails the command instead of hanging it. The variables that would point git
        at another repository are dropped, and so is any token a parent process left in
        `COCODE_GITHUB_TOKEN`.

        Returns:
            The environment to pass to `subprocess.run`
        """
        env = {key: value for key, value in os.environ.items() if key not in _REPOSITORY_ENV_VARS}
        env["GIT_TERMINAL_PROMPT"] = "0"
        # An empty GIT_ASKPASS also stops git from falling back to core.askPass and SSH_ASKPASS
        env["GIT_ASKPASS"] = ""
        env.pop(_GITHUB_TOKEN_ENV_VAR, None)
        return env

    @staticmethod
    def _repository_options(repo_path: Optional[Path]) -> List[str]:
        """
        Pin a git command to one clone, so that git neither searches the parent directories for a
        repository when the clone is missing or broken nor follows an inherited `GIT_DIR`: the command
        fails instead of acting on another repository.

        Args:
            repo_path: The clone's working tree, or None for a command that acts on no clone

        Returns:
            The options to put after `git`
        """
        if repo_path is None:
            return []
        return [f"--git-dir={repo_path / '.git'}", f"--work-tree={repo_path}"]

    def _git_command(self, args: List[str], clone_url: str, repo_path: Optional[Path] = None) -> Tuple[List[str], Dict[str, str]]:
        """
        Build a git command that talks to GitHub, and the environment to run it in.

        When a token is available, it reaches git through a credential helper configured for
        `https://github.com` alone with `git -c`, which reads the token from the `COCODE_GITHUB_TOKEN`
        variable: argv names the variable and never the token, and nothing is stored in any git
        configuration. An empty helper entry comes first, which keeps the user's own credential helpers
        out of these commands, so a rejected token cannot make git erase a login they saved. Git asks
        for credentials only when GitHub requires them, so a public repository still clones when the
        token is stale. An identity `insteadOf` rule for the exact clone URL keeps a user's rewrite of
        GitHub URLs, such as one to SSH, from taking the command away from the token. `git -c` works on
        every git version cocode can meet, unlike the `GIT_CONFIG_COUNT` variables, which need git 2.31.

        The environment is `_base_git_env`'s, and a command on an existing clone is pinned to it by
        `_repository_options`. Without a token, the user's own configuration applies unchanged.

        Args:
            args: The git subcommand and its arguments, such as `["clone", url, path]`
            clone_url: The public clone URL the command talks to
            repo_path: The cached clone the command acts on, or None for a clone

        Returns:
            The command and the environment to pass to `subprocess.run`
        """
        env = self._base_git_env()
        git = ["git", *self._repository_options(repo_path)]

        token = self._get_github_token()
        if not token:
            return [*git, *args], env

        env[_GITHUB_TOKEN_ENV_VAR] = token
        config = [
            f"{_GITHUB_CREDENTIAL_HELPER_KEY}=",
            f"{_GITHUB_CREDENTIAL_HELPER_KEY}={_GITHUB_CREDENTIAL_HELPER}",
            f"url.{clone_url}.insteadOf={clone_url}",
        ]
        options = [option for entry in config for option in ("-c", entry)]
        return [*git, *options, *args], env

    def _scrub_cached_credentials(self) -> None:
        """
        Remove the credentials that earlier cocode versions stored in the origin URL of cached clones.

        Runs once per manager, over every clone in the cache, and reads and writes only local git
        configuration. A clone whose configuration cannot be read is left as it is.
        """
        if self._cache_scrubbed:
            return
        self._cache_scrubbed = True

        for repo_dir in self.cache_dir.iterdir():
            if not (repo_dir / ".git").is_dir():
                continue
            try:
                result = subprocess.run(
                    ["git", *self._repository_options(repo_dir), "config", "--get", "remote.origin.url"],
                    cwd=repo_dir,
                    capture_output=True,
                    text=True,
                    check=True,
                    env=self._base_git_env(),
                )
            except subprocess.CalledProcessError:
                continue
            match = _CREDENTIALED_GITHUB_URL.match(result.stdout.strip())
            if not match:
                continue
            try:
                subprocess.run(
                    ["git", *self._repository_options(repo_dir), "remote", "set-url", "origin", f"https://github.com/{match.group('path')}"],
                    cwd=repo_dir,
                    capture_output=True,
                    text=True,
                    check=True,
                    env=self._base_git_env(),
                )
                log.info(f"Removed stored credentials from the origin of cached repository {repo_dir.name}")
            except subprocess.CalledProcessError:
                log.warning(f"Could not remove stored credentials from the origin of cached repository {repo_dir.name}")

    def _clone_repository(self, owner: str, repo: str, branch: Optional[str], cache_path: Path, shallow: bool = True) -> None:
        """
        Clone a repository to the cache directory.

        Args:
            owner: Repository owner
            repo: Repository name
            branch: Optional branch to clone
            cache_path: Path where to clone the repository
            shallow: Whether to perform a shallow clone

        Raises:
            GitHubRepoManagerError: If cloning fails
        """
        clone_url = self._get_clone_url(owner, repo)

        # Prepare git clone arguments
        args = ["clone"]

        if shallow:
            args.append("--depth=1")

        if branch:
            args.extend(["--branch", branch])

        args.extend([clone_url, str(cache_path)])
        cmd, env = self._git_command(args, clone_url)

        log.info(f"Cloning {owner}/{repo} to {cache_path}")

        try:
            subprocess.run(cmd, capture_output=True, text=True, check=True, cwd=self.cache_dir, env=env)
            log.info(f"Successfully cloned {owner}/{repo}")
        except subprocess.CalledProcessError as exc:
            error_msg = f"Failed to clone {owner}/{repo}: {exc.stderr}"
            log.error(error_msg)
            # Clean up partial clone if it exists
            if cache_path.exists():
                shutil.rmtree(cache_path)
            raise GitHubRepoManagerError(error_msg) from exc

    def _update_repository(self, owner: str, repo: str, cache_path: Path, branch: Optional[str] = None) -> None:
        """
        Update an existing cached repository.

        The origin is first reset to the public clone URL, which also removes the token that
        cocode versions before this fix stored in the origin URL of every cached clone.

        Args:
            owner: Repository owner
            repo: Repository name
            cache_path: Path to the cached repository
            branch: Optional branch to checkout

        Raises:
            GitHubRepoManagerError: If update fails
        """
        log.info(f"Updating cached repository at {cache_path}")
        clone_url = self._get_clone_url(owner, repo)

        try:
            # Reset the origin to the credential-free URL
            subprocess.run(
                ["git", *self._repository_options(cache_path), "remote", "set-url", "origin", clone_url],
                cwd=cache_path,
                capture_output=True,
                text=True,
                check=True,
                env=self._base_git_env(),
            )

            # Fetch latest changes
            cmd, env = self._git_command(["fetch", "origin"], clone_url, cache_path)
            subprocess.run(cmd, cwd=cache_path, capture_output=True, text=True, check=True, env=env)

            # Checkout specific branch if requested; a Git LFS filter may download through it
            if branch:
                cmd, env = self._git_command(["checkout", branch], clone_url, cache_path)
                subprocess.run(cmd, cwd=cache_path, capture_output=True, text=True, check=True, env=env)

            # Pull latest changes
            cmd, env = self._git_command(["pull"], clone_url, cache_path)
            subprocess.run(cmd, cwd=cache_path, capture_output=True, text=True, check=True, env=env)

            log.info(f"Successfully updated repository at {cache_path}")

        except subprocess.CalledProcessError as exc:
            error_msg = f"Failed to update repository at {cache_path}: {exc.stderr}"
            log.error(error_msg)
            raise GitHubRepoManagerError(error_msg) from exc

    def get_local_repo_path(
        self,
        github_url_or_identifier: str,
        force_refresh: bool = False,
        shallow: bool = True,
        temp_dir: bool = False,
    ) -> str:
        """
        Get a local path to a GitHub repository, cloning if necessary.

        Args:
            github_url_or_identifier: GitHub URL or owner/repo format
            force_refresh: If True, force a fresh clone even if cached
            shallow: Whether to perform shallow clone (faster, less history)
            temp_dir: If True, clone to a temporary directory instead of cache

        Returns:
            Local path to the repository

        Raises:
            GitHubRepoManagerError: If repository cannot be accessed
        """
        owner, repo, branch = self.parse_github_url(github_url_or_identifier)

        if temp_dir:
            # Clone to a temporary directory
            temp_path = Path(tempfile.mkdtemp(prefix=f"cocode_{owner}_{repo}_"))
            self._clone_repository(owner, repo, branch, temp_path, shallow=shallow)
            return str(temp_path)

        cache_path = self._get_cache_path(owner, repo)
        self._scrub_cached_credentials()

        # Check if we need to clone or update
        if force_refresh and cache_path.exists():
            log.info(f"Force refresh requested, removing cached repository at {cache_path}")
            shutil.rmtree(cache_path)

        if not cache_path.exists():
            # Clone the repository
            self._clone_repository(owner, repo, branch, cache_path, shallow=shallow)
        else:
            # Repository exists, update it
            try:
                self._update_repository(owner, repo, cache_path, branch)
            except GitHubRepoManagerError:
                # If update fails, try a fresh clone
                log.warning(f"Update failed, attempting fresh clone of {owner}/{repo}")
                shutil.rmtree(cache_path)
                self._clone_repository(owner, repo, branch, cache_path, shallow=shallow)

        return str(cache_path)

    def cleanup_cache(self, max_age_days: int = 7) -> None:
        """
        Clean up old cached repositories.

        Args:
            max_age_days: Remove cached repos older than this many days
        """
        import time

        current_time = time.time()
        cutoff_time = current_time - (max_age_days * 24 * 60 * 60)

        log.info(f"Cleaning up cached repositories older than {max_age_days} days")

        for repo_dir in self.cache_dir.iterdir():
            if repo_dir.is_dir():
                repo_mtime = repo_dir.stat().st_mtime
                if repo_mtime < cutoff_time:
                    log.info(f"Removing old cached repository: {repo_dir}")
                    shutil.rmtree(repo_dir)

    def list_cached_repos(self) -> List[str]:
        """
        List all cached repositories.

        Returns:
            List of cached repository identifiers
        """
        cached_repos: List[str] = []
        for repo_dir in self.cache_dir.iterdir():
            if repo_dir.is_dir():
                # Convert cache directory name back to owner/repo format
                dir_name = repo_dir.name
                if "_" in dir_name:
                    cached_repos.append(dir_name.replace("_", "/", 1))

        return cached_repos
