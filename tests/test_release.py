"""Релизный скрипт: версия по conventional-коммитам, CHANGELOG и подъём версий в файлах."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import pytest

from scripts import release

PROJECT_URL = "https://github.com/owner/repo"


def commit(
    sha: str = "a" * 40,
    *,
    type_: str = "feat",
    scope: str | None = None,
    description: str = "сделать хорошо",
    breaking: bool = False,
    references: tuple[int, ...] = (),
) -> release.Commit:
    return release.Commit(
        sha=sha,
        type=type_,
        scope=scope,
        description=description,
        breaking=breaking,
        references=references,
    )


def test_parse_commit_reads_scope_and_breaking() -> None:
    parsed = release.parse_commit("b" * 40, "feat(api)!: новый маршрут", "тело")

    assert parsed is not None
    assert parsed.type == "feat"
    assert parsed.scope == "api"
    assert parsed.breaking is True
    assert parsed.description == "новый маршрут"


def test_parse_commit_skips_non_conventional_and_release_commits() -> None:
    assert release.parse_commit("c" * 40, "Merge pull request #10 from x", "") is None
    assert release.parse_commit("c" * 40, "chore(main): release 0.2.3", "") is None


def test_parse_commit_sees_breaking_change_in_body_and_closes() -> None:
    body = "BREAKING CHANGE: формат ответа другой\n\nCloses #12"

    parsed = release.parse_commit("d" * 40, "fix: поправить ответ", body)

    assert parsed is not None
    assert parsed.breaking is True
    assert parsed.references == (12,)


def test_collect_commits_splits_git_log_records() -> None:
    raw = f"{'e' * 40}\x1ffeat: первое\x1f\x1e{'f' * 40}\x1ffix: второе\x1fCloses #3\x1e"

    commits = release.collect_commits(raw)

    assert [item.type for item in commits] == ["feat", "fix"]
    assert commits[1].references == (3,)


@pytest.mark.parametrize(
    ("types", "breaking", "expected"),
    [
        ({"docs", "chore"}, False, "none"),
        ({"fix"}, False, "patch"),
        ({"perf", "docs"}, False, "patch"),
        ({"feat", "fix"}, False, "minor"),
        ({"feat"}, True, "major"),
        ({"fix"}, True, "major"),
    ],
)
def test_bump_for(types: set[str], breaking: bool, expected: str) -> None:
    commits = [commit(type_=type_, breaking=breaking) for type_ in sorted(types)]

    assert release.bump_for(commits) == expected


def test_next_version_keeps_major_at_zero_until_one() -> None:
    assert release.next_version("0.2.3", "major") == "0.3.0"
    assert release.next_version("0.2.3", "minor") == "0.3.0"
    assert release.next_version("0.2.3", "patch") == "0.2.4"
    assert release.next_version("1.2.3", "major") == "2.0.0"


def test_next_version_rejects_unknown_bump() -> None:
    with pytest.raises(release.ReleaseError):
        release.next_version("0.2.3", "none")


def test_normalize_remote_handles_ssh_and_https() -> None:
    assert release.normalize_remote("git@github.com:owner/repo.git") == PROJECT_URL
    assert release.normalize_remote("https://github.com/owner/repo.git") == PROJECT_URL


def test_render_section_groups_commits_and_links_them() -> None:
    commits = [
        commit(sha="1" * 40, type_="feat", scope="api", description="маршрут"),
        commit(sha="2" * 40, type_="fix", description="починить", references=(7,)),
        commit(sha="3" * 40, type_="docs", description="описать"),
    ]

    section = release.render_section("0.3.0", "0.2.3", commits, PROJECT_URL, dt.date(2026, 12, 10))

    assert section.startswith(f"## [0.3.0]({PROJECT_URL}/compare/v0.2.3...v0.3.0) (2026-12-10)\n")
    assert "### Features" in section
    assert "* **api:** маршрут" in section
    assert f"[#{7}]({PROJECT_URL}/issues/7)" in section
    assert section.index("### Features") < section.index("### Bug Fixes")
    assert "### Documentation" in section


def test_render_section_uses_release_link_for_first_release() -> None:
    section = release.render_section("0.1.0", None, [commit()], PROJECT_URL, dt.date(2026, 1, 2))

    assert f"({PROJECT_URL}/releases/tag/v0.1.0)" in section


def make_project(root: Path) -> None:
    (root / "app").mkdir()
    (root / "app" / "__init__.py").write_text(
        '__all__ = ["__version__"]\n\n__version__ = "0.2.3"\n',
        encoding="utf-8",
    )
    (root / "pyproject.toml").write_text(
        '[project]\nname = "call-calendar"\nversion = "0.2.3"\n\n[tool.other]\nversion = "9.9.9"\n',
        encoding="utf-8",
    )
    (root / "CHANGELOG.md").write_text(
        "# Changelog\n\n## [0.2.3](.../v0.2.3) (2026-12-10)\n\n### Bug Fixes\n\n* старое\n",
        encoding="utf-8",
    )


def test_update_pyproject_touches_only_project_version(tmp_path: Path) -> None:
    make_project(tmp_path)

    previous = release.update_pyproject(tmp_path, "0.3.0")

    assert previous == "0.2.3"
    text = (tmp_path / "pyproject.toml").read_text(encoding="utf-8")
    assert 'version = "0.3.0"' in text
    assert 'version = "9.9.9"' in text


def test_update_package_version_keeps_the_rest(tmp_path: Path) -> None:
    make_project(tmp_path)

    previous = release.update_package_version(tmp_path, "0.3.0")

    assert previous == "0.2.3"
    text = (tmp_path / "app" / "__init__.py").read_text(encoding="utf-8")
    assert '__all__ = ["__version__"]' in text
    assert '__version__ = "0.3.0"' in text


def test_update_changelog_puts_the_section_first(tmp_path: Path) -> None:
    make_project(tmp_path)
    section = "## [0.3.0](link) (2026-12-10)\n\n### Features\n\n* новое\n"

    release.update_changelog(tmp_path, section)

    text = (tmp_path / "CHANGELOG.md").read_text(encoding="utf-8")
    assert text.startswith("# Changelog\n\n## [0.3.0](link) (2026-12-10)\n")
    assert text.index("## [0.3.0]") < text.index("## [0.2.3]")
    assert text.count("\n## ") == 2
