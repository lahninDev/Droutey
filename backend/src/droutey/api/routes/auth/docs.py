"""API docs for auth."""

from droutey.api.docs import RouteDocs, Tag
from droutey.errors.auth import INVALID_CREDENTIALS, TOO_MANY_LOGIN_ATTEMPTS, WRONG_CURRENT_PASSWORD

TAG = Tag("Auth", "Log in and out of the admin API, check the session and change the admin password.")

LOGIN = RouteDocs(
    summary="Log in",
    description=(
        "Checks the admin password and starts a session. This endpoint needs no session.\n\n"
        "The session is stored in the `droutey_session` cookie. The cookie is `HttpOnly`, "
        "`SameSite=Strict` and limited to `/api`. It is also `Secure`, unless the server turns that off. "
        "A session lasts 12 hours by default, and using it does not extend it.\n\n"
        "Failed logins are limited over a 5 minute window: 5 from one IP address, or 30 in total. "
        "At the limit, even the correct password is refused. The `Retry-After` header says how many "
        "seconds to wait. A successful login clears the count for that IP address, but not the total."
    ),
    returns="Logged in. The session cookie is set.",
    errors=(INVALID_CREDENTIALS, TOO_MANY_LOGIN_ATTEMPTS),
)
LOGOUT = RouteDocs(
    summary="Log out",
    description="Ends the current session and clears its cookie. Other sessions stay logged in.",
    returns="Logged out.",
)
GET_SESSION = RouteDocs(
    summary="Get the current session",
    description="Returns when the current session ends. Use it to check whether you are logged in.",
    returns="The current session.",
)
CHANGE_PASSWORD = RouteDocs(
    summary="Change the admin password",
    description=(
        "Sets a new admin password. You must send the current one.\n\n"
        "Every other session is ended. The session that makes this request stays logged in."
    ),
    returns="The password was changed.",
    errors=(WRONG_CURRENT_PASSWORD,),
)
