---
name: code-review
description: Run a strict, structured production code review for Bloom & Bite Cafe (Django 6.1.4, DRF 3.18.3, MySQL 9.6, Razorpay Test Mode, jQuery/Bootstrap). Use when reviewing a branch, PR, commit range, or new feature before merging to development or main.
---

# Code Review Workflow — Bloom & Bite Café

Follow `.cursor/rules/global/code-review-rules.mdc` and `.cursor/rules/project/project-architecture.mdc` to audit changes on a branch or PR.

## Step 1: Inspect Diff & Scope
1. Run `git diff development...HEAD` (or compare against the user-specified base branch) and `git status -s`.
2. Confirm `.env` and `db.sqlite3` are untouched and untracked/ignored.
3. Confirm no `localStorage` business-data simulation or hardcoded credentials were introduced.

## Step 2: Backend & Database Audit (Django + DRF + MySQL)
Check every modified/added file under `cafe/api/`, `cafe/models.py`, `cafe/migrations/`, and `config/`:
- **Auth & Permissions:** `SessionAuthentication`, CSRF enforcement on `POST`/`PATCH`/`DELETE`, `IsCustomer` vs `IsCafeAdmin`, and ownership filters (`customer=request.user.customer_profile` / `recipient=request.user`).
- **Concurrency & Locking:** `transaction.atomic()` + `select_for_update()` on checkout, coupon redemption, reservation/event creation, and payment verification.
- **Pricing & Payments:** `Decimal` math only; markup priority `Item > Category > Global` (no stacking); markup before coupon; Razorpay `rzp_test_*` check, `client.payment.fetch` capture/refund verification, idempotent order reuse, and unpaid online order fulfillment block.
- **ORM & Queries:** `select_related` / `prefetch_related` on list views; `Subquery`/`OuterRef` instead of multi-join `Sum` annotations; no `QuerySet.update()` bypassing `full_clean()`/`save()` business rules.
- **PII Protection:** Public endpoints mask names and omit email/phone/address; CSV exports use `customer_code` only; customer reviews default to `is_published=False`.

## Step 3: Frontend & Theme Audit (Templates + jQuery + CSS)
Check every modified file under `cafe/templates/` and `cafe/static/`:
- Loading, empty, and error states exist for all async API calls.
- Theme preserves black (`#1f1b18`), gold (`#d49a3a` / `#ffbe33`), and white with accessible text contrast (no dark-on-dark buttons).
- In-cafe dine-in & counter-pickup copy only (no home-delivery wording).
- Static cache-busters (`?v=N`) updated in `base.html` if `style.css` or `custom.js` changed.

## Step 4: Execute Verification Gates
Run all three checks before assigning a rating:
```bash
cd bloom_bite_project
node --check cafe/static/cafe/js/custom.js
../.venv/bin/python manage.py check
../.venv/bin/python manage.py test cafe -v 2
```

## Step 5: Produce the 7-Block Review Report
Output the exact structured report defined in `.cursor/rules/global/code-review-rules.mdc` (`Review Status`, `Issues Found` by severity, `Detailed Findings` with fixes for High/Medium, `Positive Observations`, and `Production Risk Assessment`).
