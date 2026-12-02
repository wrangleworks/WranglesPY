# Dedicated OpenAI credentials for live tests

Issue [#1301](https://github.com/wrangleworks/WranglesPY/issues/1301) moves the
OpenAI test workload off the shared GitHub provider secret. The test interface
remains `OPENAI_API_KEY`. No application credential lookup changes.

The `pytest` and `test-container` jobs in `ci.yml`, and `pytest`, `pytest-macos`
and `test-container` in `publish-tagged.yml`, call the same local action. It
assumes a dedicated AWS reader role using GitHub OIDC, retrieves one exact
Secrets Manager ARN, masks the value, validates it, and exports it to subsequent
steps. Missing configuration, retrieval failure, an empty value or an invalid
key stops the job before the live test step. There is no shared-key fallback.

The retrieval step receives the temporary AWS credentials explicitly. They do
not replace the separate AWS credentials used by connector tests. The AWS
Secrets Manager action uses its own SDK, so this also works in the CI test image,
whose Botocore installation retains only the S3 service data. The image build
does not receive the OpenAI key.

## Provisioning and rollout

An administrator with OpenAI project/key management and AWS IAM/Secrets Manager
access must complete the following before this change is ready to merge:

1. Create a designated WranglesPY **test-only** OpenAI project/service account
   credential with the permissions required by the live tests. Configure its
   budget and usage monitoring. Do not copy an existing shared provider key.
2. Store the key as a raw `SecretString` in AWS Secrets Manager in the test
   account/region. Use the console or an approved secret injection tool; do not
   place the value in a command argument, GitHub variable, issue, artifact or
   committed JSON file. JSON-wrapped secrets are deliberately rejected.
3. Create a dedicated GitHub OIDC reader role. Grant only
   `secretsmanager:GetSecretValue` on this secret's **complete ARN**, including
   its generated suffix. Do not grant `ListSecrets` or use a prefix wildcard.
   For a customer-managed KMS key, also grant `kms:Decrypt` on that key, restricted
   through Secrets Manager and the secret encryption context. The action's
   inline session policy must then also include the matching KMS permission;
   the checked-in policy assumes the default Secrets Manager encryption key.
4. Configure workflow-specific OIDC trust as described below. This requires a
   coordinated update to the repository's existing publisher-role trust.
5. Set repository Actions variables `OPENAI_TEST_ROLE_ARN` and
   `OPENAI_TEST_SECRET_ARN`. Use the existing `AWS_REGION` variable. The helper
   requires the role and secret to be in the same account and the configured
   region to match the secret ARN. These variables contain identifiers only.
6. Validate CI on the feature PR, then the main push/container path after merge.
   Validate tagged-release matrix, macOS and container paths on the next planned
   release. Do not create a production tag or dispatch a publishing workflow just
   to test this credential migration.
7. Record successful run links and the **public OpenAI project/key ID** in the
   evidence table below and link them from #1301/#1016. Confirm usage attribution
   in the provider report. Remove the obsolete GitHub OpenAI secret only after
   checking other workflows and consumers.

### Workflow-specific OIDC trust

The repository currently uses the default mutable subject format. That format
identifies the repository and ref/PR context, but does **not** distinguish
workflow files. Merely allowing `repo:wrangleworks/WranglesPY:*` does not satisfy
the workflow-scoping requirement.

Use a coordinated subject template containing `repo`, `context`, and
`workflow_ref`. Before changing the GitHub template, update the existing
CodeArtifact publishing/development role trust to accept its corresponding new
subjects. Otherwise the repository-wide template change would break existing
OIDC publishing. Keep the same repository/ref restrictions on those roles.
The intended repository template is:

```json
{"use_default": false, "include_claim_keys": ["repo", "context", "workflow_ref"]}
```

For the dedicated test role, require audience `sts.amazonaws.com` and restrict
the new subject to the repository and these workflow/ref combinations:

```text
repo:wrangleworks/WranglesPY:pull_request:workflow_ref:wrangleworks/WranglesPY/.github/workflows/ci.yml@refs/pull/*/merge
repo:wrangleworks/WranglesPY:ref:refs/heads/main:workflow_ref:wrangleworks/WranglesPY/.github/workflows/ci.yml@refs/heads/main
repo:wrangleworks/WranglesPY:ref:refs/heads/dev:workflow_ref:wrangleworks/WranglesPY/.github/workflows/ci.yml@refs/heads/dev
repo:wrangleworks/WranglesPY:ref:refs/tags/v*:workflow_ref:wrangleworks/WranglesPY/.github/workflows/publish-tagged.yml@refs/tags/v*
```

Use `StringEquals` for the audience and `StringLike` for the subject allowlist.
Verify the issued **non-secret claims**, without printing the JWT, against the
trust policy during rollout. These jobs do not select a GitHub environment;
adding an environment changes the subject context and requires updating trust.
Only trusted, reviewed PR code should be allowed to run with provider credentials.
Fork PRs that cannot obtain the required credentials fail before live tests; do
not switch to `pull_request_target` to bypass that boundary.

Keep the existing publishing trust valid while switching templates, verify both
publishing and test flows, then remove obsolete subject alternatives. Never
broaden the test reader role to other repositories or workflow paths to make a
failed run pass.

References: [GitHub OIDC subject customization](https://docs.github.com/en/actions/reference/security/oidc),
[AWS credential action](https://github.com/aws-actions/configure-aws-credentials),
[Secrets Manager action](https://github.com/aws-actions/aws-secretsmanager-get-secrets).

## Rollout evidence

No dedicated credential or IAM role has been provisioned by this code change.
Live acceptance remains pending until the administrator fills in this table.

| Evidence | Verified value/link |
| --- | --- |
| Public OpenAI test project ID | Pending provisioning |
| Public OpenAI test key ID (never the key value) | Pending provisioning |
| Workflow-specific OIDC trust and existing publisher compatibility | Pending administrator validation |
| CI matrix run | Pending provisioning |
| Main push/container run | Pending merge and provisioning |
| Tagged-release matrix/macOS/container run | Pending next planned release |
| OpenAI usage attribution (#1016) | Pending usage report |

Rotate by replacing the secret value; subsequent jobs retrieve its current
version. On migration failure, fix the secret or scoped role and rerun. Do not
reintroduce a shared-key fallback. Reverting the workflow change restores the old
GitHub secret dependency only if that credential still exists; it does not undo
IAM or repository OIDC-template changes.
