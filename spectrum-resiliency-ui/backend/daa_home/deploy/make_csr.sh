#!/usr/bin/env bash
# Create a private key and a certificate signing request (CSR) for THIS server's own DNS name, to send to the
# corporate PKI team. Run with sudo. The key never leaves the server. Nothing in nginx changes until
# install_cert.sh installs the certificate the PKI team returns.
#
#   sudo bash deploy/make_csr.sh                 # uses `hostname -f`, e.g. dukebidc96.corp.cox.com
#   sudo bash deploy/make_csr.sh other.name.com  # or an explicit name
set -euo pipefail
FQDN="${1:-$(hostname -f)}"
SHORT="$(echo "$FQDN" | cut -d. -f1)"
DIR=/etc/ssl/daa
mkdir -p "$DIR"; chmod 755 "$DIR"
KEY="$DIR/privkey-$FQDN.pem"; CSR="$DIR/$FQDN.csr"
if [[ -f "$KEY" ]]; then
  echo "Key $KEY already exists; reusing it (delete it first to generate a new one)."
else
  openssl genrsa -out "$KEY" 2048 >/dev/null 2>&1
  chmod 600 "$KEY"
fi
openssl req -new -key "$KEY" -out "$CSR" -sha256 \
  -subj "/CN=$FQDN/O=Charter Communications/OU=Data Platform" \
  -addext "subjectAltName=DNS:$FQDN,DNS:$SHORT" \
  -addext "extendedKeyUsage=serverAuth" \
  -addext "keyUsage=digitalSignature,keyEncipherment"
echo
echo "CSR written to $CSR for CN=$FQDN (SAN: $FQDN, $SHORT). Send the text below to the PKI team"
echo "and ask for a server certificate (PEM/Base64) plus the issuing CA chain:"
echo
cat "$CSR"
echo
echo "When it comes back:  sudo bash deploy/install_cert.sh /path/to/cert.pem /path/to/chain.pem"
