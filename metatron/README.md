# GuicedEE Metatron CI pool

The pool polls GuicedEE Actions and launches up to ten disposable one-job runners
for jobs labelled metatron-guiced-ci. GitHub-hosted runners remain available
through GUICED_CI_RUNNER=ubuntu-latest. The controller uses the signed-in
Metatron account's GitHub CLI and Docker Desktop. It does not share the NE1 or
Dark Factory runner groups.

The organization variable selects the default for participating repositories.
A repository variable with the same name overrides it. ProNexaSuite has a
repository-level setting, so change that setting separately when selecting
GitHub-hosted runners for that repository.

The scheduled task starts the controller at sign-in and retries every five
minutes. A stop file beside pool.py prevents new runners. Existing jobs
finish independently. Check pool.log and GitHub runner group 4 for status.
The pool retires orphaned offline runners and idle runners after ten minutes.
Each runner gets an isolated rootless Docker sidecar, Docker Compose, the native
build tools, and Azure CLI with the Container Apps extension.
Build the image with Dockerfile in this directory before starting the pool.

Security: the runner group is restricted to selected private repositories and
public repositories are disabled. Public-repository jobs use GitHub-hosted
runners. Only add private repositories whose contributors and workflow changes
are trusted; disposable containers are not a complete isolation boundary.
