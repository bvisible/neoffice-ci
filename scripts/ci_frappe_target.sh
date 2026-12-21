# Where a bench for another Frappe MAJOR comes from: sourced by the build + tests jobs of frappe-app-ci.yml when the
# caller asks for `frappe_major` (neoffice-maintenance, Neoffice/Webshop note 46, lot 1.6).
#
# The fleet runs Frappe 15 on OUR fork (bvisible/frappe version-15) and that is what the workflow does without the input.
# Two benches for Frappe 16:
#   16        UPSTREAM frappe/frappe, frappe/erpnext and frappe/builder, each at the TAG the Mac mini's reference bench runs
#             (Frappe 16.65.0, 14.12.2026), so a red run says something about the app and not about a framework that moved
#             overnight. One place to move: change a pin here, push, every caller follows (a caller reads this file from
#             `main`, as it reads the other scripts of this repository).
#   fleet-16  OURS: what the fleet will run after its move (21.12.2026). Every fork at its branch version-16, which receives
#             each push of version-15 (carry-to-16.yml); an app that has no version-16 runs the same code on both majors and
#             is taken at version-15. Nothing is listed here: the branch is asked to GitHub, so an app that gets one follows.
#
# Usage, from a step of the workflow:
#     . ~/ci_frappe_target.sh
#     ci_frappe_target 16 "$python" "$node" "$upstream_preview"   # sets FRAPPE_PATH and FRAPPE_BRANCH, or fails
#     src=$(ci_frappe_dependency 16 erpnext "$AUTH")              # "<repository url> <tag or branch>", or fails
#   ($AUTH: "https://x-access-token:…@github.com/" for our private apps, or nothing.)
#
# Every refusal is a GitHub error annotation and a non-zero status: a caller that asks for a major this file does not know
# stops at once, before ten minutes of bench init.

CI_FRAPPE_16_FRAPPE_REF="v16.65.0"
CI_FRAPPE_16_ERPNEXT_REF="v16.63.0"
CI_FRAPPE_16_BUILDER_REF="v1.40.1"
CI_FRAPPE_16_PYTHON="3.14"
CI_FRAPPE_16_NODE="24"

ci_frappe_target() {
  local major="$1" python="$2" node="$3" upstream="$4"
  if [ "$upstream" = "true" ]; then
    echo "::error::frappe_major and upstream_preview are two different benches: ask for one of them"
    return 1
  fi
  case "$major" in
    16|fleet-16)
      if [ "${python#"$CI_FRAPPE_16_PYTHON"}" = "$python" ]; then
        echo "::error::Frappe 16 needs Python $CI_FRAPPE_16_PYTHON (python-version: \"$CI_FRAPPE_16_PYTHON\"), this call asks for $python"
        return 1
      fi
      if [ "$node" != "$CI_FRAPPE_16_NODE" ]; then
        echo "::error::Frappe 16 needs Node $CI_FRAPPE_16_NODE (node_version: \"$CI_FRAPPE_16_NODE\"), this call asks for $node"
        return 1
      fi
      if [ "$major" = "fleet-16" ]; then
        FRAPPE_PATH=https://github.com/bvisible/frappe
        FRAPPE_BRANCH=version-16
        echo "FRAPPE $major: frappe $FRAPPE_BRANCH from $FRAPPE_PATH (our fork), Python $python, Node $node"
      else
        FRAPPE_PATH=https://github.com/frappe/frappe
        FRAPPE_BRANCH="$CI_FRAPPE_16_FRAPPE_REF"
        echo "FRAPPE $major: frappe $FRAPPE_BRANCH from $FRAPPE_PATH (upstream, pinned), Python $python, Node $node"
      fi
      ;;
    *)
      echo "::error::no bench is known for Frappe $major (neoffice-ci/scripts/ci_frappe_target.sh knows: 16, fleet-16)"
      return 1
      ;;
  esac
}

# Where one of OUR apps comes from on Frappe 16: version-16 when the repository has it, version-15 when the same code runs
# on both. The repository is named with dashes or with underscores. A url that carries a token is never written to the log:
# the answer goes to the caller, the refusal names the app only.
ci_fleet_16_source() {
  local dep="$1" auth="${2:-https://github.com/}" name heads attempt
  for attempt in 1 2 3; do
    for name in "${dep//_/-}" "$dep"; do
      heads=$(git ls-remote --heads "${auth}bvisible/$name" refs/heads/version-16 refs/heads/version-15 2>/dev/null) || continue
      case "$heads" in
        *refs/heads/version-16*) echo "${auth}bvisible/$name version-16"; return 0 ;;
        *refs/heads/version-15*) echo "${auth}bvisible/$name version-15"; return 0 ;;
      esac
    done
    [ "$attempt" = 3 ] || sleep "${CI_FLEET_16_WAIT:-10}"
  done
  echo "::error::bvisible/$dep has neither version-16 nor version-15, or it cannot be read (FLEET_READ_TOKEN for a private app)" >&2
  return 1
}

# The dependency apps of an upstream Frappe 16 bench are upstream's, at the tag that goes with the pinned frappe. An app
# this file does not list is refused: ask for `fleet-16` to test beside our own apps.
ci_frappe_dependency() {
  local major="$1" dep="$2"
  case "$major:$dep" in
    fleet-16:*) ci_fleet_16_source "$dep" "${3:-}" ;;
    16:erpnext) echo "https://github.com/frappe/erpnext $CI_FRAPPE_16_ERPNEXT_REF" ;;
    16:builder) echo "https://github.com/frappe/builder $CI_FRAPPE_16_BUILDER_REF" ;;
    *)
      echo "::error::no source is known for the dependency '$dep' on Frappe $major (neoffice-ci/scripts/ci_frappe_target.sh)" >&2
      return 1
      ;;
  esac
}
