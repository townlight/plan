#!/usr/bin/env bash
set -euo pipefail

# Historical evidence keeps its original identity. These are not current release claims.
required=(
  "README.md"
  "README.txt"
  "CHANGELOG.md"
  "CONTRIBUTING.md"
  "LICENSE"
  "LICENSE-CODE"
  "LICENSE-DOCS"
  ".gitignore"
  "AGENTS.md"
  "USER-MANUAL.md"
  "SECURITY.md"
  "SUPPORT.md"
  "CODE_OF_CONDUCT.md"
  ".github/PULL_REQUEST_TEMPLATE.md"
  ".github/ISSUE_TEMPLATE/bug_report.md"
  ".github/ISSUE_TEMPLATE/feature_request.md"
  ".github/ISSUE_TEMPLATE/config.yml"
  "docs/RECONCILIATION.md"
  "docs/MILESTONES.md"
  "docs/IMPLEMENTATION_PLAN.md"
  "docs/github-discussions-seed.md"
  "MILESTONE_0_7_DONE.md"
  "docs/index.html"
  "docs/browser-qa-civicplan-v0.1.2-zone-context-summary.md"
  "PRODUCTION_DEPTH_POLICY_PERSISTENCE_DONE.md"
  "PRODUCTION_DEPTH_ZONE_CONTEXT_CONTRACT_DONE.md"
  "pyproject.toml"
  "townlight_planning/__init__.py"
  "townlight_planning/main.py"
  "townlight_planning/policy_lookup.py"
  "townlight_planning/consistency.py"
  "townlight_planning/staff_analysis.py"
  "townlight_planning/plan_workflows.py"
  "townlight_planning/integration_mocks.py"
  "townlight_planning/records_export.py"
  "townlight_planning/public_ui.py"
  "install-manifest.json"
  "docs/AGENT-API.md"
  "docs/llms.txt"
  "townlight_planning/agent_ready.py"
  "tests/test_agent_ready.py"
)

echo "==> Required-artifact check"
for file in "${required[@]}"; do
  if [[ ! -f "$file" ]]; then
    echo "FAIL: missing required artifact: $file" >&2
    exit 1
  fi
done

echo "==> Current-facing shipped/planned truth check"
current_files=("README.md" "README.txt" "USER-MANUAL.md" "docs/index.html")
bad_markers=(
  "official planning determinations are available"
  "legal advice is available"
  "live GIS is available"
  "live LLM calls are available"
  "plan document ingestion is available"
  "permitting-system integrations are available"
  "production staff-review queues are available"
  "v0.2.0 recovery release"
  "0.2.0 recovery release"
  "current product release"
  "published v0.2.0 recovery label"
  "demoted recovery label"
)

for file in "${current_files[@]}"; do
  for marker in "${bad_markers[@]}"; do
    if grep -Fqi "$marker" "$file"; then
      echo "FAIL: stale/planned-as-shipped marker '$marker' found in $file" >&2
      exit 1
    fi
  done
done

required_markers=(
  "Townlight Beta 1"
  "0.4.0.dev2"
)

for marker in "${required_markers[@]}"; do
  if ! grep -Fq "$marker" README.md; then
    echo "FAIL: required current release marker '$marker' missing from README.md" >&2
    exit 1
  fi
done

echo "==> Manual structure check"
for file in README.md README.txt USER-MANUAL.md USER-MANUAL.txt; do
  if ! grep -Fq "Windows 1.13.0.3 current release" "$file"; then
    echo "VERIFY-DOCS: missing current release header in $file"
    exit 1
  fi
  if ! grep -Fq "Agent-Ready Standard v1.0" "$file"; then
    echo "VERIFY-DOCS: missing Agent-Ready Standard v1.0 section in $file"
    exit 1
  fi
done

for file in README.md USER-MANUAL.md; do
  if ! grep -Fq "Townlight Planning implements the" "$file" || ! grep -Fq "ForkCommons Agent-Ready Standard v1.0" "$file"; then
    echo "VERIFY-DOCS: missing Agent-Ready Standard v1.0 body sentence in $file"
    exit 1
  fi
done

for file in README.txt USER-MANUAL.txt; do
  if ! grep -Fq "  - Agent-Ready Standard v1.0" "$file"; then
    echo "VERIFY-DOCS: missing Agent-Ready Standard v1.0 TOC entry in $file"
    exit 1
  fi
  if ! awk '
    BEGIN { contents = 0; bad = 0; ok = 0 }
    /^Contents$/ { contents = 1; next }
    contents == 0 && $0 == "- Agent-Ready Standard v1.0" { bad = 1 }
    contents == 1 && $0 == "- Architecture" {
      if ((getline a) > 0 && a == "- Agent-Ready Standard v1.0" && (getline b) > 0 && b == "- Exploration initiatives and amendments") ok = 1
    }
    END { exit !(ok && !bad) }
  ' "$file"; then
    echo "VERIFY-DOCS: Agent-Ready Standard v1.0 TOC placement is wrong in $file"
    exit 1
  fi
done

for file in README.md USER-MANUAL.md; do
  if ! grep -Fq 'id="toc-agent-ready-standard-v10"' "$file"; then
    echo "VERIFY-DOCS: missing clickable Agent-Ready Standard v1.0 TOC entry in $file"
    exit 1
  fi
done

for file in README.md USER-MANUAL.md; do
  if ! grep -Fq "## Agent-Ready Standard v1.0" "$file"; then
    echo "VERIFY-DOCS: missing Agent-Ready Standard v1.0 heading in $file"
    exit 1
  fi
done

for file in README.md README.txt USER-MANUAL.md USER-MANUAL.txt; do
  release_line=$(grep -n "Windows 1.13.0.3 current release" "$file" | head -n 1 | cut -d: -f1 || true)
  contents_line=$(grep -n -E "^(## )?Contents$" "$file" | head -n 1 | cut -d: -f1 || true)
  if [[ -z "$release_line" || -z "$contents_line" || "$release_line" -ge "$contents_line" ]]; then
    echo "VERIFY-DOCS: release header must appear above the contents list in $file"
    exit 1
  fi
  arch_line=$(grep -n -E "^(## )?Architecture$" "$file" | head -n 1 | cut -d: -f1 || true)
  agent_line=$(grep -n -E "^(## )?Agent-Ready Standard v1.0$" "$file" | head -n 1 | cut -d: -f1 || true)
  next_line=$(grep -n -E "^(## )?Technical specifications$" "$file" | head -n 1 | cut -d: -f1 || true)
  if [[ -z "$arch_line" || -z "$agent_line" || -z "$next_line" || "$agent_line" -le "$arch_line" || "$agent_line" -ge "$next_line" ]]; then
    echo "VERIFY-DOCS: Agent-Ready section must sit between Architecture and Technical specifications in $file"
    exit 1
  fi
done

echo "VERIFY-DOCS: PASSED"
