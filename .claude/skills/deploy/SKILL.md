---
name: deploy
description: Deploy the flightforms app to production on forms.flyfun.aero
disable-model-invocation: true
---

# Deploy flightforms to production

Use the SSH user and server IP for flyfun.aero deployment from user config.
The project directory on the server is `flyfun-forms`.

## Pre-flight checks

1. Ensure the working tree is clean (`git status`)
2. Ensure we are on the `main` branch
3. Show the commits that will be deployed: `git log --oneline origin/main..HEAD`
4. Run the test suite with the locked dependencies. **If anything fails, stop: do not push or deploy.** Report the failures to the user.
   ```
   uv pip install -q --python venv/bin/python --require-hashes -r requirements.lock
   uv pip install -q --python venv/bin/python -e '.[dev]'
   uv pip check --python venv/bin/python
   venv/bin/python -m pytest -q
   ```
5. Ask the user to confirm before proceeding

## Deploy steps

1. Push to remote: `git push origin main`
2. Dependencies come from `requirements.lock` (hash-pinned), not from whatever PyPI serves at build time. To take a `flyfun-common` release (or any upgrade), bump the pin in `pyproject.toml` if needed, run `scripts/lock.sh --upgrade-package flyfun-common`, re-run the tests, and commit both files before deploying. The image build fails at `pip check` if `pyproject.toml` asks for a version the lock doesn't have.
3. SSH to the server and deploy:
   ```
   ssh <user>@<server> "cd flyfun-forms && git pull && docker compose build --pull && docker compose up -d"
   ```
   `--pull` makes the build fetch the newest `python:3.13-slim` first, so every rebuild also takes the base
   image's Debian security fixes (without it Docker reuses the base cached on the server: 2026-11-05 until
   2026-12-21). It downloads only when the base changed; that one build then reinstalls the dependencies.
4. Wait a few seconds, then verify the health check:
   ```
   ssh <user>@<server> "docker inspect --format='{{.State.Health.Status}}' flightforms"
   ```
5. Also check the endpoint is responding:
   ```
   curl -s -o /dev/null -w '%{http_code}' https://forms.flyfun.aero/health
   ```

## If something goes wrong

- Check logs: `ssh <user>@<server> "docker logs --tail 50 flightforms"`
- The container runs on port 8030 internally
- Docker container runs as UID 2000 (`app` user) — data volume must be chowned to match
- `docker compose` (v2 syntax, NOT `docker-compose`)
- Templates and mappings are bind-mounted read-only from the repo
