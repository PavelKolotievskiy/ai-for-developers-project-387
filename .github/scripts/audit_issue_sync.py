#!/usr/bin/env python3
"""Сверка находок аудита с существующими issue и создание только новых.

Скрипт намеренно не даёт агенту самому создавать задачи. Агент возвращает
структурированные находки, а детерминированный шаг:

1. строит стабильный отпечаток находки из ``kind`` и ``target``;
2. ищет issue с таким же скрытым маркером (или с тем же заголовком) среди всех
   задач, включая закрытые;
3. создаёт issue только для новой находки.

Маркер ``<!-- audit-finding: ... -->`` остаётся в теле задачи, поэтому повторный
прогон находит её и не создаёт дубль.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

MARKER_PREFIX = "<!-- audit-finding:"
MARKER_SUFFIX = "-->"
MAX_FINDINGS = 10


class SyncError(RuntimeError):
    """Ошибка подготовки или обмена с GitHub."""


def run_gh(*args: str) -> str:
    """Запустить gh и вернуть stdout; stderr попадает в сообщение об ошибке."""
    result = subprocess.run(
        ["gh", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        raise SyncError(f"gh {' '.join(args)} завершился с кодом {result.returncode}: {detail}")
    return result.stdout


def extract_json(text: str) -> Any:
    """Достать JSON из ответа агента, в том числе из markdown-блока."""
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```[A-Za-z0-9_-]*\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start == -1 or end <= start:
            raise SyncError("в выводе агента нет JSON-объекта с находками") from None
        try:
            return json.loads(cleaned[start : end + 1])
        except json.JSONDecodeError as error:
            raise SyncError(f"JSON агента не разбирается: {error}") from error


def normalize_text(value: Any) -> str:
    return " ".join(str(value or "").split()).strip()


def safe_kind(value: Any) -> str:
    kind = normalize_text(value).lower()
    kind = re.sub(r"[^a-z0-9_]+", "_", kind).strip("_")
    return kind or "other"


def finding_marker(finding: dict[str, str]) -> str:
    """Стабильный маркер: kind + target, без версий и времени прогона."""
    kind = safe_kind(finding.get("kind"))
    target = normalize_text(finding.get("target")) or "app"
    digest = hashlib.sha256(f"{kind}\0{target}".encode()).hexdigest()[:12]
    return f"{MARKER_PREFIX} {kind}-{digest} {MARKER_SUFFIX}"


def normalize_findings(data: Any, default_target: str) -> list[dict[str, str]]:
    if isinstance(data, dict):
        raw = data.get("findings", [])
    elif isinstance(data, list):
        raw = data
    else:
        raise SyncError("вывод агента должен быть объектом с полем findings")
    if not isinstance(raw, list):
        raise SyncError("поле findings должно быть списком")

    findings: list[dict[str, str]] = []
    for item in raw[:MAX_FINDINGS]:
        if not isinstance(item, dict):
            continue
        title = normalize_text(item.get("title"))
        if not title:
            continue
        kind = safe_kind(item.get("kind"))
        target = normalize_text(item.get("target")) or default_target or "app"
        body = str(item.get("body") or "").strip() or title
        findings.append(
            {
                "kind": kind,
                "target": target,
                "title": title[:256],
                "body": body,
            }
        )
    return findings


def normalize_title(value: Any) -> str:
    return normalize_text(value).casefold()


def find_existing(issues: list[dict[str, Any]], marker: str, title: str) -> dict[str, Any] | None:
    """Сначала ищем скрытый маркер, затем точное совпадение заголовка."""
    for issue in issues:
        if marker in str(issue.get("body") or ""):
            return issue
    wanted = normalize_title(title)
    for issue in issues:
        if normalize_title(issue.get("title")) == wanted:
            return issue
    return None


def list_issues(repo: str) -> list[dict[str, Any]]:
    output = run_gh(
        "issue",
        "list",
        "--repo",
        repo,
        "--state",
        "all",
        "--limit",
        "1000",
        "--json",
        "number,title,body,url,state",
    )
    try:
        issues = json.loads(output or "[]")
    except json.JSONDecodeError as error:
        raise SyncError(f"gh issue list вернул не JSON: {error}") from error
    if not isinstance(issues, list):
        raise SyncError("gh issue list вернул не список issue")
    return issues


def issue_body(
    marker: str,
    body: str,
    report: dict[str, Any],
    run_url: str,
    sha: str,
) -> str:
    app_url = report.get("app_url") or "—"
    collected_at = report.get("collected_at") or "—"
    lines = [
        marker,
        "",
        body.strip(),
        "",
        "---",
        "",
        "Автоматический аудит приложения.",
        "",
        f"- Адрес: {app_url}",
        f"- Сбор данных: {collected_at}",
        f"- Коммит: `{sha or '—'}`",
        f"- Лог прогона: {run_url or '—'}",
    ]
    return "\n".join(lines) + "\n"


def create_issue(
    repo: str,
    finding: dict[str, str],
    marker: str,
    report: dict[str, Any],
    run_url: str,
    sha: str,
    label: str,
    dry_run: bool,
) -> tuple[str, str]:
    if dry_run:
        return "", "would_create"
    body = issue_body(marker, finding["body"], report, run_url, sha)
    body_path = Path("audit-issue-body.md")
    body_path.write_text(body, encoding="utf-8")
    args = [
        "issue",
        "create",
        "--repo",
        repo,
        "--title",
        finding["title"],
        "--body-file",
        str(body_path),
    ]
    if label:
        args.extend(["--label", label])
    url = run_gh(*args).strip().splitlines()[-1].strip()
    if not url.startswith("http"):
        raise SyncError(f"gh issue create не вернул ссылку на issue: {url!r}")
    return url, "created"


def append_summary(
    report: dict[str, Any],
    results: list[dict[str, Any]],
    run_url: str,
) -> None:
    import os

    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not summary_path:
        return
    lines = ["### Автоматический аудит приложения", ""]
    lines.append(f"- Адрес: {report.get('app_url') or '—'}")
    if run_url:
        lines.append(f"- Вывод агента и лог прогона: {run_url}")
    if not results:
        lines.extend(["", "Находок нет — новые issue не создавались."])
    else:
        lines.extend(
            [
                "",
                "| Находка | Статус | Issue |",
                "| --- | --- | --- |",
            ]
        )
        for item in results:
            issue = item.get("issue_url") or "—"
            status = item.get("status") or "—"
            lines.append(f"| {item.get('title') or '—'} | {status} | {issue} |")
    with open(summary_path, "a", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")


def load_report(report_path: Path) -> dict[str, Any]:
    if not report_path.exists():
        return {}
    try:
        report = json.loads(report_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise SyncError(f"отчёт {report_path} не JSON: {error}") from error
    if not isinstance(report, dict):
        raise SyncError(f"отчёт {report_path} должен быть JSON-объектом")
    return report


def read_agent_findings(agent_output: Path, default_target: str) -> list[dict[str, str]]:
    try:
        answer = agent_output.read_text(encoding="utf-8")
    except OSError as error:
        raise SyncError(f"не удалось прочитать вывод агента {agent_output}: {error}") from error
    return normalize_findings(extract_json(answer), default_target)


def add_training_finding(findings: list[dict[str, str]], training_example: str) -> None:
    training = normalize_text(training_example)
    if not training:
        return
    findings.append(
        {
            "kind": "training_example",
            "target": "training-example",
            "title": "Учебная находка аудита",
            "body": training,
        }
    )


def issue_number_from_url(url: str) -> int | None:
    if not url.startswith("http"):
        return None
    match = re.search(r"/issues/(\d+)(?:$|[?#])", url)
    return int(match.group(1)) if match else None


def finding_result(
    finding: dict[str, str],
    marker: str,
    status: str,
    url: str,
    number: int | None,
) -> dict[str, Any]:
    return {
        "kind": finding["kind"],
        "target": finding["target"],
        "title": finding["title"],
        "marker": marker,
        "status": status,
        "issue_url": url,
        "issue_number": number,
    }


def sync_finding(
    repo: str,
    finding: dict[str, str],
    issues: list[dict[str, Any]],
    report: dict[str, Any],
    run_url: str,
    sha: str,
    label: str,
    dry_run: bool,
) -> dict[str, Any]:
    marker = finding_marker(finding)
    existing = find_existing(issues, marker, finding["title"])
    if existing is not None:
        return finding_result(
            finding,
            marker,
            "existing",
            existing.get("url") or "",
            existing.get("number"),
        )
    url, status = create_issue(
        repo,
        finding,
        marker,
        report,
        run_url,
        sha,
        label,
        dry_run,
    )
    return finding_result(finding, marker, status, url, issue_number_from_url(url))


def write_results(
    result_file: Path,
    report: dict[str, Any],
    results: list[dict[str, Any]],
    run_url: str,
) -> None:
    result_file.parent.mkdir(parents=True, exist_ok=True)
    result_file.write_text(
        json.dumps({"findings": results}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    append_summary(report, results, run_url)
    for item in results:
        print(f"{item['status']}: {item['title']} {item['issue_url']}".rstrip())
    if not results:
        print("Находок нет.")


def sync(
    agent_output: Path,
    report_path: Path,
    repo: str,
    run_url: str,
    sha: str,
    label: str,
    result_file: Path,
    dry_run: bool,
    training_example: str = "",
) -> list[dict[str, Any]]:
    report = load_report(report_path)
    findings = read_agent_findings(agent_output, report.get("app_url") or "app")
    add_training_finding(findings, training_example)
    issues = list_issues(repo)
    results = [
        sync_finding(
            repo,
            finding,
            issues,
            report,
            run_url,
            sha,
            label,
            dry_run,
        )
        for finding in findings
    ]
    write_results(result_file, report, results, run_url)
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--agent-output", type=Path, required=True)
    parser.add_argument("--report", type=Path, default=Path("app-data/health.json"))
    parser.add_argument("--repo", required=True)
    parser.add_argument("--run-url", default="")
    parser.add_argument("--sha", default="")
    parser.add_argument("--label", default="")
    parser.add_argument("--result-file", type=Path, default=Path("audit/sync-result.json"))
    parser.add_argument("--training-example", default="")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    try:
        sync(
            args.agent_output,
            args.report,
            args.repo,
            args.run_url,
            args.sha,
            args.label,
            args.result_file,
            args.dry_run,
            args.training_example,
        )
    except SyncError as error:
        print(f"::error::{error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
