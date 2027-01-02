class DuplicateAccountError(Exception):
    """A user with one of the supplied identifiers already exists."""

class InvalidPasswordError(ValueError):
    """The submitted password does not meet the password policy."""

class InvalidCredentialsError(Exception):
    """The submitted credentials are invalid."""

class GoogleSignInError(Exception):
    """Google did not return a usable verified identity."""
