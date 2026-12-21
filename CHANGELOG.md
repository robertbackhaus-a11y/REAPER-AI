# Changelog

All notable product changes are recorded here. Public Windows-installer
distribution begins with version 2.0.0.

## 2.1.1 — Planning-Order Assignment Fix

- Fixed planning-run task assignment: generated tasks now retain the planning
  order that started their run.

## 2.1.0 — Task Workspace Visual Acceptance Correction

- Added compact, collapsible planning-order groups with task status and
  progress, plus a separate group for unassigned tasks.
- Replaced permanent task-entry forms with on-demand planning-order and
  single-task forms without new character limits.
- Added the accepted exclusive master-detail task view with complete task
  text, attempts, result details and chat, change and edit actions.
- Moved project conversations to a readable searchable vertical navigation
  and retained the editor-local file tree and optional diagnostics panel.
- Preserved the existing API, persistence, task scheduling, providers and
  production data. No architecture or dependency change was made.

## 2.0.1 — Bugfix Release: Unjustified Input Limits

- Removed unjustified fixed character limits and silent content cuts from
  chat tasks, planning goals, task descriptions and project descriptions.
