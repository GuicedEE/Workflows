# GuicedEE Metatron CI pool

The pool polls GuicedEE Actions and launches up to ten disposable one-job runners
for jobs labelled metatron-guiced-ci. GitHub-hosted runners remain available
through GUICED_CI_RUNNER=ubuntu-latest. The controller uses the signed-in
Metatron account's GitHub CLI and Docker Desktop. It does not share the NE1 or
Dark Factory runner groups.

The scheduled task starts the controller at sign-in and retries every five
minutes. A stop file beside pool.py prevents new runners. Existing jobs
finish independently. Check pool.log and GitHub runner group 4 for status.
The pool retires orphaned offline runners and idle runners after ten minutes.
The runner image provides Java, Python and Git. Workloads requiring a Docker
daemon need an isolated Docker service before routing them to this pool.
