# Where a bench for another Frappe MAJOR comes from: sourced by the build + tests jobs of frappe-app-ci.yml when the
# caller asks for `frappe_major` (neoffice-maintenance, Neoffice/Webshop note 46, lot 1.6).
#
# The fleet runs Frappe 15 on OUR fork (bvisible/frappe version-15) and that is what the workflow does without the input.
# Frappe 16 is not ours yet: the bench is built on UPSTREAM frappe/frappe, frappe/erpnext and frappe/builder, each at the
# TAG the Mac mini's reference bench runs (Frappe 16.65.0, 14.12.2026), so a red run says something about the app and not
# about a framework that moved overnight. One place to move: change a pin here, push, every caller follows (a caller
# reads this file from `main`, as it reads the other scripts of this repository).
#
# Usage, from a step of the workflow:
#     . ~/ci_frappe_target.sh
#     ci_frappe_target 16 "$python" "$node" "$upstream_preview"   # sets FRAPPE_PATH and FRAPPE_BRANCH, or fails
#     src=$(ci_frappe_dependency 16 erpnext)                      # "<repository url> <tag>", or fails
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
    16)
      if [ "${python#"$CI_FRAPPE_16_PYTHON"}" = "$python" ]; then
        echo "::error::Frappe 16 needs Python $CI_FRAPPE_16_PYTHON (python-version: \"$CI_FRAPPE_16_PYTHON\"), this call asks for $python"
        return 1
      fi
      if [ "$node" != "$CI_FRAPPE_16_NODE" ]; then
        echo "::error::Frappe 16 needs Node $CI_FRAPPE_16_NODE (node_version: \"$CI_FRAPPE_16_NODE\"), this call asks for $node"
        return 1
      fi
      FRAPPE_PATH=https://github.com/frappe/frappe
      FRAPPE_BRANCH="$CI_FRAPPE_16_FRAPPE_REF"
      echo "FRAPPE $major: frappe $FRAPPE_BRANCH from $FRAPPE_PATH (upstream, pinned), Python $python, Node $node"
      ;;
    *)
      echo "::error::no bench is known for Frappe $major (neoffice-ci/scripts/ci_frappe_target.sh knows: 16)"
      return 1
      ;;
  esac
}

# The dependency apps of a Frappe 16 bench are upstream's, at the tag that goes with the pinned frappe. An app this file
# does not list is refused: the fleet's forks of the other dependencies are Frappe 15 branches, and none of them has been
# proven on Frappe 16.
ci_frappe_dependency() {
  local major="$1" dep="$2"
  case "$major:$dep" in
    16:erpnext) echo "https://github.com/frappe/erpnext $CI_FRAPPE_16_ERPNEXT_REF" ;;
    16:builder) echo "https://github.com/frappe/builder $CI_FRAPPE_16_BUILDER_REF" ;;
    *)
      echo "::error::no source is known for the dependency '$dep' on Frappe $major (neoffice-ci/scripts/ci_frappe_target.sh)" >&2
      return 1
      ;;
  esac
}
