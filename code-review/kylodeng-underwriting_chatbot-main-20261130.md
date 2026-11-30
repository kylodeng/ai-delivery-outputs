# Code Review Report
**Source:** kylodeng/underwriting_chatbot-main
**Context:** 20261130
**Generated:** 2026-11-30 21:08 UTC
**Score:** 62/100 | **Recommendation:** `REQUEST_CHANGES`

## Summary
The codebase implements a well-structured AI-assisted delivery pipeline with five Claude-powered tools, but contains several security and maintainability concerns including hardcoded email addresses, missing error handling, potential secret exposure, and incomplete code snippets.

## Findings
| Severity | Category | File | Line | Issue | Recommendation |
|---|---|---|---|---|---|
| HIGH | security | `.github/scripts/shared.py` | 13 | Hardcoded personal email address kylo.deng@capco.com is embedded directly in source code as a default value for NOTIFY_EMAIL and SENDER_EMAIL. | Remove hardcoded email defaults from source code and require them to be set exclusively via repository secrets or environment variables with no fallback. |
| HIGH | security | `.github/scripts/shared.py` | 9 | Using os.environ with direct key access for ANTHROPIC_API_KEY, GH_TOKEN, and SENDGRID_API_KEY will raise unhandled KeyError exceptions if secrets are missing, potentially leaking partial error context. | Use os.environ.get with explicit validation and raise a descriptive error that does not echo the key name or any secret value. |
| HIGH | security | `.github/workflows/tool1_code_review.yml` | 23 | All five workflow files hardcode the personal email kylo.deng@capco.com as NOTIFY_EMAIL directly in the workflow YAML, which is committed to version control. | Replace hardcoded email values in all workflow files with a repository secret such as secrets.NOTIFY_EMAIL. |
| HIGH | security | `.github/workflows/tool5_uat.yml` | None | The workflow_dispatch trigger accepts a uat_results_path input that is used to fetch a file from the output repo, creating a potential path traversal risk if the value is not sanitised. | Validate and sanitise the uat_results_path input in the Python script to ensure it cannot reference paths outside the intended directory. |
| HIGH | correctness | `.github/scripts/shared.py` | None | The get_repo_files function definition is truncated mid-sentence in the provided code, indicating incomplete implementation that could cause runtime failures. | Ensure the complete implementation of get_repo_files is present and covers pagination, error handling, and file size limits. |
| MEDIUM | security | `.github/workflows/tool5_uat.yml` | None | The create event trigger fires on creation of any branch or tag, not just release branches, which could cause unintended UAT pack generation and unnecessary API cost or secret usage. | Add a branch filter or a job-level if condition to restrict the create trigger to branches matching a release naming convention such as release. |
| MEDIUM | security | `.github/scripts/tool1_code_review.py` | None | The extract_json function processes raw Claude API responses that could contain adversarially injected content if the reviewed code contains prompt injection payloads. | Strictly validate the parsed JSON structure against an expected schema before using any values, and never execute or eval content from the response. |
| MEDIUM | maintainability | `.github/scripts/tool2_tech_docs.py` | None | The SYSTEM_ARCH prompt string is truncated mid-sentence, indicating the full prompt is missing from the provided code. | Restore the complete SYSTEM_ARCH prompt and add a unit test or CI check to validate that all prompt constants are non-empty strings. |
| MEDIUM | maintainability | `.github/scripts/tool3_business_docs.py` | None | The SYSTEM prompt template uses Python f-string-style placeholders such as project_name and version but these are plain string literals and will not be interpolated automatically. | Replace the static string with an explicit format call or f-string at the point of use to ensure placeholders are populated correctly. |
| MEDIUM | correctness | `.github/scripts/tool4_auto_testing.py` | None | The SYSTEM_GAP JSON template is truncated mid-string, meaning the prompt sent to Claude will be malformed and produce unpredictable or empty output. | Complete the SYSTEM_GAP prompt string and add a startup assertion or test to verify all system prompt constants are well-formed before making API calls. |
| MEDIUM | correctness | `.github/scripts/tool5_uat.py` | None | The SYSTEM_ANALYSE JSON template is truncated mid-string, which will result in a malformed prompt being sent to Claude and an unparseable response. | Complete the SYSTEM_ANALYSE prompt and add integration tests that validate the full prompt strings are syntactically correct JSON templates. |
| MEDIUM | performance | `.github/scripts/shared.py` | 26 | A new Anthropic client instance is created on every call to call_claude, which adds unnecessary overhead when multiple Claude calls are made within a single workflow run. | Instantiate the Anthropic client once at module level or use a module-level singleton to reuse the connection across multiple calls. |
| MEDIUM | maintainability | `.github/scripts/shared.py` | 17 | The MODEL constant is hardcoded as claude-sonnet-4-6 with no environment variable override, making it difficult to change the model without a code change. | Read the model name from an environment variable with claude-sonnet-4-6 as the default so it can be overridden per workflow without code changes. |
| LOW | maintainability | `.github/workflows/tool1_code_review.yml` | None | The pip install command installs anthropic and requests without pinned versions, which can cause non-reproducible builds if package APIs change between runs. | Add a requirements.txt with pinned versions and use pip install -r requirements.txt in all workflow files to ensure reproducible dependency resolution. |
| LOW | maintainability | `.github/scripts/tool1_code_review.py` | 1 | Multiple scripts use a sys.path.insert hack to import shared.py rather than a proper package structure or PYTHONPATH configuration. | Create a proper Python package or set PYTHONPATH in the workflow environment variable to avoid fragile path manipulation in every script. |
| LOW | correctness | `.github/workflows/tool4_auto_testing.yml` | None | The workflow path filter triggers on all py js and ts files at the repository root, which may cause the workflow to run on files that are not source code such as config or build scripts. | Narrow the path filter to specific source directories such as src and lib rather than matching all files with a given extension at the root. |

## IaC Findings
- No explicit permissions block is defined in any workflow file, meaning jobs run with the default token permissions which may be broader than necessary.
- The GH_TOKEN secret is granted to all five workflows without scoping, so a compromise of any workflow could expose the token to all repository operations.
- There is no concurrency group defined in any workflow, allowing multiple parallel runs that could cause race conditions when writing to the output repository.
- The on-create trigger in tool5_uat.yml has no branch protection filter, meaning the workflow fires on every tag creation including automated dependency update tags.
- No timeout-minutes is set on any job, so a hung Claude API call or network issue could consume Actions minutes indefinitely.
- The output repository name ai-delivery-outputs is hardcoded across all workflows rather than being a shared organisation-level variable, making it hard to change.

## Positive Observations
- Secrets are correctly sourced from GitHub Actions secrets and injected as environment variables rather than being hardcoded as credential values.
- The clean_json utility function defensively strips markdown fences from Claude responses, improving robustness of JSON parsing.
- All five tools write outputs to a dedicated output repository rather than committing directly to the source repository, providing good separation of concerns.
- Workflow triggers are well-designed with multiple activation modes including pull_request, schedule, and workflow_dispatch for each tool.
- The SYSTEM prompts include explicit rules about not inventing content and flagging unknowns with TODO markers, reducing AI hallucination risk.
- The UAT tool correctly separates generation and analysis modes, enabling a clean two-phase testing workflow.
- The GH_HEADERS dictionary centralises GitHub API authentication in one place, avoiding duplication across the codebase.
- The write_audit_entry function indicates audit logging is implemented for all tool executions, supporting compliance and traceability.

---
_Auto-generated by AI Delivery Bot (claude-sonnet-4-6)_
