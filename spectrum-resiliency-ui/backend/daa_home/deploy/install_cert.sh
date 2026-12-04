#!/usr/bin/env bash
# Install the certificate the PKI team returned for this server, point nginx at it, and reload.
#   sudo bash deploy/install_cert.sh cert.pem [chain.pem] [fqdn]
# cert.pem  : the server certificate (PEM; a .cer/.crt in Base64 is the same thing)
# chain.pem : intermediate + root CA certificates (PEM). Optional if the cert file already contains them.
set -euo pipefail
CERT="${1:?server certificate file}"; CHAIN="${2:-}"; FQDN="${3:-$(hostname -f)}"
DIR=/etc/ssl/daa; KEY="$DIR/privkey-$FQDN.pem"; CONF=/etc/nginx/conf.d/data_analysis_agent.conf
[[ -f "$KEY" ]] || { echo "No key $KEY: run deploy/make_csr.sh first (the cert must match that key)"; exit 1; }
if grep -q "BEGIN CERTIFICATE" "$CERT"; then CERT_PEM="$CERT"; else
  CERT_PEM=/tmp/daa_cert.pem; openssl x509 -inform der -in "$CERT" -out "$CERT_PEM"; fi
# the certificate must belong to our key
[[ "$(openssl x509 -noout -modulus -in "$CERT_PEM" | openssl md5)" == "$(openssl rsa -noout -modulus -in "$KEY" | openssl md5)" ]] \
  || { echo "This certificate does not match $KEY"; exit 1; }
echo "Certificate subject/SAN:"; openssl x509 -noout -subject -ext subjectAltName -dates -in "$CERT_PEM"
cat "$CERT_PEM" > "$DIR/fullchain.pem"
if [[ -n "$CHAIN" ]]; then
  if grep -q "BEGIN CERTIFICATE" "$CHAIN"; then cat "$CHAIN" >> "$DIR/fullchain.pem"; else openssl x509 -inform der -in "$CHAIN" >> "$DIR/fullchain.pem"; fi
fi
cp "$KEY" "$DIR/privkey.pem"; chmod 600 "$DIR/privkey.pem"; chmod 644 "$DIR/fullchain.pem"
sed -i "s|^\(\s*server_name\s\+\).*;|\1$FQDN;|" "$CONF"
sed -i "s|add_header X-Frame-Options DENY always;|add_header X-Frame-Options SAMEORIGIN always;|" "$CONF"
nginx -t && systemctl reload nginx
echo "Installed. Open https://$FQDN/ (the browser must trust the issuing CA; corporate PKI roots normally are)."
