# Issue rules

Used by `{{SKILL_DIR}}/report-issue.md` and `{{SKILL_DIR}}/request.md`, and by anything else that files or works an issue.

## Content

- An issue MUST hold everything anyone needs to pick it up and finish it, without asking. A design-needed issue MUST state the core idea so someone can design it.
- MUST keep it short and leave out the obvious.
- MUST end with `## Success criteria`: checkable bullets that say when it is done.
- MUST link related issues as `#<n>` in the body.
- A pure idea with no research MUST get the `idea` label. Where the repo lacks it: `gh label create idea --color FBCA04 -d "A pure idea, not researched yet" -R <owner/name>`.

## Links

- Before filing, MUST search open issues for a parent the new issue fits under, and file it as that parent's sub-issue.
  Where several open issues share one topic and no parent, MUST draft a parent issue for the user's approval, as for any new issue.
- A PR that is part of a plan or larger work MUST link its issue with `Refs #<n>`. With no issue, MUST file one first.

Numeric id: `gh api repos/<owner>/<repo>/issues/<n> --jq .id`. Node id: the same call with `--jq .node_id`. After filing:

- Blocked by another issue: MUST set it with `gh api -X POST repos/<owner>/<repo>/issues/<n>/dependencies/blocked_by -F issue_id=<blocking id>`.
- Larger work: MUST file a parent issue and each part as a sub-issue with `gh api -X POST repos/<owner>/<repo>/issues/<parent>/sub_issues -F sub_issue_id=<child id>`.

## Fields

- Org-owned repos only. Org fields:
  `gh api graphql -f query='{organization(login:"<owner>"){issueFields(first:20){nodes{... on IssueFieldSingleSelect{id name options{id name}} ... on IssueFieldDate{id name}}}}}'`.
- Set a single-select field with `-f i=<node id> -f f=<field id> -f o=<option id>` added to
  `gh api graphql -f query='mutation($i:ID!,$f:ID!,$o:ID!){setIssueFieldValue(input:{issueId:$i,issueFields:[{fieldId:$f,singleSelectOptionId:$o}]}){clientMutationId}}'`.
- Set a date field with `-f i=<node id> -f f=<field id> -f d=YYYY-MM-DD` added to
  `gh api graphql -f query='mutation($i:ID!,$f:ID!,$d:String!){setIssueFieldValue(input:{issueId:$i,issueFields:[{fieldId:$f,dateValue:$d}]}){clientMutationId}}'`.
- Where the org has `Priority` and `Effort` fields, MUST set both on each new issue. MUST set `Start date` when work starts, and `Target date` only where the date is known.

## Status

- Status ids: `gh api graphql -f query='{repository(owner:"<owner>",name:"<repo>"){planningStatuses(first:20){nodes{id name}}}}'`.
- Set it: `gh api graphql -f query='mutation($i:ID!,$s:ID!){setIssueStatus(input:{issueId:$i,statusId:$s}){issue{status{name}}}}' -f i=<node id> -f s=<status id>`.
- The mutation cannot clear a status, so MUST set a real one.
- MUST set `Backlog` on a new idea or parked work, and `Todo` on an issue picked for now.
- MUST set `In progress` when work on it starts, `Done` when it closes as completed, and `Not planned` when it closes as dropped.
