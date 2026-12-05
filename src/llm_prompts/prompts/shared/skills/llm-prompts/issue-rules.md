# Issue rules

Used by `report-issue.md`, `request.md` and anything else that files or works an issue.

## Content

- An issue MUST hold everything anyone needs to pick it up and finish it, without asking. A design-needed issue MUST state the core idea to design from.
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
- Set one: `gh api graphql -f i=<node id> -f f=<field id> -f query='mutation($i:ID!,$f:ID!){setIssueFieldValue(input:{issueId:$i,issueFields:[{fieldId:$f,<V>}]}){clientMutationId}}'`,
  with `<V>` as `singleSelectOptionId:"<option id>"` or `dateValue:"YYYY-MM-DD"`.
- Where the org has `Priority` and `Effort` fields, MUST set both on each new issue. MUST set `Start date` when work starts, and `Target date` only where the date is known.

## Status

- Status ids: `gh api graphql -f query='{repository(owner:"<owner>",name:"<repo>"){planningStatuses(first:20){nodes{id name}}}}'`.
- Set it: `gh api graphql -f query='mutation($i:ID!,$s:ID!){setIssueStatus(input:{issueId:$i,statusId:$s}){issue{status{name}}}}' -f i=<node id> -f s=<status id>`.
- MUST set a real status: the mutation cannot clear one.
- MUST set `Todo` on an issue picked for now, else `Backlog` (a new idea or parked work).
- MUST set `In progress` when work on it starts, `Done` when it closes as completed, and `Not planned` when it closes as dropped.
