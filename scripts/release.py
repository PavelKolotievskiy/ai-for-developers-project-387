"""Выпуск релиза одной командой: версия, CHANGELOG, тег и GitHub Release.

PR в main не создаётся: скрипт поднимает версию прямо в main, коммитит её, ставит тег
`vX.Y.Z`, пушит main с тегом и создаёт GitHub Release через `gh`.

Версию решают conventional-коммиты с прошлого тега: `feat` → minor,
`fix`/`perf`/`revert` → patch, `!` или `BREAKING CHANGE` → major (до 1.0 major
превращается в minor — так же вёл себя release-please с `bump-minor-pre-major`).

Запуск: `mise run release` (план без изменений — `mise run release -- --dry-run`).
"""

from __future__ import annotations

import argparse
import datetime as dt
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TAG_PREFIX = "v"

# Порядок задаёт порядок разделов в CHANGELOG.md — как было у release-please.
TYPE_SECTIONS = {
    "feat": "Features",
    "fix": "Bug Fixes",
    "perf": "Performance Improvements",
    "revert": "Reverts",
    "docs": "Documentation",
    "style": "Styles",
    "refactor": "Code Refactoring",
    "test": "Tests",
    "build": "Build System",
    "ci": "Continuous Integration",
    "chore": "Miscellaneous Chores",
}
# Типы, которые поднимают patch; feat и breaking разбираются отдельно.
PATCH_TYPES = frozenset({"fix", "perf", "revert"})

SUBJECT_RE = re.compile(
    r"^(?P<type>[a-z]+)(?:\((?P<scope>[^)]*)\))?(?P<breaking>!)?:\s+(?P<description>.+)$"
)
CLOSES_RE = re.compile(r"(?i)\b(?:closes|fixes|resolves)\s+#(?P<number>\d+)")
BREAKING_RE = re.compile(r"(?im)^BREAKING[ -]CHANGE:")
# Коммиты самого релизного процесса в CHANGELOG не нужны.
RELEASE_COMMIT_RE = re.compile(r"^chore\((?:main|release)\):\s+release\s", re.IGNORECASE)
VERSION_RE = re.compile(r"^(?P<major>\d+)\.(?P<minor>\d+)\.(?P<patch>\d+)$")
SSH_REMOTE_RE = re.compile(r"^git@(?P<host>[^:]+):(?P<path>.+)$")


class ReleaseError(Exception):
    """Релиз выпустить нельзя: объяснение печатается человеку."""


@dataclass(frozen=True)
class Commit:
    sha: str
    type: str
    scope: str | None
    description: str
    breaking: bool
    references: tuple[int, ...]


def run(*args: str, check: bool = True) -> str:
    """Выполнить команду в корне репозитория и вернуть её stdout."""
    completed = subprocess.run(
        args,
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if check and completed.returncode != 0:
        command = " ".join(args)
        raise ReleaseError(f"команда `{command}` упала:\n{completed.stderr.strip()}")
    return completed.stdout


def normalize_remote(url: str) -> str:
    """Привести `git@github.com:owner/repo.git` и https-адрес к https-виду без `.git`."""
    url = url.strip()
    if url.endswith(".git"):
        url = url[: -len(".git")]
    match = SSH_REMOTE_RE.match(url)
    if match:
        return f"https://{match['host']}/{match['path']}"
    return url


def project_url() -> str:
    return normalize_remote(run("git", "remote", "get-url", "origin"))


def parse_version(text: str) -> tuple[int, int, int]:
    match = VERSION_RE.match(text.strip().lstrip(TAG_PREFIX))
    if not match:
        raise ReleaseError(f"не понимаю версию {text!r}: нужен вид X.Y.Z")
    return int(match["major"]), int(match["minor"]), int(match["patch"])


def next_version(current: str, bump: str, *, bump_minor_pre_major: bool = True) -> str:
    major, minor, patch = parse_version(current)
    if bump == "major":
        if bump_minor_pre_major and major == 0:
            bump = "minor"
        else:
            return f"{major + 1}.0.0"
    if bump == "minor":
        return f"{major}.{minor + 1}.0"
    if bump == "patch":
        return f"{major}.{minor}.{patch + 1}"
    raise ReleaseError(f"не понимаю, что поднимать: {bump!r}")


def parse_commit(sha: str, subject: str, body: str) -> Commit | None:
    """Разобрать коммит; вернуть None, если это не conventional-commit."""
    subject = subject.strip()
    if RELEASE_COMMIT_RE.match(subject):
        return None
    match = SUBJECT_RE.match(subject)
    if not match:
        return None
    message = f"{subject}\n{body}"
    return Commit(
        sha=sha,
        type=match["type"],
        scope=(match["scope"] or "").strip() or None,
        description=match["description"].strip(),
        breaking=bool(match["breaking"]) or bool(BREAKING_RE.search(body)),
        references=tuple(sorted({int(number) for number in CLOSES_RE.findall(message)})),
    )


def collect_commits(raw: str) -> list[Commit]:
    """Разобрать вывод `git log --format=%H<US>%s<US>%b<RS>`."""
    commits = []
    for record in raw.split("\x1e"):
        # Разделители \x1c-\x1f в Python считаются пробельными символами, поэтому
        # срезаем только переводы строк: иначе последнее поле (пустое тело) съест strip().
        record = record.strip("\r\n")
        if not record:
            continue
        fields = record.split("\x1f")
        if len(fields) < 3:
            continue
        commit = parse_commit(fields[0], fields[1], fields[2])
        if commit is not None:
            commits.append(commit)
    return commits


def commits_since(tag: str | None) -> list[Commit]:
    revision = f"{tag}..HEAD" if tag else "HEAD"
    raw = run("git", "log", revision, "--no-merges", "--format=%H%x1f%s%x1f%b%x1e")
    return collect_commits(raw)


def bump_for(commits: list[Commit]) -> str:
    if any(commit.breaking for commit in commits):
        return "major"
    types = {commit.type for commit in commits}
    if "feat" in types:
        return "minor"
    if types & PATCH_TYPES:
        return "patch"
    return "none"


def render_entry(commit: Commit, url: str) -> str:
    scope = f"**{commit.scope}:** " if commit.scope else ""
    link = f"[{commit.sha[:7]}]({url}/commit/{commit.sha})"
    entry = f"* {scope}{commit.description} ({link})"
    if commit.references:
        references = ", ".join(
            f"[#{number}]({url}/issues/{number})" for number in commit.references
        )
        entry = f"{entry}, closes {references}"
    return entry


def render_section(
    version: str,
    previous: str | None,
    commits: list[Commit],
    url: str,
    date: dt.date,
) -> str:
    """Собрать раздел CHANGELOG.md в том же виде, в каком его писал release-please."""
    tag = f"{TAG_PREFIX}{version}"
    heading = f"[{version}]({url}/releases/tag/{tag})"
    if previous:
        heading = f"[{version}]({url}/compare/{TAG_PREFIX}{previous}...{tag})"
    sections: dict[str, list[str]] = {}
    for commit in commits:
        name = TYPE_SECTIONS.get(commit.type)
        if name is None:
            continue
        sections.setdefault(name, []).append(render_entry(commit, url))
    lines = [f"## {heading} ({date.isoformat()})", ""]
    for name in dict.fromkeys(TYPE_SECTIONS.values()):
        entries = sections.get(name)
        if not entries:
            continue
        lines.extend([f"### {name}", "", *entries, ""])
    return "\n".join(lines).rstrip() + "\n"


def update_pyproject(root: Path, version: str) -> str:
    """Поднять `version` в таблице [project]; вернуть старое значение."""
    path = root / "pyproject.toml"
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    table = ""
    for index, line in enumerate(lines):
        header = re.match(r"^\[(?P<table>[^\]]+)\]\s*$", line)
        if header:
            table = header["table"]
            continue
        if table != "project":
            continue
        match = re.match(r'^version\s*=\s*"(?P<version>[^"]*)"', line)
        if not match:
            continue
        lines[index] = re.sub(
            r'^version\s*=\s*"[^"]*"',
            f'version = "{version}"',
            line,
            count=1,
        )
        path.write_text("".join(lines), encoding="utf-8")
        return match["version"]
    raise ReleaseError("в pyproject.toml нет version в [project]")


def update_package_version(root: Path, version: str) -> str:
    """Поднять `__version__` в app/__init__.py; вернуть старое значение."""
    path = root / "app" / "__init__.py"
    text = path.read_text(encoding="utf-8")
    match = re.search(r'^__version__\s*=\s*"(?P<version>[^"]*)"', text, re.MULTILINE)
    if not match:
        raise ReleaseError("в app/__init__.py нет __version__")
    path.write_text(
        text[: match.start()] + f'__version__ = "{version}"' + text[match.end() :],
        encoding="utf-8",
    )
    return match["version"]


def update_changelog(root: Path, section: str) -> None:
    """Вставить раздел релиза первым после заголовка `# Changelog`."""
    path = root / "CHANGELOG.md"
    text = path.read_text(encoding="utf-8")
    position = text.find("\n## ")
    if position == -1:
        path.write_text(f"{text.rstrip()}\n\n{section}", encoding="utf-8")
        return
    path.write_text(
        f"{text[:position].rstrip()}\n\n{section}\n{text[position + 1 :]}",
        encoding="utf-8",
    )


def ensure_clean_main() -> None:
    branch = run("git", "rev-parse", "--abbrev-ref", "HEAD").strip()
    if branch != "main":
        raise ReleaseError(f"релиз выпускают из main, а сейчас ветка {branch}")
    status = run("git", "status", "--porcelain").strip()
    if status:
        raise ReleaseError("рабочее дерево не пустое: закоммитьте или уберите изменения")


def sync_with_origin() -> None:
    run("git", "fetch", "--tags", "--quiet", "origin")
    behind = run("git", "rev-list", "--count", "HEAD..@{upstream}").strip()
    if behind != "0":
        raise ReleaseError(f"main отстаёт от origin на {behind} коммит(ов): сначала git pull")
    ahead = run("git", "rev-list", "--count", "@{upstream}..HEAD").strip()
    if ahead != "0":
        print(f"вместе с релизом уйдут в origin {ahead} коммит(ов) main")


def last_tag() -> str | None:
    output = run(
        "git",
        "describe",
        "--tags",
        "--abbrev=0",
        "--match",
        f"{TAG_PREFIX}[0-9]*",
        check=False,
    ).strip()
    return output or None


def run_checks() -> None:
    try:
        run("mise", "run", "check")
    except FileNotFoundError as error:
        raise ReleaseError(
            "не нашёл mise: поставьте mise или выпустите с флагом --no-check"
        ) from error


def ensure_tag_free(version: str) -> None:
    tag = f"{TAG_PREFIX}{version}"
    if run("git", "rev-parse", "--verify", "--quiet", f"refs/tags/{tag}", check=False).strip():
        raise ReleaseError(f"тег {tag} уже существует")


def commit_and_push(version: str, *, checks: bool) -> None:
    tag = f"{TAG_PREFIX}{version}"
    if checks:
        run_checks()
    # Проверки уже прогнаны выше: второй раз через git-хук они не нужны.
    no_verify = ["--no-verify"] if checks else []
    run("git", "add", "pyproject.toml", "app/__init__.py", "CHANGELOG.md")
    run("git", "commit", *no_verify, "-m", f"chore(release): {tag}")
    run("git", "tag", "-a", tag, "-m", tag)
    run("git", "push", "origin", "main")
    run("git", "push", "origin", tag)


def create_github_release(version: str, section: str) -> None:
    tag = f"{TAG_PREFIX}{version}"
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".md", delete=False) as notes:
        notes.write(section)
        notes_path = Path(notes.name)
    try:
        run("gh", "release", "create", tag, "--title", tag, "--notes-file", str(notes_path))
    finally:
        notes_path.unlink(missing_ok=True)


def release(args: argparse.Namespace) -> int:
    ensure_clean_main()
    sync_with_origin()
    tag = last_tag()
    current = parse_version(tag) if tag else (0, 0, 0)
    current_text = ".".join(str(part) for part in current)
    commits = commits_since(tag)
    bump = "none" if args.release_as else bump_for(commits)
    if bump == "none" and not args.release_as:
        raise ReleaseError(
            "нечего выпускать: с прошлого тега нет feat/fix/breaking-коммитов, "
            "а chore/docs/test/ci релиза не требуют"
        )
    version = args.release_as if args.release_as else next_version(current_text, bump)
    if parse_version(version) <= current:
        raise ReleaseError(f"версия {version} не новее выпущенной {current_text}")
    ensure_tag_free(version)
    section = render_section(
        version,
        current_text if tag else None,
        commits,
        project_url(),
        dt.date.today(),
    )
    print(section)
    if args.dry_run:
        print(f"dry-run: выпустил бы {TAG_PREFIX}{version}, файлы и теги не тронуты")
        return 0
    if not args.yes:
        answer = input(f"Выпустить {TAG_PREFIX}{version}? [y/N] ")
        if answer.strip().lower() not in {"y", "yes", "д"}:
            raise ReleaseError("отменено")
    update_pyproject(ROOT, version)
    update_package_version(ROOT, version)
    update_changelog(ROOT, section)
    commit_and_push(version, checks=not args.no_check)
    create_github_release(version, section)
    print(f"выпущен {TAG_PREFIX}{version}: тег и GitHub Release созданы")
    return 0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Выпустить релиз без PR в main.")
    parser.add_argument("--dry-run", action="store_true", help="показать план и ничего не менять")
    parser.add_argument("--yes", action="store_true", help="не спрашивать подтверждение")
    parser.add_argument("--release-as", metavar="X.Y.Z", help="выпустить указанную версию")
    parser.add_argument(
        "--no-check",
        action="store_true",
        help="не гонять `mise run check` перед релизным коммитом",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    try:
        return release(parse_args(argv))
    except ReleaseError as error:
        print(f"ошибка: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
