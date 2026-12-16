# Private issue reporting

The footer opens a text-only report form. A Cloudflare Worker verifies the submission and creates an issue in a **separate private GitHub repository**. Visitors do not need a GitHub account. Scientific analysis and reporting use separate routes and Durable Objects; the analysis container has no reporting credentials.

**Initial state: disabled.** The code does not create the GitHub repository, configure accounts, or deploy itself. Complete the setup below before enabling it. An incomplete configuration leaves the form unavailable instead of accepting reports that cannot be delivered.

## 1. Create the private inbox

Create `xdanekp/cloneardo-feedback` on GitHub with **Private** visibility and Issues enabled. A short description such as “Private user feedback for Cloneardo” is sufficient. Keep source code and sequencing data in their existing locations. Disable Actions for this feedback repository; reports must never trigger workflows or execute submitted text. Add only the maintainers who need access, and enable two-factor authentication on their accounts. Keep the repository private throughout its lifetime, including after reports are closed.

Create a **fine-grained personal access token** restricted to this repository alone, with **Issues: read and write** and the automatically required **Metadata: read** permission. Do not select the Cloneardo source repository or grant contents, workflows or administration permissions. Set an expiry and arrange renewal. The code accepts fine-grained `github_pat_` tokens; it cannot inspect the token's actual permissions, so repository selection and scope are operator responsibilities. See [GitHub's issue-creation permissions](https://docs.github.com/en/rest/issues/issues#create-an-issue).

Reports appear under that repository's **Issues** tab. Select **Watch → Custom → Issues** and enable email in your own [notification settings](https://docs.github.com/en/subscriptions-and-notifications/get-started/configuring-notifications). Notifications depend on your GitHub settings. An anonymous reporter is not a GitHub participant: reply separately using their optional email address if appropriate. Posting a GitHub comment does not automatically email them.

## 2. Configure Turnstile and Worker secrets

Create a **Managed** Cloudflare Turnstile widget restricted to `cloneardo.sabatinisuite.com`. Use a real site key and secret; the production configuration rejects the documented dummy-key prefixes. Server validation checks success, hostname, action `report_issue` and the report UUID in `cdata`. See [server-side validation](https://developers.cloudflare.com/turnstile/get-started/server-side-validation/).

In `wrangler.jsonc`, confirm these non-secret values:

| Variable | Value |
| --- | --- |
| `FEEDBACK_ENABLED` | Keep `"false"` until setup is complete; then use `"true"` |
| `FEEDBACK_ORIGIN` | `https://cloneardo.sabatinisuite.com` (no trailing slash) |
| `FEEDBACK_GITHUB_REPOSITORY` | `xdanekp/cloneardo-feedback` |
| `FEEDBACK_TURNSTILE_SITE_KEY` | The widget's public site key |

Using the Cloudflare dashboard's **encrypted secret** fields is the simplest way to add these three Worker bindings:

- `FEEDBACK_GITHUB_TOKEN`: the fine-grained GitHub token.
- `FEEDBACK_TURNSTILE_SECRET`: the Turnstile widget secret.
- `FEEDBACK_HASH_SECRET`: a cryptographically random secret with at least 32 characters, independent of the other credentials.

Alternatively, after local Wrangler sign-in, its interactive secret commands prompt for each value:

```powershell
npx --no-install wrangler secret put FEEDBACK_GITHUB_TOKEN
npx --no-install wrangler secret put FEEDBACK_TURNSTILE_SECRET
npx --no-install wrangler secret put FEEDBACK_HASH_SECRET
```

These commands change the hosted Worker configuration; run them when you are ready to configure production. Never put secrets in `wrangler.jsonc`, browser JavaScript, Git, screenshots, command arguments or chat. See [Workers secrets](https://developers.cloudflare.com/workers/configuration/secrets/). A password manager's random generator can supply the hash secret. For a local PowerShell alternative, this copies 32 random bytes as Base64 directly to the clipboard without printing them:

```powershell
$feedbackBytes = New-Object byte[] 32
$feedbackRng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
try { $feedbackRng.GetBytes($feedbackBytes) } finally { $feedbackRng.Dispose() }
Set-Clipboard -Value ([Convert]::ToBase64String($feedbackBytes))
[Array]::Clear($feedbackBytes, 0, $feedbackBytes.Length)
Remove-Variable feedbackBytes, feedbackRng
```

Paste into the encrypted secret field and clear the clipboard afterward. Rotating the hash secret invalidates existing rate hashes and report fingerprints; reconcile unconfirmed reports first. Rotate the GitHub and Turnstile credentials when compromised or expired.

Deploy the reviewed Worker **and** web container through your normal release process. The new `ISSUE_REPORTS` binding and `v4` SQLite Durable Object migration must be included; retain earlier migrations. Do not merge or push `main` as part of setup without the repository owner's approval. Setting public variables in the dashboard alone can be overwritten by a later Wrangler deployment, so keep non-secret values consistent with the reviewed configuration.

## 3. Verify activation

Before enabling, run `npm test` and the Python suite described in the README. A Worker dry run (`npx --no-install wrangler deploy --dry-run --outdir .test-deps/worker-check`) checks bundling without publishing. Automated tests use simulated GitHub, Turnstile and durable storage; they do not prove live credentials or account settings are correct.

If Docker is unavailable, add `--containers-rollout=none` to that dry-run command to validate the Worker only. This does not validate or rebuild the web container; the release pipeline must still build and test it.

After configuring and deploying, open the footer form and send one clearly labelled test report without sensitive information. Confirm that:

1. Turnstile completes and the form confirms receipt with a report reference.
2. The issue appears only in the private feedback repository, with the expected text and no analysis data.
3. Optional technical details are absent when unchecked. They contain only browser family/major, page category and app version when checked.
4. Your GitHub notification arrives, and the analysis/demo still works.

If the form says it is disabled, check the exact variable names, HTTPS origin, site key and three secrets. If verification fails, check the widget's allowed hostname and matching site key/secret. A repository that is public, archived, missing, mismatched or has Issues disabled is rejected before posting. An expired or incorrectly scoped GitHub token also prevents delivery.

## Privacy and abuse controls

The widget loads only after someone opens a configured report form. The report includes the entered description (10–5,000 characters), optional email, optional allowlisted technical details, a random report ID and submission time. No FASTQ, reference, guide, clone name, file name, analysis result, full browser user-agent, URL query string or logs are attached to the GitHub report automatically. Normal browser requests and the verification service still expose network information to Cloudflare. Users can also paste sensitive material themselves; the form asks them not to. Attachments and unrecognized fields are rejected.

The Worker requires same-origin JSON POSTs, checks the Cloudflare client-IP header and verifies Turnstile on the server. It caps the streamed body at 24 KiB and bounds upstream requests. User text is written as indented code blocks, so submitted Markdown, HTML, images and mentions are not rendered as active content. GitHub requests use a fixed API host and configured repository; redirects are not followed. Errors do not expose credentials or upstream response bodies. No public report-reading endpoint exists.

Durable fixed-window limits apply across restarts: **10 attempts per IP per 10 minutes**, **100 attempts globally per minute**, **1,000 attempts globally per UTC day**, **5 new report reservations per IP per hour**, and **100 new report reservations globally per UTC day**. Failed delivery reservations count; matching receipt retries do not consume additional report reservations, but still consume attempt limits. People sharing an IP share its limits. Fixed windows can permit bursts around a boundary. Cloudflare's existing edge protections remain relevant for volumetric attacks; these application limits are not a complete DDoS or billing guarantee.

The reporting Durable Object stores rate counters and receipt metadata only: opaque ID, keyed payload fingerprint, state, expiry and issue number. IP keys use a secret HMAC with a daily input and never store the raw IP. This is pseudonymous metadata, not a claim of anonymous processing. Report text, email and Turnstile tokens are not stored in this object or intentionally logged. They pass through Cloudflare in memory, and successful reports are stored on GitHub. Review provider logging settings and avoid adding request-body logging. Cloudflare and GitHub process data under their own service and privacy terms.

Receipts expire after **3 days**, rate counters at their window boundary, and an hourly alarm removes expired records even without new submissions. Provider backups have separate retention; SQLite Durable Objects support [point-in-time recovery for up to 30 days](https://developers.cloudflare.com/durable-objects/api/sqlite-storage-api/). Decide and communicate a suitable private-inbox retention policy before activation; closing a GitHub issue does not delete its description or email. Maintainers should remove personal information when it is no longer needed and handle deletion requests according to their responsibilities. Restrict access to both provider accounts and keep MFA enabled.

## Interrupted delivery and recovery

The UI confirms success only when GitHub has confirmed creation or a retry finds the matching issue. There is no background queue containing report text. A rejected or unconfirmed send keeps the draft **in that browser tab's memory**; closing the dialog keeps it, but reloading or closing the page loses it. Drafts are not placed in local storage or session storage.

After an uncertain send, fields remain read-only and **Retry same report** keeps the original UUID and content. The server checks its receipt and the latest 300 private issues for a generated marker. If GitHub accepted the first send but its response was lost, the retry confirms the existing issue without creating another. An uncertain GitHub POST is never blindly repeated within the receipt window. A definite rejection, such as a GitHub 403, allows a new attempt after the configuration is fixed.

If a retry still cannot confirm delivery, the form does **not** claim that a report was filed. Copy the reference and text before leaving the page. A maintainer can inspect the private inbox for that reference and resolve the delivery uncertainty; no automatic replay will occur. Only after establishing that no issue exists should a new report be submitted. Duplicate prevention is bounded by the 3-day receipt lifetime and the listing window, not an unlimited exactly-once guarantee. Editing or deleting the marker in an issue before a lost acknowledgement is reconciled can prevent confirmation.

To stop new reporting, set `FEEDBACK_ENABLED` to `"false"` and redeploy the configuration. This does not delete existing private GitHub issues. Keep credentials scoped, review inbox membership periodically, and renew expiring tokens. Account security, visibility changes, retention decisions and live smoke testing require operator action; code alone cannot guarantee them.
