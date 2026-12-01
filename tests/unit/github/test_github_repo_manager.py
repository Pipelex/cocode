"""
Unit tests for GitHub repository manager functionality.
"""

import os
import subprocess
import tempfile
from pathlib import Path

import pytest
from pytest_mock import MockerFixture

from cocode.github.github_repo_manager import GitHubRepoManager, GitHubRepoManagerError


class TestGitHubRepoManager:
    """Test cases for GitHub repository manager."""

    def test_is_github_url_https_format(self):
        """Test detection of HTTPS GitHub URLs."""
        assert GitHubRepoManager.is_github_url("https://github.com/owner/repo")
        assert GitHubRepoManager.is_github_url("http://github.com/owner/repo")
        assert GitHubRepoManager.is_github_url("https://github.com/owner/repo.git")
        assert GitHubRepoManager.is_github_url("https://github.com/owner/repo/tree/main")

    def test_is_github_url_ssh_format(self):
        """Test detection of SSH GitHub URLs."""
        assert GitHubRepoManager.is_github_url("git@github.com:owner/repo.git")
        assert GitHubRepoManager.is_github_url("git@github.com:owner/repo")

    def test_is_github_url_short_format(self):
        """Test detection of short GitHub identifiers."""
        assert GitHubRepoManager.is_github_url("owner/repo")
        assert GitHubRepoManager.is_github_url("microsoft/vscode")
        assert GitHubRepoManager.is_github_url("facebook/react")

        # Test ambiguous cases that should be treated as GitHub repos
        assert GitHubRepoManager.is_github_url("username/project")
        assert GitHubRepoManager.is_github_url("org/library")

    def test_is_github_url_local_paths(self):
        """Test that local paths are not detected as GitHub URLs."""
        assert not GitHubRepoManager.is_github_url("./local/path")
        assert not GitHubRepoManager.is_github_url("/absolute/path")
        assert not GitHubRepoManager.is_github_url("~/home/path")
        assert not GitHubRepoManager.is_github_url("relative/path.txt")
        assert not GitHubRepoManager.is_github_url("docs/readme.md")
        assert not GitHubRepoManager.is_github_url(".")
        assert not GitHubRepoManager.is_github_url("..")

    def test_is_github_url_invalid_formats(self):
        """Test that invalid formats are not detected as GitHub URLs."""
        assert not GitHubRepoManager.is_github_url("just-a-string")
        assert not GitHubRepoManager.is_github_url("owner/")
        assert not GitHubRepoManager.is_github_url("/repo")
        assert not GitHubRepoManager.is_github_url("")

    def test_parse_github_url_https_format(self):
        """Test parsing of HTTPS GitHub URLs."""
        owner, repo, branch = GitHubRepoManager.parse_github_url("https://github.com/owner/repo")
        assert owner == "owner"
        assert repo == "repo"
        assert branch is None

        owner, repo, branch = GitHubRepoManager.parse_github_url("https://github.com/owner/repo.git")
        assert owner == "owner"
        assert repo == "repo"
        assert branch is None

        owner, repo, branch = GitHubRepoManager.parse_github_url("https://github.com/owner/repo/tree/main")
        assert owner == "owner"
        assert repo == "repo"
        assert branch == "main"

        owner, repo, branch = GitHubRepoManager.parse_github_url("https://github.com/owner/repo/tree/feature/branch")
        assert owner == "owner"
        assert repo == "repo"
        assert branch == "feature/branch"

    def test_parse_github_url_ssh_format(self):
        """Test parsing of SSH GitHub URLs."""
        owner, repo, branch = GitHubRepoManager.parse_github_url("git@github.com:owner/repo.git")
        assert owner == "owner"
        assert repo == "repo"
        assert branch is None

        owner, repo, branch = GitHubRepoManager.parse_github_url("git@github.com:owner/repo")
        assert owner == "owner"
        assert repo == "repo"
        assert branch is None

    def test_parse_github_url_short_format(self):
        """Test parsing of short GitHub identifiers."""
        owner, repo, branch = GitHubRepoManager.parse_github_url("owner/repo")
        assert owner == "owner"
        assert repo == "repo"
        assert branch is None

        owner, repo, branch = GitHubRepoManager.parse_github_url("owner/repo@main")
        assert owner == "owner"
        assert repo == "repo"
        assert branch == "main"

    def test_parse_github_url_invalid_formats(self):
        """Test that invalid formats raise appropriate errors."""
        with pytest.raises(GitHubRepoManagerError):
            GitHubRepoManager.parse_github_url("invalid-url")

        with pytest.raises(GitHubRepoManagerError):
            GitHubRepoManager.parse_github_url("https://github.com/owner")

        with pytest.raises(GitHubRepoManagerError):
            GitHubRepoManager.parse_github_url("owner/repo/extra")

    def test_get_cache_path(self):
        """Test cache path generation."""
        with tempfile.TemporaryDirectory() as temp_dir:
            manager = GitHubRepoManager(cache_dir=temp_dir)
            cache_path = manager._get_cache_path("owner", "repo")  # pyright: ignore[reportPrivateUsage]
            expected_path = Path(temp_dir) / "owner_repo"
            assert cache_path == expected_path

    def test_clone_repository_success(self, mocker: MockerFixture) -> None:
        """Test successful repository cloning."""
        mock_get_env = mocker.patch("cocode.github.github_repo_manager.get_optional_env")
        mock_get_env.return_value = "test_token"  # Mock token to avoid GitHub CLI call
        mock_run = mocker.patch("subprocess.run")
        mock_run.return_value = mocker.MagicMock(returncode=0)

        with tempfile.TemporaryDirectory() as temp_dir:
            manager = GitHubRepoManager(cache_dir=temp_dir)
            cache_path = Path(temp_dir) / "test_repo"

            manager._clone_repository("owner", "repo", None, cache_path)  # pyright: ignore[reportPrivateUsage]

            # Verify git clone command was called
            mock_run.assert_called_once()
            args = mock_run.call_args[0][0]
            assert "git" in args
            assert "clone" in args
            assert "--depth=1" in args

    def test_clone_repository_keeps_token_out_of_argv(self, mocker: MockerFixture) -> None:
        """The token reaches git through the environment, never through the command line."""
        mocker.patch("cocode.github.github_repo_manager.get_optional_env", return_value="SECRET_TOKEN")
        mock_run = mocker.patch("subprocess.run")
        mock_run.return_value = mocker.MagicMock(returncode=0)

        with tempfile.TemporaryDirectory() as temp_dir:
            manager = GitHubRepoManager(cache_dir=temp_dir)
            manager._clone_repository("owner", "repo", None, Path(temp_dir) / "test_repo")  # pyright: ignore[reportPrivateUsage]

        args = mock_run.call_args[0][0]
        assert not any("SECRET_TOKEN" in arg for arg in args)
        assert "https://github.com/owner/repo.git" in args
        env = mock_run.call_args.kwargs["env"]
        assert env["COCODE_GITHUB_TOKEN"] == "SECRET_TOKEN"
        assert not any("SECRET_TOKEN" in value for key, value in env.items() if key.startswith("GIT_CONFIG_"))

    def test_clone_repository_failure(self, mocker: MockerFixture, suppress_error_logs: None) -> None:
        """Test repository cloning failure handling."""
        from subprocess import CalledProcessError

        mock_get_env = mocker.patch("cocode.github.github_repo_manager.get_optional_env")
        mock_get_env.return_value = "test_token"
        mock_run = mocker.patch("subprocess.run")
        mock_run.side_effect = CalledProcessError(1, "git", stderr="Repository not found")

        with tempfile.TemporaryDirectory() as temp_dir:
            manager = GitHubRepoManager(cache_dir=temp_dir)
            cache_path = Path(temp_dir) / "test_repo"

            with pytest.raises(GitHubRepoManagerError):
                manager._clone_repository("owner", "repo", None, cache_path)  # pyright: ignore[reportPrivateUsage]

    def test_clone_repository_failure_does_not_show_token(self, mocker: MockerFixture, suppress_error_logs: None) -> None:
        """A failed clone's error and the error it chains carry no token."""
        mocker.patch("cocode.github.github_repo_manager.get_optional_env", return_value="SECRET_TOKEN")
        real_run = subprocess.run

        def failing_git(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
            # Run a command that fails the way git does, with the argv git would have received
            return real_run(["false", *cmd[1:]], capture_output=True, text=True, check=True)

        mocker.patch("subprocess.run", side_effect=failing_git)

        with tempfile.TemporaryDirectory() as temp_dir:
            manager = GitHubRepoManager(cache_dir=temp_dir)
            with pytest.raises(GitHubRepoManagerError) as exc_info:
                manager._clone_repository("owner", "repo", None, Path(temp_dir) / "test_repo")  # pyright: ignore[reportPrivateUsage]

        assert "SECRET_TOKEN" not in str(exc_info.value)
        assert "SECRET_TOKEN" not in str(exc_info.value.__cause__)

    def test_get_clone_url_never_carries_token(self, mocker: MockerFixture) -> None:
        """The clone URL is public whether or not a token is available."""
        mocker.patch("cocode.github.github_repo_manager.get_optional_env", return_value="test_token")

        clone_url = GitHubRepoManager._get_clone_url("owner", "repo")  # pyright: ignore[reportPrivateUsage]

        assert clone_url == "https://github.com/owner/repo.git"

    def test_get_github_token_from_env(self, mocker: MockerFixture) -> None:
        """GITHUB_PAT wins over the GitHub CLI."""
        mocker.patch("cocode.github.github_repo_manager.get_optional_env", return_value="test_token")
        mock_run = mocker.patch("subprocess.run")

        assert GitHubRepoManager._get_github_token() == "test_token"  # pyright: ignore[reportPrivateUsage]
        mock_run.assert_not_called()

    def test_get_github_token_with_gh_cli(self, mocker: MockerFixture) -> None:
        """Without GITHUB_PAT, the token comes from the GitHub CLI."""
        mocker.patch("cocode.github.github_repo_manager.get_optional_env", return_value=None)
        mock_run = mocker.patch("subprocess.run")
        mock_run.return_value = mocker.MagicMock(stdout="cli_token\n", returncode=0)

        assert GitHubRepoManager._get_github_token() == "cli_token"  # pyright: ignore[reportPrivateUsage]

    def test_get_github_token_no_auth(self, mocker: MockerFixture) -> None:
        """Without GITHUB_PAT or a signed-in GitHub CLI, there is no token."""
        from subprocess import CalledProcessError

        mocker.patch("cocode.github.github_repo_manager.get_optional_env", return_value=None)
        mocker.patch("subprocess.run", side_effect=CalledProcessError(1, "gh"))

        assert GitHubRepoManager._get_github_token() is None  # pyright: ignore[reportPrivateUsage]

    def test_git_env_without_token(self, mocker: MockerFixture) -> None:
        """Without a token, git gets no helper and is told never to prompt, on the terminal or through askpass."""
        mocker.patch.object(GitHubRepoManager, "_get_github_token", return_value=None)
        mocker.patch.dict(os.environ, {"GIT_ASKPASS": "/usr/bin/some-askpass"})
        os.environ.pop("GIT_CONFIG_COUNT", None)

        env = GitHubRepoManager()._git_env()  # pyright: ignore[reportPrivateUsage]

        assert env["GIT_TERMINAL_PROMPT"] == "0"
        assert env["GIT_ASKPASS"] == ""
        assert "GIT_CONFIG_COUNT" not in env
        assert "COCODE_GITHUB_TOKEN" not in env

    def test_git_env_appends_to_existing_git_config_entries(self, mocker: MockerFixture) -> None:
        """GIT_CONFIG_* entries already in the environment are kept, and the helper entries are added after them."""
        mocker.patch.object(GitHubRepoManager, "_get_github_token", return_value="test_token")
        mocker.patch.dict(os.environ, {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "core.quotePath", "GIT_CONFIG_VALUE_0": "false"})

        env = GitHubRepoManager()._git_env()  # pyright: ignore[reportPrivateUsage]

        assert env["GIT_CONFIG_COUNT"] == "3"
        assert env["GIT_CONFIG_KEY_0"] == "core.quotePath"
        assert env["GIT_CONFIG_KEY_1"] == "credential.https://github.com.helper"
        assert env["GIT_CONFIG_VALUE_1"] == ""
        assert env["GIT_CONFIG_KEY_2"] == "credential.https://github.com.helper"

    @staticmethod
    def _isolated_git_env(env: dict[str, str], home: Path) -> dict[str, str]:
        """Point git at a scratch home and a scratch global config, away from this machine's own."""
        global_config = home / "gitconfig"
        user_helper_log = home / "user-helper.log"
        user_helper = home / "user-helper.sh"
        user_helper.write_text(f'#!/bin/sh\necho "$1" >> "{user_helper_log}"\necho username=saveduser\necho password=savedpassword\n')
        user_helper.chmod(0o755)
        global_config.write_text(f"[credential]\n\thelper = {user_helper}\n")
        return {**env, "HOME": str(home), "GIT_CONFIG_GLOBAL": str(global_config), "GIT_CONFIG_NOSYSTEM": "1"}

    def test_git_env_answers_github_credentials_with_the_token(self, mocker: MockerFixture, tmp_path: Path) -> None:
        """The installed git gets the token from cocode's helper for github.com, and never asks the user's own helper."""
        mocker.patch.object(GitHubRepoManager, "_get_github_token", return_value="test_token")
        env = self._isolated_git_env(GitHubRepoManager()._git_env(), tmp_path)  # pyright: ignore[reportPrivateUsage]

        result = subprocess.run(
            ["git", "credential", "fill"],
            input="protocol=https\nhost=github.com\npath=owner/repo.git\n\n",
            capture_output=True,
            text=True,
            check=True,
            env=env,
        )

        assert "username=x-access-token" in result.stdout
        assert "password=test_token" in result.stdout
        assert not (tmp_path / "user-helper.log").exists()

    def test_git_env_keeps_user_helper_for_other_hosts(self, mocker: MockerFixture, tmp_path: Path) -> None:
        """cocode's helper and the reset that precedes it apply to github.com alone."""
        mocker.patch.object(GitHubRepoManager, "_get_github_token", return_value="test_token")
        env = self._isolated_git_env(GitHubRepoManager()._git_env(), tmp_path)  # pyright: ignore[reportPrivateUsage]

        result = subprocess.run(
            ["git", "credential", "fill"],
            input="protocol=https\nhost=example.com\n\n",
            capture_output=True,
            text=True,
            check=True,
            env=env,
        )

        assert "password=savedpassword" in result.stdout
        assert "test_token" not in result.stdout

    def test_update_repository_success(self, mocker: MockerFixture) -> None:
        """Test successful repository update."""
        mocker.patch.object(GitHubRepoManager, "_get_github_token", return_value=None)
        mock_run = mocker.patch("subprocess.run")
        mock_run.return_value = mocker.MagicMock(returncode=0)

        with tempfile.TemporaryDirectory() as temp_dir:
            manager = GitHubRepoManager(cache_dir=temp_dir)
            cache_path = Path(temp_dir) / "test_repo"
            cache_path.mkdir()

            manager._update_repository("owner", "repo", cache_path)  # pyright: ignore[reportPrivateUsage]

            # Verify git commands were called: set-url, fetch and pull
            commands = [call[0][0] for call in mock_run.call_args_list]
            assert commands == [
                ["git", "remote", "set-url", "origin", "https://github.com/owner/repo.git"],
                ["git", "fetch", "origin"],
                ["git", "pull"],
            ]

    def test_update_repository_scrubs_token_from_legacy_clone(self, mocker: MockerFixture) -> None:
        """A cached clone whose origin URL carries a token, as older versions stored it, loses it on update."""
        mocker.patch.object(GitHubRepoManager, "_get_github_token", return_value=None)

        with tempfile.TemporaryDirectory() as temp_dir:
            manager = GitHubRepoManager(cache_dir=temp_dir)
            cache_path = Path(temp_dir) / "owner_repo"
            subprocess.run(["git", "init", "-q", str(cache_path)], check=True)
            subprocess.run(
                ["git", "remote", "add", "origin", "https://LEGACY_TOKEN@github.com/owner/repo.git"],
                cwd=cache_path,
                check=True,
            )
            real_run = subprocess.run

            def run_locally(cmd: list[str], **kwargs: object) -> object:
                # Let the local set-url run, stop the network commands
                if cmd[:3] == ["git", "remote", "set-url"]:
                    return real_run(cmd, cwd=cache_path, capture_output=True, text=True, check=True)
                return mocker.MagicMock(returncode=0)

            mocker.patch("subprocess.run", side_effect=run_locally)

            manager._update_repository("owner", "repo", cache_path)  # pyright: ignore[reportPrivateUsage]

            config = (cache_path / ".git" / "config").read_text()
            assert "LEGACY_TOKEN" not in config
            assert "url = https://github.com/owner/repo.git" in config

    def test_update_repository_failure(self, mocker: MockerFixture, suppress_error_logs: None) -> None:
        """Test repository update failure handling."""
        from subprocess import CalledProcessError

        mocker.patch.object(GitHubRepoManager, "_get_github_token", return_value=None)
        mock_run = mocker.patch("subprocess.run")
        mock_run.side_effect = CalledProcessError(1, "git", stderr="Update failed")

        with tempfile.TemporaryDirectory() as temp_dir:
            manager = GitHubRepoManager(cache_dir=temp_dir)
            cache_path = Path(temp_dir) / "test_repo"
            cache_path.mkdir()

            with pytest.raises(GitHubRepoManagerError):
                manager._update_repository("owner", "repo", cache_path)  # pyright: ignore[reportPrivateUsage]

    def test_list_cached_repos(self):
        """Test listing cached repositories."""
        with tempfile.TemporaryDirectory() as temp_dir:
            manager = GitHubRepoManager(cache_dir=temp_dir)

            # Create some fake cached repos
            (Path(temp_dir) / "owner1_repo1").mkdir()
            (Path(temp_dir) / "owner2_repo2").mkdir()
            (Path(temp_dir) / "not_a_repo_file.txt").touch()

            cached_repos = manager.list_cached_repos()

            assert "owner1/repo1" in cached_repos
            assert "owner2/repo2" in cached_repos
            assert len(cached_repos) == 2

    def test_cleanup_cache(self):
        """Test cache cleanup functionality."""
        import time

        with tempfile.TemporaryDirectory() as temp_dir:
            manager = GitHubRepoManager(cache_dir=temp_dir)

            # Create an old directory
            old_repo_dir = Path(temp_dir) / "old_repo"
            old_repo_dir.mkdir()

            # Set modification time to 10 days ago
            old_time = time.time() - (10 * 24 * 60 * 60)
            os.utime(old_repo_dir, (old_time, old_time))

            # Create a new directory
            new_repo_dir = Path(temp_dir) / "new_repo"
            new_repo_dir.mkdir()

            # Cleanup repos older than 7 days
            manager.cleanup_cache(max_age_days=7)

            # Old repo should be deleted, new repo should remain
            assert not old_repo_dir.exists()
            assert new_repo_dir.exists()

    def test_get_local_repo_path_temp_dir(self, mocker: MockerFixture) -> None:
        """Test getting local repo path with temporary directory."""
        manager = GitHubRepoManager()

        mock_clone = mocker.patch("cocode.github.github_repo_manager.GitHubRepoManager._clone_repository")
        mock_mkdtemp = mocker.patch("tempfile.mkdtemp")
        mock_mkdtemp.return_value = "/tmp/test_temp_dir"

        result = manager.get_local_repo_path("owner/repo", temp_dir=True)

        assert result == "/tmp/test_temp_dir"
        mock_clone.assert_called_once()

    def test_get_local_repo_path_cached(self, mocker: MockerFixture) -> None:
        """Test getting local repo path with existing cache."""
        mock_clone = mocker.patch("cocode.github.github_repo_manager.GitHubRepoManager._clone_repository")
        mock_update = mocker.patch("cocode.github.github_repo_manager.GitHubRepoManager._update_repository")

        with tempfile.TemporaryDirectory() as temp_dir:
            manager = GitHubRepoManager(cache_dir=temp_dir)

            # Create existing cache directory
            cache_path = Path(temp_dir) / "owner_repo"
            cache_path.mkdir()

            result = manager.get_local_repo_path("owner/repo")

            assert result == str(cache_path)
            mock_update.assert_called_once()
            mock_clone.assert_not_called()

    def test_get_local_repo_path_fresh_clone(self, mocker: MockerFixture) -> None:
        """Test getting local repo path with fresh clone."""
        mock_clone = mocker.patch("cocode.github.github_repo_manager.GitHubRepoManager._clone_repository")

        with tempfile.TemporaryDirectory() as temp_dir:
            manager = GitHubRepoManager(cache_dir=temp_dir)

            result = manager.get_local_repo_path("owner/repo")

            expected_path = str(Path(temp_dir) / "owner_repo")
            assert result == expected_path
            mock_clone.assert_called_once()

    def test_get_local_repo_path_force_refresh(self, mocker: MockerFixture) -> None:
        """Test getting local repo path with force refresh."""
        mock_clone = mocker.patch("cocode.github.github_repo_manager.GitHubRepoManager._clone_repository")
        mock_update = mocker.patch("cocode.github.github_repo_manager.GitHubRepoManager._update_repository")

        with tempfile.TemporaryDirectory() as temp_dir:
            manager = GitHubRepoManager(cache_dir=temp_dir)

            # Create existing cache directory
            cache_path = Path(temp_dir) / "owner_repo"
            cache_path.mkdir()

            result = manager.get_local_repo_path("owner/repo", force_refresh=True)

            assert result == str(cache_path)
            mock_clone.assert_called_once()
            mock_update.assert_not_called()
