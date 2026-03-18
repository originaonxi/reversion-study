# Broken SaaS App

A small Flask authentication service with deliberate bugs.

## What is broken

- Test import paths are wrong
- One model method uses raw SQL (injection risk)
- Pillow is pinned to a vulnerable version
- JWT tokens expire after 1 hour instead of 24
- Registration/login/profile flows have issues
- Health check does not verify database

## Source of truth

Tests define what each feature means.
feature_to_files.json defines the reversion boundary.
