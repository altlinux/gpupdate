# Packaged GPUpdate Certificates

Machine-only ALT Linux plugin for public system TLS CA anchors. It does not
manage APT signing keys or repository URLs. Installing the RPM does not change
trust. See [Russian documentation](certificates.ru.md).

## Configure

The implementation is shipped with `gpoa-lib`, not a separate plugin RPM.
It needs `cryptography` 42 or newer and ALT `ca-trust`, which provides
`/usr/bin/update-ca-trust`.
Enable `Plugins=1` in a persistent Machine GPO. Certificates uses the same
activation rules as other plugins:

- An absent or non-list `PluginsList` does not restrict execution.
- If `PluginsList` is a list, it must contain `CertificatesApplier`.
- An empty list, a missing/disabled `Plugins` switch, or `--noplugins` prevents
  the plugin from running.

There is no additional CA-specific activation requirement. The plugin remains
Machine-only and runs in `before_packages`. Installing the RPM does not itself
apply policy; an enabled Machine pass can apply or withdraw managed trust.
`BaseALTCertificates.admx` and its English/Russian ADML are part of `admx-basealt`.

In **Certificates → Add trusted system CA certificates**, add
one explicit-value list row per public CA. The value name is `sha256-` followed
by the uninterrupted DER SHA-256 fingerprint; the value is single-line Base64
of that DER certificate. Transporting the pinned public certificate inline in
`Registry.pol` avoids a separate network read and any trust bootstrap loop.
Keys, bundles, URLs and non-CA certificates are not supported. Verify the
fingerprint through an independent trusted channel before saving the GPO.
The effective policy supports at most 32 distinct CA anchors, with no more than
4096 DER bytes per certificate.

The plugin owns only `gpupdate-ca-*.crt` files recorded in SDK state. Existing
files are never adopted. Multiple GPOs can retain the same certificate; when
the last contribution goes away, only the unchanged, owned anchor is removed.
With an SDK that preserves contributions by GPO, each contribution is validated
before identical certificates are merged. The matching SDK identifies the full
set of origins in a separate manifest so a hidden contribution cannot pass as
an identical duplicate. The old flat-only list remains readable during upgrades.
A snapshot with per-GPO records but no manifest is rejected without changing
trust; refresh Machine policy with the updated gpupdate/gpoa-lib pair.
The plugin stages changes with persistent recovery state, runs `update-ca-trust
extract`, and does not report readiness until the requested certificates are
in the generated TLS bundle. An invalid policy, missing state or manual drift
does not authorize removal of foreign files. Revoking an external copy remains
the administrator's responsibility.

Invalid certificate rows produce a warning and do not prevent other valid rows
from taking effect. Previously managed anchors are not removed during such a
pass. These row warnings do not block Packages. An incomplete policy snapshot or
a failure updating system trust is an error, not a skipped row, and blocks
Machine Packages while the plugin is enabled.
An effective Windows transport's unexpected fields or descendants are checked
before scoping can discard them. After Windows trust has been managed, a missing
Windows snapshot in a complete pass remains an error even when a native row is
rejected. A native projection mismatch is tolerated only for the exact rejected
row (or its known legacy text projection), not any invalid value sharing its name.

A modern partial local-only pass (`--nodomain` with a domain backend), including
its cached replay, cannot withdraw previously managed native or Windows anchors.
In contrast, a configured `local` backend's complete refresh publishes Windows
transport even with `--nodomain`; it can establish complete absence.
The existing journal cannot attribute every native anchor to local/domain input,
so removals wait for a complete pass. A completed empty configuration is a
successful withdrawal and does not by itself block Packages. User passes neither
apply Machine certificates nor automatically check Machine trust; User Packages
uses the trust already installed on the system.

Apply and verify trust before linking an APT Source GPO. There is no dependency
order between early plugins in the current GPUpdate SDK. The status factory
observes local state only; it does not contact the repository. Packages must
still validate HTTPS and signed APT metadata.

## Import from a standard Windows GPO

Upgrade `gpupdate` and `gpoa-lib` together. Use `registry-view=profile`
(the default) or `policy`, not `legacy`. Keep the certificate plugin enabled
and explicitly enable the Machine **Windows keys mapping for ALT Group Policies**
setting (`WindowsPoliciesMapping=1`). An unconfigured value does not enable
this import. An existing explicit `1` also enables it after the upgrade.
Other Windows mappings and the native ALT `TrustedCA` policy are unchanged.

In the Windows GPO editor, use **Computer Configuration → Policies → Windows
Settings → Security Settings → Public Key Policies → Trusted Root
Certification Authorities → Import**. Select the public root CA certificate
after independently verifying its fingerprint. The ALT client reads the
certificate from the applicable GPO's `Machine/Registry.pol`; copying Base64
and a fingerprint into the ALT template is not needed.

Only valid self-signed machine root CAs without unsupported trust restrictions
are imported. User certificates, intermediates, PFX, autoenrollment and Windows
distrust policies are not mapped. Unsupported restrictions prevent the affected
Windows import and produce a warning. Malformed or incomplete policy does not
authorize removal of previously managed anchors. To withdraw the Windows
contributions, disable mapping and successfully refresh Machine policy while
the plugin is still enabled. An identical certificate still contributed by
another applicable GPO or by the native ALT policy is retained.

## Application logs

Application events use the `CertificatesApplier` prefix and the
`certificates_applier` translation domain:

- INFO `I00001`: application started.
- INFO `I00002` / `I00003`: trust updated / already matches the policy.
- INFO `I00004`: no CA policy or managed anchors; application skipped.
- WARNING `W00010`: invalid rows skipped and managed CA removals deferred.
- ERROR `E00020` / `E00021`: policy validation / trust update failed.

Warnings and the frontend's coded `W61` summary obey the configured log level;
use direct `gpoa --loglevel 2` (INFO) or `3` (WARNING) to see them. They are no
longer repeated as unconditional plain-text `Warning:` lines. Optional row
rejections still do not block Packages.

`desired_count` counts requested policy anchors, not all CAs trusted by the
system. Partial results include the total `skipped_count`, whether managed
trust changed, and a safe diagnostic for the first skipped row. Failure logs
identify the stage and exception type without recording arbitrary exception
text. Certificate contents, Base64 DER and raw policy values are not logged.
Read-only `status()` does not emit application events or change trust/state.

## Migration from the external development plugin

The packaged handler keeps the class `CertificatesApplier`, module
name `certificates_applier`, all registry branches, the owned anchor filenames,
and `ResourceStateStore` namespace `certificates` / resource `system-ca-anchors`.
Do not delete the state database or recapture existing anchors during migration.
Previously managed trust can be observed, reconciled and safely withdrawn.

New SDKs ignore the old `/usr/lib/gpoa/plugins/certificates_applier.py` during
ordinary plugin loading and automatic SDK discovery. It cannot override or
run alongside the packaged writer. The old Python import paths are retained
as compatibility shims in the retired external repository.

Earlier packaged builds required explicit `CertificatesApplier` membership in
`PluginsList`; that additional restriction has been removed. Existing
`Plugins=1` configurations without a list now run Certificates on the next
Machine pass. Before refreshing policy, review the configured CA assignments
and managed trust, or restrict `PluginsList` if this is not intended. Keep other
required plugins in that list. Windows Root import still separately requires
`WindowsPoliciesMapping=1`; the native ALT `TrustedCA` policy does not.

Use `ApplierPluginRunner` handler name `certificates` for explicit application
and read-only status. Explicit administrative application, like other built-in
handlers, does not consult GPO activation flags; User execution is unsupported.
The plugin still runs in `before_packages`, not the display manager's late
phase. Explicit SDK status remains available for read-only observation; the User
early phase does not invoke it.

Release packaging must include the built-in handler's runtime dependencies.
Templates are provided by `admx-basealt`. The external plugin and template RPMs
were never released, so no RPM replacement or template ownership migration is
needed.

## Development

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=gpoa_lib:. \
    python3 -B -m unittest gpoa_lib.test.test_certificates \
    gpoa_lib.test.test_packaged_certificates \
    gpoa_lib.test.test_packaged_certificates_native -v
```

Run the template contract tests in `admx-basealt/tests` and validate its policy
files with `admx-lint`. Do not use a full live `gpupdate` run as a smoke test.
Run tests with real trust extraction only
in a sandbox whose system trust paths and SDK state are private.
