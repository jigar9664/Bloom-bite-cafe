# Reusable Cursor Prompts — Bloom & Bite Café

## 1. Review Current Branch
```
@code-review-rules.mdc @core-behavior.mdc @project-architecture.mdc
Review the current branch against `development`. Check security, MySQL constraints, CSRF, role separation, and UI states.
```

## 2. Update Architecture & Context Rules
```
@project-architecture.mdc @context.mdc
Update `project-architecture.mdc` and `context.mdc` to reflect the latest completed phase, new endpoints, models, and test counts.
```

## 3. UI & QA Audit
```
Audit customer and admin pages for loading/empty/error states, mobile responsiveness (375px), fixed navbar alignment, and BB_DEMO_MODE=false production guards.
```
