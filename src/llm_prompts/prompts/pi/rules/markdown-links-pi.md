---
roles: all
---

# Markdown links - pi-specific

- Output renders as markdown.
- MUST write each URL of 2000 characters or fewer outside code as a markdown link, format `[label](url)`.
- MUST NOT output a bare URL outside code.
- MUST give a URL over 2000 characters as the path of a file holding it or its payload, or as a short link the source provides.
  MUST NOT put such a URL in `ask_user` context.
