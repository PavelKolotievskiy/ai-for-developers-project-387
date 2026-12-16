import importlib.util
import json
from pathlib import Path

import pytest


def load_sync_module():
    path = Path(".github/scripts/audit_issue_sync.py").resolve()
    spec = importlib.util.spec_from_file_location("audit_issue_sync", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def sync_module():
    return load_sync_module()


def write_agent_output(tmp_path: Path, findings) -> Path:
    answer = tmp_path / "agent-answer.md"
    answer.write_text(
        "```json\n" + json.dumps({"findings": findings}, ensure_ascii=False) + "\n```\n",
        encoding="utf-8",
    )
    return answer


def test_second_run_does_not_create_duplicate_issue(tmp_path, monkeypatch, sync_module):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    report = tmp_path / "health.json"
    report.write_text(
        json.dumps({"app_url": "https://example.test", "collected_at": "now"}),
        encoding="utf-8",
    )
    answer = write_agent_output(
        tmp_path,
        [
            {
                "kind": "version_drift",
                "target": "https://example.test",
                "title": "Стенд отстаёт от main",
                "body": "Стенд отвечает версией 0.3.0, а main уже 0.4.0.",
            }
        ],
    )
    issues = []
    created = []

    def fake_run_gh(*args):
        if args[:2] == ("issue", "list"):
            return json.dumps(issues, ensure_ascii=False)
        if args[:2] == ("issue", "create"):
            body = Path(args[args.index("--body-file") + 1]).read_text(encoding="utf-8")
            title = args[args.index("--title") + 1]
            url = "https://github.com/acme/repo/issues/42"
            issues.append(
                {
                    "number": 42,
                    "title": title,
                    "body": body,
                    "url": url,
                    "state": "OPEN",
                }
            )
            created.append((title, body))
            return url + "\n"
        raise AssertionError(f"неожиданный вызов gh: {args}")

    monkeypatch.setattr(sync_module, "run_gh", fake_run_gh)

    first = sync_module.sync(
        answer,
        report,
        "acme/repo",
        "https://github.com/acme/repo/actions/runs/1",
        "abc123",
        "",
        tmp_path / "audit" / "sync-result.json",
        False,
    )
    second = sync_module.sync(
        answer,
        report,
        "acme/repo",
        "https://github.com/acme/repo/actions/runs/2",
        "abc123",
        "",
        tmp_path / "audit" / "sync-result.json",
        False,
    )

    assert len(created) == 1
    assert first[0]["status"] == "created"
    assert first[0]["issue_number"] == 42
    assert second[0]["status"] == "existing"
    assert second[0]["issue_url"] == "https://github.com/acme/repo/issues/42"
    assert "<!-- audit-finding:" in created[0][1]


def test_finding_marker_ignores_versions_and_run_time(sync_module):
    first = sync_module.finding_marker({"kind": "version_drift", "target": "https://example.test"})
    second = sync_module.finding_marker({"kind": "version_drift", "target": "https://example.test"})
    other_target = sync_module.finding_marker(
        {"kind": "version_drift", "target": "https://other.test"}
    )

    assert first == second
    assert first != other_target


def test_existing_issue_is_found_by_title_without_marker(sync_module):
    issues = [{"number": 7, "title": "Стенд  отвечает старой версией", "body": "без маркера"}]

    found = sync_module.find_existing(
        issues,
        "<!-- audit-finding: version_drift-deadbeef0000 -->",
        "стенд отвечает старой версией",
    )

    assert found and found["number"] == 7
