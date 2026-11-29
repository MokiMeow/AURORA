# Governance Commands

- `aurora-se governance bundle --evaluation docs/governance/bundles/lite_latest.json`
  Exports the evaluation with the ethics charter, SLO summaries, alert rules, optional SBOM and CVE artifacts, and a versioned SHA-256 manifest.

- `aurora-se governance verify bundle.json`
  Checks the manifest against every section and exits with status 1 on failure. It reports missing sections, unlisted sections, and checksum mismatches.

- `aurora-se governance policy bundle.json --require-integrity`
  Requires a valid manifest before evaluating the bias threshold and SBOM reference. By default, `policy` checks any manifest it finds and accepts legacy reports without a manifest.

- `aurora-se governance report --weekly` / `--monthly`  
  Generates weekly dashboards or monthly compliance overviews.

- `aurora-se governance compliance`  
  Parses `configs/compliance/soc2_checklist.yaml`, reporting framework status counts for audits.

Use these commands in conjunction with telemetry exports and incident runbooks to maintain compliance readiness.

For a release check, use `governance policy bundle.json --require-integrity --require-sbom-evidence`. The evidence flag requires a CycloneDX component inventory embedded in the bundle. An SBOM path by itself still works with the legacy policy. The check covers the document's basic structure and the bundle's section checksums. The producer remains responsible for full schema validation and inventory accuracy. [CycloneDX JSON reference](https://cyclonedx.org/docs/1.7/json/)

## Verify a release bundle

```powershell
aurora-se governance bundle --output artifacts/governance/bundle.json
$digest = (Get-FileHash artifacts/governance/bundle.json -Algorithm SHA256).Hash
aurora-se governance verify artifacts/governance/bundle.json --expected-sha256 $digest
```

Record the file digest in a trusted release record when publishing the bundle. At the receiving end, use the digest from that record with `verify --expected-sha256` or `policy --expected-sha256`. The expected digest covers the exact file bytes, including whitespace. The embedded manifest checks consistency between the bundle and its contents, and anyone who can edit the bundle can also regenerate that manifest.

Manifest version 1 hashes each top-level section using SHA-256 over its JSON representation with sorted object keys, compact separators, and ASCII escapes. Array order is significant. The design draws on [the BagIt manifest format](https://www.rfc-editor.org/rfc/rfc8493.html#section-2.1.3) and [SLSA's artifact digest verification](https://slsa.dev/spec/v1.2/verifying-artifacts#step-1-check-slsa-build-level).
