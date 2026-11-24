# Windows root CA fixture

`windows-root-ca.pol` is the unmodified `Machine/Registry.pol` emitted by
Windows GPMC after importing one disposable self-signed public CA into the
Trusted Root Certification Authorities store of an unlinked test GPO.
It contains 29 empty `REG_NONE` entries and one `REG_BINARY` `Blob`, no
private key. Do not import it into a live trust store.

- Registry.pol SHA-256: `8bc66b447c0b64d346b122c6de4e64ce13e25b46f3d94a26ef4706ca45d9e9d7`
- Certificate DER SHA-256: `ab8d1ce5efa686aa7675999746aace0ab1a63eed439714056723ded73763cad3`
- Windows thumbprint: `DA2A8FF36CCC24A30BCC9C4DBFD01B3D8964AE60`

The test uses a fixed time within the CA's validity period.
