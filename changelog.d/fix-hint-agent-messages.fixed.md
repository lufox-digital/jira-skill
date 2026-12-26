- The prompt hook stays silent for messages of other agents and sessions
  (`<agent-message …>`, `<cross-session-message …>`), as it does for
  background-task reports. A typed prompt still gets the hint.
- The prompt hook no longer reads the number of an architecture decision
  record (`ADR-0020`) as a Jira key.
