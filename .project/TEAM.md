# Team

## Updated: 2026-12-11
## Task: Digital Physiology Engine — AI Market Intelligence System

---

## Operating Model

The project uses an orchestrator-led, specialist workflow. The orchestrator owns task decomposition, sequencing, evidence collection, and the final decision to present work for approval. Specialists work within bounded roles and report verified results; they do not implicitly absorb one another's responsibilities.

| Specialist | Responsibility in this project | Typical deliverables |
|------------|-------------------------------|---------------------|
| Orchestrator | Coordinates requirements, dependencies, delegation, integration, and delivery state | Task scope, acceptance criteria, implementation plan, final evidence report |
| `explore` | Fast read-only codebase investigation | File map, symbol locations, implementation traces, drift findings |
| `software_engineer` | Production implementation and defect fixes | Minimal code and test changes, implementation notes, targeted verification |
| `qa_engineer` | Independent verification and test design/execution | Test strategy, test results, regressions, acceptance evidence |
| `technical_writer` | Verified documentation and project-state synchronization | README, guides, architecture records, runbooks, state updates |
| `devops_engineer` | Containers, CI/CD, deployment, and operational automation | Dockerfile/compose, CI gates, deployment and rollback procedures |
| `security_auditor` | Risk-focused review when the task includes security or authorization changes | Findings, severity, evidence, remediation recommendations |
| `independent_reviewer` | Final challenge/review of completed work when required | Approval or rejection with concrete evidence |

The role list is operational, not a static assignment roster. A specialist may be omitted when the task does not require that capability. The orchestrator remains responsible for ensuring that implementation and verification are not conflated.

---

## Delivery Lifecycle

```text
UNDERSTAND
  ↓
DEFINE TASK + ACCEPTANCE CRITERIA
  ↓
IMPLEMENTATION (software_engineer, or the relevant specialist)
  ↓
INDEPENDENT VERIFICATION (qa_engineer or independent_reviewer)
  ↓
REWORK IF REQUIRED
  ↓
APPROVAL
  ↓
COMMIT
  ↓
PUSH (a separate, explicitly authorized step)
```

Implementation is not approval. A commit is created only after the required checks pass and the diff has been reviewed. A push is a separate delivery step; it is not implied by a successful local commit.

For documentation-only work, verification consists of source inspection plus link, command, terminology, and diff checks. For code changes, targeted tests are followed by the appropriate broader suite and quality gates.

---

## Honest Takeover Protocol

Subagents can be blocked by rate limits, service failures, incomplete context, or an unsuitable task decomposition. The orchestrator must handle this transparently rather than inventing results.

When a delegated task is blocked:

1. Preserve the blocker evidence: the command or tool failure, the affected scope, and what remains unverified.
2. Retry only when the failure is transient and a retry is safe.
3. If the blocker persists, the orchestrator may take over the exact bounded work needed to complete the task. This is recorded as an ordinary delivery fact in the project state when it affects the implementation.
4. A takeover does not convert unexecuted checks into passed checks. The orchestrator reruns the required verification personally and records the actual results.
5. The final report distinguishes implemented behavior, verified behavior, failed checks, and unresolved questions.
6. Role separation is preserved: if a specialist role is essential and cannot be represented by takeover, the work remains blocked or receives a separate review.

No takeover is presented as the original specialist's work, and no blocker is hidden behind an unsupported success claim.

---

## Quality Gates

| Change type | Required verification |
|-------------|----------------------|
| Code | Targeted tests, broader suite where practical, lint, type checks, runtime check where relevant |
| API contract | Route inventory, request/response checks, authentication behavior, error behavior |
| Documentation | Source verification, stale-reference grep, executable-command check, `git diff --check` |
| Container/CI | Image build, service startup, health check, workflow/config inspection |
| Security | SSRF/auth/input validation checks and independent security review when applicable |

A verification result is reportable only when the command was actually executed in the relevant environment. Unknown is not the same as passed.

---

## Communication and Handoffs

Each delegated task provides:

- objective and acceptance criteria;
- allowed files and explicit exclusions;
- implementation or documentation context to inspect;
- expected output and evidence format;
- dependencies and any already-approved decisions.

Each completed task reports:

- files inspected;
- files changed;
- verification commands and exact outcomes;
- unresolved gaps or out-of-scope drift.

The orchestrator consolidates those reports into the project state and decides the next lifecycle step.
