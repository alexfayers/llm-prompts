- MUST put independent reads in one script.
- MUST chain a dependent call in the same script where its input follows from the previous result.
- When a result is truncated, MUST find the tool's paging or filter docs, then fetch every page in one script.
- MUST NOT `.slice()` a result you have not seen, nor return a web/page/doc read (any tool fetching a page or URL) whole - filter by match.
- MUST print rejected results from `Promise.allSettled`.{% if AGENT == "pi" %} An MCP result with `isError` rejects too.{% endif +%}
- MUST run a write that targets what another call creates after that call, never in the same `Promise.allSettled` batch.
- Where a script knows the expected result (a count, a field, a status, a match), it MUST check it in code.
  It MUST return only the failures or a short pass line, not the raw output, except a build or test runner's output.
  A script that parses output before a write MUST check the parsed fields first. On a failed check, it MUST return the raw sample around the failed field and MUST NOT write.
- Where a named tool is not available, MUST report it missing and stop - MUST NOT look for a substitute.
