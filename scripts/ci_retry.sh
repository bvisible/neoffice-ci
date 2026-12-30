# Retry a command a few times. Sourced by the steps of .github/workflows/frappe-app-ci.yml:
#
#     . ~/ci_retry.sh
#     retry bench get-app ...
#
# Why: `bench init` and `bench get-app` download from GitHub, PyPI and the yarn registry, and a registry that answers
# "502 Bad Gateway" for a minute failed the whole run of an app whose code nobody had touched (09.10.2026, `yarn
# install`, a push of one of our apps): a red CI, an issue on the tracker, a morning spent on nothing. A real error
# (a commit that does not install) fails every attempt the same way and still fails the run, a little later.
#
# CI_RETRY_ATTEMPTS (default 5: three of them lasted a quarter of an hour, and the network of our CI machine stayed poor longer
# than that on 23.12.2026, two suites lost before their first test) and CI_RETRY_DELAY (seconds before the second attempt, default 20, doubled after each
# failure) exist so that the tests do not wait. Only the first word of the command is printed: the arguments of a
# `bench get-app` carry an access token.
#
# Sourcing it also makes the downloads of the step patient. The tools give up on a connection that is slow to open long
# before the network is down: Node after 250 ms per address (« AggregateError [ETIMEDOUT] » from `yarn install`), uv after
# 10 s (« client error (Connect): operation timed out »). On 23.12.2026 the CI machine of the Mac mini opened its
# connections in 1 to 5 s for hours, and suites went red one after the other before their first test. What a caller has
# set itself is kept.
export UV_HTTP_CONNECT_TIMEOUT="${UV_HTTP_CONNECT_TIMEOUT:-60}"
export UV_HTTP_TIMEOUT="${UV_HTTP_TIMEOUT:-180}"
export UV_HTTP_RETRIES="${UV_HTTP_RETRIES:-8}"
export PIP_DEFAULT_TIMEOUT="${PIP_DEFAULT_TIMEOUT:-120}"
export PIP_RETRIES="${PIP_RETRIES:-8}"
export YARN_NETWORK_TIMEOUT="${YARN_NETWORK_TIMEOUT:-600000}"
# A Node that does not know the option refuses to start at all: it is asked first.
_ci_patient_node="${NODE_OPTIONS:+$NODE_OPTIONS }--network-family-autoselection-attempt-timeout=10000"
if NODE_OPTIONS="$_ci_patient_node" node -e 0 >/dev/null 2>&1; then
  export NODE_OPTIONS="$_ci_patient_node"
fi
unset _ci_patient_node

retry() {
  local attempts="${CI_RETRY_ATTEMPTS:-5}" delay="${CI_RETRY_DELAY:-20}" attempt=1 status
  until "$@"; do
    status=$?
    if [ "$attempt" -ge "$attempts" ]; then
      echo "::error::'$1' failed $attempt times, giving up"
      return "$status"
    fi
    echo "::warning::attempt $attempt of '$1' failed (exit $status), trying again in ${delay}s"
    sleep "$delay"
    attempt=$((attempt + 1))
    delay=$((delay * 2))
  done
}

# What a failed attempt left of an app in the bench goes before the next one: apps/<name>, written with dashes and with
# underscores. Called first inside what `retry` repeats, from the bench's folder:
#
#     get_it() { forget_app "$dep"; bench get-app "$dep" ...; }
#
# `bench get-app` clones a repository named with dashes under that name, renames the folder to the app's own name
# (neoffice-theme -> neoffice_theme), then installs it, and its --overwrite looks at the first name only. On 30.12.2026 an
# install died after the rename because a shared cache had just been emptied, and each of the four attempts that followed
# stopped on « [Errno 39] Directory not empty »: a passing failure had become a sure one.
forget_app() {
  [ -n "${1:-}" ] || return 0
  rm -rf -- "apps/${1//_/-}" "apps/${1//-/_}"
}
