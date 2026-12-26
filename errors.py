"""Application errors that can be explained and handled by the user."""


class AlsaError(Exception):
    """Expected application error (invalid input, sold-out journey, expired session, etc.). Display the message as written."""


