# Code Review Report
**Source:** kylodeng/Insurance-Training-Bot-main
**Context:** 20261130
**Generated:** 2026-11-30 20:47 UTC
**Score:** 62/100 | **Recommendation:** `REQUEST_CHANGES`

## Summary
The codebase implements a multi-tool AI delivery pipeline with generally sound structure, but contains several security concerns including hardcoded email addresses, missing error handling, unvalidated external inputs, and weak secret management patterns that should be addressed before production use.

## Findings
| Severity | Category | File | Line | Issue | Recommendation |
|---|---|---|---|---|---|
| HIGH | security | `.github/scripts/shared.py` | 13 | Hardcoded personal email addresses appear directly in source code rather than being exclusively driven by secrets or environment variables with no defaults. | Remove hardcoded email defaults and require NOTIFY_EMAIL and SENDER_EMAIL to be set exclusively via repository secrets or mandatory environment variables. |
| HIGH | security | `.github/scripts/shared.py` | 9 | API keys are accessed via os.environ with hard bracket notation which raises KeyError on missing keys but provides no sanitisation or validation of the retrieved secret values. | Add explicit validation that retrieved secrets are non-empty strings and consider masking them in any log output immediately after retrieval. |
| HIGH | security | `.github/workflows/tool1_code_review.yml` | None | GH_TOKEN is exposed as a plain environment variable at the job level making it available to all steps including any third-party actions in the workflow. | Scope the GH_TOKEN environment variable only to the specific step that requires it rather than setting it at the job or workflow env level. |
| HIGH | security | `.github/scripts/tool5_uat.py` | None | CSV input data passed to the SYSTEM_ANALYSE prompt is read and forwarded to Claude without sanitisation, creating a prompt injection risk if the CSV contains adversarial content. | Sanitise or truncate CSV content before embedding it in the Claude prompt and enforce a maximum input size to prevent prompt injection attacks. |
| HIGH | correctness | `.github/scripts/shared.py` | None | The get_repo_files function signature is shown but its implementation is truncated, so error handling for GitHub API failures, rate limits, and pagination is unverifiable. | Ensure get_repo_files handles HTTP error responses, GitHub API rate limit headers, and paginated results with explicit retry logic. |
| MEDIUM | security | `.github/workflows/tool1_code_review.yml` | None | The workflow uses FORCE_JAVASCRIPT_ACTIONS_TO_NODE24 which is a non-standard environment variable that may not be honoured by all actions and could create a false sense of security. | Pin all third-party GitHub Actions to their full commit SHA instead of relying on version tags to prevent supply-chain attacks. |
| MEDIUM | security | `.github/workflows/tool3_business_docs.yml` | None | The project_name and release_version workflow_dispatch inputs are passed into environment variables without sanitisation and could be used to inject shell metacharacters. | Validate workflow_dispatch inputs against an allowlist pattern such as alphanumeric and dots only before setting them as environment variables. |
| MEDIUM | maintainability | `.github/scripts/shared.py` | 19 | The MODEL constant is hardcoded as claude-sonnet-4-6 with no mechanism to override it at runtime, making model upgrades require a code change and redeploy. | Read the model name from an environment variable with the current value as a default to allow runtime overrides without code changes. |
| MEDIUM | performance | `.github/scripts/shared.py` | 25 | A new Anthropic client instance is created on every call_claude invocation rather than being initialised once at module level, adding unnecessary overhead for workflows that call Claude multiple times. | Instantiate the Anthropic client once at module level and reuse it across all call_claude invocations. |
| MEDIUM | correctness | `.github/scripts/tool1_code_review.py` | None | The extract_json function attempts to robustly parse Claude responses but partial code shown suggests it may silently swallow parse errors and return an empty dict, masking failures. | Ensure extract_json raises or logs a descriptive exception when JSON parsing fails rather than returning a silent empty fallback. |
| MEDIUM | security | `.github/workflows/deploy.yml` | None | The deploy workflow uses actions/checkout and third-party actions pinned to major version tags rather than full commit SHAs, exposing the pipeline to tag-mutable supply chain attacks. | Pin all actions including actions/checkout, actions/setup-python, astral-sh/setup-uv, and azure/webapps-deploy to their full immutable commit SHAs. |
| MEDIUM | maintainability | `.github/workflows/tool4_auto_testing.yml` | None | The TEST_MODE environment variable definition is visibly truncated in the provided YAML suggesting an incomplete or corrupted workflow file that could cause silent runtime failures. | Complete the TEST_MODE environment variable definition and add a validation step that explicitly checks required env vars are set before running the Python script. |
| LOW | maintainability | `.github/scripts/shared.py` | 14 | NOTIFY_EMAIL and SENDER_EMAIL default to a personal capco.com address meaning forgotten environment variable configuration silently routes all notifications to that individual. | Either make these variables required with no default or default to a shared distribution list address and document clearly that they must be overridden per deployment. |
| LOW | maintainability | `.github/workflows/tool2_tech_docs.yml` | None | Dependencies are installed with pip install anthropic requests without pinned versions meaning the workflow behaviour can change silently when new package versions are released. | Pin dependency versions in a requirements file or use uv with a lockfile consistent with the deploy workflow which already uses uv sync. |
| LOW | correctness | `.github/scripts/tool2_tech_docs.py` | None | The SYSTEM_ARCH prompt template is visibly truncated meaning the architecture document generation prompt is incomplete and will produce inconsistent or partial outputs. | Restore the full SYSTEM_ARCH prompt string and add a startup assertion that validates the prompt length exceeds a minimum threshold. |

## IaC Findings
- The deploy.yml workflow deploys to Azure App Service but no health check or smoke test step is defined after deployment to verify the service is healthy.
- No environment protection rules or manual approval gates are configured for the production deployment jobs in deploy.yml.
- The Azure App Service deployment uses publish profiles which are long-lived credentials; consider migrating to OIDC federated identity for keyless authentication.
- No resource tagging strategy is visible in any IaC or deployment configuration, making cost attribution and resource management difficult.
- There is no evidence of deployment slot swapping for zero-downtime releases in the Azure App Service deployment configuration.
- The workflow deploys API and frontend in parallel jobs with no post-deployment integration test to verify they work together correctly after release.

## Positive Observations
- Secrets are consistently sourced from environment variables and GitHub secrets rather than being hardcoded as literal values in the scripts.
- The clean_json utility function defensively strips markdown fences from Claude responses, reducing JSON parse failures in production.
- Workflow triggers are well-designed with multiple activation modes including PR events, scheduled cron, and manual dispatch providing good operational flexibility.
- The deploy workflow correctly gates deployment jobs on successful test completion using the needs dependency and conditional branch checks.
- Claude prompts include explicit output format contracts with field-level rules, reducing ambiguity and improving parse reliability.
- The shared.py module centralises cross-cutting concerns such as API clients, email, audit logging, and GitHub helpers avoiding code duplication across five tools.
- The UAT tool implements a two-mode architecture separating test generation from results analysis which is a clean separation of concerns.
- The tool4 auto-testing prompt correctly mandates the use of mocks for all external services preventing accidental real API calls during test generation.

---
_Auto-generated by AI Delivery Bot (claude-sonnet-4-6)_
