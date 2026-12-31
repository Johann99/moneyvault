# Claude Code Instructions

Read and strictly follow [AGENTS.md](AGENTS.md) for all collaboration, security, testing, branching, and commit rules in this repository.

In particular:
- Read `README.md`, `docs/VISION.md`, and `docs/STATUS.md` before making changes.
- Use synthetic test data only; never commit or log bank data, keys, sessions, or personal configs.
- Commit small, focused changes early and push directly to `main` (avoid leaving open PRs/branches unless explicitly requested).
- Follow **Conventional Commits v1.0.0** with the mandatory trailing author/LLM tag — use `[c]` for Claude commits (e.g. `feat(scope): add feature [c]`).
