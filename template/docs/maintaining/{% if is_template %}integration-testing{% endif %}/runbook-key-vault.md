# Integration Test Runbook (Azure Key Vault)

Every step of a run that tests `secrets_store: Azure Key Vault` against real Azure, and a
record of each run. It's not part of the per-release runbooks: run it when [When to Run
It](#when-to-run-it) applies, and add the run to [Test Records](#test-records). See
[Integration Testing](index.md) for the other runs.

!!! bug "Checkbox state isn't saved"
    You can tick the boxes as you go, but reloading or leaving the page clears them. Finish the
    list in one sitting.

## When to Run It

- A change to the Key Vault wiring: the `key-vault-secrets` and `key-vault-settings` actions
  and pipeline templates, or the Key Vault steps of the workflows and pipelines that read
  secrets.
- A major-version bump of `azure/login` or the `AzureKeyVault` pipeline task.

## What a Run Checks

Each run creates one Standard repo with `secrets_store: Azure Key Vault`, stores its secrets in
a vault under names that start with the repo's, and fills in the repo's Key Vault settings file
in its setup PR, which maps each secret to that name.

=== "GitHub"

    The setup PR's PR Validation reads `CODECOV_TOKEN` from the vault through a federated
    credential for pull requests, and uploads coverage. Monthly Maintenance's Copier Update
    Check reads `APPRISE_URL` through one for `main`.

=== "Azure DevOps"

    The setup PR's PR Validation, then Monthly Maintenance's Copier Update Check, Renovate,
    and Repo Health Check jobs, each read their secrets from the vault through a workload
    identity service connection.

## Before You Start

- [ ] The platform's own Before You Start steps are done: [GitHub](runbook-github.md#before-you-start)
  or [Azure DevOps](runbook-azdo.md#before-you-start). The run stores the same `CODECOV_TOKEN`
  (GitHub) or GitHub token (Azure DevOps) in the vault.
- [ ] Azure is set up in whichever way your account allows:

    === "Create a Temporary Vault"

        The run creates a key vault and a Microsoft Entra app registration in a resource group
        you name, plus, on Azure DevOps, a service connection that any pipeline may use. It
        grants the app read access to the run's secrets alone: Key Vault Secrets User on each
        secret in an Azure RBAC vault, or an access policy in an access-policy vault.

        Sign in to the Azure CLI with `az login`, as a user that can create app registrations
        and assign roles in the resource group (such as its Owner), and on Azure DevOps create
        service connections in the project. Then set the subscription and resource group,
        once, in this repo's `mise.local.toml`:

        ```toml
        [env]
        INTEGRATION_TEST_AZURE_SUBSCRIPTION = "<subscription-id>"
        INTEGRATION_TEST_AZURE_RESOURCE_GROUP = "<resource-group>"
        ```

    === "Use an Existing Vault"

        The run stores its secrets in a vault that already exists, and reads them as an
        identity that can already read every secret in it: on GitHub, an app registration
        you own, to which each run adds federated credentials; on Azure DevOps, a service
        connection that any pipeline may use. Cleanup removes the run's secrets and
        credentials.

        Sign in to the Azure CLI with `az login`, as an account that can list, set, and
        delete the vault's secrets, and on GitHub owns the app registration. Then set the
        subscription, vault, and identity, once, in this repo's `mise.local.toml`:

        ```toml
        [env]
        INTEGRATION_TEST_AZURE_SUBSCRIPTION = "<subscription-id>"
        INTEGRATION_TEST_AZURE_KEY_VAULT = "<vault>"
        # GitHub
        INTEGRATION_TEST_AZURE_CLIENT_ID = "<app-client-id>"
        # Azure DevOps
        INTEGRATION_TEST_AZDO_SERVICE_CONNECTION = "<service-connection>"
        ```

## Running the Test

- [ ] Start the run on each platform. With a temporary vault, run each platform once per
  permission model:

    === "GitHub"

        ```sh
        cd <template-repo-path>
        mise run integration-test-key-vault-gh
        mise run integration-test-key-vault-gh --permission-model access-policy
        ```

        Add `--owner <user-or-org>` to create the repo under another user or organization.

    === "Azure DevOps"

        ```sh
        cd <template-repo-path>
        mise run integration-test-key-vault-azdo
        mise run integration-test-key-vault-azdo --permission-model access-policy
        ```

    With an existing vault, run each platform's first command only.

- [ ] When each run finishes, its summary says "all checks passed". If a check failed, find
  out why in the run's log directory, which the run prints at its start and end. Fix the cause,
  clean up, and start again.
- [ ] Add the row each run's summary prints to [Test Records](#test-records), with a note on
  anything unusual, in a PR.

## Cleaning Up

- [ ] Delete what the runs made, and confirm when it asks: the repos (and on Azure DevOps,
  their pipelines), plus the vaults, app registrations, and service connections they created,
  or the secrets and federated credentials they added to an existing vault and app.

    === "GitHub"

        ```sh
        mise run integration-test-key-vault-cleanup-gh
        ```

        If the runs used `--owner`, add the same `--owner <user-or-org>` here.

    === "Azure DevOps"

        ```sh
        mise run integration-test-key-vault-cleanup-azdo
        ```

## Test Records

One row per run, newest last.

| Date | Template commit | Platform | Vault | Permission model | Result | Notes |
| --- | --- | --- | --- | --- | --- | --- |
