# GuicedEE shared workflows

SonarCloud analysis is paused pending self-hosted SonarQube. The shared
projects workflow skips scanner setup, submission and automatic quality gate
lookups. Existing callers can keep their project inputs. No scanner token
is passed to the coverage verifier during the pause.

Maven verification and publishing rules remain in place. Coverage-enabled
builds still require executed tests and a fresh, mapped JaCoCo report for the
verified revision. The receipt marks import as paused and the gate as unavailable.
Run `python -B -m unittest discover -s tests/coverage -v` to check both modes.

Configure the self-hosted scanner and API endpoints before lifting the pause.
The existing scanner targets SonarCloud.
