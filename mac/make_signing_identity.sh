#!/bin/bash
# Makes the app's own code-signing identity once (a self-signed certificate + key in the login keychain), so every
# rebuild is signed the same way. macOS remembers permissions (e.g. "access files on a removable volume") by the
# signature; with the old throwaway (ad-hoc) signature each rebuild looked like a new app and was asked again.
# Only for signing this app on this Mac; it isn't trusted for anything else. build_app.sh calls this when it's missing.
set -e
NAME="VisView signing"   # no apostrophe: openssl drops it from the certificate name
if security find-certificate -c "$NAME" >/dev/null 2>&1; then echo "Signing identity already there: $NAME"; exit 0; fi
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
cat > "$TMP/cert.conf" <<CONF
[req]
distinguished_name = dn
x509_extensions = ext
prompt = no
[dn]
CN = $NAME
[ext]
basicConstraints = critical, CA:false
keyUsage = critical, digitalSignature
extendedKeyUsage = critical, codeSigning
CONF
/usr/bin/openssl req -x509 -newkey rsa:2048 -nodes -days 7300 -keyout "$TMP/key.pem" -out "$TMP/cert.pem" -config "$TMP/cert.conf" 2>/dev/null
PASS=$(/usr/bin/openssl rand -hex 16)
/usr/bin/openssl pkcs12 -export -inkey "$TMP/key.pem" -in "$TMP/cert.pem" -name "$NAME" -out "$TMP/id.p12" -passout "pass:$PASS" 2>/dev/null
# -T: codesign may use the key without asking each time
security import "$TMP/id.p12" -k "$HOME/Library/Keychains/login.keychain-db" -P "$PASS" -T /usr/bin/codesign >/dev/null
echo "Made signing identity: $NAME"
