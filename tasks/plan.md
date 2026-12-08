# Implementation Plan: v0.4.1 — Performance, Polish, Git Activity

## Overview

Four features that complete the v0.4 scope: make the graph viewer usable
on large codebases (6k+ nodes), apply Metro styling to the last untreated
page, add git commit activity to the dashboard, and wire up tray
notifications for dirty/behind repos.

## Architecture Decisions

- **Barnes-Hut** is implemented in JS inside `graph_viewer.html` — no new
  dependencies.  The existing N² loop is replaced; no Python changes.
- **Onboarding** is a GTK-only file (`onboarding.py`) — changes are CSS
  class swaps and shared `_label` import, no structural rewrite.
- **Commit activity** reads `git log --format=%aI --since=90 days` for
  each project in the git workspace scan (already threaded in
  `_check_project`).  The sparkline goes on the dashboard in the existing
  "This session" card row or as a new card.
- **Tray git notifications** reuse the existing `_notify()` helper and
  the existing `Automation._tick` loop in `tray.py`.  Git state is
  checked once per 5 minutes (not every tick) to avoid hammering disk.

## Task List

### Phase 1: Performance (graph)

- [ ] Task 1: Barnes-Hut quadtree in graph_viewer.html
- [ ] Task 2: Verify with 6k-node graph (Meena-Launcher)

### Checkpoint: Performance
- [ ] Meena-Launcher graph loads and stabilises in <5 seconds
- [ ] Drag/zoom stays at 60fps

### Phase 2: Polish (onboarding)

- [ ] Task 3: Metro treatment for onboarding.py

### Checkpoint: Polish
- [ ] Welcome tour renders with Metro styling, no functional changes

### Phase 3: Dashboard git activity

- [ ] Task 4: Gather commit-per-day history in telemetry/git
- [ ] Task 5: Commit activity sparkline on dashboard

### Checkpoint: Git activity
- [ ] Dashboard shows a commit sparkline with last 30 days

### Phase 4: Tray git notifications

- [ ] Task 6: Periodic git scan in tray automation
- [ ] Task 7: Notify on dirty or behind-remote repos

### Checkpoint: Complete
- [ ] All features working, 43+ tests pass
- [ ] Ready for v0.4.1 tag

## Risks and Mitigations

| Risk | Impact | Mitigation |
|------|--------|------------|
| Barnes-Hut edge cases (empty quadrants, coincident nodes) | Graph glitches | Add jitter to initial positions; test with 1-node and 6k-node graphs |
| nvidia-smi timeout during tray git scan | Tray hangs | Git scan runs in a thread, same as existing game detection |
| Notifications spam if many repos dirty | Annoying | Throttle: notify once per repo per 30 minutes |

## Open Questions

None — all four are self-contained.
