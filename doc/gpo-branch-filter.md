# GPO applicability by ALT branch

In the BaseALT Group Policies templates, enable **Apply this GPO on selected
ALT branches** and enter one exact branch name per row. The filter accepts
`pN` and `cNfM` names, such as `p9`, `p10`, `p11`, `p12`, `c9f2` and
`c10f2`. It also accepts `sisyphus`, `sisyphus_e2k`, `sisyphus_riscv64`,
`sisyphus_loongarch64` and `pN_loongarch64` (for example `p11_loongarch64`).
Base branches do not include their ports: to allow `sisyphus` and
`sisyphus_riscv64`, enter both separately. `p10_e2k` is not supported.

Computer and User Configuration are independent. Configure both to restrict
both parts of a GPO. Disabled and Not Configured impose no restriction.

The client uses `ALT_BRANCH_ID` from `/etc/os-release`, then from the
packaged `/usr/lib/os-release` if the system file has no branch field. If
neither file supplies the field, the client reads the branch prefix of
`DISTTAG` for the installed `rpm` package from the local RPM database. On
an architecture with a separate port, a base ID such as `sisyphus` or
`p11` requires a port DISTTAG matching the same branch family and
architecture. Check the installed metadata with:

```sh
rpm -q --qf '%{NAME} %{ARCH} %{DISTTAG}\n' rpm
```

The client does not use the network, product version or APT repositories
to determine the branch. Disabled and Not Configured skip OS branch detection.
For an enabled filter, an invalid branch field, inconclusive RPM data when
required, or an invalid filter prevents publication of the new policy snapshot.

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
