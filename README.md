# GuicedEE shared workflows

The projects workflow requires Maven verification before publishing. Callers may
set `reportSnapshotSonar` for snapshot-only pushes to master. Scanner failures
then produce a warning and a job summary. The default remains blocking. Pull
requests, releases and automatic quality gates retain their existing checks.
Verify the scanner outcome separately from the snapshot upload in Actions.
