class DuplicateAccountError(Exception):
    """A user with one of the supplied identifiers already exists."""

class InvalidPasswordError(ValueError):
    """The submitted password does not meet the password policy."""