#!/usr/bin/env bash
# The security checks CI runs, runnable locally. Needs Docker; pip-audit needs uv.
#
#   scripts/security_scan.sh all | semgrep | trivy-fs | trivy-config | trivy-image |
#                            gitleaks | hadolint | pip-audit
#
# Scanner images are pinned by digest. Accepted findings, each with its reason, are listed in
# .trivyignore.yaml, .gitleaks.toml and next to the code (`nosemgrep: rule-id - reason`).
set -euo pipefail
cd "$(dirname "$0")/.."

SEMGREP=semgrep/semgrep:1.190.0@sha256:7addb2e70ff1a67e571b3b5ace219c6148b3cb0ba533008a6e1cf5d6ef164402
TRIVY=aquasec/trivy:0.77.0@sha256:6c905f47039ccead7e05e9c452b9a880e02d5a410d7eb6b70fa71fd9f7f54a36
GITLEAKS=zricethezav/gitleaks:v8.30.1@sha256:c00b6bd0aeb3071cbcb79009cb16a60dd9e0a7c60e2be9ab65d25e6bc8abbb7f
HADOLINT=hadolint/hadolint:v2.17.0-debian@sha256:60a367c4f6679361127a2ab02bf783bbcea8f08bc6abc244416824423861c92b
IMAGES=${IMAGES:-finguard:dev finguard-ui:dev}

trivy() {
  docker run --rm -v "$PWD:/src:ro" -v finguard-trivy-cache:/root/.cache \
    -v /var/run/docker.sock:/var/run/docker.sock:ro -w /src "$TRIVY" "$@"
}

semgrep() {
  # .semgrepignore lists what is not scanned, and why.
  docker run --rm -v "$PWD:/src:ro" -w /src "$SEMGREP" semgrep scan --error --quiet \
    --metrics=off --config p/security-audit --config p/owasp-top-ten --config p/python \
    --config p/typescript --config p/react --config p/dockerfile --config p/docker-compose \
    --config p/github-actions --config p/secrets
}
trivy-fs() {
  trivy fs --quiet --scanners vuln,secret --severity MEDIUM,HIGH,CRITICAL --exit-code 1 \
    --ignorefile .trivyignore.yaml --skip-dirs .venv --skip-dirs ui/node_modules --skip-dirs secrets --skip-files .env .
}
trivy-config() {
  trivy config --quiet --severity MEDIUM,HIGH,CRITICAL --exit-code 1 \
    --ignorefile .trivyignore.yaml --skip-dirs .venv --skip-dirs ui/node_modules .
}
trivy-image() {
  # Only vulnerabilities that have a fix: the others cannot be acted on here.
  for image in $IMAGES; do
    trivy image --quiet --scanners vuln,secret --severity HIGH,CRITICAL --ignore-unfixed \
      --exit-code 1 --ignorefile .trivyignore.yaml "$image"
  done
}
gitleaks() { # the whole git history, not just the current files
  docker run --rm -v "$PWD:/src:ro" -w /src -e GIT_CONFIG_COUNT=1 \
    -e GIT_CONFIG_KEY_0=safe.directory -e GIT_CONFIG_VALUE_0=/src \
    "$GITLEAKS" git --no-banner --redact --config .gitleaks.toml .
}
hadolint() {
  for file in Dockerfile ui/Dockerfile; do
    [ ! -f "$file" ] || docker run --rm -i "$HADOLINT" hadolint --failure-threshold info - <"$file"
  done
}
pip-audit() { # the locked production and development dependencies
  uv export --locked --no-emit-project --format requirements-txt --quiet >/tmp/finguard-requirements.txt
  uvx pip-audit@2.10.1 --require-hashes --disable-pip -r /tmp/finguard-requirements.txt
}

case "${1:-}" in
all) for check in semgrep trivy-fs trivy-config trivy-image gitleaks hadolint pip-audit; do
  echo "== $check"
  "$check"
done ;;
semgrep | trivy-fs | trivy-config | trivy-image | gitleaks | hadolint | pip-audit) "$1" ;;
*)
  sed -n '2,8p' "$0"
  exit 2
  ;;
esac
