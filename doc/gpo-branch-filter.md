# GPO applicability by ALT branch

In the BaseALT Group Policies templates, enable **Apply this GPO on selected
ALT branches** and enter one allowed branch per row, for example `p10`, `p11`
or `sisyphus`. Computer and User Configuration are independent. Configure
both to restrict both parts of a GPO. Disabled and Not Configured impose no
restriction. Deploy a compatible `gpupdate` before relying on this policy.

The client uses `ALT_BRANCH_ID` from `/etc/os-release`, or from the packaged
`/usr/lib/os-release` if the system file has no branch field. It does not
infer a branch from the product version or configured APT repositories.
An invalid enabled filter or an unavailable branch prevents publication of
the new policy snapshot; do not use the filter on images without this field.

A branch mismatch keeps the GPT in its normal cache, but excludes that part
of the GPO from the active snapshot: registry settings, preferences and
scripts. Other applicable GPOs retain their precedence. If an assignment no
longer applies, any cleanup follows existing restoration and ownership rules.

Diagnostic records are under `/GPUpdate/Diagnostics/SkippedGPOs/<id>/` in
the compiled `policy` (Computer) or `policy<UID>` (User) database. Inspect the
target database, not the merged profile. Each record includes the reason,
current branch, allowed branches and GPT version. Policy values and payloads
are not copied to these records. Diagnostics are not application inputs or
part of `Previous`.

After moving to another branch, run a normal policy refresh, Machine before
User. `--noupdate` will not reapply a snapshot evaluated on a different
branch. A normal refresh reevaluates the filter even when a cached GPT still
has the current version.
