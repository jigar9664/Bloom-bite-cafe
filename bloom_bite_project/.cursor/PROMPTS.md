# Reusable Cursor Prompts — Bloom & Bite Café

## 1. Review Current Branch (Strict Production Review)
```
@code-review-rules.mdc @core-behavior.mdc @project-architecture.mdc @context.mdc
Follow the `code-review` skill to review the current branch against `development`.
Check:
- Django/DRF SessionAuth, CSRF, IsCustomer/IsCafeAdmin separation, and IDOR ownership
- MySQL transactions, select_for_update() locking, and Subquery aggregates (no Cartesian sums)
- Razorpay Test Mode (rzp_test_*), capture/refund verification, idempotency, and unpaid fulfillment blocks
- Markup priority (Item > Category > Global) and atomic coupon redemption
- UI loading/empty/error states, contrast, cache-busters, and zero localStorage simulations
Run `node --check`, `manage.py check`, and `manage.py test cafe -v 2`, then output the 7-block Review Report.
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
