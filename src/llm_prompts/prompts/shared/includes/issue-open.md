- MUST show the user the target repo, title and body, and ask the user for approval.
- MUST NOT run `gh issue create` before the user approves. Edits requested -> redraft, show again.
- On approval (github.com): `gh issue create -R <owner/name> --title "<title>" --body-file -`,
  adding `--type {{ ISSUE_TYPE }}` if the owner has issue types (`gh api orgs/<owner>/issue-types`),
  else `--label {{ ISSUE_LABEL }}` only if the repo has it (`gh label list -R <owner/name>`).
- MUST then set blocked-by and sub-issue links, the issue fields and the issue status, per `{{SKILL_DIR}}/issue-rules.md`. {{ STATUS_NOTE }}
- MUST report the issue URL.
- MUST NOT push, open a PR, or comment on other issues.
