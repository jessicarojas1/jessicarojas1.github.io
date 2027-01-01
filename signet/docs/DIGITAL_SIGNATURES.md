# Digital signature guide

## Four different things

| | What it proves | Key |
|---|---|---|
| **Electronic signature** | That somebody who could open the link or account agreed, with consent, time and method in the evidence | None. The drawn or typed name is a picture |
| **Certificate signature** | That the holder of a personal certificate signed exactly this content | The signer's, in their browser |
| **Organization seal** | That the document left your Signet in this state | The organization's. It never stands for a person |
| **Trusted timestamp** | That a signature existed at a time, according to an independent service | The timestamp service's |

Evidence, the certificate of completion and the interface name them separately.

## Standards

| Topic | Implementation |
|---|---|
| Format | PAdES (`ETSI.CAdES.detached`), CMS, SHA-256 |
| Profile | B-B. With `SIGNET_TSA_URL`: B-T. With the signer's OCSP answers or CRLs stored in the file: material for B-LT |
| Several signatures | Each one is an incremental update. Earlier ones stay valid |
| Certification | The seal is a certification signature without permitted changes, if it is the only signature. Otherwise it is an approval signature that locks all fields (FieldMDP) |
| Signed uploads | Only certificate signature fields can be added. If the author certified the file with no changes allowed, nobody can sign it, and Signet says so |
| Archive timestamps (B-LTA) | Not implemented |

Libraries: pyHanko for the format, `cryptography` (OpenSSL) for the algorithms. No cryptography of our own.

## How a signer's key stays private

1. The browser opens the `.p12` or `.pfx` file. The server receives only the certificate chain.
2. The server checks the certificate, prepares the document and returns what has to be signed.
3. The browser signs it with the private key and returns the signature.
4. The server verifies the signature against the certificate before it puts it into the document.

Checks: validity period, key usage, key strength, email address or UPN of the recipient (can be switched off in
Signing rules), revocation according to `SIGNET_REVOCATION_MODE`. With `soft`, a missing answer does not stop
the signature; with `hard` it does. Revocation is checked at the time of signing.

Files that protect the key with RC2 or 3DES are refused. Export them again with AES:

    openssl pkcs12 -legacy -in old.p12 -nodes -out temp.pem && openssl pkcs12 -export -in temp.pem -out new.p12 && rm temp.pem

`temp.pem` contains the key without protection. Do this on an encrypted disk.

## Smart cards, CAC/PIV, HSM, certificate stores

A web page cannot reach a smart card or the certificate store of Windows or macOS. Signet does not pretend
otherwise. What exists and what does not:

| | State |
|---|---|
| Certificate file | Works |
| Smart card, CAC/PIV, Windows store | Needs a small program on the signer's computer. **Not available.** The server side is ready for it: `/signing/{id}/certificate/prepare` and `/complete` take a signature from any source |
| Seal with a file | Works |
| Seal with Azure Key Vault or Managed HSM (RSA) | Written, **not tested against Azure** |
| Seal with a PKCS#11 HSM | Not available |
| Remote signing services | Not available |

## Set up the seal

1. Get a certificate for the organization, for document signing, from your own authority or a public one. Only an
   authority on Adobe's trust list is trusted in Acrobat without further steps.
2. File: `SIGNET_SEAL_P12_PATH`, `SIGNET_SEAL_P12_PASSWORD`. Key Vault: `SIGNET_SEAL_KEYVAULT_URL`,
   `SIGNET_SEAL_KEYVAULT_KEY`, `SIGNET_SEAL_CERT_PATH` (PEM, own certificate first), and the permission to sign.
3. Restart web and worker. Health and jobs shows "Organization seal".

Without a seal, documents are completed and hashed but carry no signature of the organization. Changes can
then only be found by comparing the hash.

Renew the certificate before it expires. Old documents keep their old seal; a timestamp service is what keeps
them verifiable afterwards.

## Check a signature without Signet

Adobe Acrobat, or any validator that knows PAdES. With tools on the command line:

    pdfsig document.pdf                 # Poppler
    pyhanko sign validate --pretty-print --trust root.pem document.pdf

Our tests extract the signature and let OpenSSL verify it, without our code
(`test_openssl_verifies_the_signatures_without_our_code`).
