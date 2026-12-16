# Workshop

The catalog lists reviewed built-in provider records and their expected targets and effects. Listing reads metadata and artifact bytes. The host enables selected providers for an Engine workspace. A package found on disk and a completed synthetic test have their own statuses. The catalog keeps runtime availability unverified until the provider is selected and exercised.

Use an absolute host policy file outside the workspace. The host controls this file and the CLI arguments. The agent can provide standard input.

```json
{
  "root": "/absolute/private/workspace",
  "providers": ["csv-orders", "workshop-sha256"],
  "allow_new": true,
  "allow_originals": false,
  "permission_version": "1"
}
```

```sh
printf '%s\n' '{"capability":"data.orders"}' |
  genesis-hands catalog --host-config /absolute/host.json
```

The host file may set `quota_bytes` and opt into `allow_candidate_tests`. Built-in constructor settings belong in `provider_options`. For example, the host supplies a loopback `origin` and a trusted Chromium executable for `web-playwright-draft`. The host can pin each selected built-in's catalog artifact digest in `provider_pins` for deployments where the source and configuration must stay fixed. Effective provider versions also bind the loaded provider version. Review a new preview whenever the provider or its configuration changes.

The CLI loads the provider named by the operation. A workflow loads and checks every provider named by its steps. Plain file operations and recovery use the core directly. An absent optional provider fails the operation that requires it and leaves other operations available.

## Authorize quotation prices

The trusted host must set prices separately for either Office quotation provider, even when the result is a new output bundle. The selected provider checks that exact price decision against the quotation before it renders. Supply the price in the host file under the exact provider name.

```json
{
  "provider_options": {
    "workbench.office": {"approved_unit_price_usd": 21},
    "office.offer": {"approved_currency": "TRY", "approved_unit_prices": {"probe": "21.75", "setup": "102.50"}}
  }
}
```

These examples assume the host also lists the corresponding names in `providers`. The WORKBENCH integer in request parameters is the proposed amount. The offer's decimal amounts come from its input file. The preview and apply commands report `price_approval_required` if the selected provider lacks the relevant host price setting. The offer also requires an explicit host-approved currency. A changed host price or currency requires a new preview. When an Office provider is selected directly or by a workflow, the CLI checks its runtime before opening the journal. Missing dependencies return `provider_unavailable`.

## Apply a reviewed plan

```sh
genesis-hands preview --host-config /absolute/host.json < request.json > plan.json
genesis-hands apply --host-config /absolute/host.json < plan.json
printf '%s\n' '{"key":"orders-001"}' |
  genesis-hands status --host-config /absolute/host.json
```

`preview` accepts the Engine request and returns the complete plan. `apply` receives that plan unchanged. For a plan that requires a human decision, the trusted caller adds `--confirm` with the digest of the reviewed plan. An original-writing preview can use `{"key":"edit","operations":[{"op":"write","path":"price.txt","text":"21"}]}` within a host workspace that allows originals. The host reviews the complete plan before confirmation. Use `preview-undo` and a fresh host approval for recovery. Keep plans out of shared logs because they can include private input values.

## Reuse two capabilities

The packaged example runs the same workflow twice with fresh keys and targets. Its first provider filters synthetic orders and calculates totals in integer cents. Its second provider computes the SHA-256 of the resulting CSV. The output bundle contains both files and the example independently checks the checksum against the saved table.

```sh
python3 -m genesis_hands.workshop.demo workflow
```

The host defines workflows in the optional `workflows` list. Each entry declares `name`, input role names in `inputs`, ordered `steps` and final `outputs`. A step gives its `id`, `capability`, exact `provider`, input bindings, and fixed `params`. A binding references `input/<role>` or `<earlier-step>/<output>`. Each run maps logical input roles to authorized source paths. The workflow's effective version binds the definition and the activated provider versions. The Engine rejects a previous plan if either changes.

Workflows use deterministic providers with byte inputs and outputs and explicit positive verification. A provider that has external or in-place effects cannot be part of this workflow adapter. Directly affected files are owned by the Engine transaction.

## Test and approve a new candidate

```sh
python3 -m genesis_hands.workshop.demo candidate
```

The example creates a Python candidate in a temporary workspace. A trusted program independently supplies a synthetic input and expected output. The test runs in a networkless Bubblewrap namespace and verifies the output against the expected bytes outside that process. Test receipts contain the tested source digest and identity. The trusted program reviews and binds that record, then explicitly opens a sandboxed `CandidateProvider` for the Engine. The candidate stays inside the sandbox on every render and verification.

The example then tests and authorizes a new version. An old plan fails stale and the refreshed plan completes. The example prints statuses, source digests and case counts.

For a local candidate test through the CLI, the host selects the source file under the authorized workspace and grants `allow_candidate_tests`. The fixture describes known synthetic bytes as base64.

```sh
genesis-hands candidate-test --host-config /absolute/host.json \
  --candidate /absolute/private/workspace/candidate.py < fixture.json
```

```json
{"fixtures":[{"inputs":{"source":"QWJj"},"params":{},"expected":{"result.txt":"QUJD"}}]}
```

The candidate exports a `provider` object or module-level `name`, `version`, `render` and `verify`. A test receipt cannot activate the provider through JSON. A trusted Python host decides separately through `Catalog.activate` with the reviewed record and source bytes. Candidate testing requires Linux Bubblewrap and a system Python. When the sandbox cannot start, the test fails. Tests exercise specified fixtures and resource boundaries. The host still reviews the code and the exact artifact before activation.

The Python API can enumerate entry point metadata from explicit directories using `discover_entry_points`. That API does not import the modules or activate the providers.
