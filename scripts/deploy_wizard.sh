#!/usr/bin/env sh
# POSIX interactive setup, invoked by deploy.sh.

deployment_wizard() {
  printf 'DeltaRAG setup\nDeployment mode [lite/full/demo, default lite]: '
  read -r wizard_mode
  wizard_mode=${wizard_mode:-lite}
  case "$wizard_mode" in
    lite|full|demo) ;;
    *) echo "Choose lite, full or demo." >&2; return 2 ;;
  esac
  set -- "--$wizard_mode"
  if [ "$wizard_mode" = full ]; then
    printf 'Components [default postgres, optional qdrant,rustfs,redis,docling]: '
    read -r wizard_components
    set -- "$@" --components "${wizard_components:-postgres}"
  fi
  if [ "$wizard_mode" != demo ]; then
    printf 'Model provider [cloud/ollama, default cloud]: '
    read -r wizard_model
    case "${wizard_model:-cloud}" in
      ollama) set -- "$@" --ollama ;;
      cloud) ;;
      *) echo "Choose cloud or ollama." >&2; return 2 ;;
    esac
  fi
  printf 'Public hostname for automatic HTTPS [blank for local HTTP]: '
  read -r wizard_domain
  if [ -n "$wizard_domain" ]; then
    set -- "$@" --domain "$wizard_domain" --proxy caddy
  else
    printf 'Local port [%s]: ' "$PORT"
    read -r wizard_port
    set -- "$@" --port "${wizard_port:-$PORT}"
  fi
  if [ "$wizard_mode" != demo ]; then
    echo "Configure your model and credentials in Studio after startup."
  fi
  printf '\nsh %s' "$(shell_quote "$REPO_ROOT/scripts/deploy.sh")"
  for option in "$@"; do printf ' %s' "$(shell_quote "$option")"; done
  printf '\nStart this deployment? [y/N] '
  read -r wizard_answer
  case "$wizard_answer" in
    y|Y|yes|YES) exec sh "$REPO_ROOT/scripts/deploy.sh" "$@" ;;
  esac
}
