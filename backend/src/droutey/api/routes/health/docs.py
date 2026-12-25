"""API docs for the health checks."""

from droutey.api.docs import RouteDocs, Tag

TAG = Tag("Health", "Checks for load balancers and container platforms. They need no login.")

LIVE = RouteDocs(
    summary="Check that the process is up",
    description="Always answers while the process runs. It does not check the database.",
    returns="The process is up.",
)
READY = RouteDocs(
    summary="Check that the app can serve requests",
    description="Runs a small database query, with a limit of 2 seconds.",
    returns="The database answers.",
)
